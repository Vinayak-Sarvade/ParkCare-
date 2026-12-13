"""Blueprint registration for the ParkCare web application."""

from flask import Flask


def register_blueprints(app: Flask) -> None:
    """Register all application blueprints on the Flask app instance."""
    from app.routes.admin import admin_bp
    from app.routes.auth import auth_bp
    from app.routes.citizen import citizen_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.main import main_bp
    from app.routes.parkcare_ai import parkcare_ai_bp
    from app.routes.worker import worker_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(citizen_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(worker_bp)
    app.register_blueprint(parkcare_ai_bp)
    app.register_blueprint(dashboard_bp)
