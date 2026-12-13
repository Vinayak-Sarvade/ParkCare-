"""Assignment model tracking worker task allocations for verified complaints."""

from datetime import datetime, timezone

from app.extensions import db


ASSIGNMENT_STATUSES = ("Assigned", "Accepted", "Reassigned", "In Progress", "Completed")


class Assignment(db.Model):
    """Represents a maintenance complaint assigned by an admin to a worker."""

    __tablename__ = "assignments"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(db.Integer, db.ForeignKey("complaints.id"), nullable=False, index=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    assigned_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    assigned_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    accepted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    assignment_status = db.Column(db.String(30), nullable=False, default="Assigned", index=True)
    notes = db.Column(db.Text, nullable=True)
    completion_notes = db.Column(db.Text, nullable=True)
    completion_image_filename = db.Column(db.String(255), nullable=True)

    complaint = db.relationship("Complaint", back_populates="assignments")
    worker = db.relationship("User", foreign_keys=[worker_id], back_populates="assigned_tasks")
    admin = db.relationship("User", foreign_keys=[assigned_by], back_populates="assignments_created")

    def __repr__(self) -> str:
        return (
            f"<Assignment id={self.id} complaint_id={self.complaint_id} "
            f"worker_id={self.worker_id} status={self.assignment_status!r}>"
        )
