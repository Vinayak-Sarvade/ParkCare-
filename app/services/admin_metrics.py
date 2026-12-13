"""Database-backed KPI, analytics, park cleanliness, and icon helpers for the Admin GIS Dashboard."""

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func

from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import COMPLAINT_CATEGORIES, Complaint
from app.models.park import Park
from app.models.user import User


OPEN_COMPLAINT_STATUSES = ("Submitted", "Pending", "Verified", "Assigned", "In Progress")
RESOLVED_COMPLAINT_STATUSES = ("Resolved", "Closed")


CATEGORY_ICONS: dict[str, str] = {
    "Garbage Overflow": "fa-solid fa-trash-can",
    "Damaged Benches": "fa-solid fa-chair",
    "Broken Streetlights": "fa-solid fa-lightbulb",
    "Water Leakage": "fa-solid fa-droplet",
    "Damaged Walking Paths": "fa-solid fa-road",
    "Playground Equipment": "fa-solid fa-child-reaching",
    "Dry Plants and Grass": "fa-solid fa-seedling",
    "Other Maintenance Issues": "fa-solid fa-wrench",
}

STATUS_ICONS: dict[str, str] = {
    "Submitted": "fa-solid fa-paper-plane",
    "Pending": "fa-solid fa-clock",
    "Verified": "fa-solid fa-check-double",
    "Assigned": "fa-solid fa-user-check",
    "In Progress": "fa-solid fa-screwdriver-wrench",
    "Resolved": "fa-solid fa-circle-check",
    "Closed": "fa-solid fa-lock",
    "Rejected": "fa-solid fa-circle-xmark",
}


def get_category_icon(category: str) -> str:
    """Return the Font Awesome icon class for a complaint category."""
    return CATEGORY_ICONS.get(category, "fa-solid fa-wrench")


def get_status_icon(status: str) -> str:
    """Return the Font Awesome icon class for a complaint status."""
    return STATUS_ICONS.get(status, "fa-solid fa-circle-info")


def parse_date_range(start_raw: str | None, end_raw: str | None) -> tuple[date | None, date | None]:
    """Parse optional YYYY-MM-DD query dates safely, swapping if inverted."""
    start_dt: date | None = None
    end_dt: date | None = None

    if start_raw:
        try:
            start_dt = date.fromisoformat(start_raw.strip())
        except ValueError:
            start_dt = None

    if end_raw:
        try:
            end_dt = date.fromisoformat(end_raw.strip())
        except ValueError:
            end_dt = None

    if start_dt and end_dt and start_dt > end_dt:
        start_dt, end_dt = end_dt, start_dt

    return start_dt, end_dt


def _ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive SQLite timestamps to UTC-aware datetimes safely."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _complaint_resolution_hours(item: Complaint) -> float | None:
    """Return accurate resolution time in hours using worker completion or updated timestamp."""
    created = _ensure_utc(item.created_at)
    if created is None or item.status not in RESOLVED_COMPLAINT_STATUSES:
        return None

    end_ts: datetime | None = None
    for task in item.assignments:
        if task.assignment_status != "Reassigned" and task.completed_at is not None:
            end_ts = _ensure_utc(task.completed_at)
            break
    if end_ts is None:
        end_ts = _ensure_utc(item.updated_at)
    if end_ts is None:
        return None
    return max(0.0, (end_ts - created).total_seconds() / 3600.0)


def parse_month_year(month_raw: str | None, year_raw: str | None) -> tuple[int | None, int | None]:
    """Parse optional integer month (1-12) and year (2000-2100) filters safely."""
    month_val: int | None = None
    year_val: int | None = None

    if year_raw and year_raw.strip().isdigit():
        parsed_year = int(year_raw.strip())
        if 2000 <= parsed_year <= 2100:
            year_val = parsed_year

    if month_raw and month_raw.strip().isdigit():
        parsed_month = int(month_raw.strip())
        if 1 <= parsed_month <= 12:
            month_val = parsed_month

    return month_val, year_val


def get_available_complaint_years() -> list[int]:
    """Return sorted distinct years present in SQLite complaints plus the current UTC year."""
    years = {datetime.now(timezone.utc).year}
    for (created_at,) in db.session.query(Complaint.created_at).all():
        if created_at is not None:
            years.add(created_at.year)
    return sorted(years, reverse=True)


def _filter_complaints_by_dates(query, start_dt: date | None, end_dt: date | None):
    """Apply inclusive UTC date boundaries to a Complaint SQLAlchemy query."""
    if start_dt is not None:
        start_ts = datetime.combine(start_dt, datetime.min.time(), tzinfo=timezone.utc)
        query = query.filter(Complaint.created_at >= start_ts)
    if end_dt is not None:
        end_ts = datetime.combine(end_dt + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        query = query.filter(Complaint.created_at < end_ts)
    return query


def apply_analytics_filters(
    query,
    start_dt: date | None = None,
    end_dt: date | None = None,
    month: int | None = None,
    year: int | None = None,
    park_id: int | None = None,
    category: str | None = None,
):
    """Apply date range, year/month, park, and category filters to a Complaint query."""
    query = _filter_complaints_by_dates(query, start_dt, end_dt)

    if year is not None and month is not None:
        last_day = monthrange(year, month)[1]
        m_start = datetime(year, month, 1, tzinfo=timezone.utc)
        m_end = datetime(year, month, last_day, tzinfo=timezone.utc) + timedelta(days=1)
        query = query.filter(Complaint.created_at >= m_start, Complaint.created_at < m_end)
    elif year is not None:
        y_start = datetime(year, 1, 1, tzinfo=timezone.utc)
        y_end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
        query = query.filter(Complaint.created_at >= y_start, Complaint.created_at < y_end)
    elif month is not None:
        query = query.filter(db.extract("month", Complaint.created_at) == month)

    if park_id is not None:
        query = query.filter(Complaint.park_id == park_id)
    if category and category in COMPLAINT_CATEGORIES:
        query = query.filter(Complaint.category == category)

    return query


def get_admin_kpis() -> dict[str, float | int]:
    """Calculate live complaint, park, worker, and Service Level metrics from SQLite."""
    status_rows = (
        db.session.query(Complaint.status, func.count(Complaint.id))
        .group_by(Complaint.status)
        .all()
    )
    status_counts = dict(status_rows)

    total = sum(status_counts.values())
    submitted = status_counts.get("Submitted", 0)
    verified = status_counts.get("Verified", 0)
    pending = (
        submitted
        + status_counts.get("Pending", 0)
        + verified
        + status_counts.get("Assigned", 0)
    )
    in_progress = status_counts.get("In Progress", 0)
    resolved = status_counts.get("Resolved", 0) + status_counts.get("Closed", 0)
    rejected = status_counts.get("Rejected", 0)
    critical = Complaint.query.filter_by(priority="Critical").count()

    total_parks = Park.query.count()
    total_workers = User.query.filter_by(role="worker").count()
    active_workers = User.query.filter_by(role="worker", is_available=True).count()

    # Actual resolution performance percentage over total complaints in SQLite
    service_level_pct = round((resolved / total) * 100, 1) if total > 0 else 0.0

    return {
        "total": total,
        "submitted": submitted,
        "verified": verified,
        "pending": pending,
        "in_progress": in_progress,
        "resolved": resolved,
        "rejected": rejected,
        "critical": critical,
        "total_parks": total_parks,
        "workers": total_workers,
        "active_workers": active_workers,
        "service_level_pct": service_level_pct,
    }


def build_worker_summaries(
    start_dt: date | None = None,
    end_dt: date | None = None,
    month: int | None = None,
    year: int | None = None,
    park_id: int | None = None,
    category: str | None = None,
) -> list[dict]:
    """Compute non-duplicated assigned, completed, and average resolution metrics per worker."""
    workers = User.query.filter_by(role="worker").order_by(User.full_name.asc()).all()

    filtered_complaint_ids: set[int] | None = None
    if any(val is not None and val != "" for val in (start_dt, end_dt, month, year, park_id, category)):
        id_rows = apply_analytics_filters(
            db.session.query(Complaint.id),
            start_dt=start_dt,
            end_dt=end_dt,
            month=month,
            year=year,
            park_id=park_id,
            category=category,
        ).all()
        filtered_complaint_ids = {row[0] for row in id_rows}

    summaries: list[dict] = []

    for worker in workers:
        raw_tasks = Assignment.query.filter_by(worker_id=worker.id).all()
        tasks = [
            t
            for t in raw_tasks
            if t.assignment_status != "Reassigned"
            and t.complaint is not None
            and (filtered_complaint_ids is None or t.complaint_id in filtered_complaint_ids)
        ]

        # Deduplicate by complaint_id in case multiple active rows ever exist for one complaint
        by_complaint: dict[int, Assignment] = {}
        for task in tasks:
            by_complaint[task.complaint_id] = task
        unique_tasks = list(by_complaint.values())

        active_count = 0
        completed_count = 0
        resolution_durations: list[float] = []

        for task in unique_tasks:
            comp = task.complaint
            is_completed = (
                task.assignment_status == "Completed"
                or comp.status in RESOLVED_COMPLAINT_STATUSES
            )
            if is_completed:
                completed_count += 1
                start_ts = _ensure_utc(task.started_at or task.accepted_at or task.assigned_at)
                end_ts = _ensure_utc(task.completed_at or comp.updated_at)
                if start_ts is not None and end_ts is not None:
                    resolution_durations.append(max(0.0, (end_ts - start_ts).total_seconds() / 3600.0))
            elif task.assignment_status in ("Assigned", "Accepted", "In Progress") and comp.status in (
                "Assigned",
                "In Progress",
            ):
                active_count += 1

        if not worker.is_available:
            availability = "Unavailable"
        elif active_count >= 5:
            availability = "Busy"
        else:
            availability = "Available"

        total_handled = active_count + completed_count
        completion_rate = round((completed_count / total_handled) * 100, 1) if total_handled > 0 else 0.0
        avg_hours = (
            round(sum(resolution_durations) / len(resolution_durations), 1)
            if resolution_durations
            else 0.0
        )

        summaries.append(
            {
                "worker": worker,
                "active_count": active_count,
                "completed_count": completed_count,
                "total_assignments": total_handled,
                "completion_rate": completion_rate,
                "avg_resolution_hours": avg_hours,
                "availability": availability,
            }
        )

    return summaries


def get_park_cleanliness_metrics(
    start_dt: date | None = None,
    end_dt: date | None = None,
    month: int | None = None,
    year: int | None = None,
    park_id: int | None = None,
    category: str | None = None,
) -> list[dict]:
    """Calculate per-park complaint counts, resolution performance, top category, and Cleanliness Index."""
    park_query = Park.query.order_by(Park.name.asc())
    if park_id is not None:
        park_query = park_query.filter(Park.id == park_id)
    parks = park_query.all()

    all_complaints = apply_analytics_filters(
        Complaint.query,
        start_dt=start_dt,
        end_dt=end_dt,
        month=month,
        year=year,
        park_id=park_id,
        category=category,
    ).all()

    by_park: dict[str, list[Complaint]] = {}
    for item in all_complaints:
        by_park.setdefault(item.resolved_park_name, []).append(item)

    metrics: list[dict] = []
    for park in parks:
        items = by_park.get(park.name, [])
        total = len(items)
        open_items = [c for c in items if c.status in OPEN_COMPLAINT_STATUSES]
        resolved_items = [c for c in items if c.status in RESOLVED_COMPLAINT_STATUSES]
        rejected_items = [c for c in items if c.status == "Rejected"]
        critical_open = sum(1 for c in open_items if c.priority in ("Critical", "Urgent"))

        cat_counts: dict[str, int] = {}
        res_durations: list[float] = []
        for item in items:
            cat_counts[item.category] = cat_counts.get(item.category, 0) + 1
            dur = _complaint_resolution_hours(item)
            if dur is not None:
                res_durations.append(dur)

        top_category = (
            max(cat_counts.items(), key=lambda pair: (pair[1], pair[0]))[0]
            if cat_counts
            else "None reported"
        )
        resolution_rate = round((len(resolved_items) / total) * 100, 1) if total > 0 else 0.0
        avg_hours = round(sum(res_durations) / len(res_durations), 1) if res_durations else 0.0

        # Deterministic Cleanliness Index (0-100) derived solely from open & critical issues
        cleanliness_index = max(0, min(100, 100 - (len(open_items) * 12) - (critical_open * 8)))

        metrics.append(
            {
                "park": park,
                "total_complaints": total,
                "open_complaints": len(open_items),
                "resolved_complaints": len(resolved_items),
                "rejected_complaints": len(rejected_items),
                "critical_open": critical_open,
                "top_category": top_category,
                "resolution_rate": resolution_rate,
                "avg_resolution_hours": avg_hours,
                "cleanliness_index": cleanliness_index,
            }
        )

    return metrics


def _bucket_complaints(complaints: list[Complaint], granularity: str) -> tuple[list[str], list[int]]:
    """Aggregate a list of Complaint objects into sorted daily, weekly, or monthly buckets."""
    gran = granularity if granularity in ("daily", "weekly", "monthly") else "daily"
    bucket_counts: dict[str, int] = {}
    for item in complaints:
        dt = item.created_at
        if dt is None:
            continue
        if gran == "monthly":
            key = dt.strftime("%Y-%m")
        elif gran == "weekly":
            iso_year, iso_week, _ = dt.isocalendar()
            key = f"{iso_year}-W{iso_week:02d}"
        else:
            key = dt.strftime("%Y-%m-%d")
        bucket_counts[key] = bucket_counts.get(key, 0) + 1

    if not bucket_counts:
        today = datetime.now(timezone.utc)
        if gran == "monthly":
            return [today.strftime("%Y-%m")], [0]
        if gran == "weekly":
            iso_year, iso_week, _ = today.isocalendar()
            return [f"{iso_year}-W{iso_week:02d}"], [0]
        return [today.strftime("%Y-%m-%d")], [0]

    labels = sorted(bucket_counts.keys())
    return labels, [bucket_counts[label] for label in labels]


def get_trend_series(
    granularity: str = "daily",
    start_dt: date | None = None,
    end_dt: date | None = None,
    month: int | None = None,
    year: int | None = None,
    park_id: int | None = None,
    category: str | None = None,
) -> tuple[list[str], list[int]]:
    """Aggregate actual complaint counts over daily, weekly, or monthly buckets."""
    complaints = (
        apply_analytics_filters(
            Complaint.query,
            start_dt=start_dt,
            end_dt=end_dt,
            month=month,
            year=year,
            park_id=park_id,
            category=category,
        )
        .order_by(Complaint.created_at.asc())
        .all()
    )
    return _bucket_complaints(complaints, granularity)


def get_analytics_payload(
    granularity: str = "daily",
    start_dt: date | None = None,
    end_dt: date | None = None,
    month: int | None = None,
    year: int | None = None,
    park_id: int | None = None,
    category: str | None = None,
) -> tuple[dict, dict]:
    """Build all Stage 9 Chart.js datasets and summary KPIs from actual SQLite records."""
    filtered_complaints = (
        apply_analytics_filters(
            Complaint.query,
            start_dt=start_dt,
            end_dt=end_dt,
            month=month,
            year=year,
            park_id=park_id,
            category=category,
        )
        .order_by(Complaint.created_at.asc())
        .all()
    )

    cat_map: dict[str, int] = {}
    status_map: dict[str, int] = {}
    priority_map: dict[str, int] = {"Low": 0, "Medium": 0, "High": 0, "Critical": 0}
    resolved_items: list[Complaint] = []
    pending_count = 0
    in_progress_count = 0
    rejected_count = 0

    for item in filtered_complaints:
        cat_map[item.category] = cat_map.get(item.category, 0) + 1
        status_map[item.status] = status_map.get(item.status, 0) + 1

        if item.priority in ("Critical", "Urgent"):
            priority_map["Critical"] += 1
        elif item.priority in ("Low", "Medium", "High"):
            priority_map[item.priority] += 1

        if item.status in RESOLVED_COMPLAINT_STATUSES:
            resolved_items.append(item)
        elif item.status == "Rejected":
            rejected_count += 1
        elif item.status == "In Progress":
            in_progress_count += 1
        else:
            pending_count += 1

    category_labels = list(COMPLAINT_CATEGORIES)
    category_counts = [cat_map.get(cat, 0) for cat in category_labels]

    status_labels = ["Submitted", "Verified", "Assigned", "In Progress", "Resolved", "Closed", "Rejected"]
    status_counts = [status_map.get(st, 0) for st in status_labels]

    park_metrics = get_park_cleanliness_metrics(
        start_dt=start_dt,
        end_dt=end_dt,
        month=month,
        year=year,
        park_id=park_id,
        category=category,
    )

    park_labels = [m["park"].name for m in park_metrics]
    park_counts = [m["total_complaints"] for m in park_metrics]
    park_open_counts = [m["open_complaints"] for m in park_metrics]
    park_resolved_counts = [m["resolved_complaints"] for m in park_metrics]
    park_cleanliness_scores = [m["cleanliness_index"] for m in park_metrics]

    worker_summaries = build_worker_summaries(
        start_dt=start_dt,
        end_dt=end_dt,
        month=month,
        year=year,
        park_id=park_id,
        category=category,
    )

    trend_labels, trend_counts = _bucket_complaints(filtered_complaints, granularity)
    monthly_labels, monthly_counts = _bucket_complaints(filtered_complaints, "monthly")
    weekly_labels, weekly_counts = _bucket_complaints(filtered_complaints, "weekly")

    resolved_count = len(resolved_items)
    total_count = len(filtered_complaints)
    active_open = pending_count + in_progress_count
    resolution_rate = round((resolved_count / total_count) * 100, 1) if total_count > 0 else 0.0

    durations = [d for d in (_complaint_resolution_hours(item) for item in resolved_items) if d is not None]
    avg_hours = round(sum(durations) / len(durations), 1) if durations else 0.0

    total_workers = User.query.filter_by(role="worker").count()
    active_workers = User.query.filter_by(role="worker", is_available=True).count()
    worker_assigned_total = sum(w["active_count"] for w in worker_summaries)
    worker_completed_total = sum(w["completed_count"] for w in worker_summaries)

    chart_data = {
        "trend": {"labels": trend_labels, "counts": trend_counts, "granularity": granularity},
        "monthly_trend": {"labels": monthly_labels, "counts": monthly_counts},
        "weekly_trend": {"labels": weekly_labels, "counts": weekly_counts},
        "categories": {"labels": category_labels, "counts": category_counts},
        "statuses": {"labels": status_labels, "counts": status_counts},
        "priorities": {
            "labels": ["Low", "Medium", "High", "Urgent / Critical"],
            "counts": [
                priority_map["Low"],
                priority_map["Medium"],
                priority_map["High"],
                priority_map["Critical"],
            ],
        },
        "parks": {
            "labels": park_labels,
            "counts": park_counts,
            "open_counts": park_open_counts,
            "resolved_counts": park_resolved_counts,
            "cleanliness": park_cleanliness_scores,
        },
        "workers": {
            "labels": [w["worker"].full_name for w in worker_summaries],
            "active_counts": [w["active_count"] for w in worker_summaries],
            "completed_counts": [w["completed_count"] for w in worker_summaries],
            "avg_hours": [w["avg_resolution_hours"] for w in worker_summaries],
        },
        "performance": {
            "labels": ["Resolved / Closed", "Active Pipeline", "Rejected"],
            "counts": [resolved_count, active_open, rejected_count],
        },
    }

    summary = {
        "total": total_count,
        "pending": pending_count,
        "in_progress": in_progress_count,
        "resolved": resolved_count,
        "active": active_open,
        "rejected": rejected_count,
        "resolution_rate": resolution_rate,
        "avg_resolution_hours": avg_hours,
        "priority_low": priority_map["Low"],
        "priority_medium": priority_map["Medium"],
        "priority_high": priority_map["High"],
        "priority_urgent": priority_map["Critical"],
        "total_workers": total_workers,
        "active_workers": active_workers,
        "worker_pending_tasks": worker_assigned_total,
        "worker_completed_tasks": worker_completed_total,
    }
    return chart_data, summary


def get_full_analytics_context(
    granularity: str = "daily",
    start_dt: date | None = None,
    end_dt: date | None = None,
    month: int | None = None,
    year: int | None = None,
    park_id: int | None = None,
    category: str | None = None,
) -> dict:
    """Return JSON-safe analytics charts/KPIs alongside park, worker, and filtered rows."""
    chart_data, summary = get_analytics_payload(
        granularity=granularity,
        start_dt=start_dt,
        end_dt=end_dt,
        month=month,
        year=year,
        park_id=park_id,
        category=category,
    )
    filtered_complaints = (
        apply_analytics_filters(
            Complaint.query,
            start_dt=start_dt,
            end_dt=end_dt,
            month=month,
            year=year,
            park_id=park_id,
            category=category,
        )
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .all()
    )

    park_metrics = get_park_cleanliness_metrics(
        start_dt=start_dt,
        end_dt=end_dt,
        month=month,
        year=year,
        park_id=park_id,
        category=category,
    )

    worker_summaries = build_worker_summaries(
        start_dt=start_dt,
        end_dt=end_dt,
        month=month,
        year=year,
        park_id=park_id,
        category=category,
    )
    return {
        "chart_data": chart_data,
        "summary": summary,
        "park_metrics": park_metrics,
        "worker_summaries": worker_summaries,
        "filtered_complaints": filtered_complaints,
    }


def get_admin_alerts(limit: int = 8) -> dict:
    """Fetch actionable admin alerts (unverified submissions and critical open issues)."""
    awaiting_verification = (
        Complaint.query.filter(Complaint.status.in_(("Submitted", "Pending")))
        .order_by(Complaint.created_at.desc())
        .limit(limit)
        .all()
    )
    critical_open = (
        Complaint.query.filter(
            Complaint.priority == "Critical",
            Complaint.status.notin_(("Resolved", "Closed", "Rejected")),
        )
        .order_by(Complaint.created_at.desc())
        .limit(limit)
        .all()
    )

    alert_items: list[dict] = []
    seen_ids: set[int] = set()

    for item in critical_open:
        seen_ids.add(item.id)
        alert_items.append(
            {
                "complaint": item,
                "type": "critical",
                "badge": "Critical",
                "summary": f"Critical priority issue at {item.resolved_park_name}",
            }
        )

    for item in awaiting_verification:
        if item.id in seen_ids:
            continue
        alert_items.append(
            {
                "complaint": item,
                "type": "verify",
                "badge": "Verify",
                "summary": f"New submission awaiting verification ({item.category})",
            }
        )

    unread_count = (
        Complaint.query.filter(Complaint.status.in_(("Submitted", "Pending"))).count()
        + Complaint.query.filter(
            Complaint.priority == "Critical",
            Complaint.status.notin_(("Resolved", "Closed", "Rejected", "Submitted", "Pending")),
        ).count()
    )

    return {
        "unread_count": unread_count,
        "items": alert_items[:limit],
    }


def get_gis_map_payload() -> dict:
    """Build park and complaint marker arrays for Leaflet GIS monitoring maps."""
    parks = Park.query.order_by(Park.name.asc()).all()
    park_metrics = {m["park"].id: m for m in get_park_cleanliness_metrics()}

    park_markers = []
    for park in parks:
        if park.latitude is None or park.longitude is None:
            continue
        metric = park_metrics.get(park.id, {})
        park_markers.append(
            {
                "id": park.id,
                "name": park.name,
                "location": park.location,
                "lat": park.latitude,
                "lng": park.longitude,
                "open_complaints": metric.get("open_complaints", 0),
                "cleanliness_index": metric.get("cleanliness_index", 100),
            }
        )

    complaints = Complaint.query.order_by(Complaint.created_at.desc()).all()
    complaint_markers = []
    for item in complaints:
        lat = item.latitude
        lng = item.longitude
        is_exact_gps = True
        if (lat is None or lng is None) and item.park is not None:
            lat = item.park.latitude
            lng = item.park.longitude
            is_exact_gps = False
        if lat is None or lng is None:
            continue
        complaint_markers.append(
            {
                "id": item.id,
                "complaint_number": item.complaint_number,
                "title": item.title,
                "category": item.category,
                "park_name": item.resolved_park_name,
                "priority": item.priority,
                "status": item.status,
                "is_exact_gps": is_exact_gps,
                "lat": lat,
                "lng": lng,
            }
        )

    return {"parks": park_markers, "complaints": complaint_markers}
