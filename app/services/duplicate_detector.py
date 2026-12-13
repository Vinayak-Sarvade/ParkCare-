"""Duplicate complaint detection using text similarity and geographic proximity."""

from difflib import SequenceMatcher
import math
import re

from app.models.complaint import Complaint


STOPWORDS = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "in",
    "on",
    "at",
    "to",
    "of",
    "and",
    "or",
    "near",
    "by",
    "for",
    "with",
    "park",
    "this",
    "that",
    "it",
}


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 coordinates."""
    radius_m = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)

    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda / 2.0) ** 2)
    return 2.0 * radius_m * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _meaningful_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def _compute_text_similarity(text_a: str, text_b: str) -> float:
    """Combine token Jaccard overlap and sequence similarity into a [0, 1] score."""
    tokens_a = _meaningful_tokens(text_a)
    tokens_b = _meaningful_tokens(text_b)

    jaccard = 0.0
    if tokens_a and tokens_b:
        union = tokens_a | tokens_b
        jaccard = len(tokens_a & tokens_b) / len(union)

    seq_ratio = SequenceMatcher(None, (text_a or "").lower(), (text_b or "").lower()).ratio()
    return round(max(jaccard, (0.6 * jaccard + 0.4 * seq_ratio)), 3)


def detect_potential_duplicates(
    title: str,
    description: str,
    park_id: int | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    exclude_complaint_id: int | None = None,
    limit: int = 3,
) -> list[dict]:
    """Identify open/recent complaints with similar text and nearby location.

    Returns potential duplicate warnings for user/admin awareness. Never deletes records.
    """
    draft_text = f"{title or ''} {description or ''}".strip()
    if len(draft_text) < 8:
        return []

    query = Complaint.query.filter(Complaint.status.notin_(("Closed", "Rejected")))
    if exclude_complaint_id is not None:
        query = query.filter(Complaint.id != exclude_complaint_id)

    candidates = query.order_by(Complaint.created_at.desc()).limit(100).all()
    matches: list[dict] = []

    for existing in candidates:
        existing_text = f"{existing.title} {existing.description}"
        sim = _compute_text_similarity(draft_text, existing_text)

        same_park = park_id is not None and existing.park_id == park_id
        distance_m: float | None = None
        nearby_gps = False

        if (
            latitude is not None
            and longitude is not None
            and existing.latitude is not None
            and existing.longitude is not None
        ):
            distance_m = round(haversine_meters(latitude, longitude, existing.latitude, existing.longitude), 1)
            nearby_gps = distance_m <= 250.0

        is_similar_nearby = sim >= 0.35 and (same_park or nearby_gps)
        is_strong_text_match = sim >= 0.62

        if not (is_similar_nearby or is_strong_text_match):
            continue

        reasons: list[str] = [f"{int(round(sim * 100))}% text similarity"]
        if nearby_gps and distance_m is not None:
            reasons.append(f"{int(round(distance_m))}m away")
        elif same_park:
            reasons.append("same park")

        matches.append(
            {
                "id": existing.id,
                "complaint_number": existing.complaint_number,
                "title": existing.title,
                "park_name": existing.resolved_park_name,
                "status": existing.status,
                "similarity_pct": int(round(sim * 100)),
                "distance_m": distance_m,
                "reason": " • ".join(reasons),
            }
        )

    matches.sort(key=lambda item: item["similarity_pct"], reverse=True)
    return matches[:limit]
