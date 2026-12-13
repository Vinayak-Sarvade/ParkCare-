"""Worker Field Operations Dashboard, task execution, and completion proof routes."""

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from sqlalchemy import or_
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.notification import Notification
from app.services.admin_metrics import get_category_icon, get_status_icon
from app.services.complaint_workflow import (
    WorkflowError,
    worker_accept_assignment,
    worker_resolve_assignment,
    worker_start_assignment,
)
from app.services.upload_service import (
    ImageValidationError,
    save_validated_image,
    validate_uploaded_image,
)
from app.utils.auth import login_required, role_required
from app.utils.geo import build_google_maps_url


worker_bp = Blueprint("worker", __name__, url_prefix="/worker")


@worker_bp.context_processor
def inject_worker_shell_context() -> dict:
    """Expose unread worker notifications and icon helpers to worker templates."""
    if getattr(g, "current_user", None) is not None and g.current_user.role == "worker":
        unread_notifications = (
            Notification.query.filter_by(user_id=g.current_user.id, is_read=False)
            .order_by(Notification.created_at.desc())
            .limit(8)
            .all()
        )
    else:
        unread_notifications = []

    return {
        "worker_notifications": unread_notifications,
        "get_category_icon": get_category_icon,
        "get_status_icon": get_status_icon,
    }


def _get_worker_assignments(worker_id: int) -> tuple[dict[str, int], list[Assignment], list[Assignment]]:
    """Query non-reassigned assignments for the worker and compute live stats."""
    assignments = (
        Assignment.query.filter(
            Assignment.worker_id == worker_id,
            Assignment.assignment_status != "Reassigned",
        )
        .order_by(Assignment.assigned_at.desc(), Assignment.id.desc())
        .all()
    )

    active_tasks: list[Assignment] = []
    completed_tasks: list[Assignment] = []
    pending_count = 0
    in_progress_count = 0

    for item in assignments:
        complaint = item.complaint
        if complaint is None:
            continue

        if item.assignment_status == "Completed" or complaint.status in ("Resolved", "Closed"):
            completed_tasks.append(item)
        elif complaint.status == "Rejected":
            continue
        else:
            active_tasks.append(item)
            if item.assignment_status == "In Progress" or complaint.status == "In Progress":
                in_progress_count += 1
            else:
                pending_count += 1

    stats = {
        "total_assigned": len(active_tasks) + len(completed_tasks),
        "pending": pending_count,
        "in_progress": in_progress_count,
        "completed": len(completed_tasks),
    }
    return stats, active_tasks, completed_tasks


def _get_owned_assignment(complaint_id: int, worker_id: int) -> tuple[Complaint | None, Assignment | None]:
    """Verify the complaint exists and is currently assigned to or completed by ``worker_id``."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        return None, None

    assignment = (
        Assignment.query.filter(
            Assignment.complaint_id == complaint.id,
            Assignment.worker_id == worker_id,
            Assignment.assignment_status != "Reassigned",
        )
        .order_by(Assignment.assigned_at.desc(), Assignment.id.desc())
        .first()
    )
    return complaint, assignment


def _build_worker_map_markers(assignments: list[Assignment]) -> list[dict]:
    """Build interactive map markers strictly for complaints assigned to the current worker."""
    markers: list[dict] = []
    for item in assignments:
        c = item.complaint
        if c is None:
            continue
        lat = c.latitude
        lng = c.longitude
        is_exact_gps = True
        if (lat is None or lng is None) and c.park is not None:
            lat = c.park.latitude
            lng = c.park.longitude
            is_exact_gps = False
        if lat is None or lng is None:
            continue

        markers.append(
            {
                "id": c.id,
                "complaint_number": c.complaint_number,
                "title": c.title,
                "category": c.category,
                "priority": c.priority,
                "status": c.status,
                "park_name": c.resolved_park_name,
                "assigned_at": item.assigned_at.strftime("%Y-%m-%d %H:%M UTC"),
                "is_exact_gps": is_exact_gps,
                "lat": lat,
                "lng": lng,
                "google_maps_url": build_google_maps_url(lat, lng),
            }
        )
    return markers


@worker_bp.route("/dashboard")
@login_required
@role_required("worker")
def dashboard():
    """Render the Worker Field Operations Dashboard backed by live SQLite data."""
    stats, active_tasks, completed_tasks = _get_worker_assignments(g.current_user.id)
    map_markers = _build_worker_map_markers(active_tasks)
    task_nav_urls = {}
    for task in active_tasks:
        c = task.complaint
        lat = c.latitude if c.latitude is not None else (c.park.latitude if c.park else None)
        lng = c.longitude if c.longitude is not None else (c.park.longitude if c.park else None)
        task_nav_urls[c.id] = build_google_maps_url(lat, lng)

    return render_template(
        "dashboard/worker.html",
        stats=stats,
        active_tasks=active_tasks,
        completed_tasks=completed_tasks,
        map_markers=map_markers,
        task_nav_urls=task_nav_urls,
    )


@worker_bp.route("/map")
@login_required
@role_required("worker")
def task_map():
    """Interactive GPS map displaying only the logged-in worker's assigned complaint locations."""
    stats, active_tasks, completed_tasks = _get_worker_assignments(g.current_user.id)
    map_markers = _build_worker_map_markers(active_tasks + completed_tasks)
    return render_template(
        "dashboard/worker_map.html",
        stats=stats,
        map_markers=map_markers,
    )


@worker_bp.route("/tasks")
@login_required
@role_required("worker")
def tasks():
    """Filterable list of active tasks assigned to the logged-in worker."""
    stats, active_tasks, _ = _get_worker_assignments(g.current_user.id)
    selected_filter = request.args.get("status", "").strip()

    if selected_filter in ("Assigned", "Accepted", "In Progress"):
        filtered = [t for t in active_tasks if t.assignment_status == selected_filter]
    else:
        selected_filter = ""
        filtered = active_tasks

    return render_template(
        "dashboard/worker_tasks.html",
        stats=stats,
        tasks=filtered,
        selected_filter=selected_filter,
    )


@worker_bp.route("/completed")
@login_required
@role_required("worker")
def completed_tasks():
    """Display all completed tasks and work history for the logged-in worker."""
    stats, _, completed = _get_worker_assignments(g.current_user.id)
    return render_template(
        "dashboard/worker_completed.html",
        stats=stats,
        completed_tasks=completed,
    )


@worker_bp.route("/complaints/<int:complaint_id>")
@login_required
@role_required("worker")
def complaint_detail(complaint_id: int):
    """Show full complaint & task execution details for an assigned worker."""
    stats, _, _ = _get_worker_assignments(g.current_user.id)
    complaint, assignment = _get_owned_assignment(complaint_id, g.current_user.id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("worker.dashboard")), 404

    if assignment is None:
        return render_template("errors/403.html", required_roles=("worker",)), 403

    map_lat = complaint.latitude
    map_lng = complaint.longitude
    coord_source = "gps"
    if (map_lat is None or map_lng is None) and complaint.park is not None:
        map_lat = complaint.park.latitude
        map_lng = complaint.park.longitude
        coord_source = "park"

    return render_template(
        "dashboard/worker_complaint_detail.html",
        stats=stats,
        complaint=complaint,
        assignment=assignment,
        map_lat=map_lat,
        map_lng=map_lng,
        coord_source=coord_source,
        google_maps_url=build_google_maps_url(map_lat, map_lng),
    )


@worker_bp.route("/complaints/<int:complaint_id>/accept", methods=["POST"])
@login_required
@role_required("worker")
def accept_task(complaint_id: int):
    """Accept an assigned maintenance task."""
    complaint, assignment = _get_owned_assignment(complaint_id, g.current_user.id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("worker.dashboard")), 404

    if assignment is None:
        return render_template("errors/403.html", required_roles=("worker",)), 403

    try:
        worker_accept_assignment(assignment, g.current_user)
        db.session.commit()
        flash(f"Task {complaint.complaint_number} accepted.", "success")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id))


@worker_bp.route("/complaints/<int:complaint_id>/start", methods=["POST"])
@login_required
@role_required("worker")
def start_work(complaint_id: int):
    """Transition an assigned/accepted task to In Progress."""
    complaint, assignment = _get_owned_assignment(complaint_id, g.current_user.id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("worker.dashboard")), 404

    if assignment is None:
        return render_template("errors/403.html", required_roles=("worker",)), 403

    try:
        worker_start_assignment(assignment, g.current_user)
        db.session.commit()
        flash(f"Work started on {complaint.complaint_number}. Status is now In Progress.", "success")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id))


@worker_bp.route("/complaints/<int:complaint_id>/resolve", methods=["POST"])
@login_required
@role_required("worker")
def resolve_task(complaint_id: int):
    """Mark an in-progress task as Resolved with completion notes and optional photo."""
    complaint, assignment = _get_owned_assignment(complaint_id, g.current_user.id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("worker.dashboard")), 404

    if assignment is None:
        return render_template("errors/403.html", required_roles=("worker",)), 403

    completion_notes = request.form.get("completion_notes", "").strip()
    if len(completion_notes) < 5:
        flash("Completion notes of at least 5 characters are required to mark a task resolved.", "danger")
        return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id)), 400

    uploaded_file = request.files.get("completion_image")
    validated_image: tuple[bytes, str, str] | None = None
    if uploaded_file and uploaded_file.filename:
        try:
            validated_image = validate_uploaded_image(uploaded_file)
        except ImageValidationError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id)), 400

    saved_filename = None
    if validated_image is not None:
        image_bytes, ext, _ = validated_image
        try:
            saved_filename = save_validated_image(
                image_bytes=image_bytes,
                extension=ext,
                upload_folder=current_app.config["UPLOAD_FOLDER"],
            )
        except ImageValidationError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id)), 400

    try:
        worker_resolve_assignment(
            assignment,
            g.current_user,
            completion_notes=completion_notes,
            completion_image_filename=saved_filename,
        )
        db.session.commit()
        flash(f"Complaint {complaint.complaint_number} marked as Resolved!", "success")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("worker.complaint_detail", complaint_id=complaint.id))


@worker_bp.route("/uploads/<path:filename>")
@login_required
@role_required("worker")
def uploaded_image(filename: str):
    """Safely serve complaint or completion photos only for complaints assigned to this worker."""
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename:
        return render_template("errors/403.html", required_roles=("worker",)), 403

    matching_assignment = (
        Assignment.query.join(Complaint, Assignment.complaint_id == Complaint.id)
        .filter(
            Assignment.worker_id == g.current_user.id,
            Assignment.assignment_status != "Reassigned",
            or_(
                Complaint.image_filename == safe_name,
                Assignment.completion_image_filename == safe_name,
            ),
        )
        .first()
    )
    if matching_assignment is None:
        return render_template("errors/403.html", required_roles=("worker",)), 403

    response = make_response(
        send_from_directory(current_app.config["UPLOAD_FOLDER"], safe_name, as_attachment=False)
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@worker_bp.route("/notifications")
@login_required
@role_required("worker")
def notifications():
    """Display assignment notifications for the logged-in worker."""
    stats, _, _ = _get_worker_assignments(g.current_user.id)
    all_notifications = (
        Notification.query.filter_by(user_id=g.current_user.id)
        .order_by(Notification.created_at.desc())
        .all()
    )
    return render_template(
        "dashboard/worker_notifications.html",
        stats=stats,
        notifications=all_notifications,
    )


@worker_bp.route("/notifications/mark-read", methods=["POST"])
@login_required
@role_required("worker")
def mark_notifications_read():
    """Mark all unread notifications for the logged-in worker as read."""
    Notification.query.filter_by(user_id=g.current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    flash("All notifications marked as read.", "info")
    return redirect(url_for("worker.notifications"))


@worker_bp.route("/profile")
@login_required
@role_required("worker")
def profile():
    """Display the logged-in worker's profile and task statistics."""
    stats, _, _ = _get_worker_assignments(g.current_user.id)
    return render_template("dashboard/worker_profile.html", stats=stats)
