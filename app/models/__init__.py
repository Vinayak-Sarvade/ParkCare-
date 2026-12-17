"""Database models package for ParkCare.

All SQLAlchemy models are imported here so their table metadata is registered
before ``db.create_all()`` runs during database initialization.
"""

from app.models.assignment import ASSIGNMENT_STATUSES, Assignment
from app.models.complaint import (
    COMPLAINT_CATEGORIES,
    COMPLAINT_PRIORITIES,
    COMPLAINT_STATUSES,
    LIFECYCLE_STATUSES,
    Complaint,
)
from app.models.media import UploadedMedia
from app.models.notification import Notification
from app.models.park import Park, seed_default_parks
from app.models.status_history import StatusHistory
from app.models.user import VALID_ROLES, User

__all__ = [
    "User",
    "VALID_ROLES",
    "Park",
    "seed_default_parks",
    "Complaint",
    "COMPLAINT_CATEGORIES",
    "COMPLAINT_PRIORITIES",
    "COMPLAINT_STATUSES",
    "LIFECYCLE_STATUSES",
    "Assignment",
    "ASSIGNMENT_STATUSES",
    "StatusHistory",
    "Notification",
    "UploadedMedia",
]
