"""Tests for ParkCare AI – Your Smart Green Assistant (replacement chatbot)."""

import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

from dotenv import load_dotenv
from google.genai import errors as genai_errors

from app import create_app
from app.extensions import db
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.user import User
from config import Config


def _mock_http_json_response(payload: dict) -> MagicMock:
    """Create a context-managed urllib response mock returning JSON bytes."""
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class ParkCareAiAssistantTests(unittest.TestCase):
    """Verify old chatbot removal, new ParkCare AI UI, 20+ questions, follow-ups, typos, and errors."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_parkcare_ai.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-parkcare-ai-secret"
            GEMINI_API_KEY = None
            GEMINI_CHAT_MODEL = "gemini-3.1-flash-lite"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(upload_path)

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def _create_user(self, full_name: str, email: str, password: str, role: str = "citizen") -> int:
        with self.app.app_context():
            user = User(full_name=full_name, email=email, role=role)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            return user.id

    def test_old_chatbot_removed_and_new_ui_present_without_leaking_keys(self) -> None:
        self.assertEqual(self.client.post("/citizen/api/chatbot", json={"message": "hi"}).status_code, 404)
        self.assertEqual(self.client.get("/static/js/citizen_chatbot.js").status_code, 404)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "super-secret-do-not-expose"}):
            home_res = self.client.get("/")
            self.assertEqual(home_res.status_code, 200)
            self.assertIn(b"ParkCare AI", home_res.data)
            self.assertIn(b"Your Smart Green Assistant", home_res.data)
            self.assertNotIn(b"super-secret-do-not-expose", home_res.data)

            page_res = self.client.get("/parkcare-ai")
            self.assertEqual(page_res.status_code, 200)
            self.assertIn(b"Clear Conversation", page_res.data)
            self.assertIn(b"ParkCare AI is thinking", page_res.data)
            self.assertNotIn(b"super-secret-do-not-expose", page_res.data)

            status_res = self.client.get("/api/parkcare-ai/status")
            self.assertEqual(status_res.status_code, 200)
            st = status_res.get_json()
            self.assertTrue(st["configured"])
            self.assertEqual(st["provider"], "gemini")
            self.assertNotIn("super-secret-do-not-expose", json.dumps(st))

    def test_unconfigured_ai_and_invalid_inputs_handled_honestly(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            for key in (
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
                "GROQ_API_KEY",
                "OPENAI_API_KEY",
                "OPENROUTER_API_KEY",
                "OLLAMA_HOST",
                "OLLAMA_BASE_URL",
            ):
                os.environ.pop(key, None)

            status_res = self.client.get("/api/parkcare-ai/status")
            self.assertFalse(status_res.get_json()["configured"])

            # Empty & oversized inputs rejected with 400
            self.assertEqual(self.client.post("/api/parkcare-ai/chat", json={"message": ""}).status_code, 400)
            self.assertEqual(
                self.client.post("/api/parkcare-ai/chat", json={"message": "a" * 2005}).status_code,
                400,
            )

            # Unconfigured AI returns 503 honestly instead of canned fake answers
            chat_res = self.client.post(
                "/api/parkcare-ai/chat",
                json={"message": "What is the capital of Japan?"},
            )
            self.assertEqual(chat_res.status_code, 503)
            data = chat_res.get_json()
            self.assertFalse(data["ok"])
            self.assertFalse(data["configured"])

        # Placeholder key from .env.example must also be treated as unconfigured
        with patch.dict(os.environ, {"GEMINI_API_KEY": "your_gemini_api_key_here"}):
            placeholder_status = self.client.get("/api/parkcare-ai/status")
            self.assertFalse(placeholder_status.get_json()["configured"])

    def test_twenty_plus_questions_followups_typos_privacy_and_clear_history(self) -> None:
        c1_id = self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        c2_id = self._create_user("Leo Citizen", "leo@example.com", "Secret123", "citizen")
        with self.app.app_context():
            park = Park.query.first()
            db.session.add_all(
                [
                    Complaint(
                        complaint_number="PKC-AI-101",
                        user_id=c1_id,
                        park_id=park.id,
                        park_name=park.name,
                        category="Broken Streetlights",
                        title="Maya park light",
                        description="Light out at east gate.",
                        priority="High",
                        status="Verified",
                    ),
                    Complaint(
                        complaint_number="PKC-SECRET-999",
                        user_id=c2_id,
                        park_id=park.id,
                        park_name=park.name,
                        category="Garbage Overflow",
                        title="Leo private complaint",
                        description="Should never enter Maya's AI system prompt.",
                        priority="Low",
                        status="Submitted",
                    ),
                ]
            )
            db.session.commit()

        self.client.post("/login", data={"email": "maya@example.com", "password": "Secret123"})

        questions = [
            # General knowledge
            "What is the capital of France?",
            "Explain Newton's first law of motion simply.",
            "How does solar energy generate electricity?",
            "Why is biodiversity important for ecosystems?",
            # Public parks & gardens
            "What benefits do public parks bring to urban neighborhoods?",
            "How should community gardens plan seasonal planting?",
            # Park maintenance
            "How often should wooden park benches be inspected and sealed?",
            "What is the safest way to repair cracked park walking paths?",
            # Environmental & waste management
            "How does urban tree canopy reduce heat island effects?",
            "Explain best practices for park waste segregation and composting.",
            "How can parks prevent litter overflow on busy weekends?",
            # Trees & plants
            "How does photosynthesis work in oak and maple trees?",
            "Why do park lawns turn dry and how can drip irrigation help?",
            # Park safety
            "Why is functional park lighting critical for evening safety?",
            "What safety checks matter most for children's playground equipment?",
            # ParkCare website questions
            "How do I submit a complaint with GPS coordinates on ParkCare?",
            "What happens after a complaint is marked Verified in ParkCare?",
            "What is the status of my ticket PKC-AI-101?",
            # Misspelled questions
            "hw do treess clena air in prks?",
            "expalin watre leakege maintnance in gardns",
            # Conversational follow-up questions
            "Can you summarize that previous maintenance answer in one tip?",
            "And what priority should that usually have?",
        ]
        self.assertGreaterEqual(len(questions), 20)

        captured_calls = []

        def fake_generate_content(model, contents, config):
            captured_calls.append({"model": model, "contents": contents, "config": config})
            last_text = contents[-1].parts[0].text
            mock_resp = MagicMock()
            mock_resp.text = f"AI response for: {last_text}"
            return mock_resp

        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.__exit__.return_value = False
        fake_client.models.generate_content.side_effect = fake_generate_content

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-key"}):
            with patch("app.services.parkcare_ai_service.genai.Client", return_value=fake_client) as mock_client_cls:
                for idx, question in enumerate(questions):
                    res = self.client.post("/api/parkcare-ai/chat", json={"message": question})
                    self.assertEqual(res.status_code, 200, f"Question {idx + 1} failed")
                    payload = res.get_json()
                    self.assertTrue(payload["ok"])
                    self.assertEqual(payload["provider"], "gemini")
                    self.assertIn(question, payload["reply"])

                mock_client_cls.assert_called_with(api_key="test-gemini-key")

                # Verify conversation context grows on follow-up turns & respects privacy
                last_sent = captured_calls[-1]
                self.assertEqual(last_sent["model"], "gemini-3.1-flash-lite")
                self.assertGreater(len(last_sent["contents"]), 2)
                sys_prompt = last_sent["config"].system_instruction
                self.assertIn("PKC-AI-101", sys_prompt)
                self.assertNotIn("PKC-SECRET-999", sys_prompt)
                self.assertNotIn("Leo private complaint", sys_prompt)

                # History endpoint returns persisted messages
                hist_res = self.client.get("/api/parkcare-ai/history")
                self.assertEqual(hist_res.status_code, 200)
                self.assertGreater(len(hist_res.get_json()["messages"]), 0)

                # Clear conversation removes session history
                clear_res = self.client.post("/api/parkcare-ai/clear")
                self.assertEqual(clear_res.status_code, 200)
                self.assertEqual(self.client.get("/api/parkcare-ai/history").get_json()["messages"], [])

    def test_dotenv_loading_and_gemini_sdk_error_handling(self) -> None:
        env_path = Path(self.temp_dir.name) / ".env"
        env_path.write_text("GEMINI_API_KEY=dotenv-loaded-key\nGEMINI_CHAT_MODEL=gemini-3.1-flash-lite\n", encoding="utf-8")

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("GEMINI_CHAT_MODEL", None)
            self.assertTrue(load_dotenv(env_path, override=True))
            self.assertEqual(os.environ.get("GEMINI_API_KEY"), "dotenv-loaded-key")

            # Invalid API key -> 401 with specific error_category and zero key leak
            invalid_client = MagicMock()
            invalid_client.__enter__.return_value = invalid_client
            invalid_client.__exit__.return_value = False
            invalid_client.models.generate_content.side_effect = genai_errors.APIError(
                400,
                {
                    "error": {
                        "code": 400,
                        "status": "INVALID_ARGUMENT",
                        "message": "API key not valid. Please pass a valid API key.",
                        "details": [{"reason": "API_KEY_INVALID"}],
                    }
                },
            )
            with patch("app.services.parkcare_ai_service.genai.Client", return_value=invalid_client):
                bad_res = self.client.post("/api/parkcare-ai/chat", json={"message": "What is a park?"})
                self.assertEqual(bad_res.status_code, 401)
                bad_data = bad_res.get_json()
                self.assertFalse(bad_data["ok"])
                self.assertEqual(bad_data["error_category"], "Invalid API Key")
                self.assertIn("API_KEY_INVALID", bad_data["reply"])
                self.assertNotIn("dotenv-loaded-key", json.dumps(bad_data))

            # Restricted key / disabled API -> 403 with specific error_category
            restricted_client = MagicMock()
            restricted_client.__enter__.return_value = restricted_client
            restricted_client.__exit__.return_value = False
            restricted_client.models.generate_content.side_effect = genai_errors.APIError(
                403,
                {
                    "error": {
                        "code": 403,
                        "status": "PERMISSION_DENIED",
                        "message": "Requests from referer <empty> are blocked.",
                        "details": [{"reason": "API_KEY_HTTP_REFERRER_BLOCKED"}],
                    }
                },
            )
            with patch("app.services.parkcare_ai_service.genai.Client", return_value=restricted_client):
                perm_res = self.client.post("/api/parkcare-ai/chat", json={"message": "Check key restrictions"})
                self.assertEqual(perm_res.status_code, 403)
                perm_data = perm_res.get_json()
                self.assertEqual(perm_data["error_category"], "API Key Restriction or Disabled API")
                self.assertIn("API_KEY_HTTP_REFERRER_BLOCKED", perm_data["reply"])

            # Rate limit / quota exceeded -> 429
            quota_client = MagicMock()
            quota_client.__enter__.return_value = quota_client
            quota_client.__exit__.return_value = False
            quota_client.models.generate_content.side_effect = genai_errors.APIError(
                429, {"error": {"message": "Resource has been exhausted (quota)."}}
            )
            with patch("app.services.parkcare_ai_service.genai.Client", return_value=quota_client):
                quota_res = self.client.post("/api/parkcare-ai/chat", json={"message": "Why are parks important?"})
                self.assertEqual(quota_res.status_code, 429)
                self.assertEqual(quota_res.get_json()["error_category"], "Rate Limit / Quota Exceeded")
                self.assertFalse(quota_res.get_json()["ok"])

            # Network failure -> 502
            net_client = MagicMock()
            net_client.__enter__.return_value = net_client
            net_client.__exit__.return_value = False
            net_client.models.generate_content.side_effect = TimeoutError("Connection timed out")
            with patch("app.services.parkcare_ai_service.genai.Client", return_value=net_client):
                net_res = self.client.post("/api/parkcare-ai/chat", json={"message": "How do we maintain parks?"})
                self.assertEqual(net_res.status_code, 502)
                self.assertEqual(net_res.get_json()["error_category"], "Network / Timeout Error")
                self.assertFalse(net_res.get_json()["ok"])

        # Dynamic .env detection without requiring app restart
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("GOOGLE_API_KEY", None)
            live_env = Path(self.temp_dir.name) / "live.env"
            live_env.write_text("GEMINI_API_KEY=\n", encoding="utf-8")
            self.app.config["ENV_FILE_PATH"] = str(live_env)
            self.assertFalse(self.client.get("/api/parkcare-ai/status").get_json()["configured"])

            live_env.write_text("GEMINI_API_KEY=saved-live-key\n", encoding="utf-8")
            live_status = self.client.get("/api/parkcare-ai/status").get_json()
            self.assertTrue(live_status["configured"])
            self.assertEqual(live_status["provider"], "gemini")
            self.app.config.pop("ENV_FILE_PATH", None)

    def test_api_error_handling_for_openai_compatible_and_failures(self) -> None:
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-groq-key"}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("GOOGLE_API_KEY", None)

            with patch(
                "urllib.request.urlopen",
                return_value=_mock_http_json_response(
                    {"choices": [{"message": {"content": "Groq LLM answer"}}]}
                ),
            ):
                ok_res = self.client.post("/api/parkcare-ai/chat", json={"message": "Hello"})
                self.assertEqual(ok_res.status_code, 200)
                self.assertEqual(ok_res.get_json()["provider"], "groq")

            for err in (
                urllib.error.URLError("network down"),
                TimeoutError("timed out"),
                ValueError("bad json"),
            ):
                with patch("urllib.request.urlopen", side_effect=err):
                    fail_res = self.client.post("/api/parkcare-ai/chat", json={"message": "Retry"})
                    self.assertEqual(fail_res.status_code, 502)
                    fail_data = fail_res.get_json()
                    self.assertFalse(fail_data["ok"])
                    self.assertNotIn("test-groq-key", json.dumps(fail_data))


if __name__ == "__main__":
    unittest.main()
