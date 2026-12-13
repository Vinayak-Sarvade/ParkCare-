"""Authentication and role-based access control helpers for ParkCare."""

from functools import wraps

from flask import flash, g, redirect, render_template, session, url_for

from app.extensions import db
from app.models.user import User


# Mapping of user roles to their respective dashboard endpoints
ROLE_DASHBOARD_ENDPOINTS = {
    "citizen": "citizen.dashboard",
    "admin": "admin.dashboard",
    "worker": "worker.dashboard",
}


def get_dashboard_url(role: str) -> str:
    """Return the dashboard URL corresponding to a valid user role."""
    endpoint = ROLE_DASHBOARD_ENDPOINTS.get(role, "main.index")
    return url_for(endpoint)


def load_logged_in_user() -> None:
    """Populate ``g.current_user`` from the active Flask session if valid."""
    user_id = session.get("user_id")
    if user_id is None:
        g.current_user = None
        return

    user = db.session.get(User, user_id)
    if user is None:
        # Clear stale session if the user record no longer exists
        session.clear()
        g.current_user = None
        return

    g.current_user = user


def login_required(view):
    """Redirect unauthenticated visitors to the login page."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if getattr(g, "current_user", None) is None:
            flash("Please log in to access this page.", "warning")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped_view


def role_required(*allowed_roles: str):
    """Restrict access to authenticated users holding one of ``allowed_roles``."""

    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            user = getattr(g, "current_user", None)
            if user is None:
                flash("Please log in to access this page.", "warning")
                return redirect(url_for("auth.login"))

            if user.role not in allowed_roles:
                flash("You do not have permission to access this area.", "danger")
                return render_template("errors/403.html", required_roles=allowed_roles), 403

            return view(*args, **kwargs)

        return wrapped_view

    return decorator
