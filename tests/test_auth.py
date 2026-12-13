"""Unit and integration tests for Stage 2 Database and Authentication."""

import os
import tempfile
import unittest
from pathlib import Path

from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models.user import User
from config import Config


class AuthAndRoleAccessTests(unittest.TestCase):
    """Verify User model, hashing, registration, login/logout, and role-based access."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_parkcare.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-secret-key"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(upload_path)

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def _register(
        self,
        full_name: str,
        email: str,
        password: str,
        role: str = "citizen",
        confirm_password: str | None = None,
    ):
        return self.client.post(
            "/register",
            data={
                "full_name": full_name,
                "email": email,
                "role": role,
                "password": password,
                "confirm_password": password if confirm_password is None else confirm_password,
            },
            follow_redirects=False,
        )

    def _login(self, email: str, password: str):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def test_existing_home_and_health_routes_work(self) -> None:
        home_res = self.client.get("/")
        health_res = self.client.get("/health")
        self.assertEqual(home_res.status_code, 200)
        self.assertEqual(health_res.status_code, 200)
        self.assertEqual(health_res.get_json()["status"], "healthy")

    def test_user_model_password_hashing_and_unique_email(self) -> None:
        raw_secret = "GardenSafe123"
        with self.app.app_context():
            user = User(full_name="Alice Green", email="alice@example.com", role="citizen")
            user.set_password(raw_secret)
            db.session.add(user)
            db.session.commit()

            stored = User.query.filter_by(email="alice@example.com").first()
            self.assertIsNotNone(stored)
            self.assertNotEqual(stored.password_hash, raw_secret)
            self.assertTrue(stored.check_password(raw_secret))
            self.assertFalse(stored.check_password("WrongPass999"))
            self.assertIsNotNone(stored.created_at)

            duplicate = User(full_name="Alice Two", email="alice@example.com", role="admin")
            duplicate.set_password("AnotherPass123")
            db.session.add(duplicate)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    def test_registration_success_and_validation(self) -> None:
        # Successful registration
        res = self._register("Bob Citizen", "Bob@Example.com", "ParkPass123", role="citizen")
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/login"))

        with self.app.app_context():
            user = User.query.filter_by(email="bob@example.com").first()
            self.assertIsNotNone(user)
            self.assertEqual(user.full_name, "Bob Citizen")
            self.assertEqual(user.role, "citizen")
            self.assertNotEqual(user.password_hash, "ParkPass123")

        # Duplicate email rejected
        dup_res = self._register("Bob Clone", "bob@example.com", "ParkPass123", role="citizen")
        self.assertEqual(dup_res.status_code, 400)
        self.assertIn(b"already exists", dup_res.data)

        # Missing required fields / bad email / mismatched password / invalid role
        bad_res = self._register("", "not-an-email", "123", role="superuser", confirm_password="456")
        self.assertEqual(bad_res.status_code, 400)
        self.assertIn(b"Full name is required", bad_res.data)
        self.assertIn(b"valid email address", bad_res.data)
        self.assertIn(b"valid role", bad_res.data)
        self.assertIn(b"at least 6 characters", bad_res.data)
        self.assertIn(b"Passwords do not match", bad_res.data)

    def test_login_logout_and_invalid_attempts(self) -> None:
        self._register("Clara Worker", "clara@example.com", "WorkerPass123", role="worker")

        # Invalid password rejected
        bad_login = self._login("clara@example.com", "WrongPassword")
        self.assertEqual(bad_login.status_code, 401)
        self.assertIn(b"Invalid email address or password", bad_login.data)

        # Valid login redirects to worker dashboard and sets session
        good_login = self._login("clara@example.com", "WorkerPass123")
        self.assertEqual(good_login.status_code, 302)
        self.assertTrue(good_login.headers["Location"].endswith("/worker/dashboard"))

        with self.client.session_transaction() as sess:
            self.assertIn("user_id", sess)
            self.assertEqual(sess["user_role"], "worker")

        # Logout clears session and blocks dashboard access
        logout_res = self.client.post("/logout", follow_redirects=False)
        self.assertEqual(logout_res.status_code, 302)
        self.assertTrue(logout_res.headers["Location"].endswith("/login"))

        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)

        after_logout = self.client.get("/worker/dashboard", follow_redirects=False)
        self.assertEqual(after_logout.status_code, 302)
        self.assertTrue(after_logout.headers["Location"].endswith("/login"))

    def test_role_based_access_restrictions(self) -> None:
        # Unauthenticated users cannot access any dashboard
        for path in ("/dashboard", "/citizen/dashboard", "/admin/dashboard", "/worker/dashboard"):
            res = self.client.get(path, follow_redirects=False)
            self.assertEqual(res.status_code, 302)
            self.assertTrue(res.headers["Location"].endswith("/login"))

        # Register one user per role
        self._register("Citizen User", "citizen@example.com", "Secret123", role="citizen")
        self._register("Admin User", "admin@example.com", "Secret123", role="admin")
        self._register("Worker User", "worker@example.com", "Secret123", role="worker")

        role_matrix = [
            ("citizen@example.com", "/citizen/dashboard", ("/admin/dashboard", "/worker/dashboard")),
            ("admin@example.com", "/admin/dashboard", ("/citizen/dashboard", "/worker/dashboard")),
            ("worker@example.com", "/worker/dashboard", ("/citizen/dashboard", "/admin/dashboard")),
        ]

        for email, allowed_path, forbidden_paths in role_matrix:
            login_res = self._login(email, "Secret123")
            self.assertEqual(login_res.status_code, 302)
            self.assertTrue(login_res.headers["Location"].endswith(allowed_path))

            allowed_res = self.client.get(allowed_path)
            self.assertEqual(allowed_res.status_code, 200)

            for forbidden_path in forbidden_paths:
                forbidden_res = self.client.get(forbidden_path)
                self.assertEqual(forbidden_res.status_code, 403)
                self.assertIn(b"Access Restricted", forbidden_res.data)

            self.client.post("/logout")


if __name__ == "__main__":
    unittest.main()
