"""Role-protected dashboard redirect route."""

from flask import Blueprint, g, redirect

from app.utils.auth import get_dashboard_url, login_required


dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/dashboard")
@login_required
def index():
    """Redirect an authenticated user to their role-specific dashboard."""
    return redirect(get_dashboard_url(g.current_user.role))
