"""Unit and integration tests for Stage 5 Admin Dashboard and Complaint Management."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.assignment import Assignment
from app.models.complaint import Complaint
from app.models.notification import Notification
from app.models.park import Park
from app.models.status_history import StatusHistory
from app.models.user import User
from config import Config


class AdminManagementTests(unittest.TestCase):
    """Verify Admin dashboard, triage, worker assignment, lifecycle history, analytics, and security."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_stage5.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-stage5-secret"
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

    def _submit_citizen_complaint(
        self,
        title: str = "Broken streetlight near south lawn",
        category: str = "Broken Streetlights",
        priority: str = "Critical",
    ) -> int:
        with self.app.app_context():
            park = Park.query.first()
            park_id = park.id

        res = self.client.post(
            "/citizen/report",
            data={
                "title": title,
                "park_id": str(park_id),
                "category": category,
                "description": "Lamp post is dark and glass shade is cracked near walkway.",
                "priority": priority,
            },
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 302)
        with self.app.app_context():
            return Complaint.query.order_by(Complaint.id.desc()).first().id

    def test_admin_authentication_and_unauthorized_access_restrictions(self) -> None:
        citizen_id = self._create_user("Sam Citizen", "citizen@example.com", "Secret123", "citizen")
        worker_id = self._create_user("Wes Worker", "worker@example.com", "Secret123", "worker")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")

        self._login("citizen@example.com", "Secret123")
        complaint_id = self._submit_citizen_complaint()
        self.client.post("/logout")

        admin_get_routes = (
            "/admin/dashboard",
            "/admin/complaints",
            f"/admin/complaints/{complaint_id}",
            "/admin/workers",
            f"/admin/workers/{worker_id}",
            "/admin/analytics",
        )
        admin_post_routes = (
            f"/admin/complaints/{complaint_id}/verify",
            f"/admin/complaints/{complaint_id}/reject",
            f"/admin/complaints/{complaint_id}/priority",
            f"/admin/complaints/{complaint_id}/assign",
            f"/admin/complaints/{complaint_id}/status",
        )

        # Unauthenticated requests redirect to /login
        for route in admin_get_routes:
            res = self.client.get(route, follow_redirects=False)
            self.assertEqual(res.status_code, 302)
            self.assertTrue(res.headers["Location"].endswith("/login"))

        # Citizen and Worker receive 403 on all admin GET and POST routes
        for email in ("citizen@example.com", "worker@example.com"):
            self._login(email, "Secret123")
            for route in admin_get_routes:
                self.assertEqual(self.client.get(route).status_code, 403)
            for route in admin_post_routes:
                self.assertEqual(self.client.post(route, data={}).status_code, 403)
            self.client.post("/logout")

        # Admin authenticates and reaches dashboard
        login_res = self._login("admin@example.com", "Secret123")
        self.assertEqual(login_res.status_code, 302)
        self.assertTrue(login_res.headers["Location"].endswith("/admin/dashboard"))

        dash_res = self.client.get("/admin/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        self.assertIn(b"Admin Dashboard", dash_res.data)
        self.assertNotIn(b"password_hash", dash_res.data)
        self.assertGreater(citizen_id, 0)

    def test_verification_assignment_reassignment_lifecycle_and_history(self) -> None:
        citizen_id = self._create_user("Sam Citizen", "citizen@example.com", "Secret123", "citizen")
        w1_id = self._create_user("Worker One", "w1@example.com", "Secret123", "worker")
        w2_id = self._create_user("Worker Two", "w2@example.com", "Secret123", "worker")
        admin_id = self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")

        # Citizen submits complaint
        self._login("citizen@example.com", "Secret123")
        complaint_id = self._submit_citizen_complaint()
        self.client.post("/logout")

        # Admin logs in
        self._login("admin@example.com", "Secret123")

        # Invalid lifecycle jump (Submitted -> Closed) is blocked
        bad_jump = self.client.post(
            f"/admin/complaints/{complaint_id}/status",
            data={"status": "Closed"},
        )
        self.assertEqual(bad_jump.status_code, 400)

        # Invalid assignment before verification is blocked
        unverified_assign = self.client.post(
            f"/admin/complaints/{complaint_id}/assign",
            data={"worker_id": str(w1_id)},
        )
        self.assertEqual(unverified_assign.status_code, 400)

        # Verify complaint
        verify_res = self.client.post(
            f"/admin/complaints/{complaint_id}/verify",
            data={"priority": "High", "note": "Verified on intake review"},
            follow_redirects=False,
        )
        self.assertEqual(verify_res.status_code, 302)

        with self.app.app_context():
            c = db.session.get(Complaint, complaint_id)
            self.assertEqual(c.status, "Verified")
            self.assertEqual(c.priority, "High")
            self.assertTrue(c.priority_verified)

        # Invalid worker assignment: assigning to a citizen or non-existent user fails
        for invalid_uid in (citizen_id, admin_id, 999999):
            bad_worker_res = self.client.post(
                f"/admin/complaints/{complaint_id}/assign",
                data={"worker_id": str(invalid_uid)},
            )
            self.assertEqual(bad_worker_res.status_code, 400)

        # Assign verified complaint to Worker One
        assign_res = self.client.post(
            f"/admin/complaints/{complaint_id}/assign",
            data={"worker_id": str(w1_id), "notes": "Check lamp wiring"},
            follow_redirects=False,
        )
        self.assertEqual(assign_res.status_code, 302)

        with self.app.app_context():
            c = db.session.get(Complaint, complaint_id)
            self.assertEqual(c.status, "Assigned")
            w1_notifs = Notification.query.filter_by(user_id=w1_id, complaint_id=complaint_id).all()
            self.assertEqual(len(w1_notifs), 1)

        # Reassign to Worker Two (retains assignment history)
        reassign_res = self.client.post(
            f"/admin/complaints/{complaint_id}/assign",
            data={"worker_id": str(w2_id), "notes": "Worker One on leave"},
            follow_redirects=False,
        )
        self.assertEqual(reassign_res.status_code, 302)

        # Advance controlled lifecycle: Assigned -> In Progress -> Resolved -> Closed
        for target_status in ("In Progress", "Resolved", "Closed"):
            step_res = self.client.post(
                f"/admin/complaints/{complaint_id}/status",
                data={"status": target_status},
                follow_redirects=False,
            )
            self.assertEqual(step_res.status_code, 302)

        with self.app.app_context():
            c = db.session.get(Complaint, complaint_id)
            self.assertEqual(c.status, "Closed")

            assignments = Assignment.query.filter_by(complaint_id=complaint_id).order_by(Assignment.id.asc()).all()
            self.assertEqual(len(assignments), 2)
            self.assertEqual(assignments[0].assignment_status, "Reassigned")
            self.assertEqual(assignments[1].worker_id, w2_id)
            self.assertEqual(assignments[1].assignment_status, "Completed")

            history_statuses = [
                h.new_status
                for h in StatusHistory.query.filter_by(complaint_id=complaint_id)
                .order_by(StatusHistory.id.asc())
                .all()
            ]
            self.assertEqual(
                history_statuses,
                ["Submitted", "Verified", "Assigned", "Assigned", "In Progress", "Resolved", "Closed"],
            )

        # Check worker management & detail views show completed task for Worker Two
        workers_res = self.client.get("/admin/workers")
        self.assertEqual(workers_res.status_code, 200)
        self.assertIn(b"Worker Two", workers_res.data)

        w2_detail = self.client.get(f"/admin/workers/{w2_id}")
        self.assertEqual(w2_detail.status_code, 200)
        self.assertIn(b"Completed", w2_detail.data)

    def test_complaint_rejection_requires_reason_and_retains_it(self) -> None:
        self._create_user("Sam Citizen", "citizen@example.com", "Secret123", "citizen")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")

        self._login("citizen@example.com", "Secret123")
        complaint_id = self._submit_citizen_complaint(title="Duplicate litter report", category="Garbage Overflow", priority="Low")
        self.client.post("/logout")

        self._login("admin@example.com", "Secret123")

        # Missing/short rejection reason is rejected with 400
        bad_reject = self.client.post(
            f"/admin/complaints/{complaint_id}/reject",
            data={"rejection_reason": "no"},
        )
        self.assertEqual(bad_reject.status_code, 400)

        # Valid rejection stores reason and history
        reason = "Duplicate of an existing cleanup ticket already scheduled."
        good_reject = self.client.post(
            f"/admin/complaints/{complaint_id}/reject",
            data={"rejection_reason": reason},
            follow_redirects=False,
        )
        self.assertEqual(good_reject.status_code, 302)

        with self.app.app_context():
            c = db.session.get(Complaint, complaint_id)
            self.assertEqual(c.status, "Rejected")
            self.assertEqual(c.rejection_reason, reason)
            last_hist = StatusHistory.query.filter_by(complaint_id=complaint_id).order_by(StatusHistory.id.desc()).first()
            self.assertEqual(last_hist.new_status, "Rejected")
            self.assertEqual(last_hist.note, reason)

        detail_res = self.client.get(f"/admin/complaints/{complaint_id}")
        self.assertEqual(detail_res.status_code, 200)
        self.assertIn(reason.encode("utf-8"), detail_res.data)

    def test_dashboard_statistics_filters_and_analytics(self) -> None:
        self._create_user("Sam Citizen", "citizen@example.com", "Secret123", "citizen")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")

        self._login("citizen@example.com", "Secret123")
        c1_id = self._submit_citizen_complaint("Critical lamp outage", "Broken Streetlights", "Critical")
        c2_id = self._submit_citizen_complaint("Water fountain leak", "Water Leakage", "High")
        self.client.post("/logout")

        self._login("admin@example.com", "Secret123")
        self.client.post(f"/admin/complaints/{c2_id}/verify", data={"priority": "High"})

        # Dashboard renders real counts
        dash = self.client.get("/admin/dashboard")
        self.assertEqual(dash.status_code, 200)
        body = dash.data.decode("utf-8")
        self.assertIn("Total Complaints", body)
        self.assertIn("Submitted Complaints", body)
        self.assertIn("Verified Complaints", body)
        self.assertIn("Critical Priority", body)

        # Filter by status=Verified and priority=High returns only c2
        with self.app.app_context():
            c1_num = db.session.get(Complaint, c1_id).complaint_number
            c2_num = db.session.get(Complaint, c2_id).complaint_number

        filtered = self.client.get("/admin/complaints?status=Verified&priority=High")
        self.assertEqual(filtered.status_code, 200)
        self.assertIn(c2_num.encode("utf-8"), filtered.data)
        self.assertNotIn(c1_num.encode("utf-8"), filtered.data)

        # Search by complaint number returns only c1
        searched = self.client.get(f"/admin/complaints?q={c1_num}")
        self.assertEqual(searched.status_code, 200)
        self.assertIn(c1_num.encode("utf-8"), searched.data)
        self.assertNotIn(c2_num.encode("utf-8"), searched.data)

        # Analytics page renders Chart.js with real data
        analytics_res = self.client.get("/admin/analytics")
        self.assertEqual(analytics_res.status_code, 200)
        self.assertIn(b"Complaint Category Distribution", analytics_res.data)
        self.assertIn(b"Resolution Performance", analytics_res.data)


if __name__ == "__main__":
    unittest.main()
