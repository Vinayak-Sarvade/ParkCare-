"""Complaint model for tracking citizen-submitted park maintenance issues."""

from datetime import datetime, timezone

from app.extensions import db


COMPLAINT_CATEGORIES = (
    "Garbage Overflow",
    "Damaged Benches",
    "Broken Streetlights",
    "Water Leakage",
    "Damaged Walking Paths",
    "Playground Equipment",
    "Dry Plants and Grass",
    "Other Maintenance Issues",
)

COMPLAINT_PRIORITIES = ("Low", "Medium", "High", "Critical")
LIFECYCLE_STATUSES = ("Submitted", "Verified", "Assigned", "In Progress", "Resolved", "Closed")
COMPLAINT_STATUSES = LIFECYCLE_STATUSES + ("Rejected", "Pending")


class Complaint(db.Model):
    """Represents a park or garden maintenance complaint submitted by a citizen."""

    __tablename__ = "complaints"

    id = db.Column(db.Integer, primary_key=True)
    complaint_number = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    park_id = db.Column(db.Integer, db.ForeignKey("parks.id"), nullable=True, index=True)
    park_name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(80), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=False)
    image_filename = db.Column(db.String(255), nullable=True)
    location_note = db.Column(db.String(200), nullable=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    priority = db.Column(db.String(20), nullable=False, default="Medium")
    suggested_priority = db.Column(db.String(20), nullable=True)
    priority_verified = db.Column(db.Boolean, nullable=False, default=False)
    ai_suggested_category = db.Column(db.String(80), nullable=True)
    ai_priority_reason = db.Column(db.Text, nullable=True)
    ai_duplicate_warning = db.Column(db.Text, nullable=True)
    ai_image_analysis = db.Column(db.Text, nullable=True)
    ai_improved_description = db.Column(db.Boolean, nullable=False, default=False)
    rejection_reason = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), nullable=False, default="Submitted", index=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    citizen = db.relationship("User", back_populates="complaints")
    park = db.relationship("Park", back_populates="complaints")
    assignments = db.relationship(
        "Assignment",
        back_populates="complaint",
        order_by="Assignment.assigned_at.desc()",
        cascade="all, delete-orphan",
    )
    status_history = db.relationship(
        "StatusHistory",
        back_populates="complaint",
        order_by="StatusHistory.created_at.desc(), StatusHistory.id.desc()",
        cascade="all, delete-orphan",
    )

    def __init__(self, **kwargs):
        # Support legacy Stage 3 keyword ``tracking_code`` seamlessly
        if "tracking_code" in kwargs and "complaint_number" not in kwargs:
            kwargs["complaint_number"] = kwargs.pop("tracking_code")
        super().__init__(**kwargs)

    @property
    def tracking_code(self) -> str:
        """Backward-compatible alias for ``complaint_number``."""
        return self.complaint_number

    @tracking_code.setter
    def tracking_code(self, value: str) -> None:
        self.complaint_number = value

    @property
    def display_id(self) -> str:
        """Return a readable complaint identifier for tables and tracking views."""
        return self.complaint_number or f"PKC-{self.id:04d}"

    @property
    def resolved_park_name(self) -> str:
        """Return the linked park's name or fallback stored park_name."""
        if self.park is not None:
            return self.park.name
        return self.park_name

    @property
    def active_assignment(self):
        """Return the current active assignment for this complaint, if any."""
        for item in self.assignments:
            if item.assignment_status != "Reassigned":
                return item
        return None

    @property
    def completed_assignment(self):
        """Return the completed assignment carrying worker resolution proof, if any."""
        for item in self.assignments:
            if item.assignment_status == "Completed":
                return item
        return None

    def __repr__(self) -> str:
        return f"<Complaint id={self.id} complaint_number={self.complaint_number!r} status={self.status!r}>"
