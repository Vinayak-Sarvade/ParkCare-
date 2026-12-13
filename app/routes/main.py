"""Main routes for the ParkCare public homepage and production health checks."""

import os

from flask import Blueprint, current_app, jsonify, render_template
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.services.parkcare_ai_service import is_parkcare_ai_configured


main_bp = Blueprint("main", __name__)


def _check_database_connection() -> tuple[bool, str]:
    """Verify live database connectivity through Flask-SQLAlchemy."""
    try:
        db.session.execute(text("SELECT 1"))
        dialect = db.engine.dialect.name.upper()
        label = "SQLite" if dialect == "SQLITE" else dialect
        return True, f"Connected ({label} via Flask-SQLAlchemy)"
    except SQLAlchemyError as exc:
        return False, f"Database error: {exc.__class__.__name__}"


@main_bp.route("/")
def index():
    """Render the responsive ParkCare homepage with live database status."""
    db_connected, db_message = _check_database_connection()
    return render_template(
        "index.html",
        db_connected=db_connected,
        db_message=db_message,
    )


@main_bp.route("/health")
def health():
    """Return a JSON health check confirming database, upload storage, and AI readiness."""
    db_connected, db_message = _check_database_connection()
    upload_folder = current_app.config.get("UPLOAD_FOLDER", "")
    uploads_ready = bool(upload_folder and os.path.isdir(upload_folder) and os.access(upload_folder, os.W_OK))
    ai_ready = is_parkcare_ai_configured()

    status_code = 200 if (db_connected and uploads_ready) else 500
    return jsonify(
        {
            "application": "ParkCare",
            "status": "healthy" if status_code == 200 else "degraded",
            "database": db_message,
            "uploads_ready": uploads_ready,
            "ai_configured": ai_ready,
        }
    ), status_code
