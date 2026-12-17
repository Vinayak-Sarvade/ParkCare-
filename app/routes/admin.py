"""Admin GIS dashboard, live monitoring, complaint triage, worker management, reports, and analytics."""

import csv
import io

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import or_, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import (
    COMPLAINT_CATEGORIES,
    COMPLAINT_PRIORITIES,
    COMPLAINT_STATUSES,
    Complaint,
)
from app.models.park import Park
from app.models.user import User
from app.services.admin_metrics import (
    _complaint_resolution_hours,
    apply_analytics_filters,
    build_worker_summaries,
    get_admin_alerts,
    get_admin_kpis,
    get_analytics_payload,
    get_available_complaint_years,
    get_category_icon,
    get_full_analytics_context,
    get_gis_map_payload,
    get_park_cleanliness_metrics,
    get_status_icon,
    parse_date_range,
    parse_month_year,
)
from app.services.complaint_workflow import (
    ALLOWED_STATUS_TRANSITIONS,
    WorkflowError,
    assign_complaint_to_worker,
    reject_complaint,
    transition_complaint_status,
    update_complaint_priority,
    verify_complaint,
)
from app.services.duplicate_detector import detect_potential_duplicates
from app.services.smart_assignment import recommend_workers_for_complaint
from app.services.upload_service import serve_uploaded_image_response
from app.utils.auth import login_required, role_required


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.context_processor
def inject_admin_shell_context() -> dict:
    """Provide real alerts and Font Awesome icon helpers to all Admin templates."""
    if getattr(g, "current_user", None) is not None and g.current_user.role == "admin":
        alerts = get_admin_alerts(limit=6)
    else:
        alerts = {"unread_count": 0, "items": []}

    return {
        "admin_alerts": alerts,
        "get_category_icon": get_category_icon,
        "get_status_icon": get_status_icon,
    }


def _apply_complaint_filters(
    search_q: str,
    selected_category: str,
    selected_status: str,
    selected_priority: str,
    selected_park: str,
    start_raw: str = "",
    end_raw: str = "",
    sort_order: str = "newest",
    month_raw: str = "",
    year_raw: str = "",
):
    """Build a filtered, sorted SQLAlchemy Complaint query and normalized filter dict."""
    query = Complaint.query

    if search_q:
        like_term = f"%{search_q}%"
        query = query.filter(
            or_(
                Complaint.complaint_number.ilike(like_term),
                Complaint.title.ilike(like_term),
                Complaint.park_name.ilike(like_term),
            )
        )

    if selected_category in COMPLAINT_CATEGORIES:
        query = query.filter(Complaint.category == selected_category)
    else:
        selected_category = ""

    if selected_status in COMPLAINT_STATUSES:
        query = query.filter(Complaint.status == selected_status)
    else:
        selected_status = ""

    if selected_priority in COMPLAINT_PRIORITIES:
        query = query.filter(Complaint.priority == selected_priority)
    else:
        selected_priority = ""

    park_id_val: int | None = None
    if selected_park.isdigit():
        park_id_val = int(selected_park)
    else:
        selected_park = ""

    start_dt, end_dt = parse_date_range(start_raw, end_raw)
    month_val, year_val = parse_month_year(month_raw, year_raw)
    query = apply_analytics_filters(
        query,
        start_dt=start_dt,
        end_dt=end_dt,
        month=month_val,
        year=year_val,
        park_id=park_id_val,
        category=selected_category or None,
    )

    if sort_order == "oldest":
        query = query.order_by(Complaint.created_at.asc(), Complaint.id.asc())
    else:
        sort_order = "newest"
        query = query.order_by(Complaint.created_at.desc(), Complaint.id.desc())

    filters = {
        "q": search_q,
        "category": selected_category,
        "status": selected_status,
        "priority": selected_priority,
        "park_id": selected_park,
        "start_date": start_dt.isoformat() if start_dt else "",
        "end_date": end_dt.isoformat() if end_dt else "",
        "month": str(month_val) if month_val else "",
        "year": str(year_val) if year_val else "",
        "sort": sort_order,
    }
    return query, filters


@admin_bp.route("/dashboard")
@login_required
@role_required("admin")
def dashboard():
    """Render the GIS-style Admin Command Center with live SQLite data."""
    granularity = request.args.get("granularity", "daily").strip().lower()
    if granularity not in ("daily", "weekly", "monthly"):
        granularity = "daily"
    start_dt, end_dt = parse_date_range(request.args.get("start_date"), request.args.get("end_date"))

    kpis = get_admin_kpis()
    recent_complaints = (
        Complaint.query.order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .limit(8)
        .all()
    )
    user_stats = {
        "total": User.query.count(),
        "citizens": User.query.filter_by(role="citizen").count(),
        "admins": User.query.filter_by(role="admin").count(),
        "workers": kpis["workers"],
    }
    park_metrics = get_park_cleanliness_metrics()
    worker_summaries = build_worker_summaries()
    gis_payload = get_gis_map_payload()
    chart_data, analytics_summary = get_analytics_payload(granularity, start_dt, end_dt)

    return render_template(
        "dashboard/admin.html",
        stats=kpis,
        user_stats=user_stats,
        recent_complaints=recent_complaints,
        park_metrics=park_metrics,
        worker_summaries=worker_summaries,
        gis_payload=gis_payload,
        chart_data=chart_data,
        analytics_summary=analytics_summary,
        trend_granularity=granularity,
        start_date=start_dt.isoformat() if start_dt else "",
        end_date=end_dt.isoformat() if end_dt else "",
    )


@admin_bp.route("/monitoring")
@login_required
@role_required("admin")
def live_monitoring():
    """Dedicated GIS Live Complaint Map & Park Monitoring view."""
    kpis = get_admin_kpis()
    gis_payload = get_gis_map_payload()
    active_feed = (
        Complaint.query.filter(Complaint.status.notin_(("Closed", "Rejected")))
        .order_by(Complaint.created_at.desc())
        .limit(12)
        .all()
    )
    return render_template(
        "dashboard/admin_monitoring.html",
        stats=kpis,
        gis_payload=gis_payload,
        active_feed=active_feed,
    )


@admin_bp.route("/map")
@login_required
@role_required("admin")
def complaint_map():
    """Dedicated Complaint Map showing all complaints with valid GPS coordinates."""
    geotagged = (
        Complaint.query.filter(
            Complaint.latitude.isnot(None),
            Complaint.longitude.isnot(None),
        )
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .all()
    )
    complaint_markers = [
        {
            "id": item.id,
            "complaint_number": item.complaint_number,
            "title": item.title,
            "category": item.category,
            "priority": item.priority,
            "status": item.status,
            "park_name": item.resolved_park_name,
            "lat": item.latitude,
            "lng": item.longitude,
        }
        for item in geotagged
    ]
    parks_list = [
        {
            "id": p.id,
            "name": p.name,
            "location": p.location,
            "lat": p.latitude,
            "lng": p.longitude,
        }
        for p in Park.query.order_by(Park.name.asc()).all()
        if p.latitude is not None and p.longitude is not None
    ]
    return render_template(
        "dashboard/admin_complaint_map.html",
        complaint_markers=complaint_markers,
        parks=parks_list,
        statuses=COMPLAINT_STATUSES,
    )


@admin_bp.route("/parks")
@login_required
@role_required("admin")
def parks():
    """Park-wise complaint monitoring and Park Cleanliness Index view."""
    park_metrics = get_park_cleanliness_metrics()
    gis_payload = get_gis_map_payload()
    return render_template(
        "dashboard/admin_parks.html",
        park_metrics=park_metrics,
        gis_payload=gis_payload,
    )


@admin_bp.route("/complaints")
@login_required
@role_required("admin")
def complaints():
    """Search, filter, and sort all complaints in SQLite."""
    query, filters = _apply_complaint_filters(
        search_q=request.args.get("q", "").strip(),
        selected_category=request.args.get("category", "").strip(),
        selected_status=request.args.get("status", "").strip(),
        selected_priority=request.args.get("priority", "").strip(),
        selected_park=request.args.get("park_id", "").strip(),
        start_raw=request.args.get("start_date", ""),
        end_raw=request.args.get("end_date", ""),
        sort_order=request.args.get("sort", "newest").strip().lower(),
    )

    complaint_list = query.all()
    all_parks = Park.query.order_by(Park.name.asc()).all()

    return render_template(
        "dashboard/admin_complaints.html",
        complaints=complaint_list,
        parks=all_parks,
        categories=COMPLAINT_CATEGORIES,
        statuses=COMPLAINT_STATUSES,
        priorities=COMPLAINT_PRIORITIES,
        filters=filters,
    )


@admin_bp.route("/complaints/<int:complaint_id>")
@login_required
@role_required("admin")
def complaint_detail(complaint_id: int):
    """Display full complaint inspection, map, assignment, and history view."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("admin.complaints"))

    worker_summaries = build_worker_summaries()
    recommended_workers = recommend_workers_for_complaint(complaint)
    duplicate_matches = detect_potential_duplicates(
        title=complaint.title,
        description=complaint.description,
        park_id=complaint.park_id,
        latitude=complaint.latitude,
        longitude=complaint.longitude,
        exclude_complaint_id=complaint.id,
    )
    allowed_next = ALLOWED_STATUS_TRANSITIONS.get(complaint.status, ())

    map_lat = complaint.latitude
    map_lng = complaint.longitude
    coord_source = "gps"
    if (map_lat is None or map_lng is None) and complaint.park is not None:
        map_lat = complaint.park.latitude
        map_lng = complaint.park.longitude
        coord_source = "park"

    return render_template(
        "dashboard/admin_complaint_detail.html",
        complaint=complaint,
        priorities=COMPLAINT_PRIORITIES,
        worker_summaries=worker_summaries,
        recommended_workers=recommended_workers,
        duplicate_matches=duplicate_matches,
        allowed_next_statuses=allowed_next,
        map_lat=map_lat,
        map_lng=map_lng,
        coord_source=coord_source,
    )


@admin_bp.route("/api/complaints/<int:complaint_id>/recommend-workers")
@login_required
@role_required("admin")
def api_recommend_workers(complaint_id: int):
    """Return Smart Worker Assignment recommendations for a complaint."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        return jsonify({"error": "Complaint not found."}), 404
    return jsonify({"recommendations": recommend_workers_for_complaint(complaint)}), 200


@admin_bp.route("/uploads/<path:filename>")
@login_required
@role_required("admin")
def uploaded_image(filename: str):
    """Safely serve uploaded complaint or completion photos to authenticated administrators."""
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename:
        return render_template("errors/403.html", required_roles=("admin",)), 403

    complaint = Complaint.query.filter_by(image_filename=safe_name).first()
    completion = Assignment.query.filter_by(completion_image_filename=safe_name).first()
    if complaint is None and completion is None:
        return render_template("errors/403.html", required_roles=("admin",)), 403

    return serve_uploaded_image_response(safe_name, current_app.config["UPLOAD_FOLDER"])


@admin_bp.route("/complaints/<int:complaint_id>/verify", methods=["POST"])
@login_required
@role_required("admin")
def verify_complaint_action(complaint_id: int):
    """Verify a submitted complaint and optionally confirm priority."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("admin.complaints"))

    new_priority = request.form.get("priority", "").strip() or None
    note = request.form.get("note", "").strip() or None

    try:
        verify_complaint(complaint, g.current_user, new_priority=new_priority, note=note)
        db.session.commit()
        flash(f"Complaint {complaint.complaint_number} verified.", "success")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/reject", methods=["POST"])
@login_required
@role_required("admin")
def reject_complaint_action(complaint_id: int):
    """Reject a complaint with a mandatory administrative reason."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("admin.complaints"))

    reason = request.form.get("rejection_reason", "")
    try:
        reject_complaint(complaint, g.current_user, reason)
        db.session.commit()
        flash(f"Complaint {complaint.complaint_number} has been rejected.", "info")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/priority", methods=["POST"])
@login_required
@role_required("admin")
def update_priority_action(complaint_id: int):
    """Verify or adjust a complaint's priority level."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("admin.complaints"))

    new_priority = request.form.get("priority", "").strip()
    try:
        update_complaint_priority(complaint, g.current_user, new_priority)
        db.session.commit()
        flash(f"Priority updated to {new_priority}.", "success")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/assign", methods=["POST"])
@login_required
@role_required("admin")
def assign_worker_action(complaint_id: int):
    """Assign or reassign a verified complaint to a maintenance worker."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("admin.complaints"))

    worker_id_raw = request.form.get("worker_id", "").strip()
    notes = request.form.get("notes", "").strip() or None
    worker = db.session.get(User, int(worker_id_raw)) if worker_id_raw.isdigit() else None

    try:
        assign_complaint_to_worker(complaint, worker, g.current_user, notes=notes)
        db.session.commit()
        flash(
            f"Complaint {complaint.complaint_number} assigned to {worker.full_name}.",
            "success",
        )
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/status", methods=["POST"])
@login_required
@role_required("admin")
def update_status_action(complaint_id: int):
    """Advance a complaint along the controlled lifecycle."""
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        flash("Complaint not found.", "warning")
        return redirect(url_for("admin.complaints"))

    target_status = request.form.get("status", "").strip()
    note = request.form.get("note", "").strip() or None

    try:
        transition_complaint_status(complaint, g.current_user, target_status, note=note)
        db.session.commit()
        flash(f"Complaint status updated to {target_status}.", "success")
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id)), 400

    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/workers")
@login_required
@role_required("admin")
def workers():
    """List registered maintenance workers with workload and availability."""
    worker_summaries = build_worker_summaries()
    assignable_complaints = (
        Complaint.query.filter(Complaint.status.in_(("Verified", "Assigned")))
        .order_by(Complaint.created_at.desc())
        .all()
    )
    return render_template(
        "dashboard/admin_workers.html",
        worker_summaries=worker_summaries,
        assignable_complaints=assignable_complaints,
    )


@admin_bp.route("/workers/<int:worker_id>")
@login_required
@role_required("admin")
def worker_detail(worker_id: int):
    """View individual worker profile, availability, and assignment history."""
    worker = db.session.get(User, worker_id)
    if worker is None or worker.role != "worker":
        flash("Maintenance worker not found.", "warning")
        return redirect(url_for("admin.workers"))

    assignments = (
        Assignment.query.filter_by(worker_id=worker.id)
        .order_by(Assignment.assigned_at.desc())
        .all()
    )
    active_count = sum(
        1
        for a in assignments
        if a.assignment_status in ("Assigned", "Accepted", "In Progress")
        and a.complaint is not None
        and a.complaint.status in ("Assigned", "In Progress")
    )
    completed_count = sum(
        1
        for a in assignments
        if a.assignment_status == "Completed"
        or (a.complaint is not None and a.complaint.status in ("Resolved", "Closed"))
    )
    assignable_complaints = (
        Complaint.query.filter(Complaint.status.in_(("Verified", "Assigned")))
        .order_by(Complaint.created_at.desc())
        .all()
    )

    return render_template(
        "dashboard/admin_worker_detail.html",
        worker=worker,
        assignments=assignments,
        active_count=active_count,
        completed_count=completed_count,
        assignable_complaints=assignable_complaints,
    )


@admin_bp.route("/workers/<int:worker_id>/availability", methods=["POST"])
@login_required
@role_required("admin")
def toggle_worker_availability(worker_id: int):
    """Toggle a maintenance worker's availability status."""
    worker = db.session.get(User, worker_id)
    if worker is None or worker.role != "worker":
        flash("Maintenance worker not found.", "warning")
        return redirect(url_for("admin.workers"))

    worker.is_available = not worker.is_available
    db.session.commit()
    state_label = "Available" if worker.is_available else "Unavailable"
    flash(f"{worker.full_name} marked as {state_label}.", "success")
    return redirect(url_for("admin.worker_detail", worker_id=worker.id))


@admin_bp.route("/citizens")
@login_required
@role_required("admin")
def citizens():
    """List registered citizens with search and live complaint counts."""
    search_q = request.args.get("q", "").strip()
    query = User.query.filter_by(role="citizen")
    if search_q:
        like_term = f"%{search_q}%"
        query = query.filter(
            or_(
                User.full_name.ilike(like_term),
                User.email.ilike(like_term),
            )
        )
    citizen_users = query.order_by(User.created_at.desc(), User.id.desc()).all()

    citizen_rows = []
    for citizen in citizen_users:
        total_count = citizen.complaints.count()
        resolved_count = citizen.complaints.filter(
            Complaint.status.in_(("Resolved", "Closed"))
        ).count()
        pending_count = citizen.complaints.filter(
            Complaint.status.in_(("Submitted", "Verified", "Assigned"))
        ).count()
        citizen_rows.append(
            {
                "user": citizen,
                "total": total_count,
                "pending": pending_count,
                "resolved": resolved_count,
            }
        )

    return render_template(
        "dashboard/admin_citizens.html",
        citizen_rows=citizen_rows,
        search_q=search_q,
        total_citizens=User.query.filter_by(role="citizen").count(),
    )


@admin_bp.route("/reports")
@login_required
@role_required("admin")
def reports():
    """Generate filterable operational summary reports with CSV export and print layout."""
    query, filters = _apply_complaint_filters(
        search_q=request.args.get("q", "").strip(),
        selected_category=request.args.get("category", "").strip(),
        selected_status=request.args.get("status", "").strip(),
        selected_priority=request.args.get("priority", "").strip(),
        selected_park=request.args.get("park_id", "").strip(),
        start_raw=request.args.get("start_date", ""),
        end_raw=request.args.get("end_date", ""),
        sort_order=request.args.get("sort", "newest").strip().lower(),
        month_raw=request.args.get("month", ""),
        year_raw=request.args.get("year", ""),
    )
    report_rows = query.all()
    all_parks = Park.query.order_by(Park.name.asc()).all()
    years = get_available_complaint_years()

    return render_template(
        "dashboard/admin_reports.html",
        complaints=report_rows,
        parks=all_parks,
        categories=COMPLAINT_CATEGORIES,
        statuses=COMPLAINT_STATUSES,
        priorities=COMPLAINT_PRIORITIES,
        years=years,
        filters=filters,
    )


@admin_bp.route("/reports/export")
@login_required
@role_required("admin")
def export_reports_csv():
    """Export filtered complaint records as a downloadable CSV report."""
    query, _ = _apply_complaint_filters(
        search_q=request.args.get("q", "").strip(),
        selected_category=request.args.get("category", "").strip(),
        selected_status=request.args.get("status", "").strip(),
        selected_priority=request.args.get("priority", "").strip(),
        selected_park=request.args.get("park_id", "").strip(),
        start_raw=request.args.get("start_date", ""),
        end_raw=request.args.get("end_date", ""),
        sort_order=request.args.get("sort", "newest").strip().lower(),
        month_raw=request.args.get("month", ""),
        year_raw=request.args.get("year", ""),
    )
    rows = query.all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Complaint Number",
            "Citizen Name",
            "Park Name",
            "Category",
            "Title",
            "Priority",
            "Status",
            "Resolution Hours",
            "Latitude",
            "Longitude",
            "Submitted At (UTC)",
        ]
    )
    for item in rows:
        res_hrs = _complaint_resolution_hours(item)
        writer.writerow(
            [
                item.complaint_number,
                item.citizen.full_name if item.citizen else "",
                item.resolved_park_name,
                item.category,
                item.title,
                item.priority,
                item.status,
                res_hrs if res_hrs is not None else "",
                item.latitude if item.latitude is not None else "",
                item.longitude if item.longitude is not None else "",
                item.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=parkcare_complaints_report.csv"},
    )


def _parse_analytics_request_filters() -> dict:
    """Parse shared filter query parameters for analytics views, API, and CSV export."""
    granularity = request.args.get("granularity", "daily").strip().lower()
    if granularity not in ("daily", "weekly", "monthly"):
        granularity = "daily"

    start_dt, end_dt = parse_date_range(request.args.get("start_date"), request.args.get("end_date"))
    month_val, year_val = parse_month_year(request.args.get("month"), request.args.get("year"))

    park_raw = request.args.get("park_id", "").strip()
    park_id_val = int(park_raw) if park_raw.isdigit() else None

    cat_raw = request.args.get("category", "").strip()
    category_val = cat_raw if cat_raw in COMPLAINT_CATEGORIES else None

    return {
        "granularity": granularity,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "month": month_val,
        "year": year_val,
        "park_id": park_id_val,
        "category": category_val,
        "start_date": start_dt.isoformat() if start_dt else "",
        "end_date": end_dt.isoformat() if end_dt else "",
        "month_str": str(month_val) if month_val else "",
        "year_str": str(year_val) if year_val else "",
        "park_id_str": str(park_id_val) if park_id_val else "",
        "category_str": category_val or "",
    }


@admin_bp.route("/analytics")
@login_required
@role_required("admin")
def analytics():
    """Render live SQLite-backed Stage 9 Analytics Dashboard with filters and reports."""
    f = _parse_analytics_request_filters()
    ctx = get_full_analytics_context(
        granularity=f["granularity"],
        start_dt=f["start_dt"],
        end_dt=f["end_dt"],
        month=f["month"],
        year=f["year"],
        park_id=f["park_id"],
        category=f["category"],
    )
    all_parks = Park.query.order_by(Park.name.asc()).all()
    years = get_available_complaint_years()

    return render_template(
        "dashboard/admin_analytics.html",
        chart_data=ctx["chart_data"],
        summary=ctx["summary"],
        park_metrics=ctx["park_metrics"],
        worker_summaries=ctx["worker_summaries"],
        parks=all_parks,
        categories=COMPLAINT_CATEGORIES,
        years=years,
        trend_granularity=f["granularity"],
        start_date=f["start_date"],
        end_date=f["end_date"],
        selected_month=f["month_str"],
        selected_year=f["year_str"],
        selected_park_id=f["park_id_str"],
        selected_category=f["category_str"],
    )


@admin_bp.route("/analytics/export")
@login_required
@role_required("admin")
def export_analytics_csv():
    """Export filtered Stage 9 Analytics summary, park metrics, worker metrics, and rows as CSV."""
    f = _parse_analytics_request_filters()
    ctx = get_full_analytics_context(
        granularity=f["granularity"],
        start_dt=f["start_dt"],
        end_dt=f["end_dt"],
        month=f["month"],
        year=f["year"],
        park_id=f["park_id"],
        category=f["category"],
    )
    summary = ctx["summary"]

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["SECTION", "METRIC", "VALUE"])
    writer.writerow(["Complaint Summary", "Total Complaints", summary["total"]])
    writer.writerow(["Complaint Summary", "Pending Complaints", summary["pending"]])
    writer.writerow(["Complaint Summary", "In Progress Complaints", summary["in_progress"]])
    writer.writerow(["Complaint Summary", "Resolved / Closed Complaints", summary["resolved"]])
    writer.writerow(["Complaint Summary", "Rejected Complaints", summary["rejected"]])
    writer.writerow(["Complaint Summary", "Resolution Rate (%)", summary["resolution_rate"]])
    writer.writerow(["Complaint Summary", "Avg Resolution Time (Hours)", summary["avg_resolution_hours"]])
    writer.writerow(["Priority Breakdown", "Low", summary["priority_low"]])
    writer.writerow(["Priority Breakdown", "Medium", summary["priority_medium"]])
    writer.writerow(["Priority Breakdown", "High", summary["priority_high"]])
    writer.writerow(["Priority Breakdown", "Urgent / Critical", summary["priority_urgent"]])
    writer.writerow(["Worker Summary", "Total Registered Workers", summary["total_workers"]])
    writer.writerow(["Worker Summary", "Active Workers", summary["active_workers"]])
    writer.writerow(["Worker Summary", "Assigned Pending Tasks", summary["worker_pending_tasks"]])
    writer.writerow(["Worker Summary", "Completed Tasks", summary["worker_completed_tasks"]])
    writer.writerow([])

    writer.writerow(
        [
            "PARK PERFORMANCE",
            "Total Complaints",
            "Open Complaints",
            "Resolved Complaints",
            "Resolution Rate (%)",
            "Avg Resolution Hours",
            "Most Reported Category",
            "Cleanliness Score (0-100)",
        ]
    )
    for pm in ctx["park_metrics"]:
        writer.writerow(
            [
                pm["park"].name,
                pm["total_complaints"],
                pm["open_complaints"],
                pm["resolved_complaints"],
                pm["resolution_rate"],
                pm["avg_resolution_hours"],
                pm["top_category"],
                pm["cleanliness_index"],
            ]
        )
    writer.writerow([])

    writer.writerow(
        [
            "WORKER PERFORMANCE",
            "Availability",
            "Active Assigned Tasks",
            "Completed Tasks",
            "Avg Resolution Hours",
            "Completion Rate (%)",
        ]
    )
    for ws in ctx["worker_summaries"]:
        writer.writerow(
            [
                ws["worker"].full_name,
                ws["availability"],
                ws["active_count"],
                ws["completed_count"],
                ws["avg_resolution_hours"],
                ws["completion_rate"],
            ]
        )

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=parkcare_analytics_report.csv"},
    )


@admin_bp.route("/api/analytics")
@login_required
@role_required("admin")
def api_analytics():
    """Return filtered Chart.js analytics JSON for dynamic dashboard controls."""
    f = _parse_analytics_request_filters()
    chart_data, summary = get_analytics_payload(
        granularity=f["granularity"],
        start_dt=f["start_dt"],
        end_dt=f["end_dt"],
        month=f["month"],
        year=f["year"],
        park_id=f["park_id"],
        category=f["category"],
    )
    return jsonify({"chart_data": chart_data, "summary": summary}), 200


@admin_bp.route("/notifications")
@login_required
@role_required("admin")
def notifications():
    """Display actionable municipal triage and critical priority notifications."""
    alerts = get_admin_alerts(limit=25)
    return render_template("dashboard/admin_notifications.html", alerts=alerts)


@admin_bp.route("/settings")
@login_required
@role_required("admin")
def settings():
    """Display admin profile, database health, and system configuration overview."""
    try:
        db.session.execute(text("SELECT 1"))
        db_ok = True
        dialect = db.engine.dialect.name.upper()
        label = "SQLite" if dialect == "SQLITE" else ("PostgreSQL" if dialect == "POSTGRESQL" else dialect)
        db_status = f"Connected ({label} via Flask-SQLAlchemy)"
    except SQLAlchemyError as exc:
        db_ok = False
        db_status = f"Database error: {exc.__class__.__name__}"

    kpis = get_admin_kpis()
    return render_template(
        "dashboard/admin_settings.html",
        db_ok=db_ok,
        db_status=db_status,
        stats=kpis,
    )
