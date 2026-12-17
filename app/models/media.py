"""Persistent database storage model for validated complaint and completion photos."""

from datetime import datetime, timezone

from app.extensions import db


class UploadedMedia(db.Model):
    """Stores compressed complaint/completion photos in PostgreSQL (BYTEA) or SQLite (BLOB)."""

    __tablename__ = "uploaded_media"

    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), unique=True, nullable=False, index=True)
    mime_type = db.Column(db.String(80), nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    def __repr__(self) -> str:
        return f"<UploadedMedia filename={self.filename!r} bytes={self.byte_size}>"
