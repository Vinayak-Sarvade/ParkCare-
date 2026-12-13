"""Unit and integration tests for Stage 6 Worker Dashboard and Admin-Worker lifecycle."""

import io
import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.status_history import StatusHistory
from app.models.user import User
from config import Config


VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class WorkerDashboardTests(unittest.TestCase):
    """Verify Worker overview, task execution, completion uploads, isolation, and Admin sync."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_stage6.db"
        self.upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-stage6-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(self.upload_path)

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def _create_user(self, full_name: str, email: str, password: str, role: str) -> int:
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

    def _setup_assigned_complaint(self, worker_id: int) -> tuple[int, str, str]:
        with self.app.app_context():
            park = Park.query.first()
            park_id = park.id

        self._login("citizen@example.com", "Secret123")
        self.client.post(
            "/citizen/report",
            data={
                "title": "Broken wooden bench near oak path",
                "park_id": str(park_id),
                "category": "Damaged Benches",
                "description": "Bench plank is split and unsafe for park visitors.",
                "priority": "High",
                "latitude": "40.782900",
                "longitude": "-73.965400",
                "image": (io.BytesIO(VALID_PNG_BYTES), "broken_bench.png"),
            },
            content_type="multipart/form-data",
        )
        self.client.post("/logout")

        with self.app.app_context():
            complaint = Complaint.query.order_by(Complaint.id.desc()).first()
            complaint_id = complaint.id
            complaint_number = complaint.complaint_number
            citizen_img = complaint.image_filename

        self._login("admin@example.com", "Secret123")
        self.client.post(f"/admin/complaints/{complaint_id}/verify", data={"priority": "High"})
        self.client.post(
            f"/admin/complaints/{complaint_id}/assign",
            data={"worker_id": str(worker_id), "notes": "Replace cracked oak slats"},
        )
        self.client.post("/logout")
        return complaint_id, complaint_number, citizen_img

    def test_worker_end_to_end_workflow_and_admin_sync(self) -> None:
        self._create_user("Sam Citizen", "citizen@example.com", "Secret123", "citizen")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")
        w1_id = self._create_user("Maya Worker", "w1@example.com", "Secret123", "worker")

        complaint_id, complaint_number, citizen_img = self._setup_assigned_complaint(w1_id)

        # Worker logs in and sees dashboard overview & all required fields
        login_res = self._login("w1@example.com", "Secret123")
        self.assertEqual(login_res.status_code, 302)
        self.assertTrue(login_res.headers["Location"].endswith("/worker/dashboard"))

        dash = self.client.get("/worker/dashboard")
        self.assertEqual(dash.status_code, 200)
        body = dash.data.decode("utf-8")
        self.assertIn("Total Assigned", body)
        self.assertIn("Pending Complaints", body)
        self.assertIn("In Progress", body)
        self.assertIn("Completed", body)
        self.assertIn(complaint_number, body)
        self.assertIn("Broken wooden bench near oak path", body)
        self.assertIn("Damaged Benches", body)
        self.assertIn("40.782900, -73.965400", body)
        self.assertIn("View Details", body)
        self.assertIn("Accept Task", body)
        self.assertIn("Start Work", body)

        # Worker can view complaint details and citizen-uploaded image
        detail = self.client.get(f"/worker/complaints/{complaint_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Replace cracked oak slats", detail.data)

        img_res = self.client.get(f"/worker/uploads/{citizen_img}")
        try:
            self.assertEqual(img_res.status_code, 200)
            self.assertEqual(img_res.headers.get("X-Content-Type-Options"), "nosniff")
        finally:
            img_res.close()

        # Worker cannot mark resolved before starting work
        early_resolve = self.client.post(
            f"/worker/complaints/{complaint_id}/resolve",
            data={"completion_notes": "Tried resolving too early"},
        )
        self.assertEqual(early_resolve.status_code, 400)

        # Worker accepts task
        accept_res = self.client.post(f"/worker/complaints/{complaint_id}/accept", follow_redirects=False)
        self.assertEqual(accept_res.status_code, 302)
        with self.app.app_context():
            assignment = Assignment.query.filter_by(complaint_id=complaint_id, worker_id=w1_id).first()
            self.assertEqual(assignment.assignment_status, "Accepted")

        # Worker starts work -> Complaint becomes In Progress
        start_res = self.client.post(f"/worker/complaints/{complaint_id}/start", follow_redirects=False)
        self.assertEqual(start_res.status_code, 302)
        with self.app.app_context():
            c = db.session.get(Complaint, complaint_id)
            assignment = Assignment.query.filter_by(complaint_id=complaint_id, worker_id=w1_id).first()
            self.assertEqual(c.status, "In Progress")
            self.assertEqual(assignment.assignment_status, "In Progress")

        # Invalid completion notes or invalid image rejected without changing status
        bad_notes = self.client.post(
            f"/worker/complaints/{complaint_id}/resolve",
            data={"completion_notes": "ok"},
        )
        self.assertEqual(bad_notes.status_code, 400)

        bad_img = self.client.post(
            f"/worker/complaints/{complaint_id}/resolve",
            data={
                "completion_notes": "Replaced damaged wooden bench slats cleanly.",
                "completion_image": (io.BytesIO(b"not an image"), "fake.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_img.status_code, 400)

        # Valid resolution with completion notes & completion photo
        resolve_res = self.client.post(
            f"/worker/complaints/{complaint_id}/resolve",
            data={
                "completion_notes": "Replaced broken oak planks and tightened bolts.",
                "completion_image": (io.BytesIO(VALID_PNG_BYTES), "repaired_bench.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(resolve_res.status_code, 302)

        with self.app.app_context():
            c = db.session.get(Complaint, complaint_id)
            assignment = Assignment.query.filter_by(complaint_id=complaint_id, worker_id=w1_id).first()
            self.assertEqual(c.status, "Resolved")
            self.assertEqual(assignment.assignment_status, "Completed")
            self.assertEqual(assignment.completion_notes, "Replaced broken oak planks and tightened bolts.")
            self.assertIsNotNone(assignment.completion_image_filename)
            completion_img = assignment.completion_image_filename
            self.assertTrue((self.upload_path / completion_img).exists())

            hist = [h.new_status for h in StatusHistory.query.filter_by(complaint_id=complaint_id).all()]
            self.assertIn("In Progress", hist)
            self.assertIn("Resolved", hist)

        # Completed Tasks page displays work history
        completed_page = self.client.get("/worker/completed")
        self.assertEqual(completed_page.status_code, 200)
        self.assertIn(b"Replaced broken oak planks", completed_page.data)
        self.client.post("/logout")

        # Admin Dashboard reflects Resolved status & displays worker completion proof
        self._login("admin@example.com", "Secret123")
        admin_detail = self.client.get(f"/admin/complaints/{complaint_id}")
        self.assertEqual(admin_detail.status_code, 200)
        self.assertIn(b"Replaced broken oak planks and tightened bolts.", admin_detail.data)
        self.assertIn(b"Worker Resolution", admin_detail.data)

        admin_img = self.client.get(f"/admin/uploads/{completion_img}")
        try:
            self.assertEqual(admin_img.status_code, 200)
        finally:
            admin_img.close()

    def test_worker_strict_isolation_and_reassignment_access(self) -> None:
        self._create_user("Sam Citizen", "citizen@example.com", "Secret123", "citizen")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")
        w1_id = self._create_user("Worker One", "w1@example.com", "Secret123", "worker")
        w2_id = self._create_user("Worker Two", "w2@example.com", "Secret123", "worker")

        complaint_id, _, citizen_img = self._setup_assigned_complaint(w1_id)

        # Citizen & Admin cannot access worker routes
        for email in ("citizen@example.com", "admin@example.com"):
            self._login(email, "Secret123")
            self.assertEqual(self.client.get("/worker/dashboard").status_code, 403)
            self.assertEqual(self.client.get(f"/worker/complaints/{complaint_id}").status_code, 403)
            self.client.post("/logout")

        # Worker Two cannot access Worker One's assigned complaint or photo
        self._login("w2@example.com", "Secret123")
        self.assertEqual(self.client.get(f"/worker/complaints/{complaint_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/worker/uploads/{citizen_img}").status_code, 403)
        self.assertEqual(self.client.post(f"/worker/complaints/{complaint_id}/accept").status_code, 403)
        self.assertEqual(self.client.post(f"/worker/complaints/{complaint_id}/start").status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/worker/complaints/{complaint_id}/resolve",
                data={"completion_notes": "Unauthorized resolve attempt"},
            ).status_code,
            403,
        )
        self.client.post("/logout")

        # Admin reassigns from Worker One to Worker Two
        self._login("admin@example.com", "Secret123")
        self.client.post(f"/admin/complaints/{complaint_id}/assign", data={"worker_id": str(w2_id)})
        self.client.post("/logout")

        # Worker One loses access; Worker Two gains access
        self._login("w1@example.com", "Secret123")
        self.assertEqual(self.client.get(f"/worker/complaints/{complaint_id}").status_code, 403)
        self.client.post("/logout")

        self._login("w2@example.com", "Secret123")
        self.assertEqual(self.client.get(f"/worker/complaints/{complaint_id}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
