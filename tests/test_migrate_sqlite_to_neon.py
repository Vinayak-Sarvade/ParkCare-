"""Tests for scripts/migrate_sqlite_to_neon.py using isolated temporary databases only."""

import hashlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
from sqlalchemy import create_engine, text

from app import create_app
from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.media import UploadedMedia
from app.models.notification import Notification
from app.models.park import Park
from app.models.status_history import StatusHistory
from app.models.user import User
from config import Config
from scripts import migrate_sqlite_to_neon as migrator


def _make_sample_png_bytes(color: tuple[int, int, int] = (20, 120, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
    return buf.getvalue()


class SqliteToNeonMigrationScriptTests(unittest.TestCase):
    """Verify backup safety, schema/FK checks, atomic rollback, duplicate guard, and BYTEA parity."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.src_db_path = self.root / "source.db"
        self.target_db_path = self.root / "target.db"
        self.backup_dir = self.root / "backups"
        self.upload_dir = self.root / "uploads"

        class SourceCfg(Config):
            TESTING = True
            SECRET_KEY = "test-migration-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.src_db_path}"
            UPLOAD_FOLDER = str(self.upload_dir)

        self.src_app = create_app(SourceCfg)
        with self.src_app.app_context():
            citizen = User(full_name="Mig Citizen", email="migc@example.com", role="citizen")
            citizen.set_password("Secret123")
            worker = User(full_name="Mig Worker", email="migw@example.com", role="worker")
            worker.set_password("Secret123")
            admin = User(full_name="Mig Admin", email="miga@example.com", role="admin")
            admin.set_password("Secret123")
            db.session.add_all([citizen, worker, admin])
            db.session.flush()

            park = Park.query.first()
            img_a = _make_sample_png_bytes((15, 110, 55))
            img_b = _make_sample_png_bytes((220, 175, 80))
            db.session.add_all(
                [
                    UploadedMedia(
                        filename="complaint_test_a.png",
                        mime_type="image/png",
                        byte_size=len(img_a),
                        data=img_a,
                    ),
                    UploadedMedia(
                        filename="worker_done_b.png",
                        mime_type="image/png",
                        byte_size=len(img_b),
                        data=img_b,
                    ),
                ]
            )

            complaint = Complaint(
                complaint_number="PKC-MIG-001",
                user_id=citizen.id,
                park_id=park.id,
                park_name=park.name,
                category="Broken Bench",
                title="Loose bench plank",
                description="Bench bolt came loose near main fountain.",
                image_filename="complaint_test_a.png",
                latitude=40.7829,
                longitude=-73.9654,
                priority="High",
                priority_verified=True,
                status="Resolved",
            )
            db.session.add(complaint)
            db.session.flush()

            assignment = Assignment(
                complaint_id=complaint.id,
                worker_id=worker.id,
                assigned_by=admin.id,
                assignment_status="Completed",
                completion_notes="Replaced bolt.",
                completion_image_filename="worker_done_b.png",
            )
            history = StatusHistory(
                complaint_id=complaint.id,
                changed_by=admin.id,
                old_status="Submitted",
                new_status="Resolved",
                note="Verified and completed.",
            )
            notif = Notification(
                user_id=worker.id,
                complaint_id=complaint.id,
                title="Task Assigned",
                message="Please repair bench.",
                is_read=True,
            )
            db.session.add_all([assignment, history, notif])
            db.session.commit()

            db.session.remove()
            db.engine.dispose()

        self.target_engine = create_engine(f"sqlite:///{self.target_db_path}")

    def tearDown(self) -> None:
        self.target_engine.dispose()
        self.temp_dir.cleanup()

    def test_full_seven_table_migration_backup_non_overwrite_and_duplicate_guard(self) -> None:
        src_sha_before = hashlib.sha256(self.src_db_path.read_bytes()).hexdigest()

        # Run 1: Succeeds and verifies all 7 tables + BYTEA hashes
        summary = migrator.run_migration(
            sqlite_path=self.src_db_path,
            backup_dir=self.backup_dir,
            target_engine=self.target_engine,
        )

        # Original SQLite DB bytes must be completely unchanged
        src_sha_after = hashlib.sha256(self.src_db_path.read_bytes()).hexdigest()
        self.assertEqual(src_sha_before, src_sha_after)

        self.assertEqual(summary["counts"]["users"], 3)
        self.assertEqual(summary["counts"]["parks"], 5)
        self.assertEqual(summary["counts"]["uploaded_media"], 2)
        self.assertEqual(summary["counts"]["complaints"], 1)
        self.assertEqual(summary["counts"]["assignments"], 1)
        self.assertEqual(summary["counts"]["status_history"], 1)
        self.assertEqual(summary["counts"]["notifications"], 1)
        self.assertEqual(
            summary["media_files"],
            ["complaint_test_a.png", "worker_done_b.png"],
        )

        # Verify backup non-overwrite even on rapid repeated backup calls
        backup_one = summary["backup_path"]
        backup_two = migrator.create_sqlite_hot_backup(self.src_db_path, self.backup_dir)
        self.assertTrue(backup_one.is_file())
        self.assertTrue(backup_two.is_file())
        self.assertNotEqual(backup_one, backup_two)

        # Verify duplicate run against populated target aborts safely without changing rows
        with self.assertRaises(RuntimeError) as ctx:
            migrator.run_migration(
                sqlite_path=self.src_db_path,
                backup_dir=self.backup_dir,
                target_engine=self.target_engine,
            )
        self.assertIn("Duplicate migration blocked", str(ctx.exception))

        with self.target_engine.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one(), 3)
            self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM parks")).scalar_one(), 5)

    def test_transaction_rolls_back_completely_on_verification_failure(self) -> None:
        with mock.patch.object(
            migrator,
            "verify_migration",
            side_effect=RuntimeError("Simulated media SHA-256 mismatch"),
        ):
            with self.assertRaises(RuntimeError):
                migrator.run_migration(
                    sqlite_path=self.src_db_path,
                    backup_dir=self.backup_dir,
                    target_engine=self.target_engine,
                )

        # Target transaction must have rolled back completely (0 rows committed)
        with self.target_engine.connect() as conn:
            for tbl in migrator.MIGRATION_TABLE_ORDER:
                exists = conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
                    {"t": tbl},
                ).fetchone()
                if exists:
                    self.assertEqual(
                        conn.execute(text(f'SELECT COUNT(*) FROM "{tbl}"')).scalar_one(),
                        0,
                    )

    def test_missing_required_column_and_orphan_fk_rejected_before_migration(self) -> None:
        # 1. Missing column detected before inserting anything
        bad_schema_db = self.root / "bad_schema.db"
        conn = sqlite3.connect(str(bad_schema_db))
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, full_name TEXT)")
        for tbl in migrator.MIGRATION_TABLE_ORDER[1:]:
            conn.execute(f"CREATE TABLE {tbl} (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()

        with self.assertRaises(RuntimeError) as ctx:
            migrator.run_migration(
                sqlite_path=bad_schema_db,
                backup_dir=self.backup_dir,
                target_engine=self.target_engine,
            )
        self.assertIn("SQLite schema validation failed", str(ctx.exception))

        # 2. Orphan foreign key caught before inserting into target
        orphan_conn = sqlite3.connect(str(self.src_db_path))
        orphan_conn.execute("PRAGMA foreign_keys = OFF")
        orphan_conn.execute(
            "INSERT INTO complaints (complaint_number, user_id, park_id, park_name, category, title, description, priority, priority_verified, ai_improved_description, status, created_at, updated_at) "
            "VALUES ('PKC-ORPHAN', 9999, 1, 'Park', 'Other', 'Orphan', 'Desc', 'Low', 0, 0, 'Submitted', '2026-01-01T00:00:00', '2026-01-01T00:00:00')"
        )
        orphan_conn.commit()
        orphan_conn.close()

        with self.assertRaises(RuntimeError) as fk_ctx:
            migrator.run_migration(
                sqlite_path=self.src_db_path,
                backup_dir=self.backup_dir,
                target_engine=self.target_engine,
            )
        self.assertIn("foreign", str(fk_ctx.exception).lower())

    def test_postgres_sequence_reset_invoked_for_postgresql_dialect(self) -> None:
        fake_conn = mock.MagicMock()
        fake_conn.dialect.name = "postgresql"
        seq_result = mock.MagicMock()
        seq_result.scalar_one_or_none.return_value = "public.users_id_seq"
        max_result = mock.MagicMock()
        max_result.scalar_one.side_effect = [12, 5, 2, 1, 1, 6, 1]
        fake_conn.execute.side_effect = [
            seq_result,
            max_result,
            mock.MagicMock(),
            seq_result,
            max_result,
            mock.MagicMock(),
            seq_result,
            max_result,
            mock.MagicMock(),
            seq_result,
            max_result,
            mock.MagicMock(),
            seq_result,
            max_result,
            mock.MagicMock(),
            seq_result,
            max_result,
            mock.MagicMock(),
            seq_result,
            max_result,
            mock.MagicMock(),
        ]
        migrator.reset_postgres_sequences(fake_conn)
        self.assertEqual(fake_conn.execute.call_count, 21)
