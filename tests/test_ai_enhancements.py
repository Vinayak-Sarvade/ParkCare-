"""Unit and integration tests for Stage 8 AI Enhancements."""

import io
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.user import User
from config import Config


VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class AiEnhancementsTests(unittest.TestCase):
    """Verify all Stage 8 AI features, fallbacks, input validation, SQLite storage, and security."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_stage8.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-stage8-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(upload_path)

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def _create_user(
        self,
        full_name: str,
        email: str,
        password: str,
        role: str,
        is_available: bool = True,
    ) -> int:
        with self.app.app_context():
            user = User(full_name=full_name, email=email, role=role, is_available=is_available)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            return user.id

    def _login(self, email: str, password: str):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def _get_first_park_id(self) -> int:
        with self.app.app_context():
            return Park.query.first().id

    def test_text_classification_priority_prediction_and_description_assistant(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        self._login("maya@example.com", "Secret123")

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)

            # 1. Text classification across multiple categories
            cases = [
                ("Overflowing trash bin near gate", "Garbage is spilling onto the lawn", "Garbage Overflow"),
                ("Broken wooden bench", "Bench plank is cracked", "Damaged Benches"),
                ("Dark walkway lamp", "Two streetlights are flickering and out", "Broken Streetlights"),
                ("Burst water pipe", "Sprinkler valve is leaking heavily", "Water Leakage"),
                ("Cracked jogging pathway", "Uneven sidewalk tiles on main path", "Damaged Walking Paths"),
                ("Loose playground swing", "Swing chain damaged near slide", "Playground Equipment"),
                ("Dry grass and wilting plants", "Overgrown shrubs need garden pruning", "Dry Plants and Grass"),
            ]
            for title, desc, expected_cat in cases:
                res = self.client.post(
                    "/citizen/api/classify-text",
                    json={"title": title, "description": desc},
                )
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.get_json()["suggested_category"], expected_cat)

            # Incorrect oversized input rejected
            bad_cls = self.client.post(
                "/citizen/api/classify-text",
                json={"title": "x" * 250, "description": "short"},
            )
            self.assertEqual(bad_cls.status_code, 400)

            # 2. Priority prediction with explanation
            prio_res = self.client.post(
                "/citizen/api/suggest-priority",
                json={
                    "category": "Broken Streetlights",
                    "title": "Exposed wire on lamp post",
                    "description": "Exposed wire sparking near children walkway.",
                },
            )
            self.assertEqual(prio_res.status_code, 200)
            prio_data = prio_res.get_json()
            self.assertEqual(prio_data["suggested_priority"], "Critical")
            self.assertIn("exposed wire", prio_data["reason"].lower())

            # 3. Description Assistant
            bad_desc = self.client.post("/citizen/api/improve-description", json={"description": "hi"})
            self.assertEqual(bad_desc.status_code, 400)

            good_desc = self.client.post(
                "/citizen/api/improve-description",
                json={
                    "title": "Broken light",
                    "description": "no light nr gate pls fix",
                    "category": "Broken Streetlights",
                    "park_id": str(self._get_first_park_id()),
                },
            )
            self.assertEqual(good_desc.status_code, 200)
            improved = good_desc.get_json()["improved_description"]
            self.assertIn("Broken Streetlights", improved)
            self.assertIn("please", improved.lower())

    def test_duplicate_detection_never_deletes_and_persists_ai_fields(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")
        park_id = self._get_first_park_id()

        self._login("maya@example.com", "Secret123")

        # First complaint submitted
        self.client.post(
            "/citizen/report",
            data={
                "title": "Overflowing garbage bin by south fountain",
                "park_id": str(park_id),
                "category": "Garbage Overflow",
                "description": "Trash bin near the south fountain is overflowing onto the grass.",
                "latitude": "40.782900",
                "longitude": "-73.965400",
            },
        )

        # Duplicate check API flags nearby similar complaint
        dup_api = self.client.post(
            "/citizen/api/check-duplicates",
            json={
                "title": "Overflowing garbage bin near south fountain",
                "description": "The trash bin by the south fountain is overflowing.",
                "park_id": str(park_id),
                "latitude": "40.783000",
                "longitude": "-73.965450",
            },
        )
        self.assertEqual(dup_api.status_code, 200)
        dup_json = dup_api.get_json()
        self.assertGreaterEqual(dup_json["count"], 1)

        # Submitting similar second complaint stores warning and keeps BOTH complaints
        self.client.post(
            "/citizen/report",
            data={
                "title": "Overflowing garbage bin near south fountain",
                "park_id": str(park_id),
                "category": "Garbage Overflow",
                "description": "The trash bin by the south fountain is overflowing.",
                "latitude": "40.783000",
                "longitude": "-73.965450",
                "ai_improved_description": "1",
            },
        )

        with self.app.app_context():
            all_c = Complaint.query.order_by(Complaint.id.asc()).all()
            self.assertEqual(len(all_c), 2)
            second = all_c[1]
            self.assertIsNotNone(second.ai_suggested_category)
            self.assertIsNotNone(second.ai_priority_reason)
            self.assertIsNotNone(second.ai_duplicate_warning)
            self.assertTrue(second.ai_improved_description)
            second_id = second.id

        self.client.post("/logout")

        # Admin views AI insights & can override priority
        self._login("admin@example.com", "Secret123")
        detail = self.client.get(f"/admin/complaints/{second_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"AI Analysis", detail.data)
        self.assertIn(b"Duplicate Alert", detail.data)

        override = self.client.post(
            f"/admin/complaints/{second_id}/priority",
            data={"priority": "High"},
            follow_redirects=False,
        )
        self.assertEqual(override.status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.session.get(Complaint, second_id).priority, "High")

    def test_smart_worker_recommendation_and_admin_approval(self) -> None:
        citizen_id = self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        admin_id = self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")
        w_expert = self._create_user("Expert Worker", "expert@example.com", "Secret123", "worker", is_available=True)
        w_busy = self._create_user("Busy Worker", "busy@example.com", "Secret123", "worker", is_available=True)
        w_off = self._create_user("Off Worker", "off@example.com", "Secret123", "worker", is_available=False)
        park_id = self._get_first_park_id()

        with self.app.app_context():
            # Give Expert Worker a completed Water Leakage task and Busy Worker 2 active tasks
            past_c = Complaint(
                complaint_number="PKC-PAST-1",
                user_id=citizen_id,
                park_id=park_id,
                park_name="Emerald Grove Central Park",
                category="Water Leakage",
                title="Old pipe leak",
                description="Fixed pipe leak near path.",
                priority="High",
                status="Resolved",
            )
            busy_c1 = Complaint(
                complaint_number="PKC-BUSY-1",
                user_id=citizen_id,
                park_id=park_id,
                park_name="Emerald Grove Central Park",
                category="Damaged Benches",
                title="Busy 1",
                description="Bench issue one.",
                priority="Medium",
                status="In Progress",
            )
            busy_c2 = Complaint(
                complaint_number="PKC-BUSY-2",
                user_id=citizen_id,
                park_id=park_id,
                park_name="Emerald Grove Central Park",
                category="Damaged Benches",
                title="Busy 2",
                description="Bench issue two.",
                priority="Medium",
                status="Assigned",
            )
            target_c = Complaint(
                complaint_number="PKC-TARGET-1",
                user_id=citizen_id,
                park_id=park_id,
                park_name="Emerald Grove Central Park",
                category="Water Leakage",
                title="New sprinkler leak",
                description="Sprinkler leaking onto main walkway.",
                priority="High",
                status="Verified",
            )
            db.session.add_all([past_c, busy_c1, busy_c2, target_c])
            db.session.flush()

            db.session.add_all(
                [
                    Assignment(
                        complaint_id=past_c.id,
                        worker_id=w_expert,
                        assigned_by=admin_id,
                        assignment_status="Completed",
                    ),
                    Assignment(
                        complaint_id=busy_c1.id,
                        worker_id=w_busy,
                        assigned_by=admin_id,
                        assignment_status="In Progress",
                    ),
                    Assignment(
                        complaint_id=busy_c2.id,
                        worker_id=w_busy,
                        assigned_by=admin_id,
                        assignment_status="Assigned",
                    ),
                ]
            )
            db.session.commit()
            target_id = target_c.id

        # Non-admins blocked from recommendation API
        self._login("maya@example.com", "Secret123")
        self.assertEqual(self.client.get(f"/admin/api/complaints/{target_id}/recommend-workers").status_code, 403)
        self.client.post("/logout")

        # Admin gets ranked worker recommendations without auto-assigning
        self._login("admin@example.com", "Secret123")
        rec_res = self.client.get(f"/admin/api/complaints/{target_id}/recommend-workers")
        self.assertEqual(rec_res.status_code, 200)
        recs = rec_res.get_json()["recommendations"]
        self.assertEqual(recs[0]["worker_id"], w_expert)
        self.assertEqual(recs[-1]["worker_id"], w_off)

        with self.app.app_context():
            self.assertEqual(db.session.get(Complaint, target_id).status, "Verified")

    def test_unavailable_image_ai_fallback_and_old_chatbot_removed(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        self._login("maya@example.com", "Secret123")

        # Obsolete Stage 8 chatbot endpoint must be removed
        self.assertEqual(self.client.post("/citizen/api/chatbot", json={"message": "hi"}).status_code, 404)

        # Image API error fallback when key is configured but external API fails
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-for-error-test"}):
            with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
                img_res = self.client.post(
                    "/citizen/api/suggest-category",
                    data={"image": (io.BytesIO(VALID_PNG_BYTES), "test.png")},
                    content_type="multipart/form-data",
                )
                self.assertEqual(img_res.status_code, 200)
                payload = img_res.get_json()
                self.assertFalse(payload["available"])
                self.assertIn("unreachable", payload["message"].lower())


if __name__ == "__main__":
    unittest.main()
