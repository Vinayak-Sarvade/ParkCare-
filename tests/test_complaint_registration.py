"""Unit and integration tests for Stage 4 Smart Complaint Registration System."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.extensions import db
from app.models.complaint import COMPLAINT_CATEGORIES, Complaint
from app.models.park import Park
from app.models.user import User
from app.services.upload_service import MAX_IMAGE_SIZE_BYTES
from config import Config


# Minimal valid 1x1 PNG header + bytes for testing secure image uploads
VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class ComplaintRegistrationTests(unittest.TestCase):
    """Verify complaint form, uploads, GPS fallback, AI service, security, and DB storage."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_stage4.db"
        self.upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-stage4-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(self.upload_path)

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

    def _login(self, email: str, password: str):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def _get_first_park_id(self) -> int:
        with self.app.app_context():
            park = Park.query.first()
            self.assertIsNotNone(park)
            return park.id

    def test_valid_complaint_submission_with_image_and_dashboard_integration(self) -> None:
        citizen_id = self._create_user("Nora Patel", "nora@example.com", "CitizenPass123", role="citizen")
        park_id = self._get_first_park_id()
        self._login("nora@example.com", "CitizenPass123")

        form_res = self.client.get("/citizen/report")
        self.assertEqual(form_res.status_code, 200)
        for cat in COMPLAINT_CATEGORIES:
            self.assertIn(cat.encode("utf-8"), form_res.data)

        submit_res = self.client.post(
            "/citizen/report",
            data={
                "title": "Overflowing trash bins near main fountain",
                "park_id": str(park_id),
                "category": "Garbage Overflow",
                "description": "Three garbage bins near the central fountain are overflowing onto the path.",
                "priority": "High",
                "latitude": "40.782900",
                "longitude": "-73.965400",
                "location_note": "South edge of central fountain",
                "user_id": "99999",  # Tampered user_id must be ignored on server
                "image": (io.BytesIO(VALID_PNG_BYTES), "../../evil_name.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )

        self.assertEqual(submit_res.status_code, 302)
        self.assertIn("/citizen/complaints/", submit_res.headers["Location"])
        self.assertTrue(submit_res.headers["Location"].endswith("/success"))

        # Verify database persistence and citizen ownership
        with self.app.app_context():
            complaint = Complaint.query.first()
            self.assertIsNotNone(complaint)
            self.assertEqual(complaint.user_id, citizen_id)
            self.assertEqual(complaint.park_id, park_id)
            self.assertEqual(complaint.status, "Submitted")
            self.assertEqual(complaint.priority, "High")
            self.assertFalse(complaint.priority_verified)
            self.assertTrue(complaint.complaint_number.startswith("PKC-"))
            self.assertIsNotNone(complaint.image_filename)
            self.assertNotIn("..", complaint.image_filename)
            stored_file = self.upload_path / complaint.image_filename
            self.assertTrue(stored_file.exists())
            complaint_id = complaint.id
            complaint_number = complaint.complaint_number
            image_filename = complaint.image_filename

        # Verify success page displays complaint number and details
        success_res = self.client.get(f"/citizen/complaints/{complaint_id}/success")
        self.assertEqual(success_res.status_code, 200)
        self.assertIn(complaint_number.encode("utf-8"), success_res.data)
        self.assertIn(b"Submitted", success_res.data)

        # Verify uploaded image is served securely with nosniff header
        img_res = self.client.get(f"/citizen/uploads/{image_filename}")
        try:
            self.assertEqual(img_res.status_code, 200)
            self.assertEqual(img_res.headers.get("X-Content-Type-Options"), "nosniff")
        finally:
            img_res.close()

        # Verify complaint appears in My Complaints and Citizen Dashboard live stats
        list_res = self.client.get("/citizen/complaints")
        self.assertEqual(list_res.status_code, 200)
        self.assertIn(complaint_number.encode("utf-8"), list_res.data)

        dash_res = self.client.get("/citizen/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        self.assertIn(complaint_number.encode("utf-8"), dash_res.data)
        self.assertNotIn(b"No Complaints Submitted Yet", dash_res.data)

    def test_missing_required_fields_rejected(self) -> None:
        self._create_user("Nora Patel", "nora@example.com", "CitizenPass123", role="citizen")
        self._login("nora@example.com", "CitizenPass123")

        res = self.client.post(
            "/citizen/report",
            data={
                "title": "",
                "park_id": "",
                "category": "",
                "description": "",
            },
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn(b"Complaint title is required", res.data)
        self.assertIn(b"Please select a public park", res.data)
        self.assertIn(b"valid complaint category", res.data)
        self.assertIn(b"Detailed description is required", res.data)

        with self.app.app_context():
            self.assertEqual(Complaint.query.count(), 0)

    def test_invalid_image_formats_and_oversized_uploads_rejected(self) -> None:
        self._create_user("Nora Patel", "nora@example.com", "CitizenPass123", role="citizen")
        park_id = self._get_first_park_id()
        self._login("nora@example.com", "CitizenPass123")

        base_payload = {
            "title": "Broken park light near west trail",
            "park_id": str(park_id),
            "category": "Broken Streetlights",
            "description": "Lamp post number 4 is dark and the glass cover is cracked.",
        }

        # Disallowed extension
        bad_ext = self.client.post(
            "/citizen/report",
            data={**base_payload, "image": (io.BytesIO(b"#!/bin/sh\necho pwn"), "script.sh")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_ext.status_code, 400)
        self.assertIn(b"Unsupported image format", bad_ext.data)

        # Spoofed extension (.jpg containing plain HTML/script instead of JPEG bytes)
        spoofed = self.client.post(
            "/citizen/report",
            data={**base_payload, "image": (io.BytesIO(b"<script>alert(1)</script>"), "fake.jpg")},
            content_type="multipart/form-data",
        )
        self.assertEqual(spoofed.status_code, 400)
        self.assertIn(b"not a valid JPG, PNG, or WEBP image", spoofed.data)

        # Oversized image (> 5 MB)
        oversized_bytes = VALID_PNG_BYTES + (b"\x00" * (MAX_IMAGE_SIZE_BYTES + 128))
        too_large = self.client.post(
            "/citizen/report",
            data={**base_payload, "image": (io.BytesIO(oversized_bytes), "huge.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(too_large.status_code, 400)
        self.assertIn(b"maximum allowed size", too_large.data)

        self.assertEqual(list(self.upload_path.glob("*")), [])
        with self.app.app_context():
            self.assertEqual(Complaint.query.count(), 0)

    def test_gps_permission_denied_fallback_allows_submission(self) -> None:
        self._create_user("Nora Patel", "nora@example.com", "CitizenPass123", role="citizen")
        park_id = self._get_first_park_id()
        self._login("nora@example.com", "CitizenPass123")

        # Empty latitude & longitude (GPS denied) + manual location note succeeds cleanly
        res = self.client.post(
            "/citizen/report",
            data={
                "title": "Damaged wooden bench by oak tree",
                "park_id": str(park_id),
                "category": "Damaged Benches",
                "description": "Bench seat is loose and splintered near the north oak grove.",
                "latitude": "",
                "longitude": "",
                "location_note": "Next to North Oak Grove sign",
            },
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 302)

        with self.app.app_context():
            saved = Complaint.query.first()
            self.assertIsNotNone(saved)
            self.assertIsNone(saved.latitude)
            self.assertIsNone(saved.longitude)
            self.assertEqual(saved.location_note, "Next to North Oak Grove sign")

    def test_duplicate_complaint_numbers_never_persist_and_retry_succeeds(self) -> None:
        self._create_user("Nora Patel", "nora@example.com", "CitizenPass123", role="citizen")
        park_id = self._get_first_park_id()
        self._login("nora@example.com", "CitizenPass123")

        # First submission gets a deterministic complaint number via patch
        with patch(
            "app.routes.citizen.generate_unique_complaint_number",
            side_effect=["PKC-DUP-0001", "PKC-DUP-0001", "PKC-DUP-0002"],
        ):
            res1 = self.client.post(
                "/citizen/report",
                data={
                    "title": "Dry grass near east entrance",
                    "park_id": str(park_id),
                    "category": "Dry Plants and Grass",
                    "description": "Large dry grass patch near the east gate needs watering.",
                },
                follow_redirects=False,
            )
            self.assertEqual(res1.status_code, 302)

            # Second submission initially hits duplicate PKC-DUP-0001, rolls back, and retries with PKC-DUP-0002
            res2 = self.client.post(
                "/citizen/report",
                data={
                    "title": "Cracked walking path tiles",
                    "park_id": str(park_id),
                    "category": "Damaged Walking Paths",
                    "description": "Several paving stones are raised along the main jogging loop.",
                },
                follow_redirects=False,
            )
            self.assertEqual(res2.status_code, 302)

        with self.app.app_context():
            numbers = sorted(c.complaint_number for c in Complaint.query.all())
            self.assertEqual(numbers, ["PKC-DUP-0001", "PKC-DUP-0002"])

    def test_ai_service_honesty_and_authorization_boundaries(self) -> None:
        self._create_user("Citizen One", "c1@example.com", "CitizenPass123", role="citizen")
        self._create_user("Citizen Two", "c2@example.com", "CitizenPass123", role="citizen")
        self._create_user("Admin User", "admin@example.com", "AdminPass123", role="admin")
        park_id = self._get_first_park_id()

        # Citizen One submits a complaint with an image
        self._login("c1@example.com", "CitizenPass123")

        # Without AI API key configured, AI service honestly reports unavailable
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)
            ai_res = self.client.post(
                "/citizen/api/suggest-category",
                data={"image": (io.BytesIO(VALID_PNG_BYTES), "photo.png")},
                content_type="multipart/form-data",
            )
            self.assertEqual(ai_res.status_code, 200)
            payload = ai_res.get_json()
            self.assertFalse(payload["available"])
            self.assertIsNone(payload["suggested_category"])

        self.client.post(
            "/citizen/report",
            data={
                "title": "Water leak at drinking fountain",
                "park_id": str(park_id),
                "category": "Water Leakage",
                "description": "Constant water leak pooling around the drinking fountain base.",
                "image": (io.BytesIO(VALID_PNG_BYTES), "leak.png"),
            },
            content_type="multipart/form-data",
        )
        with self.app.app_context():
            c1_complaint = Complaint.query.first()
            c1_id = c1_complaint.id
            c1_img = c1_complaint.image_filename

        self.client.post("/logout")

        # Citizen Two cannot view Citizen One's success page or uploaded image
        self._login("c2@example.com", "CitizenPass123")
        self.assertEqual(self.client.get(f"/citizen/complaints/{c1_id}/success").status_code, 403)
        self.assertEqual(self.client.get(f"/citizen/uploads/{c1_img}").status_code, 403)
        self.client.post("/logout")

        # Admin cannot submit a citizen complaint
        self._login("admin@example.com", "AdminPass123")
        self.assertEqual(self.client.get("/citizen/report").status_code, 403)
        self.assertEqual(
            self.client.post(
                "/citizen/report",
                data={
                    "title": "Admin trying citizen submit",
                    "park_id": str(park_id),
                    "category": "Garbage Overflow",
                    "description": "Should be blocked by citizen role guard.",
                },
            ).status_code,
            403,
        )

    def test_csrf_protection_blocks_missing_token_when_enabled(self) -> None:
        self.app.config["CSRF_ENABLED"] = True
        self._create_user("Nora Patel", "nora@example.com", "CitizenPass123", role="citizen")
        res = self.client.post(
            "/login",
            data={"email": "nora@example.com", "password": "CitizenPass123"},
        )
        self.assertEqual(res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
