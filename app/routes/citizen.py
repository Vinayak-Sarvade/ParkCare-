"""Citizen portal routes, complaint submission, AI suggestion, and tracking views."""

from datetime import datetime, timezone
import secrets

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models.complaint import (
    COMPLAINT_CATEGORIES,
    COMPLAINT_PRIORITIES,
    COMPLAINT_STATUSES,
    Complaint,
)
from app.models.park import Park
from app.services.ai_categorizer import is_ai_configured, suggest_category_from_image
from app.services.ai_nlp import classify_complaint_text, improve_description
from app.services.complaint_workflow import record_status_history
from app.services.duplicate_detector import detect_potential_duplicates
from app.services.priority_helper import suggest_priority
from app.services.upload_service import (
    ImageValidationError,
    save_validated_image,
    validate_uploaded_image,
)
from app.utils.auth import login_required, role_required
from app.utils.geo import parse_and_validate_coordinates


citizen_bp = Blueprint("citizen", __name__, url_prefix="/citizen")


def _get_citizen_metrics(user_id: int) -> tuple[dict[str, int], list[Complaint]]:
    """Query live complaint counts and recent complaints for a single citizen."""
    status_rows = (
        db.session.query(Complaint.status, func.count(Complaint.id))
        .filter(Complaint.user_id == user_id)
        .group_by(Complaint.status)
        .all()
    )
    counts_by_status = dict(status_rows)

    stats = {
        "total": sum(counts_by_status.values()),
        "pending": (
            counts_by_status.get("Submitted", 0)
            + counts_by_status.get("Pending", 0)
            + counts_by_status.get("Verified", 0)
            + counts_by_status.get("Assigned", 0)
        ),
        "in_progress": counts_by_status.get("In Progress", 0),
        "resolved": counts_by_status.get("Resolved", 0) + counts_by_status.get("Closed", 0),
    }

    recent_complaints = (
        Complaint.query.filter_by(user_id=user_id)
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .limit(5)
        .all()
    )
    return stats, recent_complaints


def generate_unique_complaint_number() -> str:
    """Generate a collision-checked complaint tracking number."""
    date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
    for _ in range(10):
        candidate = f"PKC-{date_part}-{secrets.token_hex(3).upper()}"
        if Complaint.query.filter_by(complaint_number=candidate).first() is None:
            return candidate
    return f"PKC-{date_part}-{secrets.token_hex(5).upper()}"


def _get_citizen_map_data(user_id: int) -> tuple[list[dict], list[dict]]:
    """Build park markers and the logged-in citizen's geotagged complaint markers."""
    parks = Park.query.order_by(Park.name.asc()).all()
    park_markers = [
        {
            "id": p.id,
            "name": p.name,
            "location": p.location,
            "lat": p.latitude,
            "lng": p.longitude,
        }
        for p in parks
        if p.latitude is not None and p.longitude is not None
    ]

    geotagged = (
        Complaint.query.filter(
            Complaint.user_id == user_id,
            Complaint.latitude.isnot(None),
            Complaint.longitude.isnot(None),
        )
        .order_by(Complaint.created_at.desc())
        .all()
    )
    complaint_markers = [
        {
            "id": item.id,
            "display_id": item.display_id,
            "complaint_number": item.complaint_number,
            "title": item.title,
            "park_name": item.resolved_park_name,
            "category": item.category,
            "status": item.status,
            "priority": item.priority,
            "lat": item.latitude,
            "lng": item.longitude,
        }
        for item in geotagged
    ]
    return park_markers, complaint_markers


@citizen_bp.route("/dashboard")
@login_required
@role_required("citizen")
def dashboard():
    """Render the professional Citizen Dashboard backed by real SQLite records."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    park_markers, map_markers = _get_citizen_map_data(g.current_user.id)
    return render_template(
        "dashboard/citizen.html",
        stats=stats,
        recent_complaints=recent_complaints,
        park_markers=park_markers,
        map_markers=map_markers,
    )


@citizen_bp.route("/complaints")
@login_required
@role_required("citizen")
def complaints():
    """List all complaints submitted by the currently logged-in citizen."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    selected_status = request.args.get("status", "").strip()

    query = Complaint.query.filter_by(user_id=g.current_user.id)
    if selected_status in COMPLAINT_STATUSES:
        query = query.filter_by(status=selected_status)
    else:
        selected_status = ""

    complaint_list = query.order_by(Complaint.created_at.desc(), Complaint.id.desc()).all()
    return render_template(
        "dashboard/citizen_complaints.html",
        stats=stats,
        recent_complaints=recent_complaints,
        complaints=complaint_list,
        selected_status=selected_status,
        statuses=COMPLAINT_STATUSES,
    )


@citizen_bp.route("/complaints/<int:complaint_id>")
@login_required
@role_required("citizen")
def complaint_detail(complaint_id: int):
    """Show full details for one complaint owned by the logged-in citizen."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        return render_template(
            "dashboard/citizen_complaint_detail.html",
            stats=stats,
            recent_complaints=recent_complaints,
            complaint=None,
        ), 404

    if complaint.user_id != g.current_user.id:
        return render_template("errors/403.html", required_roles=("citizen",)), 403

    return render_template(
        "dashboard/citizen_complaint_detail.html",
        stats=stats,
        recent_complaints=recent_complaints,
        complaint=complaint,
    )


@citizen_bp.route("/complaints/<int:complaint_id>/success")
@login_required
@role_required("citizen")
def complaint_success(complaint_id: int):
    """Render confirmation page after a citizen submits a complaint."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    complaint = db.session.get(Complaint, complaint_id)
    if complaint is None:
        return render_template(
            "dashboard/citizen_complaint_detail.html",
            stats=stats,
            recent_complaints=recent_complaints,
            complaint=None,
        ), 404

    if complaint.user_id != g.current_user.id:
        return render_template("errors/403.html", required_roles=("citizen",)), 403

    return render_template(
        "dashboard/citizen_complaint_success.html",
        stats=stats,
        recent_complaints=recent_complaints,
        complaint=complaint,
    )


@citizen_bp.route("/track")
@login_required
@role_required("citizen")
def track_complaint():
    """Look up status for one of the logged-in citizen's complaints."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    query_text = request.args.get("q", "").strip()
    matched_complaint = None
    searched = bool(query_text)

    if query_text:
        normalized = query_text.upper()
        base_query = Complaint.query.filter_by(user_id=g.current_user.id)
        matched_complaint = base_query.filter(
            func.upper(Complaint.complaint_number) == normalized
        ).first()
        if matched_complaint is None and query_text.isdigit():
            matched_complaint = base_query.filter_by(id=int(query_text)).first()

    return render_template(
        "dashboard/citizen_track.html",
        stats=stats,
        recent_complaints=recent_complaints,
        query_text=query_text,
        searched=searched,
        matched_complaint=matched_complaint,
    )


@citizen_bp.route("/park-map")
@login_required
@role_required("citizen")
def park_map():
    """Render an interactive Leaflet map displaying parks and the citizen's geotagged complaints."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    park_markers, map_markers = _get_citizen_map_data(g.current_user.id)
    return render_template(
        "dashboard/citizen_park_map.html",
        stats=stats,
        recent_complaints=recent_complaints,
        park_markers=park_markers,
        map_markers=map_markers,
    )


@citizen_bp.route("/report", methods=["GET", "POST"])
@login_required
@role_required("citizen")
def report_complaint():
    """Display and process the smart complaint registration form for citizens."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    parks = Park.query.order_by(Park.name.asc()).all()
    ai_configured = is_ai_configured()

    form_values = {
        "title": "",
        "park_id": "",
        "category": "",
        "description": "",
        "priority": "Medium",
        "location_note": "",
        "latitude": "",
        "longitude": "",
        "ai_suggested_category": "",
    }

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        park_id_raw = request.form.get("park_id", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        priority_input = request.form.get("priority", "").strip()
        location_note = request.form.get("location_note", "").strip()
        lat_raw = request.form.get("latitude", "").strip()
        lng_raw = request.form.get("longitude", "").strip()
        ai_suggested = request.form.get("ai_suggested_category", "").strip()

        form_values = {
            "title": title,
            "park_id": park_id_raw,
            "category": category,
            "description": description,
            "priority": priority_input or "Medium",
            "location_note": location_note,
            "latitude": lat_raw,
            "longitude": lng_raw,
            "ai_suggested_category": ai_suggested if ai_suggested in COMPLAINT_CATEGORIES else "",
        }

        errors: list[str] = []

        if not title:
            errors.append("Complaint title is required.")
        elif len(title) < 5 or len(title) > 160:
            errors.append("Complaint title must be between 5 and 160 characters.")

        selected_park = None
        if not park_id_raw:
            errors.append("Please select a public park or garden.")
        elif not park_id_raw.isdigit():
            errors.append("Selected park is invalid.")
        else:
            selected_park = db.session.get(Park, int(park_id_raw))
            if selected_park is None:
                errors.append("Selected park was not found.")

        if category not in COMPLAINT_CATEGORIES:
            errors.append("Please select a valid complaint category.")

        if not description:
            errors.append("Detailed description is required.")
        elif len(description) < 10 or len(description) > 3000:
            errors.append("Detailed description must be between 10 and 3000 characters.")

        if len(location_note) > 200:
            errors.append("Manual location note cannot exceed 200 characters.")

        latitude, longitude, coord_error = parse_and_validate_coordinates(lat_raw, lng_raw)
        if coord_error:
            errors.append(coord_error)

        suggested_prio, prio_reason = suggest_priority(category, description, title)
        if not priority_input:
            final_priority = suggested_prio
        elif priority_input in COMPLAINT_PRIORITIES:
            final_priority = priority_input
        else:
            final_priority = suggested_prio
            errors.append("Please select a valid priority level (Low, Medium, High, or Critical).")

        # Validate uploaded image only if a file was included
        uploaded_file = request.files.get("image")
        validated_image: tuple[bytes, str, str] | None = None
        if uploaded_file and uploaded_file.filename:
            try:
                validated_image = validate_uploaded_image(uploaded_file)
            except ImageValidationError as exc:
                errors.append(str(exc))

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "dashboard/citizen_report.html",
                stats=stats,
                recent_complaints=recent_complaints,
                parks=parks,
                categories=COMPLAINT_CATEGORIES,
                priorities=COMPLAINT_PRIORITIES,
                ai_configured=ai_configured,
                form_values=form_values,
            ), 400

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
                return render_template(
                    "dashboard/citizen_report.html",
                    stats=stats,
                    recent_complaints=recent_complaints,
                    parks=parks,
                    categories=COMPLAINT_CATEGORIES,
                    priorities=COMPLAINT_PRIORITIES,
                    ai_configured=ai_configured,
                    form_values=form_values,
                ), 400

        # Compute Stage 8 AI enrichment metadata to persist in SQLite
        text_classification = classify_complaint_text(title, description)
        ai_cat_to_store = form_values["ai_suggested_category"] or text_classification["suggested_category"]
        ai_img_summary = request.form.get("ai_image_analysis", "").strip()[:500] or None
        ai_improved_flag = request.form.get("ai_improved_description") == "1"

        dupes = detect_potential_duplicates(
            title=title,
            description=description,
            park_id=selected_park.id,
            latitude=latitude,
            longitude=longitude,
        )
        duplicate_warning = (
            f"Potential duplicate(s): {', '.join(d['complaint_number'] for d in dupes)}"
            if dupes
            else None
        )

        # Persist complaint connected strictly to the authenticated citizen
        created_complaint = None
        for _ in range(3):
            complaint = Complaint(
                complaint_number=generate_unique_complaint_number(),
                user_id=g.current_user.id,
                park_id=selected_park.id,
                park_name=selected_park.name,
                category=category,
                title=title,
                description=description,
                image_filename=saved_filename,
                location_note=location_note or None,
                latitude=latitude,
                longitude=longitude,
                priority=final_priority,
                suggested_priority=suggested_prio,
                priority_verified=False,
                ai_suggested_category=ai_cat_to_store,
                ai_priority_reason=prio_reason,
                ai_duplicate_warning=duplicate_warning,
                ai_image_analysis=ai_img_summary,
                ai_improved_description=ai_improved_flag,
                status="Submitted",
            )
            db.session.add(complaint)
            try:
                db.session.flush()
                record_status_history(
                    complaint,
                    g.current_user.id,
                    old_status=None,
                    new_status="Submitted",
                    note="Complaint submitted by citizen.",
                )
                db.session.commit()
                created_complaint = complaint
                break
            except IntegrityError:
                db.session.rollback()

        if created_complaint is None:
            flash("Could not generate a unique complaint number. Please try again.", "danger")
            return render_template(
                "dashboard/citizen_report.html",
                stats=stats,
                recent_complaints=recent_complaints,
                parks=parks,
                categories=COMPLAINT_CATEGORIES,
                priorities=COMPLAINT_PRIORITIES,
                ai_configured=ai_configured,
                form_values=form_values,
            ), 500

        flash(f"Complaint {created_complaint.complaint_number} submitted successfully!", "success")
        return redirect(url_for("citizen.complaint_success", complaint_id=created_complaint.id))

    return render_template(
        "dashboard/citizen_report.html",
        stats=stats,
        recent_complaints=recent_complaints,
        parks=parks,
        categories=COMPLAINT_CATEGORIES,
        priorities=COMPLAINT_PRIORITIES,
        ai_configured=ai_configured,
        form_values=form_values,
    )


@citizen_bp.route("/uploads/<path:filename>")
@login_required
@role_required("citizen")
def uploaded_image(filename: str):
    """Safely serve a complaint image only to its owning citizen."""
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename:
        return render_template("errors/403.html", required_roles=("citizen",)), 403

    owner_record = Complaint.query.filter_by(
        user_id=g.current_user.id,
        image_filename=safe_name,
    ).first()
    if owner_record is None:
        return render_template("errors/403.html", required_roles=("citizen",)), 403

    response = make_response(
        send_from_directory(current_app.config["UPLOAD_FOLDER"], safe_name, as_attachment=False)
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@citizen_bp.route("/api/suggest-category", methods=["POST"])
@login_required
@role_required("citizen")
def api_suggest_category():
    """Return an AI image category suggestion if a real AI provider is configured."""
    uploaded_file = request.files.get("image")
    try:
        image_bytes, _, mime_type = validate_uploaded_image(uploaded_file)
    except ImageValidationError as exc:
        return jsonify({"available": False, "error": str(exc), "message": str(exc)}), 400

    result = suggest_category_from_image(image_bytes, mime_type)
    return jsonify(result), 200


@citizen_bp.route("/api/suggest-priority", methods=["POST"])
@login_required
@role_required("citizen")
def api_suggest_priority():
    """Suggest complaint priority based on category and severity description."""
    payload = request.get_json(silent=True) or {}
    category = str(payload.get("category", "")).strip()
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()

    suggested, reason = suggest_priority(category, description, title)
    return jsonify({"suggested_priority": suggested, "reason": reason}), 200


@citizen_bp.route("/api/classify-text", methods=["POST"])
@login_required
@role_required("citizen")
def api_classify_text():
    """Classify complaint title/description into one of ParkCare's 8 categories."""
    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    if len(title) > 200 or len(description) > 3500:
        return jsonify({"error": "Input text exceeds maximum allowed length."}), 400

    return jsonify(classify_complaint_text(title, description)), 200


@citizen_bp.route("/api/improve-description", methods=["POST"])
@login_required
@role_required("citizen")
def api_improve_description():
    """Improve a short citizen complaint draft into a clear professional report."""
    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    category = str(payload.get("category", "")).strip()
    park_id_raw = str(payload.get("park_id", "")).strip()

    if len(description) < 5:
        return jsonify({"ok": False, "message": "Please enter at least 5 characters first."}), 400
    if len(description) > 3000:
        return jsonify({"ok": False, "message": "Description exceeds 3000 characters."}), 400

    park_name = ""
    if park_id_raw.isdigit():
        park = db.session.get(Park, int(park_id_raw))
        if park is not None:
            park_name = park.name

    result = improve_description(title, description, category=category, park_name=park_name)
    return jsonify(result), 200


@citizen_bp.route("/api/check-duplicates", methods=["POST"])
@login_required
@role_required("citizen")
def api_check_duplicates():
    """Check whether similar complaints already exist near the same park or GPS point."""
    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    park_id_raw = str(payload.get("park_id", "")).strip()
    lat_raw = str(payload.get("latitude", "")).strip()
    lng_raw = str(payload.get("longitude", "")).strip()

    park_id = int(park_id_raw) if park_id_raw.isdigit() else None
    lat, lng, coord_err = parse_and_validate_coordinates(lat_raw, lng_raw)
    if coord_err:
        lat, lng = None, None

    dupes = detect_potential_duplicates(
        title=title,
        description=description,
        park_id=park_id,
        latitude=lat,
        longitude=lng,
    )
    return jsonify({"duplicates": dupes, "count": len(dupes)}), 200


@citizen_bp.route("/profile")
@login_required
@role_required("citizen")
def profile():
    """Display the logged-in citizen's profile and complaint summary."""
    stats, recent_complaints = _get_citizen_metrics(g.current_user.id)
    return render_template(
        "dashboard/citizen_profile.html",
        stats=stats,
        recent_complaints=recent_complaints,
    )
