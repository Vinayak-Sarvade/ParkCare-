"""Modular AI image categorization service for ParkCare.

Checks whether a real external AI vision model/API is configured. Never
impersonates rule-based logic as AI when no AI provider is configured.
"""

import base64
import json
import os
import urllib.error
import urllib.request

from flask import current_app

from app.models.complaint import COMPLAINT_CATEGORIES


def _get_ai_provider_config() -> tuple[str | None, str | None]:
    """Return ``(provider_name, api_key)`` if a real AI vision API is configured."""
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


def is_ai_configured() -> bool:
    """Return True only when an actual external AI vision API key is configured."""
    provider, key = _get_ai_provider_config()
    return bool(provider and key)


def _match_official_category(raw_value: str | None) -> str | None:
    """Map an AI response string strictly to one of the official categories."""
    if not raw_value:
        return None
    normalized = raw_value.strip().lower()
    for category in COMPLAINT_CATEGORIES:
        if category.lower() == normalized:
            return category
    return None


def _call_gemini_vision(api_key: str, image_bytes: bytes, mime_type: str) -> dict:
    """Request category classification from Gemini Vision REST API."""
    model = (
        os.environ.get("GEMINI_VISION_MODEL")
        or current_app.config.get("GEMINI_VISION_MODEL")
        or "gemini-3.1-flash-lite"
    ).strip() or "gemini-3.1-flash-lite"
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    categories_text = ", ".join(COMPLAINT_CATEGORIES)
    prompt = (
        "Inspect this public park maintenance photo and choose the single best matching "
        f"category strictly from this list: {categories_text}. "
        'Respond ONLY with compact JSON: {"category": "<exact category>", "confidence": "high|medium|low", "visible_issue": "<short 1-sentence summary>"}.'
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ]
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12) as response:
        body = json.loads(response.read().decode("utf-8"))

    text_output = (
        body.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
        .strip()
    )
    cleaned = text_output.strip("`").removeprefix("json").strip()
    parsed = json.loads(cleaned)
    matched = _match_official_category(parsed.get("category"))
    if not matched:
        return {
            "available": False,
            "suggested_category": None,
            "confidence": None,
            "provider": "gemini",
            "message": "AI could not confidently match a category. Please choose one manually.",
        }

    return {
        "available": True,
        "suggested_category": matched,
        "confidence": parsed.get("confidence", "medium"),
        "visible_issue": parsed.get("visible_issue", ""),
        "provider": "gemini",
        "message": f"AI suggests '{matched}'. Please confirm or change it before submitting.",
    }


def _call_openai_vision(api_key: str, image_bytes: bytes, mime_type: str) -> dict:
    """Request category classification from OpenAI Vision REST API."""
    model = os.environ.get("OPENAI_VISION_MODEL", "gpt-4o-mini")
    endpoint = "https://api.openai.com/v1/chat/completions"
    categories_text = ", ".join(COMPLAINT_CATEGORIES)
    data_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Classify this park maintenance image strictly into one of: "
                            f"{categories_text}. Return JSON: "
                            '{"category": "<exact category>", "confidence": "high|medium|low", "visible_issue": "<short 1-sentence summary>"}.'
                        ),
                    },
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "max_tokens": 100,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12) as response:
        body = json.loads(response.read().decode("utf-8"))

    content = body["choices"][0]["message"]["content"]
    parsed = json.loads(content)
    matched = _match_official_category(parsed.get("category"))
    if not matched:
        return {
            "available": False,
            "suggested_category": None,
            "confidence": None,
            "provider": "openai",
            "message": "AI could not confidently match a category. Please choose one manually.",
        }

    return {
        "available": True,
        "suggested_category": matched,
        "confidence": parsed.get("confidence", "medium"),
        "visible_issue": parsed.get("visible_issue", ""),
        "provider": "openai",
        "message": f"AI suggests '{matched}'. Please confirm or change it before submitting.",
    }


def suggest_category_from_image(image_bytes: bytes, mime_type: str) -> dict:
    """Suggest a complaint category from an uploaded image if a real AI API is configured."""
    provider, api_key = _get_ai_provider_config()
    if not provider or not api_key:
        return {
            "available": False,
            "suggested_category": None,
            "confidence": None,
            "provider": None,
            "message": "AI category suggestion is not configured (no AI API key detected). Please select a category manually.",
        }

    try:
        if provider == "gemini":
            return _call_gemini_vision(api_key, image_bytes, mime_type)
        return _call_openai_vision(api_key, image_bytes, mime_type)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError, IndexError, ValueError):
        return {
            "available": False,
            "suggested_category": None,
            "confidence": None,
            "provider": provider,
            "message": "AI vision service is currently unreachable. Please select a category manually.",
        }
