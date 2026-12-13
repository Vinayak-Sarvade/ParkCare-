"""Routes and conversation session APIs for ParkCare AI – Your Smart Green Assistant."""

from flask import Blueprint, g, jsonify, render_template, request, session

from app.services.parkcare_ai_service import (
    ASSISTANT_TITLE,
    MAX_HISTORY_MESSAGES,
    ask_parkcare_ai,
    get_configured_ai_provider,
    is_parkcare_ai_configured,
)


parkcare_ai_bp = Blueprint("parkcare_ai", __name__)

SESSION_HISTORY_KEY = "parkcare_ai_history"
MAX_MESSAGE_LENGTH = 2000


def _get_session_history() -> list[dict[str, str]]:
    """Retrieve sanitized conversation history from the Flask session."""
    raw = session.get(SESSION_HISTORY_KEY, [])
    if not isinstance(raw, list):
        return []
    return [
        {"role": item["role"], "content": item["content"]}
        for item in raw
        if isinstance(item, dict)
        and item.get("role") in ("user", "assistant")
        and isinstance(item.get("content"), str)
    ]


@parkcare_ai_bp.route("/parkcare-ai")
def chat_page():
    """Render the dedicated full-page interface for ParkCare AI – Your Smart Green Assistant."""
    provider, _ = get_configured_ai_provider()
    return render_template(
        "parkcare_ai.html",
        assistant_title=ASSISTANT_TITLE,
        ai_configured=bool(provider),
        ai_provider=provider,
        history=_get_session_history(),
    )


@parkcare_ai_bp.route("/api/parkcare-ai/status")
def status():
    """Return non-sensitive AI configuration status."""
    provider, _ = get_configured_ai_provider()
    return jsonify(
        {
            "assistant_name": ASSISTANT_TITLE,
            "configured": bool(provider),
            "provider": provider,
        }
    ), 200


@parkcare_ai_bp.route("/api/parkcare-ai/history")
def history():
    """Return the current session's ParkCare AI conversation history."""
    return jsonify(
        {
            "assistant_name": ASSISTANT_TITLE,
            "configured": is_parkcare_ai_configured(),
            "messages": _get_session_history(),
        }
    ), 200


@parkcare_ai_bp.route("/api/parkcare-ai/chat", methods=["POST"])
def chat():
    """Process a user prompt using the configured AI LLM and maintain session context."""
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("message", "")).strip()

    if not message:
        return jsonify(
            {
                "ok": False,
                "configured": is_parkcare_ai_configured(),
                "error": "Message is required.",
                "reply": "Please enter a question to chat with ParkCare AI.",
            }
        ), 400

    if len(message) > MAX_MESSAGE_LENGTH:
        return jsonify(
            {
                "ok": False,
                "configured": is_parkcare_ai_configured(),
                "error": f"Message exceeds {MAX_MESSAGE_LENGTH} characters.",
                "reply": f"Please keep your message under {MAX_MESSAGE_LENGTH} characters.",
            }
        ), 400

    chat_history = _get_session_history()
    current_user = getattr(g, "current_user", None)
    result = ask_parkcare_ai(message, history=chat_history, current_user=current_user)

    if not result["ok"]:
        return jsonify(
            {
                "ok": False,
                "configured": result["configured"],
                "provider": result["provider"],
                "error_category": result.get("error_category", "AI Error"),
                "error": result.get("error", "AI request failed."),
                "reply": result["reply"],
            }
        ), result["status_code"]

    updated_history = (
        chat_history
        + [
            {"role": "user", "content": message},
            {"role": "assistant", "content": result["reply"]},
        ]
    )[-MAX_HISTORY_MESSAGES:]
    session[SESSION_HISTORY_KEY] = updated_history
    session.modified = True

    return jsonify(
        {
            "ok": True,
            "configured": True,
            "provider": result["provider"],
            "reply": result["reply"],
            "history": updated_history,
        }
    ), 200


@parkcare_ai_bp.route("/api/parkcare-ai/clear", methods=["POST"])
def clear_history():
    """Clear the current session's ParkCare AI conversation history."""
    session.pop(SESSION_HISTORY_KEY, None)
    session.modified = True
    return jsonify({"ok": True, "messages": []}), 200
