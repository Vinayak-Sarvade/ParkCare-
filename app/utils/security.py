"""CSRF token generation and verification helpers for ParkCare."""

import hmac
import secrets

from flask import abort, current_app, request, session


CSRF_SESSION_KEY = "_csrf_token"


def get_csrf_token() -> str:
    """Return the active session's CSRF token, creating one if absent."""
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_hex(32)
        session[CSRF_SESSION_KEY] = token
    return token


def is_csrf_enabled() -> bool:
    """Determine whether CSRF verification is active for the current app."""
    configured = current_app.config.get("CSRF_ENABLED")
    if configured is not None:
        return bool(configured)
    return not bool(current_app.config.get("TESTING", False))


def enforce_csrf_protection() -> None:
    """Validate CSRF tokens on state-changing requests when enabled."""
    if not is_csrf_enabled():
        return

    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return

    session_token = session.get(CSRF_SESSION_KEY)
    submitted_token = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")

    if not session_token or not submitted_token:
        abort(400, description="Missing CSRF token.")

    if not hmac.compare_digest(session_token, submitted_token):
        abort(400, description="Invalid CSRF token.")
