"""Shared Flask extensions initialized without binding to a specific app instance."""

from flask_sqlalchemy import SQLAlchemy


# Global SQLAlchemy ORM instance bound in create_app()
db = SQLAlchemy()
