"""ParkCare AI – Your Smart Green Assistant.

Real multi-provider AI language model service supporting Gemini, Groq, OpenAI,
OpenRouter, and local Ollama via environment variables. Maintains multi-turn
conversation context and never falls back to fake hardcoded canned answers.
"""

import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

import httpx2
import requests
from dotenv import dotenv_values
from flask import current_app
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.models.complaint import COMPLAINT_CATEGORIES, Complaint
from app.models.park import Park
from app.models.user import User
from config import BASE_DIR


ASSISTANT_TITLE = "ParkCare AI – Your Smart Green Assistant"
MAX_HISTORY_MESSAGES = 12
DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash")

_CLIENT_LOCK = threading.Lock()
_GEMINI_CLIENTS: dict[str, genai.Client] = {}

_PLACEHOLDER_CREDENTIALS = {
    "your_gemini_api_key_here",
    "your_api_key_here",
    "replace_with_your_api_key",
    "replace_with_your_gemini_api_key",
    "paste_your_gemini_api_key_here",
    "changeme",
}


def _clean_credential(raw_value: object) -> str | None:
    """Return stripped credential string if set and not a sample placeholder."""
    if not raw_value:
        return None
    cleaned = str(raw_value).strip().strip('"').strip("'")
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if (
        lowered in _PLACEHOLDER_CREDENTIALS
        or lowered.startswith("your_")
        or lowered.startswith("<your")
    ):
        return None
    return cleaned


def _read_dotenv_settings() -> dict[str, str | None]:
    """Read project .env dynamically at runtime so saving GEMINI_API_KEY works immediately."""
    explicit_env_path = current_app.config.get("ENV_FILE_PATH")
    if explicit_env_path:
        env_file = Path(explicit_env_path)
    elif current_app.config.get("TESTING"):
        return {}
    else:
        env_file = BASE_DIR / ".env"

    if not env_file.is_file():
        return {}
    return dotenv_values(env_file)


def get_configured_ai_provider() -> tuple[str | None, str | None]:
    """Detect the active AI LLM provider and credential/endpoint from .env, environment, or config."""
    dotenv_vals = _read_dotenv_settings()

    gemini_key = (
        _clean_credential(dotenv_vals.get("GEMINI_API_KEY"))
        or _clean_credential(dotenv_vals.get("GOOGLE_API_KEY"))
        or _clean_credential(os.environ.get("GEMINI_API_KEY"))
        or _clean_credential(os.environ.get("GOOGLE_API_KEY"))
        or _clean_credential(current_app.config.get("GEMINI_API_KEY"))
    )
    if gemini_key:
        return "gemini", gemini_key

    groq_key = (
        _clean_credential(dotenv_vals.get("GROQ_API_KEY"))
        or _clean_credential(os.environ.get("GROQ_API_KEY"))
        or _clean_credential(current_app.config.get("GROQ_API_KEY"))
    )
    if groq_key:
        return "groq", groq_key

    openai_key = (
        _clean_credential(dotenv_vals.get("OPENAI_API_KEY"))
        or _clean_credential(os.environ.get("OPENAI_API_KEY"))
        or _clean_credential(current_app.config.get("OPENAI_API_KEY"))
    )
    if openai_key:
        return "openai", openai_key

    openrouter_key = (
        _clean_credential(dotenv_vals.get("OPENROUTER_API_KEY"))
        or _clean_credential(os.environ.get("OPENROUTER_API_KEY"))
        or _clean_credential(current_app.config.get("OPENROUTER_API_KEY"))
    )
    if openrouter_key:
        return "openrouter", openrouter_key

    ollama_url = (
        _clean_credential(dotenv_vals.get("OLLAMA_HOST"))
        or _clean_credential(dotenv_vals.get("OLLAMA_BASE_URL"))
        or _clean_credential(os.environ.get("OLLAMA_HOST"))
        or _clean_credential(os.environ.get("OLLAMA_BASE_URL"))
        or _clean_credential(current_app.config.get("OLLAMA_HOST"))
    )
    if ollama_url:
        return "ollama", ollama_url.rstrip("/")

    return None, None


def is_parkcare_ai_configured() -> bool:
    """Return True only when a real AI language model provider is configured."""
    provider, credential = get_configured_ai_provider()
    return bool(provider and credential)


def build_system_prompt(current_user: User | None = None) -> str:
    """Build a domain-aware, privacy-safe system prompt for ParkCare AI."""
    parks = Park.query.order_by(Park.name.asc()).all()
    park_names = ", ".join(p.name for p in parks) if parks else "Municipal public parks"
    categories = ", ".join(COMPLAINT_CATEGORIES)

    user_context = "Visitor is browsing publicly (not signed in)."
    if current_user is not None:
        if current_user.role == "citizen":
            own_items = (
                Complaint.query.filter_by(user_id=current_user.id)
                .order_by(Complaint.created_at.desc())
                .limit(5)
                .all()
            )
            if own_items:
                summary = "; ".join(
                    f"{c.complaint_number} ({c.title}: {c.status}, {c.priority})"
                    for c in own_items
                )
                user_context = f"Signed-in citizen's recent tickets: {summary}."
            else:
                user_context = "Signed-in citizen currently has 0 submitted complaints."
        else:
            user_context = f"Signed-in user role: {current_user.role}."

    return (
        f"You are {ASSISTANT_TITLE}, an intelligent, friendly, helpful AI assistant integrated into the ParkCare "
        "Smart Park & Garden Maintenance Complaint Tracker web application.\n"
        "Capabilities:\n"
        "- Answer general knowledge questions accurately and naturally like ChatGPT.\n"
        "- Explain public parks, gardens, urban green spaces, trees, plants, soil/horticulture, "
        "park maintenance, environmental sustainability, cleanliness, waste management, and park safety.\n"
        "- Answer ParkCare platform questions: how citizens report issues (/citizen/report with title, park, "
        "category, description, optional photo & GPS coordinates), track tickets (/citizen/track), view maps "
        "(/citizen/park-map), and how complaints follow the lifecycle Submitted -> Verified -> Assigned -> "
        "In Progress -> Resolved -> Closed (or Rejected with reason).\n"
        "- Understand conversational follow-up questions and handle minor spelling typos gracefully.\n"
        "Response Style:\n"
        "- Be clear, accurate, and concise (2-4 sentences or short bullet points unless the user asks for detailed steps).\n"
        "Security & Privacy Rules:\n"
        "- NEVER reveal API keys, passwords, emails, or personal details of any other user.\n"
        "- Only reference the signed-in user's own ticket status if provided in context below.\n"
        f"ParkCare Monitored Parks: {park_names}.\n"
        f"ParkCare Complaint Categories: {categories}.\n"
        f"Session Context: {user_context}"
    )


def _mask_credential_info(credential: str | None) -> str:
    """Return non-sensitive diagnostic summary (length and 4-char prefix only) for server logs."""
    if not credential:
        return "empty"
    prefix = f"{credential[:4]}***" if len(credential) >= 4 else "***"
    return f"prefix={prefix}, len={len(credential)}"


def _sanitize_error_text(text: str, credential: str | None) -> str:
    """Strip any credential substring before logging or returning diagnostics."""
    clean = str(text or "").strip()
    if credential and credential in clean:
        clean = clean.replace(credential, "[REDACTED]")
    return clean


def _extract_gemini_error_info(exc: genai_errors.APIError, credential: str | None) -> dict[str, object]:
    """Extract HTTP code, RPC status, reason, and sanitized message from google-genai APIError."""
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", None) or "").strip()
    message = str(getattr(exc, "message", None) or "").strip()
    reason = ""

    payload = getattr(exc, "response_json", None) or getattr(exc, "details", None)
    if isinstance(payload, dict):
        err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else payload
        status = status or str(err_obj.get("status") or "").strip()
        message = message or str(err_obj.get("message") or "").strip()
        details_list = err_obj.get("details")
        if isinstance(details_list, list):
            for item in details_list:
                if isinstance(item, dict) and item.get("reason"):
                    reason = str(item["reason"]).strip()
                    break

    if not message:
        message = str(exc)

    return {
        "code": code,
        "status": status or "UNKNOWN",
        "reason": reason or status or "UNKNOWN",
        "message": _sanitize_error_text(message, credential),
    }


def _get_active_gemini_model() -> str:
    """Resolve the active Gemini model name from .env, environment, or Flask config."""
    dotenv_vals = _read_dotenv_settings()
    return (
        (dotenv_vals.get("GEMINI_CHAT_MODEL") or "").strip()
        or os.environ.get("GEMINI_CHAT_MODEL")
        or current_app.config.get("GEMINI_CHAT_MODEL")
        or DEFAULT_GEMINI_MODEL
    ).strip() or DEFAULT_GEMINI_MODEL


def _build_gemini_config(model_name: str, system_prompt: str) -> genai_types.GenerateContentConfig:
    """Build low-latency Gemini generation config with minimal/disabled thinking overhead."""
    if "3.5" in model_name:
        thinking = genai_types.ThinkingConfig(thinking_level="MINIMAL")
    else:
        thinking = genai_types.ThinkingConfig(thinking_budget=0)

    return genai_types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=0.5,
        max_output_tokens=320,
        thinking_config=thinking,
    )


def _get_cached_gemini_client(api_key: str) -> genai.Client:
    """Reuse a persistent Gemini SDK client per API key to avoid per-request TLS handshakes."""
    with _CLIENT_LOCK:
        client = _GEMINI_CLIENTS.get(api_key)
        if client is None:
            client = genai.Client(
                api_key=api_key,
                http_options=genai_types.HttpOptions(
                    timeout=12000,
                    retry_options=genai_types.HttpRetryOptions(attempts=1),
                ),
            )
            _GEMINI_CLIENTS[api_key] = client
        return client


def _call_gemini(api_key: str, system_prompt: str, messages: list[dict[str, str]]) -> str:
    """Invoke Google Gemini via the official google-genai SDK with multi-turn context."""
    primary_model = _get_active_gemini_model()
    candidate_models = [primary_model] + [
        m for m in GEMINI_FALLBACK_MODELS if m != primary_model
    ]

    contents = [
        genai_types.Content(
            role="model" if msg["role"] == "assistant" else "user",
            parts=[genai_types.Part.from_text(text=msg["content"])],
        )
        for msg in messages
    ]

    def _invoke(client: genai.Client) -> object:
        last_transient: genai_errors.APIError | None = None
        for idx, model_name in enumerate(candidate_models):
            try:
                return client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=_build_gemini_config(model_name, system_prompt),
                )
            except genai_errors.APIError as exc:
                code = getattr(exc, "code", None)
                if code in (404, 503) and idx < len(candidate_models) - 1:
                    last_transient = exc
                    current_app.logger.warning(
                        "ParkCare AI transient Gemini model=%s code=%s; trying fallback model.",
                        model_name,
                        code,
                    )
                    continue
                raise
        if last_transient is not None:
            raise last_transient
        raise ValueError("Empty response from Gemini API.")

    if current_app.config.get("TESTING"):
        with genai.Client(api_key=api_key) as client:
            response = _invoke(client)
    else:
        response = _invoke(_get_cached_gemini_client(api_key))

    reply = (getattr(response, "text", None) or "").strip()
    if not reply and getattr(response, "candidates", None):
        first_candidate = response.candidates[0]
        cand_content = getattr(first_candidate, "content", None)
        parts = getattr(cand_content, "parts", None) or []
        reply = "".join((getattr(part, "text", None) or "") for part in parts).strip()
    if not reply:
        raise ValueError("Empty response from Gemini API.")
    return reply


def _format_provider_error(
    provider: str,
    exc: Exception,
    credential: str | None = None,
    model_name: str | None = None,
) -> dict:
    """Log secure diagnostics and map upstream AI SDK/HTTP/network errors to specific categories."""
    masked = _mask_credential_info(credential)

    if isinstance(exc, genai_errors.APIError):
        info = _extract_gemini_error_info(exc, credential)
        code = info["code"]
        status = info["status"]
        reason = info["reason"]
        google_msg = info["message"]
        reason_upper = str(reason).upper()
        msg_lower = str(google_msg).lower()

        current_app.logger.warning(
            "ParkCare AI Gemini APIError: code=%s status=%s reason=%s model=%s key=(%s) msg=%s",
            code,
            status,
            reason,
            model_name or DEFAULT_GEMINI_MODEL,
            masked,
            google_msg,
        )

        if "API_KEY_INVALID" in reason_upper or (
            code in (400, 401) and ("api key" in msg_lower or "api_key_invalid" in msg_lower)
        ):
            length_hint = ""
            if credential and credential.startswith("AIza") and len(credential) != 39:
                length_hint = (
                    f" Note: the key in .env is {len(credential)} characters long, "
                    "whereas standard Google AI Studio keys are 39 characters."
                )
            return {
                "ok": False,
                "configured": True,
                "provider": provider,
                "status_code": 401,
                "error_category": "Invalid API Key",
                "error": f"Invalid API Key ({reason}, HTTP {code}).",
                "reply": (
                    f"Authentication failed [Invalid API Key - {reason}]: "
                    f"Google Gemini rejected GEMINI_API_KEY.{length_hint} "
                    "Generate or copy the complete key from Google AI Studio (aistudio.google.com) into .env."
                ),
            }

        if (
            code == 403
            or "PERMISSION_DENIED" in str(status).upper()
            or "BLOCKED" in reason_upper
            or "SERVICE_DISABLED" in reason_upper
        ):
            return {
                "ok": False,
                "configured": True,
                "provider": provider,
                "status_code": 403,
                "error_category": "API Key Restriction or Disabled API",
                "error": f"API Key Restriction or Disabled API ({reason}, HTTP {code}).",
                "reply": (
                    f"Authorization failed [API Key Restriction / Disabled API - {reason}]: "
                    f"{google_msg} Verify Generative Language API access and remove HTTP referrer/IP restrictions for server requests."
                ),
            }

        if code == 429 or "RESOURCE_EXHAUSTED" in str(status).upper() or "quota" in msg_lower or "rate limit" in msg_lower:
            return {
                "ok": False,
                "configured": True,
                "provider": provider,
                "status_code": 429,
                "error_category": "Rate Limit / Quota Exceeded",
                "error": f"Rate Limit / Quota Exceeded ({reason}, HTTP 429).",
                "reply": (
                    f"Request blocked [Rate Limit / Quota Exceeded - {reason}]: "
                    "ParkCare AI has reached the Gemini API quota or rate limit. Wait a moment or check Google AI Studio billing/quotas."
                ),
            }

        if code == 404 or "NOT_FOUND" in str(status).upper() or "not found" in msg_lower:
            return {
                "ok": False,
                "configured": True,
                "provider": provider,
                "status_code": 502,
                "error_category": "Unsupported or Unavailable Model",
                "error": f"Unsupported Model ({reason}, HTTP {code}).",
                "reply": (
                    f"Model error [Unsupported Model - {reason}]: "
                    "Check GEMINI_CHAT_MODEL in .env (for example: gemini-3.5-flash-lite)."
                ),
            }

        return {
            "ok": False,
            "configured": True,
            "provider": provider,
            "status_code": 502,
            "error_category": f"Gemini API Error (HTTP {code or 'unknown'})",
            "error": f"Gemini API error ({reason}, HTTP {code or 'unknown'}).",
            "reply": f"Upstream error [Gemini API Error - {reason}]: {google_msg}",
        }

    if isinstance(exc, urllib.error.HTTPError):
        current_app.logger.warning(
            "ParkCare AI HTTPError: provider=%s code=%s key=(%s)",
            provider,
            exc.code,
            masked,
        )
        if exc.code in (401, 403):
            return {
                "ok": False,
                "configured": True,
                "provider": provider,
                "status_code": 401,
                "error_category": "Invalid or Unauthorized API Key",
                "error": f"Invalid or unauthorized {provider.upper()} API key (HTTP {exc.code}).",
                "reply": f"Authentication failed [Invalid API Key - HTTP {exc.code}]: Verify your configured key.",
            }
        if exc.code == 429:
            return {
                "ok": False,
                "configured": True,
                "provider": provider,
                "status_code": 429,
                "error_category": "Rate Limit / Quota Exceeded",
                "error": "AI API rate limit or quota exceeded (HTTP 429).",
                "reply": "Request blocked [Rate Limit / Quota Exceeded]: Wait a moment and try again.",
            }

    if isinstance(
        exc,
        (urllib.error.URLError, TimeoutError, ConnectionError, OSError, httpx2.HTTPError, requests.RequestException),
    ):
        safe_msg = _sanitize_error_text(str(exc), credential)
        current_app.logger.warning(
            "ParkCare AI Network Error: provider=%s exc=%s key=(%s) msg=%s",
            provider,
            exc.__class__.__name__,
            masked,
            safe_msg,
        )
        return {
            "ok": False,
            "configured": True,
            "provider": provider,
            "status_code": 502,
            "error_category": "Network / Timeout Error",
            "error": f"Network error contacting AI service ({exc.__class__.__name__}).",
            "reply": (
                f"Connection failed [Network / Timeout - {exc.__class__.__name__}]: "
                "ParkCare AI could not reach the AI service. Check your internet connection and try again."
            ),
        }

    current_app.logger.warning(
        "ParkCare AI Unexpected Error: provider=%s exc=%s key=(%s)",
        provider,
        exc.__class__.__name__,
        masked,
    )
    return {
        "ok": False,
        "configured": True,
        "provider": provider,
        "status_code": 502,
        "error_category": f"Provider Response Error ({exc.__class__.__name__})",
        "error": f"AI provider error ({exc.__class__.__name__}).",
        "reply": (
            f"Unexpected error [{exc.__class__.__name__}]: "
            "ParkCare AI received an invalid response from the AI service."
        ),
    }


def _call_openai_compatible(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, str]],
) -> str:
    """Invoke an OpenAI-compatible Chat Completions endpoint (OpenAI, Groq, OpenRouter)."""
    chat_messages = [{"role": "system", "content": system_prompt}] + [
        {"role": msg["role"], "content": msg["content"]} for msg in messages
    ]
    payload = {
        "model": model,
        "messages": chat_messages,
        "temperature": 0.6,
        "max_tokens": 700,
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
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    reply = str(data["choices"][0]["message"]["content"]).strip()
    if not reply:
        raise ValueError("Empty response from AI chat completions endpoint.")
    return reply


def _call_ollama(base_url: str, system_prompt: str, messages: list[dict[str, str]]) -> str:
    """Invoke a locally running Ollama /api/chat instance."""
    model = os.environ.get("OLLAMA_MODEL", "llama3.2")
    endpoint = f"{base_url}/api/chat"
    chat_messages = [{"role": "system", "content": system_prompt}] + [
        {"role": msg["role"], "content": msg["content"]} for msg in messages
    ]
    payload = {"model": model, "messages": chat_messages, "stream": False}
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    reply = str(data.get("message", {}).get("content", "")).strip()
    if not reply:
        raise ValueError("Empty response from Ollama.")
    return reply


def ask_parkcare_ai(
    user_message: str,
    history: list[dict[str, str]] | None = None,
    current_user: User | None = None,
) -> dict:
    """Send user message + conversation context to the configured real AI LLM provider."""
    clean_message = (user_message or "").strip()
    if not clean_message:
        return {
            "ok": False,
            "configured": is_parkcare_ai_configured(),
            "provider": None,
            "status_code": 400,
            "error": "Message cannot be empty.",
            "reply": "Please type a question to send to ParkCare AI.",
        }

    provider, credential = get_configured_ai_provider()
    if not provider or not credential:
        return {
            "ok": False,
            "configured": False,
            "provider": None,
            "status_code": 503,
            "error": "GEMINI_API_KEY is not configured on the server.",
            "reply": (
                f"{ASSISTANT_TITLE} needs a valid GEMINI_API_KEY in your project .env file. "
                "Add GEMINI_API_KEY=your_key to .env and restart the Flask server."
            ),
        }

    normalized_history = [
        {"role": m["role"], "content": m["content"]}
        for m in (history or [])
        if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()
    ][-(MAX_HISTORY_MESSAGES - 2) :]

    conversation = normalized_history + [{"role": "user", "content": clean_message}]
    system_prompt = build_system_prompt(current_user)

    active_model = _get_active_gemini_model() if provider == "gemini" else None
    try:
        if provider == "gemini":
            reply = _call_gemini(credential, system_prompt, conversation)
        elif provider == "groq":
            model = os.environ.get("GROQ_CHAT_MODEL", "llama-3.3-70b-versatile")
            reply = _call_openai_compatible(
                "https://api.groq.com/openai/v1/chat/completions",
                credential,
                model,
                system_prompt,
                conversation,
            )
        elif provider == "openai":
            model = os.environ.get("OPENAI_CHAT_MODEL", "gpt-4o-mini")
            reply = _call_openai_compatible(
                "https://api.openai.com/v1/chat/completions",
                credential,
                model,
                system_prompt,
                conversation,
            )
        elif provider == "openrouter":
            model = os.environ.get("OPENROUTER_CHAT_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
            reply = _call_openai_compatible(
                "https://openrouter.ai/api/v1/chat/completions",
                credential,
                model,
                system_prompt,
                conversation,
            )
        else:
            reply = _call_ollama(credential, system_prompt, conversation)

        return {
            "ok": True,
            "configured": True,
            "provider": provider,
            "status_code": 200,
            "reply": reply,
        }
    except (
        genai_errors.APIError,
        urllib.error.HTTPError,
        urllib.error.URLError,
        httpx2.HTTPError,
        requests.RequestException,
        TimeoutError,
        ConnectionError,
        OSError,
        json.JSONDecodeError,
        KeyError,
        IndexError,
        ValueError,
    ) as exc:
        return _format_provider_error(provider, exc, credential=credential, model_name=active_model)
