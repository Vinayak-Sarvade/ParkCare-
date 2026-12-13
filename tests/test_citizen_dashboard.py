"""Unit and integration tests for Stage 3 Professional Citizen Dashboard."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.complaint import Complaint
from app.models.user import User
from config import Config


class CitizenDashboardTests(unittest.TestCase):
    """Verify Citizen Dashboard stats, recent complaints, empty state, responsiveness, and security."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_citizen_dashboard.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-citizen-secret"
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

    def _login(self, email: str, password: str):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def test_citizen_dashboard_after_login_and_empty_state(self) -> None:
        self._create_user("Maya Lin", "maya@example.com", "CitizenPass123", role="citizen")

        login_res = self._login("maya@example.com", "CitizenPass123")
        self.assertEqual(login_res.status_code, 302)
        self.assertTrue(login_res.headers["Location"].endswith("/citizen/dashboard"))

        res = self.client.get("/citizen/dashboard")
        self.assertEqual(res.status_code, 200)

        # Top nav, welcome message, sidebar links, quick actions, and responsive markers
        body = res.data.decode("utf-8")
        self.assertIn("Welcome, Maya Lin", body)
        self.assertIn("Total Complaints", body)
        self.assertIn("Pending Complaints", body)
        self.assertIn("In Progress Complaints", body)
        self.assertIn("Resolved Complaints", body)
        self.assertIn("Report Complaint", body)
        self.assertIn("My Complaints", body)
        self.assertIn("Track Complaint", body)
        self.assertIn("Park Map", body)
        self.assertIn("Profile", body)
        self.assertIn("Logout", body)
        self.assertIn("Report a New Complaint", body)
        self.assertIn("Track Existing Complaint", body)
        self.assertIn("View Park Map", body)

        # Empty state displayed when citizen has 0 complaints
        self.assertIn("No Complaints Submitted Yet", body)
        self.assertIn("Report Your First Complaint", body)

        # Mobile responsiveness markers
        self.assertIn('name="viewport"', body)
        self.assertIn("citizenSidebarOffcanvas", body)
        self.assertIn("d-lg-none", body)
        self.assertIn("col-12 col-sm-6 col-xl-3", body)

    def test_database_statistics_recent_complaints_and_isolation(self) -> None:
        maya_id = self._create_user("Maya Lin", "maya@example.com", "CitizenPass123", role="citizen")
        other_id = self._create_user("Leo Park", "leo@example.com", "CitizenPass123", role="citizen")

        with self.app.app_context():
            complaints = [
                Complaint(
                    tracking_code="PKC-1001",
                    user_id=maya_id,
                    park_name="Cedar Grove Park",
                    category="Broken Bench",
                    title="Damaged wooden bench near pond",
                    description="Two slats are cracked near the south pond path.",
                    priority="High",
                    status="Pending",
                ),
                Complaint(
                    tracking_code="PKC-1002",
                    user_id=maya_id,
                    park_name="Riverside Garden",
                    category="Path Lighting",
                    title="Flickering lamp post",
                    description="North gate lamp post turns off intermittently.",
                    priority="Medium",
                    status="Pending",
                ),
                Complaint(
                    tracking_code="PKC-1003",
                    user_id=maya_id,
                    park_name="Botanical Meadow",
                    category="Irrigation Leak",
                    title="Sprinkler head leaking",
                    description="Water pooling along the east walkway.",
                    priority="Urgent",
                    status="In Progress",
                    latitude=40.7851,
                    longitude=-73.9683,
                ),
                Complaint(
                    tracking_code="PKC-1004",
                    user_id=maya_id,
                    park_name="Oakwood Commons",
                    category="Litter Overflow",
                    title="Overflowing bins by playground",
                    description="Weekend picnic bins need emptying.",
                    priority="Low",
                    status="Resolved",
                ),
                Complaint(
                    tracking_code="PKC-2001",
                    user_id=other_id,
                    park_name="Secret Other Park",
                    category="Vandalism",
                    title="Private citizen B complaint",
                    description="Must never appear on Maya's dashboard.",
                    priority="High",
                    status="Pending",
                ),
            ]
            db.session.add_all(complaints)
            db.session.commit()
            other_complaint_id = complaints[-1].id
            maya_complaint_id = complaints[0].id

        self._login("maya@example.com", "CitizenPass123")
        res = self.client.get("/citizen/dashboard")
        self.assertEqual(res.status_code, 200)
        body = res.data.decode("utf-8")

        # Citizen A sees her own stats (Total=4, Pending=2, In Progress=1, Resolved=1)
        self.assertIn(">4<", body)
        self.assertIn(">2<", body)
        self.assertIn(">1<", body)
        self.assertNotIn("No Complaints Submitted Yet", body)

        # Recent complaints table shows required columns & Citizen A's items
        self.assertIn("PKC-1001", body)
        self.assertIn("Cedar Grove Park", body)
        self.assertIn("Broken Bench", body)
        self.assertIn("View Details", body)
        self.assertIn("table-responsive", body)

        # Citizen B's complaint is isolated and never shown
        self.assertNotIn("PKC-2001", body)
        self.assertNotIn("Secret Other Park", body)

        # Citizen A can view her own complaint details
        own_detail = self.client.get(f"/citizen/complaints/{maya_complaint_id}")
        self.assertEqual(own_detail.status_code, 200)
        self.assertIn(b"Damaged wooden bench near pond", own_detail.data)

        # Citizen A cannot view Citizen B's complaint details (403 Forbidden)
        other_detail = self.client.get(f"/citizen/complaints/{other_complaint_id}")
        self.assertEqual(other_detail.status_code, 403)

        # Citizen A cannot track Citizen B's complaint
        track_other = self.client.get("/citizen/track?q=PKC-2001")
        self.assertEqual(track_other.status_code, 200)
        self.assertIn(b"No Matching Complaint Found", track_other.data)

        # Citizen A can track her own complaint
        track_own = self.client.get("/citizen/track?q=PKC-1003")
        self.assertEqual(track_own.status_code, 200)
        self.assertIn(b"Sprinkler head leaking", track_own.data)

        # All remaining citizen navigation routes work
        for route in ("/citizen/complaints", "/citizen/park-map", "/citizen/profile", "/citizen/report"):
            page_res = self.client.get(route)
            self.assertEqual(page_res.status_code, 200)

    def test_citizen_routes_block_admin_worker_and_logged_out_users(self) -> None:
        self._create_user("Admin User", "admin@example.com", "AdminPass123", role="admin")
        self._create_user("Worker User", "worker@example.com", "WorkerPass123", role="worker")
        self._create_user("Citizen User", "citizen@example.com", "CitizenPass123", role="citizen")

        citizen_routes = (
            "/citizen/dashboard",
            "/citizen/complaints",
            "/citizen/track",
            "/citizen/park-map",
            "/citizen/profile",
            "/citizen/report",
        )

        # Unauthenticated requests redirect to /login
        for route in citizen_routes:
            res = self.client.get(route, follow_redirects=False)
            self.assertEqual(res.status_code, 302)
            self.assertTrue(res.headers["Location"].endswith("/login"))

        # Admin and Worker accounts get 403 on citizen-only routes
        for email, pwd in (("admin@example.com", "AdminPass123"), ("worker@example.com", "WorkerPass123")):
            self._login(email, pwd)
            for route in citizen_routes:
                res = self.client.get(route)
                self.assertEqual(res.status_code, 403)
            self.client.post("/logout")

        # Citizen logs in, views dashboard, logs out, and loses access
        self._login("citizen@example.com", "CitizenPass123")
        self.assertEqual(self.client.get("/citizen/dashboard").status_code, 200)

        logout_res = self.client.post("/logout", follow_redirects=False)
        self.assertEqual(logout_res.status_code, 302)
        self.assertTrue(logout_res.headers["Location"].endswith("/login"))

        blocked_after_logout = self.client.get("/citizen/dashboard", follow_redirects=False)
        self.assertEqual(blocked_after_logout.status_code, 302)
        self.assertTrue(blocked_after_logout.headers["Location"].endswith("/login"))


if __name__ == "__main__":
    unittest.main()
