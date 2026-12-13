"""Deterministic priority suggestion helper based on issue category and severity."""


CRITICAL_KEYWORDS = (
    "exposed wire",
    "electric shock",
    "spark",
    "fire",
    "collapsed",
    "sinkhole",
    "broken glass",
    "severe injury",
    "sharp metal",
    "flooding",
    "burst pipe",
    "fallen tree",
    "blocking path",
)

HIGH_KEYWORDS = (
    "urgent",
    "danger",
    "unsafe",
    "dark",
    "pitch black",
    "no light",
    "leaking",
    "leak",
    "overflow",
    "broken swing",
    "broken slide",
    "tripping hazard",
    "crack",
    "damaged",
)

CATEGORY_BASE_PRIORITY = {
    "Broken Streetlights": "High",
    "Playground Equipment": "High",
    "Water Leakage": "High",
    "Damaged Walking Paths": "Medium",
    "Garbage Overflow": "Medium",
    "Damaged Benches": "Medium",
    "Dry Plants and Grass": "Low",
    "Other Maintenance Issues": "Medium",
}


def suggest_priority(category: str, description: str, title: str = "") -> tuple[str, str]:
    """Suggest a complaint priority (Low/Medium/High/Critical) and explain why."""
    combined_text = f"{title} {description}".lower()

    for keyword in CRITICAL_KEYWORDS:
        if keyword in combined_text:
            return (
                "Critical",
                f"AI predicted Critical (Urgent) due to safety/hazard indicator ('{keyword}'). Admin may override.",
            )

    for keyword in HIGH_KEYWORDS:
        if keyword in combined_text:
            return (
                "High",
                f"AI predicted High based on severity indicator ('{keyword}') and issue category. Admin may override.",
            )

    base = CATEGORY_BASE_PRIORITY.get(category, "Medium")
    return (
        base,
        f"AI predicted {base} based on standard severity for '{category or 'this issue'}'. Admin may override.",
    )
