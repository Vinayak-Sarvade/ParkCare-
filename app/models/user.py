"""User model for ParkCare authentication and role-based access control."""

from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


# Supported ParkCare user roles
VALID_ROLES = ("citizen", "admin", "worker")


class User(db.Model):
    """Represents a registered Citizen, Municipal Admin, or Maintenance Worker."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="citizen")
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    complaints = db.relationship(
        "Complaint",
        back_populates="citizen",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )
    assigned_tasks = db.relationship(
        "Assignment",
        foreign_keys="Assignment.worker_id",
        back_populates="worker",
        lazy="dynamic",
    )
    assignments_created = db.relationship(
        "Assignment",
        foreign_keys="Assignment.assigned_by",
        back_populates="admin",
        lazy="dynamic",
    )
    notifications = db.relationship(
        "Notification",
        back_populates="recipient",
        order_by="Notification.created_at.desc()",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )

    def set_password(self, password: str) -> None:
        """Hash and store the user's password securely using Werkzeug."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        """Verify a plain-text password against the stored password hash."""
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email!r} role={self.role!r}>"
