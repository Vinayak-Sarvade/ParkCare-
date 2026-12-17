"""Modular NLP services for complaint text classification and description improvement."""

import json
import os
import re
import urllib.error
import urllib.request

from flask import current_app

from app.models.complaint import COMPLAINT_CATEGORIES


# Weighted keywords/phrases mapped to ParkCare's canonical 8 categories
CATEGORY_SIGNAL_WEIGHTS: dict[str, dict[str, float]] = {
    "Garbage Overflow": {
        "garbage": 3.0,
        "trash": 3.0,
        "litter": 2.8,
        "bin": 2.5,
        "bins": 2.5,
        "overflow": 2.5,
        "overflowing": 2.8,
        "waste": 2.2,
        "dump": 2.0,
        "plastic": 1.6,
        "smell": 1.5,
        "rubbish": 2.6,
    },
    "Damaged Benches": {
        "bench": 3.5,
        "benches": 3.5,
        "seat": 2.6,
        "seating": 2.4,
        "plank": 2.2,
        "slat": 2.2,
        "splinter": 2.0,
        "wood": 1.4,
        "armrest": 2.2,
    },
    "Broken Streetlights": {
        "light": 3.0,
        "lights": 3.0,
        "streetlight": 3.5,
        "streetlights": 3.5,
        "lamp": 3.2,
        "bulb": 2.8,
        "dark": 2.4,
        "flickering": 2.6,
        "pole": 2.0,
        "wire": 2.0,
        "lighting": 3.0,
    },
    "Water Leakage": {
        "water": 3.0,
        "leak": 3.4,
        "leaking": 3.4,
        "leakage": 3.5,
        "pipe": 2.8,
        "sprinkler": 3.0,
        "fountain": 2.6,
        "tap": 2.5,
        "flood": 2.4,
        "flooding": 2.4,
        "puddle": 2.0,
        "valve": 2.4,
    },
    "Damaged Walking Paths": {
        "path": 3.2,
        "pathway": 3.4,
        "pathways": 3.4,
        "walkway": 3.2,
        "sidewalk": 3.0,
        "pavement": 2.8,
        "tile": 2.4,
        "tiles": 2.4,
        "pothole": 3.0,
        "crack": 2.2,
        "cracked": 2.2,
        "jogging": 2.2,
        "trail": 2.5,
        "uneven": 2.0,
    },
    "Playground Equipment": {
        "playground": 3.6,
        "swing": 3.4,
        "swings": 3.4,
        "slide": 3.2,
        "seesaw": 3.2,
        "climbing": 2.6,
        "monkey bars": 3.0,
        "children": 2.0,
        "kids": 1.8,
        "play": 1.6,
    },
    "Dry Plants and Grass": {
        "plant": 2.8,
        "plants": 2.8,
        "grass": 3.2,
        "lawn": 3.0,
        "dry": 2.4,
        "dead": 2.0,
        "tree": 2.5,
        "trees": 2.5,
        "garden": 2.8,
        "bush": 2.4,
        "shrub": 2.4,
        "weeds": 2.4,
        "overgrown": 2.6,
        "pruning": 2.4,
        "wilting": 2.6,
    },
    "Other Maintenance Issues": {
        "fence": 1.8,
        "gate": 1.8,
        "sign": 1.8,
        "graffiti": 2.0,
        "restroom": 2.2,
        "toilet": 2.2,
        "maintenance": 1.5,
        "other": 1.5,
    },
}

CATEGORY_ALIASES: dict[str, str] = {
    "garbage": "Garbage Overflow",
    "garbage overflow": "Garbage Overflow",
    "broken bench": "Damaged Benches",
    "damaged benches": "Damaged Benches",
    "damaged playground": "Playground Equipment",
    "playground equipment": "Playground Equipment",
    "water leakage": "Water Leakage",
    "broken lights": "Broken Streetlights",
    "broken streetlights": "Broken Streetlights",
    "garden maintenance": "Dry Plants and Grass",
    "dry plants and grass": "Dry Plants and Grass",
    "damaged pathway": "Damaged Walking Paths",
    "damaged walking paths": "Damaged Walking Paths",
    "other": "Other Maintenance Issues",
    "other maintenance issues": "Other Maintenance Issues",
}

SHORTHAND_EXPANSIONS: tuple[tuple[str, str], ...] = (
    (r"\bbroken\s+light(s)?\b", "non-functioning park light fixture\\1"),
    (r"\bno\s+light(s)?\b", "missing illumination from park lighting"),
    (r"\boverflow\b", "overflowing capacity"),
    (r"\bpls\b", "please"),
    (r"\bplz\b", "please"),
    (r"\bnr\b", "near"),
    (r"\bw/\b", "with"),
    (r"\bbtw\b", "between"),
)


def _get_text_ai_provider() -> tuple[str | None, str | None]:
    """Return ``(provider, api_key)`` if Gemini or OpenAI API key is configured."""
    from app.services.parkcare_ai_service import _clean_credential, _read_dotenv_settings

    dotenv_vals = _read_dotenv_settings()
    gemini_key = (
        _clean_credential(dotenv_vals.get("GEMINI_API_KEY"))
        or _clean_credential(os.environ.get("GEMINI_API_KEY"))
        or _clean_credential(current_app.config.get("GEMINI_API_KEY"))
    )
    if gemini_key:
        return "gemini", gemini_key

    openai_key = (
        _clean_credential(dotenv_vals.get("OPENAI_API_KEY"))
        or _clean_credential(os.environ.get("OPENAI_API_KEY"))
        or _clean_credential(current_app.config.get("OPENAI_API_KEY"))
    )
    if openai_key:
        return "openai", openai_key

    return None, None


def normalize_category_name(raw_name: str | None) -> str | None:
    """Resolve category aliases to one of the 8 canonical COMPLAINT_CATEGORIES."""
    if not raw_name:
        return None
    key = raw_name.strip().lower()
    if key in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[key]
    for canonical in COMPLAINT_CATEGORIES:
        if canonical.lower() == key:
            return canonical
    return None


def _call_llm_json(provider: str, api_key: str, prompt: str) -> dict | None:
    """Call configured Gemini or OpenAI text API and parse JSON safely."""
    try:
        if provider == "gemini":
            model = (
                os.environ.get("GEMINI_TEXT_MODEL")
                or current_app.config.get("GEMINI_TEXT_MODEL")
                or "gemini-3.1-flash-lite"
            ).strip() or "gemini-3.1-flash-lite"
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {"contents": [{"parts": [{"text": prompt}]}]}
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            raw_text = (
                body.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
                .strip()
            )
            cleaned = raw_text.strip("`").removeprefix("json").strip()
            return json.loads(cleaned)

        model = os.environ.get("OPENAI_TEXT_MODEL", "gpt-4o-mini")
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 220,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return json.loads(body["choices"][0]["message"]["content"])
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError, IndexError, ValueError):
        return None


def classify_complaint_text(title: str, description: str) -> dict:
    """Classify a complaint description into one of ParkCare's 8 categories."""
    combined = f"{title or ''} {description or ''}".strip()
    if len(combined) < 3:
        return {
            "suggested_category": "Other Maintenance Issues",
            "confidence": 0.25,
            "confidence_label": "Low",
            "matched_signals": [],
            "source": "local_nlp",
            "message": "Enter a short title or description for an AI category suggestion.",
        }

    provider, api_key = _get_text_ai_provider()
    if provider and api_key:
        categories_str = ", ".join(COMPLAINT_CATEGORIES)
        prompt = (
            f"Classify this park maintenance complaint into strictly one category from: {categories_str}. "
            f"Title: {title!r}. Description: {description!r}. "
            'Return JSON only: {"category": "<exact category>", "confidence": 0.0-1.0, "reason": "<short>"}.'
        )
        llm_res = _call_llm_json(provider, api_key, prompt)
        if llm_res:
            matched = normalize_category_name(llm_res.get("category"))
            if matched:
                conf = float(llm_res.get("confidence", 0.85))
                conf = max(0.1, min(0.99, conf))
                return {
                    "suggested_category": matched,
                    "confidence": round(conf, 2),
                    "confidence_label": "High" if conf >= 0.75 else ("Medium" if conf >= 0.45 else "Low"),
                    "matched_signals": [llm_res.get("reason", "AI text classification")],
                    "source": provider,
                    "message": f"AI classified this issue as '{matched}'. You can edit or confirm it.",
                }

    # Local zero-cost NLP token/phrase scorer
    lower_text = combined.lower()
    tokens = set(re.findall(r"[a-z]+", lower_text))
    scores: dict[str, float] = {}
    matched_by_cat: dict[str, list[str]] = {}

    for category, weights in CATEGORY_SIGNAL_WEIGHTS.items():
        score = 0.0
        hits: list[str] = []
        for signal, weight in weights.items():
            if " " in signal:
                if signal in lower_text:
                    score += weight
                    hits.append(signal)
            elif signal in tokens:
                score += weight
                hits.append(signal)
        scores[category] = score
        matched_by_cat[category] = hits

    best_cat = max(scores, key=lambda c: scores[c])
    best_score = scores[best_cat]
    if best_score <= 0.0:
        return {
            "suggested_category": "Other Maintenance Issues",
            "confidence": 0.35,
            "confidence_label": "Low",
            "matched_signals": [],
            "source": "local_nlp",
            "message": "Suggested 'Other Maintenance Issues'. Add specific keywords or edit manually.",
        }

    total_score = sum(scores.values())
    confidence = min(0.96, max(0.45, round(best_score / max(total_score, best_score) * 0.92, 2)))
    conf_label = "High" if confidence >= 0.75 else ("Medium" if confidence >= 0.5 else "Low")
    hits = matched_by_cat[best_cat][:4]

    return {
        "suggested_category": best_cat,
        "confidence": confidence,
        "confidence_label": conf_label,
        "matched_signals": hits,
        "source": "local_nlp",
        "message": (
            f"AI Suggested: '{best_cat}' (signals: {', '.join(hits)}). "
            "You can confirm or edit the category before submitting."
        ),
    }


def improve_description(
    title: str,
    description: str,
    category: str = "",
    park_name: str = "",
) -> dict:
    """Rewrite a short citizen description into a clear, professional report without changing meaning."""
    raw_desc = (description or "").strip()
    if len(raw_desc) < 5:
        return {
            "ok": False,
            "improved_description": raw_desc,
            "source": "local_nlp",
            "message": "Please enter at least 5 characters before using the Description Assistant.",
        }

    provider, api_key = _get_text_ai_provider()
    if provider and api_key:
        prompt = (
            "Rewrite this park maintenance complaint description into 2 clear, polite, professional sentences "
            "for municipal park staff without inventing facts or changing the original meaning. "
            f"Title: {title!r}. Park: {park_name!r}. Category: {category!r}. Draft: {raw_desc!r}. "
            'Return JSON only: {"improved_description": "<text>"}.'
        )
        llm_res = _call_llm_json(provider, api_key, prompt)
        if llm_res and str(llm_res.get("improved_description", "")).strip():
            return {
                "ok": True,
                "improved_description": str(llm_res["improved_description"]).strip(),
                "source": provider,
                "message": "AI improved your description. Review and apply if accurate.",
            }

    # Local grammar/clarity enhancer preserving exact user facts
    polished = re.sub(r"\s+", " ", raw_desc).strip()
    for pattern, replacement in SHORTHAND_EXPANSIONS:
        polished = re.sub(pattern, replacement, polished, flags=re.IGNORECASE)

    polished = polished[0].upper() + polished[1:]
    if polished[-1] not in ".!?":
        polished += "."

    context_parts: list[str] = []
    if category:
        context_parts.append(f"Issue type: {category}")
    if park_name:
        context_parts.append(f"Location: {park_name}")

    prefix = f"[{'; '.join(context_parts)}] " if context_parts else ""
    final_text = f"{prefix}{polished} Please inspect and schedule maintenance when available."

    return {
        "ok": True,
        "improved_description": final_text,
        "source": "local_nlp",
        "message": "AI Description Assistant generated a clearer municipal report. Review before applying.",
    }
