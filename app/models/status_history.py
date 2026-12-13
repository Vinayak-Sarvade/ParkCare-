"""StatusHistory model recording every complaint lifecycle transition."""

from datetime import datetime, timezone

from app.extensions import db


class StatusHistory(db.Model):
    """Audit log entry for a complaint status or administrative review change."""

    __tablename__ = "status_history"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(db.Integer, db.ForeignKey("complaints.id"), nullable=False, index=True)
    changed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    old_status = db.Column(db.String(30), nullable=True)
    new_status = db.Column(db.String(30), nullable=False)
    note = db.Column(db.Text, nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    complaint = db.relationship("Complaint", back_populates="status_history")
    actor = db.relationship("User", foreign_keys=[changed_by])

    def __repr__(self) -> str:
        return f"<StatusHistory complaint_id={self.complaint_id} {self.old_status!r}->{self.new_status!r}>"
