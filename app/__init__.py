"""Application factory and database initialization helpers for ParkCare."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import click
from dotenv import load_dotenv
from flask import Flask, g, jsonify, redirect, request
from sqlalchemy import inspect, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import OperationalError, ProgrammingError
from werkzeug.middleware.proxy_fix import ProxyFix

from app.extensions import db
from app.routes import register_blueprints
from app.utils.auth import get_dashboard_url, load_logged_in_user
from app.utils.security import enforce_csrf_protection, get_csrf_token
from config import BASE_DIR, DEV_DEFAULT_SECRET, Config


def _safe_add_column(table_name: str, column_name: str, column_ddl: str) -> None:
    """Add a missing column to an existing SQLite or PostgreSQL table idempotently."""
    inspector = inspect(db.engine)
    existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
    if column_name in existing_cols:
        return
    try:
        db.session.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_ddl}"))
        db.session.commit()
    except (OperationalError, ProgrammingError) as exc:
        db.session.rollback()
        msg = str(exc).lower()
        if "duplicate column" not in msg and "already exists" not in msg:
            raise


def _sync_complaints_schema() -> None:
    """Safely upgrade existing tables without dropping or losing user/complaint records."""
    inspector = inspect(db.engine)
    table_names = set(inspector.get_table_names())
    ts_type = "TIMESTAMP WITH TIME ZONE" if db.engine.dialect.name == "postgresql" else "DATETIME"

    if "users" in table_names:
        _safe_add_column("users", "is_available", "BOOLEAN NOT NULL DEFAULT TRUE")

    if "complaints" not in table_names:
        return

    existing_cols = {col["name"] for col in inspector.get_columns("complaints")}
    required_cols = {"complaint_number", "park_id", "image_filename", "priority_verified"}
    if not required_cols.issubset(existing_cols):
        row_count = db.session.execute(text("SELECT COUNT(*) FROM complaints")).scalar() or 0
        if row_count == 0:
            from app.models.complaint import Complaint

            db.session.remove()
            Complaint.__table__.drop(db.engine)
            return

    _safe_add_column("complaints", "rejection_reason", "TEXT")
    _safe_add_column("complaints", "ai_priority_reason", "TEXT")
    _safe_add_column("complaints", "ai_duplicate_warning", "TEXT")
    _safe_add_column("complaints", "ai_image_analysis", "TEXT")
    _safe_add_column("complaints", "ai_improved_description", "BOOLEAN NOT NULL DEFAULT FALSE")

    if "assignments" in table_names:
        _safe_add_column("assignments", "accepted_at", ts_type)
        _safe_add_column("assignments", "started_at", ts_type)
        _safe_add_column("assignments", "completed_at", ts_type)
        _safe_add_column("assignments", "completion_notes", "TEXT")
        _safe_add_column("assignments", "completion_image_filename", "VARCHAR(255)")


def _ensure_sqlite_parent_dir(db_uri: str) -> None:
    """Create parent directory for file-backed SQLite databases when configured to custom mounts."""
    try:
        parsed = make_url(db_uri)
    except Exception:
        return
    if parsed.drivername.startswith("sqlite") and parsed.database and parsed.database != ":memory:":
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)


def init_database(app: Flask) -> None:
    """Create database tables if absent, apply safe additive migrations, and seed parks."""
    with app.app_context():
        os.makedirs(app.instance_path, exist_ok=True)
        _ensure_sqlite_parent_dir(app.config["SQLALCHEMY_DATABASE_URI"])
        _sync_complaints_schema()
        db.create_all()
        from app.models.park import seed_default_parks

        seed_default_parks()
        db.session.execute(text("SELECT 1"))
        db.session.commit()


def create_app(config_class: type[Config] = Config) -> Flask:
    """Create and configure the ParkCare Flask application."""
    flask_app = Flask(__name__, instance_relative_config=True)
    flask_app.config.from_object(config_class)

    if not flask_app.config.get("TESTING"):
        load_dotenv(BASE_DIR / ".env", override=False)
        env_gemini = os.environ.get("GEMINI_API_KEY", "").strip()
        if env_gemini and not flask_app.config.get("GEMINI_API_KEY"):
            flask_app.config["GEMINI_API_KEY"] = env_gemini

        if (
            flask_app.config.get("IS_PRODUCTION")
            and flask_app.config.get("SECRET_KEY") == DEV_DEFAULT_SECRET
        ):
            flask_app.logger.warning(
                "ParkCare is running with IS_PRODUCTION=True while using the default dev SECRET_KEY. "
                "Set a strong random SECRET_KEY environment variable before going live."
            )

    # Support TLS-terminating reverse proxies (Render, Railway, Nginx)
    flask_app.wsgi_app = ProxyFix(flask_app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # Ensure required local/mounted runtime directories exist
    os.makedirs(flask_app.instance_path, exist_ok=True)
    os.makedirs(flask_app.config["UPLOAD_FOLDER"], exist_ok=True)
    _ensure_sqlite_parent_dir(flask_app.config["SQLALCHEMY_DATABASE_URI"])

    # Initialize Flask-SQLAlchemy
    db.init_app(flask_app)

    # Import models package so metadata is registered prior to db.create_all()
    from app import models  # noqa: F401

    # Load current user from Flask session and enforce CSRF before each request
    flask_app.before_request(load_logged_in_user)
    flask_app.before_request(enforce_csrf_protection)

    @flask_app.context_processor
    def inject_auth_context() -> dict[str, object]:
        """Expose authenticated user, dashboard helper, and CSRF token to all templates."""
        current_user = getattr(g, "current_user", None)
        dashboard_url = get_dashboard_url(current_user.role) if current_user else None
        return {
            "current_user": current_user,
            "dashboard_url": dashboard_url,
            "csrf_token": get_csrf_token,
        }

    # Register modular route blueprints
    register_blueprints(flask_app)

    @flask_app.after_request
    def apply_security_headers(response):
        """Attach baseline HTTP security headers across all responses."""
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.is_secure:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    @flask_app.errorhandler(404)
    def page_not_found(_error):
        """Handle missing routes cleanly without leaking server internals."""
        if request.path.startswith("/api/") or "/api/" in request.path:
            return jsonify({"ok": False, "error": "Requested resource was not found."}), 404
        return (
            "<h2>404 – Page Not Found</h2><p>The requested ParkCare page could not be found.</p>"
            "<p><a href='/'>Return to ParkCare Home</a></p>",
            404,
        )

    @flask_app.errorhandler(500)
    def internal_server_error(_error):
        """Roll back broken DB sessions and return safe generic 500 error responses."""
        db.session.rollback()
        if request.path.startswith("/api/") or "/api/" in request.path or request.path == "/health":
            return jsonify({"ok": False, "error": "Internal server error."}), 500
        return (
            "<h2>500 – Temporary Server Error</h2><p>ParkCare encountered an unexpected error. "
            "Please try again shortly.</p><p><a href='/'>Return to ParkCare Home</a></p>",
            500,
        )

    @flask_app.errorhandler(413)
    def request_entity_too_large(_error):
        """Handle oversized multipart uploads gracefully."""
        from flask import flash

        if request.path.startswith("/citizen/api/"):
            return jsonify({"available": False, "message": "Uploaded image exceeds the maximum allowed size."}), 413
        flash("Uploaded file is too large. Maximum allowed image size is 5 MB.", "danger")
        return redirect(request.referrer or "/citizen/report"), 413

    # Ensure the database is ready on startup
    init_database(flask_app)

    @flask_app.cli.command("init-db")
    def init_db_command() -> None:
        """Initialize the database schema and seed default parks."""
        init_database(flask_app)
        click.echo("Initialized the ParkCare database successfully.")

    @flask_app.cli.command("db-stats")
    def db_stats_command() -> None:
        """Print live row counts for every core ParkCare table."""
        from app.models import Assignment, Complaint, Notification, Park, StatusHistory, UploadedMedia, User

        counts = {
            "users": User.query.count(),
            "parks": Park.query.count(),
            "complaints": Complaint.query.count(),
            "assignments": Assignment.query.count(),
            "status_history": StatusHistory.query.count(),
            "notifications": Notification.query.count(),
            "uploaded_media": UploadedMedia.query.count(),
        }
        click.echo(json.dumps(counts, indent=2))

    @flask_app.cli.command("db-backup")
    @click.option(
        "--output-dir",
        default=str(BASE_DIR / "backups"),
        help="Directory where the timestamped database backup is saved.",
    )
    def db_backup_command(output_dir: str) -> None:
        """Create an atomic SQLite hot backup (if using SQLite) and portable JSON snapshot."""
        from app.models import Assignment, Complaint, Notification, Park, StatusHistory, UploadedMedia, User

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

        parsed = make_url(flask_app.config["SQLALCHEMY_DATABASE_URI"])
        if parsed.drivername.startswith("sqlite") and parsed.database and parsed.database != ":memory:":
            db_target = out_dir / f"parkcare_{stamp}.db"
            with closing(sqlite3.connect(parsed.database)) as src, closing(sqlite3.connect(db_target)) as dst:
                src.backup(dst)
            click.echo(f"SQLite hot backup written to: {db_target}")

        snapshot = {
            "exported_at_utc": stamp,
            "parks": [{"id": p.id, "name": p.name, "location": p.location} for p in Park.query.all()],
            "users": [
                {"id": u.id, "full_name": u.full_name, "email": u.email, "role": u.role}
                for u in User.query.all()
            ],
            "complaints": [
                {
                    "id": c.id,
                    "complaint_number": c.complaint_number,
                    "user_id": c.user_id,
                    "park_id": c.park_id,
                    "park_name": c.park_name,
                    "category": c.category,
                    "title": c.title,
                    "priority": c.priority,
                    "status": c.status,
                    "latitude": c.latitude,
                    "longitude": c.longitude,
                    "image_filename": c.image_filename,
                }
                for c in Complaint.query.all()
            ],
            "assignments_count": Assignment.query.count(),
            "status_history_count": StatusHistory.query.count(),
            "notifications_count": Notification.query.count(),
            "uploaded_media_count": UploadedMedia.query.count(),
        }
        json_target = out_dir / f"parkcare_snapshot_{stamp}.json"
        json_target.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        click.echo(f"Snapshot written to: {json_target}")

    return flask_app
