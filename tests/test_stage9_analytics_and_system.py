"""Stage 9 tests for Advanced Analytics, CSV/print reports, zero-duplicate accuracy, and end-to-end E2E lifecycle."""

import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.user import User
from app.services.complaint_workflow import (
    assign_complaint_to_worker,
    transition_complaint_status,
    verify_complaint,
)
from config import Config


PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class Stage9AnalyticsAndSystemTests(unittest.TestCase):
    """Verify Stage 9 SQLite analytics, filters, CSV exports, deduplication, and full E2E workflow."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_stage9.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-stage9-secret"
            GEMINI_API_KEY = None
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
        return self.client.post("/login", data={"email": email, "password": password}, follow_redirects=False)

    def test_empty_dataset_analytics_and_rbac(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        self._create_user("Sam Worker", "sam@example.com", "Secret123", "worker")
        self._create_user("Ada Admin", "ada@example.com", "Secret123", "admin")

        for email in ("maya@example.com", "sam@example.com"):
            self._login(email, "Secret123")
            for url in ("/admin/analytics", "/admin/api/analytics", "/admin/analytics/export"):
                self.assertEqual(self.client.get(url).status_code, 403)
            self.client.post("/logout")

        self._login("ada@example.com", "Secret123")
        res = self.client.get("/admin/analytics")
        self.assertEqual(res.status_code, 200)
        html = res.data.decode("utf-8")
        self.assertIn("How Calculated Scores", html)
        self.assertIn("No complaints match the current filter selection.", html)

        api_res = self.client.get("/admin/api/analytics")
        self.assertEqual(api_res.status_code, 200)
        data = api_res.get_json()
        self.assertEqual(data["summary"]["total"], 0)
        self.assertEqual(data["summary"]["resolution_rate"], 0.0)
        self.assertEqual(data["summary"]["avg_resolution_hours"], 0.0)

    def test_stage9_analytics_filters_deduplication_resolution_time_and_exports(self) -> None:
        cit_id = self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        w1_id = self._create_user("Alex Worker", "alex@example.com", "Secret123", "worker")
        w2_id = self._create_user("Bina Worker", "bina@example.com", "Secret123", "worker")
        admin_id = self._create_user("Ada Admin", "ada@example.com", "Secret123", "admin")

        with self.app.app_context():
            parks = Park.query.order_by(Park.id.asc()).all()
            park_a, park_b = parks[0], parks[1]
            now = datetime.now(timezone.utc)
            older = now - timedelta(days=45)

            c1 = Complaint(
                complaint_number="PKC-S9-001",
                user_id=cit_id,
                park_id=park_a.id,
                park_name=park_a.name,
                category="Garbage Overflow",
                title="Bins overflowing",
                description="Need collection immediately.",
                priority="Low",
                status="Submitted",
                created_at=older,
                updated_at=older,
            )
            c2 = Complaint(
                complaint_number="PKC-S9-002",
                user_id=cit_id,
                park_id=park_a.id,
                park_name=park_a.name,
                category="Broken Streetlights",
                title="Pathway lamp dark",
                description="Lamp post out near lake.",
                priority="Critical",
                status="Submitted",
                created_at=now - timedelta(hours=10),
                updated_at=now - timedelta(hours=10),
            )
            c3 = Complaint(
                complaint_number="PKC-S9-003",
                user_id=cit_id,
                park_id=park_b.id,
                park_name=park_b.name,
                category="Water Leakage",
                title="Fountain leaking",
                description="Water pooling on walkway.",
                priority="High",
                status="Submitted",
                created_at=now - timedelta(hours=5),
                updated_at=now - timedelta(hours=5),
            )
            c4 = Complaint(
                complaint_number="PKC-S9-004",
                user_id=cit_id,
                park_id=park_b.id,
                park_name=park_b.name,
                category="Damaged Benches",
                title="Bench splintered",
                description="Duplicate report of bench.",
                priority="Medium",
                status="Rejected",
                rejection_reason="Duplicate of existing maintenance order.",
                created_at=now - timedelta(hours=2),
                updated_at=now - timedelta(hours=1),
            )
            db.session.add_all([c1, c2, c3, c4])
            db.session.commit()

            # Verify c2 -> assign to Alex -> reassign to Bina -> Bina resolves in 6 hours
            admin_user = db.session.get(User, admin_id)
            worker1 = db.session.get(User, w1_id)
            worker2 = db.session.get(User, w2_id)
            verify_complaint(c2, admin_user)
            assign_complaint_to_worker(c2, worker1, admin_user)
            assign_complaint_to_worker(c2, worker2, admin_user)
            transition_complaint_status(c2, admin_user, "In Progress")
            transition_complaint_status(c2, admin_user, "Resolved")

            bina_task = Assignment.query.filter_by(complaint_id=c2.id, worker_id=w2_id).first()
            bina_task.started_at = now - timedelta(hours=6)
            bina_task.completed_at = now
            db.session.commit()

            # Verify c3 -> assign to Alex (In Progress)
            verify_complaint(c3, admin_user)
            assign_complaint_to_worker(c3, worker1, admin_user)
            transition_complaint_status(c3, admin_user, "In Progress")
            db.session.commit()

            park_a_id = park_a.id

        self._login("ada@example.com", "Secret123")
        api_all = self.client.get("/admin/api/analytics").get_json()
        summary = api_all["summary"]
        charts = api_all["chart_data"]

        # Totals & exact zero-duplication worker tallies
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["pending"], 1)  # c1 Submitted
        self.assertEqual(summary["in_progress"], 1)  # c3 In Progress
        self.assertEqual(summary["resolved"], 1)  # c2 Resolved
        self.assertEqual(summary["rejected"], 1)  # c4 Rejected
        self.assertEqual(summary["priority_low"], 1)
        self.assertEqual(summary["priority_medium"], 1)
        self.assertEqual(summary["priority_high"], 1)
        self.assertEqual(summary["priority_urgent"], 1)
        self.assertEqual(summary["total_workers"], 2)
        self.assertEqual(summary["active_workers"], 2)
        # Reassigned task on Alex must NOT double-count as completed!
        self.assertEqual(summary["worker_completed_tasks"], 1)
        self.assertEqual(summary["worker_pending_tasks"], 1)
        self.assertGreaterEqual(summary["avg_resolution_hours"], 9.5)

        # Charts populated accurately
        self.assertGreaterEqual(len(charts["monthly_trend"]["labels"]), 2)
        self.assertGreaterEqual(len(charts["weekly_trend"]["labels"]), 2)
        self.assertEqual(charts["workers"]["labels"], ["Alex Worker", "Bina Worker"])
        self.assertEqual(charts["workers"]["active_counts"], [1, 0])
        self.assertEqual(charts["workers"]["completed_counts"], [0, 1])

        # Park & category filters isolate exact rows
        filtered = self.client.get(
            f"/admin/api/analytics?park_id={park_a_id}&category=Broken+Streetlights"
        ).get_json()
        self.assertEqual(filtered["summary"]["total"], 1)
        self.assertEqual(filtered["summary"]["resolved"], 1)

        # Month & Year filter isolates older month cleanly
        older_month_res = self.client.get(
            f"/admin/api/analytics?month={older.month}&year={older.year}"
        ).get_json()
        self.assertEqual(older_month_res["summary"]["total"], 1)

        # CSV export endpoints (analytics + reports)
        csv_analytics = self.client.get("/admin/analytics/export")
        self.assertEqual(csv_analytics.status_code, 200)
        self.assertIn("text/csv", csv_analytics.content_type)
        analytics_csv_text = csv_analytics.data.decode("utf-8")
        self.assertIn("PARK PERFORMANCE", analytics_csv_text)
        self.assertIn("WORKER PERFORMANCE", analytics_csv_text)
        self.assertIn("Bina Worker", analytics_csv_text)

        csv_reports = self.client.get("/admin/reports/export?priority=Critical")
        self.assertEqual(csv_reports.status_code, 200)
        report_csv_text = csv_reports.data.decode("utf-8")
        self.assertIn("PKC-S9-002", report_csv_text)
        self.assertNotIn("PKC-S9-001", report_csv_text)

    def test_end_to_end_citizen_admin_worker_lifecycle_updates_analytics(self) -> None:
        admin_id = self._create_user("Ada Admin", "ada@example.com", "Secret123", "admin")
        worker_id = self._create_user("Sam Worker", "sam@example.com", "Secret123", "worker")

        # 1. Citizen registration & login
        reg_res = self.client.post(
            "/register",
            data={
                "full_name": "E2E Citizen",
                "email": "e2e@example.com",
                "password": "Password123",
                "confirm_password": "Password123",
                "role": "citizen",
            },
            follow_redirects=True,
        )
        self.assertEqual(reg_res.status_code, 200)
        self.assertEqual(self._login("e2e@example.com", "Password123").status_code, 302)

        with self.app.app_context():
            park = Park.query.first()
            park_id = park.id

        # 2. Citizen submits complaint with image + GPS
        sub_res = self.client.post(
            "/citizen/report",
            data={
                "title": "Broken swing chain",
                "park_id": str(park_id),
                "category": "Playground Equipment",
                "description": "One swing chain snapped near the children sandpit.",
                "latitude": "40.7812",
                "longitude": "-73.9665",
                "priority": "High",
                "photo": (io.BytesIO(PNG_BYTES), "swing.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(sub_res.status_code, 200)

        with self.app.app_context():
            comp = Complaint.query.filter_by(title="Broken swing chain").first()
            self.assertIsNotNone(comp)
            comp_id = comp.id
            comp_num = comp.complaint_number

        self.client.post("/logout")

        # 3. Admin verifies and assigns worker
        self._login("ada@example.com", "Secret123")
        self.assertEqual(self.client.post(f"/admin/complaints/{comp_id}/verify").status_code, 302)
        self.assertEqual(
            self.client.post(
                f"/admin/complaints/{comp_id}/assign",
                data={"worker_id": str(worker_id), "notes": "Replace chain safely"},
            ).status_code,
            302,
        )
        self.client.post("/logout")

        # 4. Worker accepts, starts, uploads completion photo, and resolves
        self._login("sam@example.com", "Secret123")
        self.assertEqual(self.client.post(f"/worker/complaints/{comp_id}/accept").status_code, 302)
        self.assertEqual(self.client.post(f"/worker/complaints/{comp_id}/start").status_code, 302)
        resolve_res = self.client.post(
            f"/worker/complaints/{comp_id}/resolve",
            data={
                "completion_notes": "Installed heavy-duty galvanized swing chain.",
                "completion_image": (io.BytesIO(PNG_BYTES), "fixed.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(resolve_res.status_code, 200)
        self.client.post("/logout")

        # 5. Citizen tracks resolved complaint
        self._login("e2e@example.com", "Password123")
        track_res = self.client.get(f"/citizen/track?q={comp_num}")
        self.assertEqual(track_res.status_code, 200)
        self.assertIn("Resolved", track_res.data.decode("utf-8"))
        self.client.post("/logout")

        # 6. Admin analytics reflects resolved record cleanly
        self._login("ada@example.com", "Secret123")
        stats = self.client.get("/admin/api/analytics").get_json()["summary"]
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["resolved"], 1)
        self.assertEqual(stats["resolution_rate"], 100.0)

    def test_all_primary_routes_render_responsive_pages_without_500_errors(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        self._create_user("Sam Worker", "sam@example.com", "Secret123", "worker")
        self._create_user("Ada Admin", "ada@example.com", "Secret123", "admin")

        public_routes = ("/", "/login", "/register", "/parkcare-ai")
        for url in public_routes:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Public route failed: {url}")
            self.assertIn(b'name="viewport"', res.data)

        self._login("maya@example.com", "Secret123")
        for url in ("/citizen/dashboard", "/citizen/report", "/citizen/complaints", "/citizen/track", "/citizen/park-map", "/citizen/profile"):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Citizen route failed: {url}")
            self.assertIn(b'name="viewport"', res.data)
        self.client.post("/logout")

        self._login("sam@example.com", "Secret123")
        for url in ("/worker/dashboard", "/worker/tasks", "/worker/completed", "/worker/map", "/worker/notifications", "/worker/profile"):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Worker route failed: {url}")
            self.assertIn(b'name="viewport"', res.data)
        self.client.post("/logout")

        self._login("ada@example.com", "Secret123")
        for url in (
            "/admin/dashboard",
            "/admin/monitoring",
            "/admin/complaints",
            "/admin/map",
            "/admin/parks",
            "/admin/workers",
            "/admin/reports",
            "/admin/analytics",
            "/admin/notifications",
            "/admin/settings",
        ):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Admin route failed: {url}")
            self.assertIn(b'name="viewport"', res.data)


if __name__ == "__main__":
    unittest.main()
