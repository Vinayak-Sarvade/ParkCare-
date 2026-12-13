"""Geolocation validation, Google Maps URL, and Leaflet marker metadata helpers."""

import math


STATUS_MARKER_META: dict[str, dict[str, str]] = {
    "Submitted": {"color": "#d97706", "label": "Submitted", "icon": "bi-send-fill"},
    "Pending": {"color": "#d97706", "label": "Pending", "icon": "bi-clock-fill"},
    "Verified": {"color": "#0284c7", "label": "Verified", "icon": "bi-patch-check-fill"},
    "Assigned": {"color": "#6366f1", "label": "Assigned", "icon": "bi-person-check-fill"},
    "In Progress": {"color": "#2563eb", "label": "In Progress", "icon": "bi-tools"},
    "Resolved": {"color": "#16a34a", "label": "Resolved", "icon": "bi-check-circle-fill"},
    "Closed": {"color": "#14532d", "label": "Closed", "icon": "bi-lock-fill"},
    "Rejected": {"color": "#dc2626", "label": "Rejected", "icon": "bi-x-circle-fill"},
}


def parse_and_validate_coordinates(
    lat_raw: str | None,
    lng_raw: str | None,
) -> tuple[float | None, float | None, str | None]:
    """Parse and validate optional latitude/longitude strings on the server."""
    lat_str = (lat_raw or "").strip()
    lng_str = (lng_raw or "").strip()

    if not lat_str and not lng_str:
        return None, None, None
    if bool(lat_str) != bool(lng_str):
        return None, None, "Please provide both latitude and longitude, or leave GPS coordinates blank."

    try:
        lat = float(lat_str)
        lng = float(lng_str)
    except ValueError:
        return None, None, "Latitude and longitude must be valid numbers."

    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None, None, "Latitude and longitude must be finite numbers."

    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        return None, None, "Latitude must be between -90 and 90, and longitude between -180 and 180."

    return round(lat, 6), round(lng, 6), None


def build_google_maps_url(latitude: float | None, longitude: float | None) -> str | None:
    """Return a Google Maps navigation link for valid coordinates."""
    if latitude is None or longitude is None:
        return None
    return f"https://www.google.com/maps/dir/?api=1&destination={latitude:.6f},{longitude:.6f}"


def get_status_marker_meta(status: str) -> dict[str, str]:
    """Return marker color and icon metadata for a complaint status."""
    return STATUS_MARKER_META.get(
        status,
        {"color": "#2d6a4f", "label": status or "Unknown", "icon": "bi-geo-alt-fill"},
    )
