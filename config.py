"""Application configuration for ParkCare (local development and production)."""

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv


# Root directory of the project
BASE_DIR = Path(__file__).resolve().parent

# Load environment variables from project root .env (explicit host env vars take priority)
load_dotenv(BASE_DIR / ".env", override=False)

# Directory where the default local SQLite database file is stored
INSTANCE_DIR = BASE_DIR / "instance"

DEV_DEFAULT_SECRET = "parkcare-dev-secret-key-change-me"


def _env_bool(name: str, default: bool = False) -> bool:
    """Parse boolean environment flags consistently."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def normalize_database_url(raw_url: str | None) -> str:
    """Normalize provider DATABASE_URL strings for SQLAlchemy 2.0 + Psycopg 3."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return f"sqlite:///{INSTANCE_DIR / 'parkcare.db'}"
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


IS_PRODUCTION = (
    os.environ.get("FLASK_ENV", "").strip().lower() == "production"
    or bool(os.environ.get("RENDER"))
    or bool(os.environ.get("RAILWAY_ENVIRONMENT"))
)


class Config:
    """Default configuration settings supporting local development and production WSGI hosting."""

    # Explicitly disable Flask debug mode unless opted in via FLASK_DEBUG=true
    DEBUG = _env_bool("FLASK_DEBUG", default=False)
    IS_PRODUCTION = IS_PRODUCTION

    # Secret key used by Flask for signed session cookies and CSRF tokens
    SECRET_KEY = os.environ.get("SECRET_KEY", "").strip() or DEV_DEFAULT_SECRET

    # Gemini AI configuration (read securely on the backend only; never exposed to templates/JS)
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    GEMINI_CHAT_MODEL = (
        os.environ.get("GEMINI_CHAT_MODEL", "gemini-3.1-flash-lite").strip()
        or "gemini-3.1-flash-lite"
    )
    GEMINI_TEXT_MODEL = (
        os.environ.get("GEMINI_TEXT_MODEL", "gemini-3.1-flash-lite").strip()
        or "gemini-3.1-flash-lite"
    )
    GEMINI_VISION_MODEL = (
        os.environ.get("GEMINI_VISION_MODEL", "gemini-3.1-flash-lite").strip()
        or "gemini-3.1-flash-lite"
    )

    # Persistent database configuration (supports Neon PostgreSQL DATABASE_URL or local SQLite)
    SQLALCHEMY_DATABASE_URI = normalize_database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    # Session and HTTPS-ready cookie hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", default=IS_PRODUCTION)
    SESSION_COOKIE_NAME = "parkcare_session"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    PREFERRED_URL_SCHEME = os.environ.get(
        "PREFERRED_URL_SCHEME",
        "https" if IS_PRODUCTION else "http",
    )

    # Persistent folder for citizen/worker complaint photos (overridable to a mounted disk path)
    UPLOAD_FOLDER = (
        os.environ.get("UPLOAD_FOLDER", "").strip()
        or str(BASE_DIR / "app" / "static" / "uploads")
    )

    # Maximum total HTTP request size (6 MB ceiling; individual images capped at 5 MB)
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024
