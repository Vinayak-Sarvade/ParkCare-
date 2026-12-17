"""Tests for the ParkCare dark forest glassmorphism redesign and Admin Citizens view."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.user import User
from config import Config


class GlassmorphismRedesignTests(unittest.TestCase):
    """Verify consistent dark glassmorphism assets, metrics, charts, and citizens management."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_glass_ui.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            WTF_CSRF_ENABLED = False
            SECRET_KEY = "test-glass-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(upload_path)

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

    def _login(self, email: str, password: str) -> None:
        resp = self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )
        self.assertIn(resp.status_code, (200, 302))

    def _logout(self) -> None:
        self.client.post("/logout", follow_redirects=False)

    def test_all_three_dashboards_render_dark_glassmorphism_and_role_isolation(self) -> None:
        admin_id = self._create_user("Glass Admin", "gadmin@example.com", "AdminPass#123", "admin")
        worker_id = self._create_user("Glass Worker", "gworker@example.com", "WorkerPass#123", "worker")
        citizen_id = self._create_user("Glass Citizen", "gcitizen@example.com", "CitizenPass#123", "citizen")

        with self.app.app_context():
            park = Park.query.first()
            complaint = Complaint(
                complaint_number="PKC-GLS-101",
                user_id=citizen_id,
                park_id=park.id,
                park_name=park.name,
                title="Damaged pergola beam",
                category="Broken Bench",
                description="Pergola seating beam needs bolt replacement.",
                priority="High",
                status="Assigned",
            )
            db.session.add(complaint)
            db.session.flush()
            assignment = Assignment(
                complaint_id=complaint.id,
                worker_id=worker_id,
                assigned_by=admin_id,
                assignment_status="Assigned",
            )
            db.session.add(assignment)
            db.session.commit()

        # 1. Admin Dashboard & Sub-page Check
        self._login("gadmin@example.com", "AdminPass#123")
        admin_resp = self.client.get("/admin/dashboard")
        self.assertEqual(admin_resp.status_code, 200)
        admin_html = admin_resp.get_data(as_text=True)
        for token in (
            "parkcare-dashboard-body",
            "glass_dashboards.css",
            "energy_fibres.js",
            "dashboard_effects.js",
            "pc-energy-backdrop",
            "pc-dashboard-rise",
            "pc-hero-glass",
            "Total Registered Citizens",
            "dashMonthlyTrendChart",
            "dashWorkerChart",
            "data-counter=",
            'href="/admin/citizens"',
        ):
            self.assertIn(token, admin_html)

        # Sub-page inherits dark glass layout
        parks_resp = self.client.get("/admin/parks")
        self.assertEqual(parks_resp.status_code, 200)
        self.assertIn("glass_dashboards.css", parks_resp.get_data(as_text=True))
        self._logout()

        # 2. Worker Dashboard Check + Admin Leak Prevention
        self._login("gworker@example.com", "WorkerPass#123")
        worker_resp = self.client.get("/worker/dashboard")
        self.assertEqual(worker_resp.status_code, 200)
        worker_html = worker_resp.get_data(as_text=True)
        for token in (
            "parkcare-dashboard-body",
            "glass_dashboards.css",
            "energy_fibres.js",
            "dashboard_effects.js",
            "pc-energy-backdrop",
            "pc-dashboard-rise",
            "worker-task-card",
            "PKC-GLS-101",
            "data-counter=",
        ):
            self.assertIn(token, worker_html)
        self.assertNotIn("Total Registered Citizens", worker_html)

        worker_tasks_resp = self.client.get("/worker/tasks")
        self.assertEqual(worker_tasks_resp.status_code, 200)
        self.assertIn("glass_dashboards.css", worker_tasks_resp.get_data(as_text=True))
        self._logout()

        # 3. Citizen Dashboard Check + Admin Leak Prevention
        self._login("gcitizen@example.com", "CitizenPass#123")
        citizen_resp = self.client.get("/citizen/dashboard")
        self.assertEqual(citizen_resp.status_code, 200)
        citizen_html = citizen_resp.get_data(as_text=True)
        for token in (
            "parkcare-dashboard-body",
            "glass_dashboards.css",
            "energy_fibres.js",
            "dashboard_effects.js",
            "pc-energy-backdrop",
            "pc-dashboard-rise",
            "pc-hero-glass",
            "PKC-GLS-101",
            "data-counter=",
        ):
            self.assertIn(token, citizen_html)
        self.assertNotIn("Total Registered Citizens", citizen_html)

        citizen_list_resp = self.client.get("/citizen/complaints")
        self.assertEqual(citizen_list_resp.status_code, 200)
        self.assertIn("glass_dashboards.css", citizen_list_resp.get_data(as_text=True))

    def test_admin_citizens_route_rbac_and_search(self) -> None:
        self._create_user("Dir Admin", "dadmin@example.com", "AdminPass#123", "admin")
        self._create_user("Aarav Patel", "aarav@example.com", "CitizenPass#123", "citizen")
        self._create_user("Meera Nair", "meera@example.com", "CitizenPass#123", "citizen")
        self._create_user("Field Worker", "dworker@example.com", "WorkerPass#123", "worker")

        # Citizen blocked from /admin/citizens
        self._login("aarav@example.com", "CitizenPass#123")
        blocked_citizen = self.client.get("/admin/citizens")
        self.assertIn(blocked_citizen.status_code, (302, 403))
        self._logout()

        # Worker blocked from /admin/citizens
        self._login("dworker@example.com", "WorkerPass#123")
        blocked_worker = self.client.get("/admin/citizens")
        self.assertIn(blocked_worker.status_code, (302, 403))
        self._logout()

        # Admin views and filters citizens
        self._login("dadmin@example.com", "AdminPass#123")
        list_resp = self.client.get("/admin/citizens")
        self.assertEqual(list_resp.status_code, 200)
        html = list_resp.get_data(as_text=True)
        self.assertIn("Aarav Patel", html)
        self.assertIn("Meera Nair", html)

        search_resp = self.client.get("/admin/citizens?q=Aarav")
        self.assertEqual(search_resp.status_code, 200)
        search_html = search_resp.get_data(as_text=True)
        self.assertIn("Aarav Patel", search_html)
        self.assertNotIn("Meera Nair", search_html)
