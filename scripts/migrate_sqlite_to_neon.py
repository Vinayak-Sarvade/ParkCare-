"""Reusable, transactional SQLite-to-Neon PostgreSQL migration script for ParkCare.

Safety guarantees:
- Creates an atomic, non-overwriting timestamped hot backup of the source SQLite DB.
- Opens and reads the source SQLite database strictly in read-only mode (`?mode=ro`).
- Validates source SQLite tables/columns against SQLAlchemy models before migration.
- Verifies foreign-key integrity both before migration (SQLite) and after insert (target DB).
- Creates PostgreSQL schema directly from SQLAlchemy metadata without duplicate park seeding.
- Wraps schema creation, inserts, sequence resets, and verification in one transaction.
- Refuses duplicate runs if any destination table already contains records.
- Verifies row counts, media filename sets, byte sizes, and SHA-256 hashes (without leaking secrets/bytes).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Boolean, DateTime, LargeBinary, create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.engine.url import make_url

# Ensure project root is importable when invoked as `python scripts/migrate_sqlite_to_neon.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import models as _registered_models  # noqa: F401, E402
from app.extensions import db  # noqa: E402
from config import INSTANCE_DIR, normalize_database_url  # noqa: E402

# Foreign-key parent-to-child insertion order across all 7 ParkCare tables
MIGRATION_TABLE_ORDER: tuple[str, ...] = (
    "users",
    "parks",
    "uploaded_media",
    "complaints",
    "assignments",
    "status_history",
    "notifications",
)

# Authoritative FK checks: (child_table, fk_column, parent_table, nullable)
FOREIGN_KEY_RULES: tuple[tuple[str, str, str, bool], ...] = (
    ("complaints", "user_id", "users", False),
    ("complaints", "park_id", "parks", True),
    ("assignments", "complaint_id", "complaints", False),
    ("assignments", "worker_id", "users", False),
    ("assignments", "assigned_by", "users", False),
    ("status_history", "complaint_id", "complaints", False),
    ("status_history", "changed_by", "users", False),
    ("notifications", "user_id", "users", False),
    ("notifications", "complaint_id", "complaints", True),
)


def parse_args() -> argparse.Namespace:
    """Parse optional CLI flags for safe migration execution."""
    parser = argparse.ArgumentParser(
        description="Safely migrate ParkCare records from local SQLite to Neon PostgreSQL.",
    )
    parser.add_argument(
        "--sqlite-path",
        default=os.environ.get("SQLITE_DB_PATH", "").strip() or str(INSTANCE_DIR / "parkcare.db"),
        help="Path to the source SQLite database (default: instance/parkcare.db).",
    )
    parser.add_argument(
        "--backup-dir",
        default=str(PROJECT_ROOT / "backups"),
        help="Directory where the timestamped SQLite hot backup is stored (default: backups/).",
    )
    parser.add_argument(
        "--hostaddr",
        default=os.environ.get("PGHOSTADDR", "").strip() or None,
        help="Optional resolved IPv4/IPv6 address passed to libpq while preserving TLS SNI.",
    )
    return parser.parse_args()


def _reserve_unique_backup_path(backup_dir: Path) -> Path:
    """Atomically reserve a unique backup filename that never overwrites an existing file."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    for suffix_idx in range(0, 1000):
        suffix = f"_{suffix_idx}" if suffix_idx > 0 else ""
        candidate = backup_dir / f"parkcare_pre_neon_{stamp}{suffix}.db"
        try:
            fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError("Unable to reserve a unique SQLite backup filename.")


def create_sqlite_hot_backup(sqlite_path: Path, backup_dir: Path) -> Path:
    """Create a consistent timestamped backup without modifying or overwriting backups."""
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")

    backup_path = _reserve_unique_backup_path(backup_dir)
    source_uri = f"file:{sqlite_path.resolve().as_posix()}?mode=ro"
    src_conn = sqlite3.connect(source_uri, uri=True)
    dst_conn = sqlite3.connect(str(backup_path))
    try:
        src_conn.backup(dst_conn)
    except Exception:
        dst_conn.close()
        src_conn.close()
        if backup_path.exists():
            backup_path.unlink()
        raise
    dst_conn.close()
    src_conn.close()
    return backup_path


def resolve_postgres_engine(hostaddr: str | None = None) -> tuple[Engine, str]:
    """Load DATABASE_URL from .env/environment and build a PostgreSQL engine safely."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    raw_url = os.environ.get("DATABASE_URL", "").strip()
    if not raw_url:
        raise ValueError("DATABASE_URL is missing. Configure your Neon URL in .env or host env.")

    normalized_url = normalize_database_url(raw_url)
    parsed = make_url(normalized_url)
    if not parsed.drivername.startswith("postgresql"):
        raise ValueError("DATABASE_URL must point to a PostgreSQL database (postgresql://...).")

    connect_args: dict[str, Any] = {"connect_timeout": 15}
    if hostaddr:
        connect_args["hostaddr"] = hostaddr

    engine = create_engine(
        normalized_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    safe_target = (
        f"driver={parsed.drivername}, db={parsed.database or 'unknown'}, "
        f"sslmode={parsed.query.get('sslmode', 'default')}"
    )
    return engine, safe_target


def coerce_sqlite_value(value: Any, col_type: Any) -> Any:
    """Normalize SQLite scalar values to strict PostgreSQL column types."""
    if value is None:
        return None

    if isinstance(col_type, Boolean):
        return bool(int(value)) if isinstance(value, (int, str)) else bool(value)

    if isinstance(col_type, LargeBinary):
        return bytes(value)

    if isinstance(col_type, DateTime):
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str):
            text_val = value.strip()
            if text_val.endswith("Z"):
                text_val = text_val[:-1] + "+00:00"
            dt = datetime.fromisoformat(text_val)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    return value


def validate_sqlite_schema(sqlite_conn: sqlite3.Connection) -> None:
    """Ensure all 7 ParkCare tables and required SQLAlchemy columns exist in SQLite."""
    existing_tables = {
        row[0]
        for row in sqlite_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    missing_tables = [tbl for tbl in MIGRATION_TABLE_ORDER if tbl not in existing_tables]
    if missing_tables:
        raise RuntimeError(
            "Source SQLite database is missing required tables: " + ", ".join(missing_tables)
        )

    schema_errors: list[str] = []
    for table_name in MIGRATION_TABLE_ORDER:
        table_obj = db.metadata.tables[table_name]
        sqlite_cols = {
            row[1]
            for row in sqlite_conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
        }
        missing_cols = [col.name for col in table_obj.columns if col.name not in sqlite_cols]
        if missing_cols:
            required_missing = [
                col.name for col in table_obj.columns if col.name in missing_cols and not col.nullable
            ]
            label = "required columns" if required_missing else "model columns"
            schema_errors.append(f"{table_name} missing {label}: {', '.join(missing_cols)}")

    if schema_errors:
        raise RuntimeError("SQLite schema validation failed -> " + "; ".join(schema_errors))


def read_sqlite_table_rows(sqlite_conn: sqlite3.Connection, table_name: str) -> list[dict[str, Any]]:
    """Read all rows from a validated SQLite table in ID order and coerce types."""
    table_obj = db.metadata.tables[table_name]
    col_names = [col.name for col in table_obj.columns]
    col_types = {col.name: col.type for col in table_obj.columns}

    quoted_cols = ", ".join(f'"{name}"' for name in col_names)
    order_clause = ' ORDER BY "id" ASC' if "id" in col_names else ""
    cursor = sqlite_conn.execute(f'SELECT {quoted_cols} FROM "{table_name}"{order_clause}')

    rows: list[dict[str, Any]] = []
    for raw_row in cursor.fetchall():
        record = {
            col_name: coerce_sqlite_value(raw_row[idx], col_types[col_name])
            for idx, col_name in enumerate(col_names)
        }
        rows.append(record)
    return rows


def verify_sqlite_foreign_keys(
    sqlite_conn: sqlite3.Connection,
    sqlite_rows: dict[str, list[dict[str, Any]]],
) -> None:
    """Validate SQLite foreign-key integrity prior to inserting into PostgreSQL."""
    fk_violations = sqlite_conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_violations:
        raise RuntimeError(
            f"Source SQLite failed PRAGMA foreign_key_check ({len(fk_violations)} violation(s))."
        )

    ids_by_table = {
        table_name: {row["id"] for row in rows if "id" in row}
        for table_name, rows in sqlite_rows.items()
    }
    orphans: list[str] = []
    for child_tbl, fk_col, parent_tbl, nullable in FOREIGN_KEY_RULES:
        valid_parent_ids = ids_by_table[parent_tbl]
        for row in sqlite_rows[child_tbl]:
            fk_val = row.get(fk_col)
            if fk_val is None:
                if not nullable:
                    orphans.append(f"{child_tbl}.id={row.get('id')} has NULL {fk_col}")
            elif fk_val not in valid_parent_ids:
                orphans.append(
                    f"{child_tbl}.id={row.get('id')} references missing {parent_tbl}.id={fk_val}"
                )

    if orphans:
        raise RuntimeError("Pre-migration FK integrity failed -> " + "; ".join(orphans))


def ensure_target_empty(pg_conn: Connection) -> None:
    """Abort migration if any destination table already contains rows."""
    non_empty: list[str] = []
    for table_name in MIGRATION_TABLE_ORDER:
        count = int(pg_conn.execute(text(f'SELECT COUNT(*) FROM "{table_name}"')).scalar_one())
        if count > 0:
            non_empty.append(f"{table_name} ({count} rows)")

    if non_empty:
        raise RuntimeError(
            "Duplicate migration blocked: target database is not empty -> " + ", ".join(non_empty)
        )


def reset_postgres_sequences(pg_conn: Connection) -> None:
    """Advance PostgreSQL identity/serial sequences past migrated primary key IDs."""
    if pg_conn.dialect.name != "postgresql":
        return

    for table_name in MIGRATION_TABLE_ORDER:
        table_obj = db.metadata.tables[table_name]
        if "id" not in table_obj.c:
            continue
        seq_name = pg_conn.execute(
            text("SELECT pg_get_serial_sequence(:tbl, 'id')"),
            {"tbl": table_name},
        ).scalar_one_or_none()
        if not seq_name:
            continue

        max_id = int(
            pg_conn.execute(text(f'SELECT COALESCE(MAX("id"), 0) FROM "{table_name}"')).scalar_one()
        )
        if max_id > 0:
            pg_conn.execute(
                text("SELECT setval(:seq, :val, true)"),
                {"seq": seq_name, "val": max_id},
            )
        else:
            pg_conn.execute(
                text("SELECT setval(:seq, 1, false)"),
                {"seq": seq_name},
            )


def verify_target_foreign_keys(pg_conn: Connection) -> None:
    """Verify foreign-key integrity inside the target database transaction after inserts."""
    orphans: list[str] = []
    for child_tbl, fk_col, parent_tbl, _nullable in FOREIGN_KEY_RULES:
        orphan_count = int(
            pg_conn.execute(
                text(
                    f'SELECT COUNT(*) FROM "{child_tbl}" AS c '
                    f'LEFT JOIN "{parent_tbl}" AS p ON c."{fk_col}" = p."id" '
                    f'WHERE c."{fk_col}" IS NOT NULL AND p."id" IS NULL'
                )
            ).scalar_one()
        )
        if orphan_count > 0:
            orphans.append(f"{child_tbl}.{fk_col} -> {parent_tbl}.id ({orphan_count} orphan(s))")

    if orphans:
        raise RuntimeError("Post-migration FK integrity failed -> " + "; ".join(orphans))


def verify_migration(
    pg_conn: Connection,
    sqlite_rows_by_table: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Verify table counts, media filename sets, byte sizes, SHA-256 digests, and FKs."""
    verified_counts: dict[str, int] = {}
    for table_name in MIGRATION_TABLE_ORDER:
        expected = len(sqlite_rows_by_table[table_name])
        actual = int(pg_conn.execute(text(f'SELECT COUNT(*) FROM "{table_name}"')).scalar_one())
        if actual != expected:
            raise RuntimeError(
                f"Row count mismatch in '{table_name}': SQLite={expected}, target={actual}"
            )
        verified_counts[table_name] = actual

    sqlite_media = {
        row["filename"]: (
            int(row["byte_size"]),
            len(row["data"]),
            hashlib.sha256(row["data"]).hexdigest(),
        )
        for row in sqlite_rows_by_table["uploaded_media"]
    }
    pg_media_rows = pg_conn.execute(
        text('SELECT filename, byte_size, data FROM "uploaded_media"')
    ).fetchall()

    pg_media_meta: dict[str, tuple[int, int, str]] = {}
    for filename, byte_size, data in pg_media_rows:
        actual_bytes = bytes(data)
        pg_media_meta[filename] = (
            int(byte_size),
            len(actual_bytes),
            hashlib.sha256(actual_bytes).hexdigest(),
        )

    if set(pg_media_meta.keys()) != set(sqlite_media.keys()):
        missing = sorted(set(sqlite_media.keys()) - set(pg_media_meta.keys()))
        extra = sorted(set(pg_media_meta.keys()) - set(sqlite_media.keys()))
        raise RuntimeError(
            f"Media filename set mismatch: missing={missing}, unexpected={extra}"
        )

    media_hashes: dict[str, str] = {}
    for filename, expected_tuple in sqlite_media.items():
        actual_tuple = pg_media_meta[filename]
        if actual_tuple != expected_tuple:
            raise RuntimeError(f"Media byte/SHA-256 verification failed for '{filename}'")
        media_hashes[filename] = actual_tuple[2]

    verify_target_foreign_keys(pg_conn)
    return {
        "counts": verified_counts,
        "media_files": sorted(media_hashes.keys()),
        "media_hashes": media_hashes,
        "total_media_bytes": sum(val[1] for val in sqlite_media.values()),
    }


def run_migration(
    sqlite_path: Path,
    backup_dir: Path,
    hostaddr: str | None = None,
    target_engine: Engine | None = None,
) -> dict[str, Any]:
    """Back up SQLite, validate schema/FKs, migrate atomically, reset sequences, and verify."""
    backup_path = create_sqlite_hot_backup(sqlite_path, backup_dir)
    print(f"[1/5] SQLite hot backup created safely: {backup_path}")

    source_uri = f"file:{sqlite_path.resolve().as_posix()}?mode=ro"
    sqlite_conn = sqlite3.connect(source_uri, uri=True)
    try:
        validate_sqlite_schema(sqlite_conn)
        sqlite_rows = {
            table_name: read_sqlite_table_rows(sqlite_conn, table_name)
            for table_name in MIGRATION_TABLE_ORDER
        }
        verify_sqlite_foreign_keys(sqlite_conn, sqlite_rows)
    finally:
        sqlite_conn.close()

    total_source_rows = sum(len(rows) for rows in sqlite_rows.values())
    print(f"[2/5] Validated schema & FKs; read {total_source_rows} SQLite row(s) (read-only).")

    owns_engine = target_engine is None
    if target_engine is None:
        pg_engine, safe_target = resolve_postgres_engine(hostaddr=hostaddr)
    else:
        pg_engine = target_engine
        safe_target = f"driver={pg_engine.dialect.name} (injected engine)"

    print(f"[3/5] Connecting to target database ({safe_target})...")

    try:
        with pg_engine.begin() as pg_conn:
            # Create schema directly from SQLAlchemy metadata without calling seed_default_parks()
            db.metadata.create_all(bind=pg_conn)
            ensure_target_empty(pg_conn)

            for table_name in MIGRATION_TABLE_ORDER:
                rows = sqlite_rows[table_name]
                if not rows:
                    continue
                table_obj = db.metadata.tables[table_name]
                pg_conn.execute(table_obj.insert(), rows)

            reset_postgres_sequences(pg_conn)
            verification = verify_migration(pg_conn, sqlite_rows)
        print("[4/5] Target transaction committed cleanly and sequences reset.")
    finally:
        if owns_engine:
            pg_engine.dispose()

    print("[5/5] Verification summary (SQLite == Target DB):")
    for table_name in MIGRATION_TABLE_ORDER:
        print(f"      - {table_name}: {verification['counts'][table_name]} row(s)")
    print(
        f"      - uploaded_media verified: {len(verification['media_files'])} file(s), "
        f"{verification['total_media_bytes']} byte(s), SHA-256 matched"
    )
    return {"backup_path": backup_path, **verification}


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    try:
        run_migration(
            sqlite_path=Path(args.sqlite_path),
            backup_dir=Path(args.backup_dir),
            hostaddr=args.hostaddr,
        )
    except Exception as exc:
        print(f"Migration aborted cleanly (zero changes committed): {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
