"""Smart Worker Assignment recommendation engine based on availability, workload, and category experience."""

from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.user import User


def recommend_workers_for_complaint(complaint: Complaint) -> list[dict]:
    """Rank registered maintenance workers for Admin approval.

    Never auto-assigns a worker without explicit Admin confirmation.
    """
    workers = User.query.filter_by(role="worker").order_by(User.full_name.asc()).all()
    recommendations: list[dict] = []

    for worker in workers:
        tasks = Assignment.query.filter_by(worker_id=worker.id).all()
        active_count = sum(
            1
            for t in tasks
            if t.assignment_status in ("Assigned", "Accepted", "In Progress")
            and t.complaint is not None
            and t.complaint.status in ("Assigned", "In Progress")
        )
        completed_count = sum(
            1
            for t in tasks
            if t.assignment_status == "Completed"
            or (t.complaint is not None and t.complaint.status in ("Resolved", "Closed"))
        )
        category_experience = sum(
            1
            for t in tasks
            if t.complaint is not None
            and t.complaint.category == complaint.category
            and (
                t.assignment_status == "Completed"
                or t.complaint.status in ("Resolved", "Closed")
            )
        )

        # Transparent scoring (0-100): Availability (45) + Low Workload (35) + Category Experience (20)
        availability_score = 45 if worker.is_available else 0
        workload_score = max(0, 35 - (active_count * 7))
        experience_score = min(20, category_experience * 7 + min(5, completed_count))
        total_score = availability_score + workload_score + experience_score

        reasons: list[str] = []
        if worker.is_available:
            reasons.append("Available")
        else:
            reasons.append("Marked unavailable")
        reasons.append(f"{active_count} active task(s)")
        if category_experience > 0:
            reasons.append(f"{category_experience} resolved in {complaint.category}")
        elif completed_count > 0:
            reasons.append(f"{completed_count} total completed")

        recommendations.append(
            {
                "worker_id": worker.id,
                "worker_name": worker.full_name,
                "is_available": worker.is_available,
                "active_count": active_count,
                "completed_count": completed_count,
                "category_experience": category_experience,
                "score": total_score,
                "reason": " • ".join(reasons),
            }
        )

    recommendations.sort(
        key=lambda r: (r["is_available"], r["score"], -r["active_count"], r["category_experience"]),
        reverse=True,
    )
    return recommendations
