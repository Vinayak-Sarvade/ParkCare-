"""Tests for the upgraded GIS-style Admin Dashboard, metrics, maps, reports, and API."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.user import User
from config import Config


class AdminGisDashboardTests(unittest.TestCase):
    """Verify GIS Admin Dashboard KPIs, SLA, Cleanliness Index, analytics API, CSV export, and RBAC."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_admin_gis.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-gis-secret"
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

    def _login(self, email: str, password: str):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def test_gis_routes_protected_and_render_with_real_kpis(self) -> None:
        citizen_id = self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        worker_id = self._create_user("Sam Worker", "sam@example.com", "Secret123", "worker")
        self._create_user("Ada Admin", "ada@example.com", "Secret123", "admin")

        with self.app.app_context():
            parks = Park.query.order_by(Park.id.asc()).all()
            park_a, park_b = parks[0], parks[1]
            db.session.add_all(
                [
                    Complaint(
                        complaint_number="PKC-GIS-001",
                        user_id=citizen_id,
                        park_id=park_a.id,
                        park_name=park_a.name,
                        category="Broken Streetlights",
                        title="Dark path near entrance",
                        description="Streetlight out near main gate.",
                        priority="Critical",
                        status="Submitted",
                        latitude=park_a.latitude,
                        longitude=park_a.longitude,
                    ),
                    Complaint(
                        complaint_number="PKC-GIS-002",
                        user_id=citizen_id,
                        park_id=park_b.id,
                        park_name=park_b.name,
                        category="Garbage Overflow",
                        title="Full bins by lake",
                        description="Bins need emptying urgently.",
                        priority="Medium",
                        status="Resolved",
                        latitude=park_b.latitude,
                        longitude=park_b.longitude,
                    ),
                ]
            )
            db.session.commit()

        gis_routes = (
            "/admin/dashboard",
            "/admin/monitoring",
            "/admin/parks",
            "/admin/reports",
            "/admin/reports/export",
            "/admin/notifications",
            "/admin/settings",
            "/admin/api/analytics",
        )

        # Citizen & Worker blocked with 403
        for email in ("maya@example.com", "sam@example.com"):
            self._login(email, "Secret123")
            for route in gis_routes:
                self.assertEqual(self.client.get(route).status_code, 403)
            self.client.post("/logout")

        # Admin gets 200 across all GIS views
        self._login("ada@example.com", "Secret123")
        dash = self.client.get("/admin/dashboard")
        self.assertEqual(dash.status_code, 200)
        body = dash.data.decode("utf-8")

        # Verify royal-blue GIS sidebar, Font Awesome icons, KPIs, and Service Level (1/2 = 50.0%)
        self.assertIn("admin-gis-sidebar", body)
        self.assertIn("font-awesome", body)
        self.assertIn("50.0%", body)
        self.assertIn("Total Parks", body)
        self.assertIn("Active Workers", body)
        self.assertIn("Rejected Complaints", body)
        self.assertIn("Park Cleanliness Index", body)
        self.assertIn("PKC-GIS-001", body)
        self.assertIn("PKC-GIS-002", body)
        self.assertGreater(worker_id, 0)

        for route in (
            "/admin/monitoring",
            "/admin/parks",
            "/admin/reports",
            "/admin/notifications",
            "/admin/settings",
        ):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200)

        # Verify Park Cleanliness Index on /admin/parks (park_a has 1 open critical -> 100 - 12 - 8 = 80)
        parks_res = self.client.get("/admin/parks")
        self.assertIn(b"Index: 80/100", parks_res.data)
        self.assertIn(b"Index: 100/100", parks_res.data)

        # Verify CSV export
        csv_res = self.client.get("/admin/reports/export?status=Resolved")
        self.assertEqual(csv_res.status_code, 200)
        self.assertEqual(csv_res.mimetype, "text/csv")
        self.assertIn(b"PKC-GIS-002", csv_res.data)
        self.assertNotIn(b"PKC-GIS-001", csv_res.data)

        # Verify Analytics JSON API with granularity
        for gran in ("daily", "weekly", "monthly"):
            api_res = self.client.get(f"/admin/api/analytics?granularity={gran}")
            self.assertEqual(api_res.status_code, 200)
            data = api_res.get_json()
            self.assertEqual(data["summary"]["total"], 2)
            self.assertEqual(data["summary"]["resolved"], 1)
            self.assertEqual(data["summary"]["resolution_rate"], 50.0)
            self.assertEqual(data["chart_data"]["trend"]["granularity"], gran)


if __name__ == "__main__":
    unittest.main()
