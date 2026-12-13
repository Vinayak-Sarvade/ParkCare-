"""Controlled complaint lifecycle, assignment, and status history workflow service."""

from datetime import datetime, timezone

from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import COMPLAINT_PRIORITIES, Complaint
from app.models.notification import Notification
from app.models.status_history import StatusHistory
from app.models.user import User


ALLOWED_STATUS_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "Submitted": ("Verified", "Rejected"),
    "Pending": ("Verified", "Rejected"),
    "Verified": ("Rejected",),
    "Assigned": ("In Progress", "Rejected"),
    "In Progress": ("Resolved", "Rejected"),
    "Resolved": ("Closed",),
    "Closed": (),
    "Rejected": (),
}


class WorkflowError(ValueError):
    """Raised when an invalid status transition, assignment, or review action is attempted."""


def record_status_history(
    complaint: Complaint,
    changed_by_id: int,
    old_status: str | None,
    new_status: str,
    note: str | None = None,
) -> StatusHistory:
    """Append an audit trail entry for a complaint status or review event."""
    entry = StatusHistory(
        complaint_id=complaint.id,
        changed_by=changed_by_id,
        old_status=old_status,
        new_status=new_status,
        note=note,
    )
    db.session.add(entry)
    return entry


def verify_complaint(
    complaint: Complaint,
    admin_user: User,
    new_priority: str | None = None,
    note: str | None = None,
) -> None:
    """Verify a submitted complaint and optionally confirm/adjust its priority."""
    if complaint.status not in ("Submitted", "Pending"):
        raise WorkflowError(f"Only Submitted complaints can be verified (current status: {complaint.status}).")

    old_status = complaint.status
    if new_priority:
        if new_priority not in COMPLAINT_PRIORITIES:
            raise WorkflowError("Invalid priority level selected.")
        complaint.priority = new_priority
    complaint.priority_verified = True
    complaint.status = "Verified"

    details = note.strip() if note else f"Verified by admin with priority '{complaint.priority}'."
    record_status_history(complaint, admin_user.id, old_status, "Verified", details)


def reject_complaint(complaint: Complaint, admin_user: User, reason: str) -> None:
    """Reject a complaint with a mandatory explanation stored on both complaint and history."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise WorkflowError("A rejection reason of at least 5 characters is required.")

    if complaint.status in ("Resolved", "Closed", "Rejected"):
        raise WorkflowError(f"Complaints with status '{complaint.status}' cannot be rejected.")

    old_status = complaint.status
    complaint.status = "Rejected"
    complaint.rejection_reason = clean_reason

    for active in complaint.assignments:
        if active.assignment_status in ("Assigned", "Accepted", "In Progress"):
            active.assignment_status = "Reassigned"

    record_status_history(complaint, admin_user.id, old_status, "Rejected", clean_reason)


def update_complaint_priority(complaint: Complaint, admin_user: User, new_priority: str) -> None:
    """Allow admin verification and adjustment of complaint priority."""
    if new_priority not in COMPLAINT_PRIORITIES:
        raise WorkflowError("Invalid priority value. Choose Low, Medium, High, or Critical.")

    old_priority = complaint.priority
    complaint.priority = new_priority
    complaint.priority_verified = True

    note = f"Priority verified/updated from {old_priority} to {new_priority}."
    record_status_history(complaint, admin_user.id, complaint.status, complaint.status, note)


def assign_complaint_to_worker(
    complaint: Complaint,
    worker: User | None,
    admin_user: User,
    notes: str | None = None,
) -> Assignment:
    """Assign or reassign a verified complaint strictly to a registered worker user."""
    if complaint.status not in ("Verified", "Assigned"):
        raise WorkflowError(
            "Only Verified (or currently Assigned) complaints can be assigned to a worker."
        )

    if worker is None or worker.role != "worker":
        raise WorkflowError("Selected user is not a registered maintenance worker.")

    is_reassignment = complaint.status == "Assigned"
    db.session.flush()
    existing_active = Assignment.query.filter(
        Assignment.complaint_id == complaint.id,
        Assignment.assignment_status.in_(("Assigned", "Accepted", "In Progress")),
    ).all()
    for existing in existing_active:
        existing.assignment_status = "Reassigned"

    clean_notes = notes.strip() if notes else None
    assignment = Assignment(
        complaint_id=complaint.id,
        worker_id=worker.id,
        assigned_by=admin_user.id,
        assignment_status="Assigned",
        notes=clean_notes,
    )
    db.session.add(assignment)
    db.session.flush()

    old_status = complaint.status
    complaint.status = "Assigned"

    history_note = (
        f"Reassigned to worker {worker.full_name}."
        if is_reassignment
        else f"Assigned to worker {worker.full_name}."
    )
    if clean_notes:
        history_note = f"{history_note} Note: {clean_notes}"
    record_status_history(complaint, admin_user.id, old_status, "Assigned", history_note)

    notification = Notification(
        user_id=worker.id,
        complaint_id=complaint.id,
        title=f"New Park Assignment: {complaint.complaint_number}",
        message=(
            f"You have been assigned '{complaint.title}' at {complaint.resolved_park_name} "
            f"(Priority: {complaint.priority})."
        ),
    )
    db.session.add(notification)
    return assignment


def transition_complaint_status(
    complaint: Complaint,
    admin_user: User,
    target_status: str,
    note: str | None = None,
) -> None:
    """Enforce controlled lifecycle transitions and log StatusHistory."""
    allowed = ALLOWED_STATUS_TRANSITIONS.get(complaint.status, ())
    if target_status not in allowed:
        raise WorkflowError(
            f"Invalid status transition from '{complaint.status}' to '{target_status}'."
        )

    old_status = complaint.status
    complaint.status = target_status

    for active in complaint.assignments:
        if active.assignment_status in ("Assigned", "Accepted", "In Progress"):
            if target_status == "In Progress":
                active.assignment_status = "In Progress"
                if active.started_at is None:
                    active.started_at = datetime.now(timezone.utc)
            elif target_status in ("Resolved", "Closed"):
                active.assignment_status = "Completed"
                if active.completed_at is None:
                    active.completed_at = datetime.now(timezone.utc)

    clean_note = note.strip() if note else f"Status updated from {old_status} to {target_status}."
    record_status_history(complaint, admin_user.id, old_status, target_status, clean_note)


def worker_accept_assignment(assignment: Assignment, worker_user: User) -> None:
    """Record worker acceptance of an assigned task."""
    if assignment.worker_id != worker_user.id:
        raise WorkflowError("You are not authorized to act on this task.")

    if assignment.assignment_status != "Assigned" or assignment.complaint.status != "Assigned":
        raise WorkflowError("Only newly assigned tasks can be accepted.")

    assignment.assignment_status = "Accepted"
    assignment.accepted_at = datetime.now(timezone.utc)
    Notification.query.filter_by(
        user_id=worker_user.id,
        complaint_id=assignment.complaint_id,
        is_read=False,
    ).update({"is_read": True})

    record_status_history(
        assignment.complaint,
        worker_user.id,
        assignment.complaint.status,
        assignment.complaint.status,
        f"Task accepted by worker {worker_user.full_name}.",
    )


def worker_start_assignment(assignment: Assignment, worker_user: User) -> None:
    """Transition an assigned/accepted task to In Progress."""
    if assignment.worker_id != worker_user.id:
        raise WorkflowError("You are not authorized to act on this task.")

    if assignment.assignment_status not in ("Assigned", "Accepted") or assignment.complaint.status != "Assigned":
        raise WorkflowError("Only assigned or accepted tasks can be started.")

    now = datetime.now(timezone.utc)
    if assignment.accepted_at is None:
        assignment.accepted_at = now
    assignment.started_at = now
    assignment.assignment_status = "In Progress"

    old_status = assignment.complaint.status
    assignment.complaint.status = "In Progress"

    Notification.query.filter_by(
        user_id=worker_user.id,
        complaint_id=assignment.complaint_id,
        is_read=False,
    ).update({"is_read": True})

    record_status_history(
        assignment.complaint,
        worker_user.id,
        old_status,
        "In Progress",
        f"Field work started by worker {worker_user.full_name}.",
    )


def worker_resolve_assignment(
    assignment: Assignment,
    worker_user: User,
    completion_notes: str,
    completion_image_filename: str | None = None,
) -> None:
    """Mark an in-progress task as Resolved with mandatory completion notes and optional photo."""
    if assignment.worker_id != worker_user.id:
        raise WorkflowError("You are not authorized to resolve this task.")

    if assignment.assignment_status != "In Progress" or assignment.complaint.status != "In Progress":
        raise WorkflowError("Please start work on this task before marking it as resolved.")

    clean_notes = (completion_notes or "").strip()
    if len(clean_notes) < 5:
        raise WorkflowError("Completion notes of at least 5 characters are required.")

    now = datetime.now(timezone.utc)
    assignment.assignment_status = "Completed"
    assignment.completed_at = now
    assignment.completion_notes = clean_notes
    if completion_image_filename:
        assignment.completion_image_filename = completion_image_filename

    old_status = assignment.complaint.status
    assignment.complaint.status = "Resolved"

    record_status_history(
        assignment.complaint,
        worker_user.id,
        old_status,
        "Resolved",
        f"Resolved by worker {worker_user.full_name}: {clean_notes}",
    )
