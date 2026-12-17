"""Tests for the redesigned dark liquid-metal public pages (Home, Roles, Login, Register)."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from config import Config


class PublicLiquidRedesignTests(unittest.TestCase):
    """Verify Home, Roles, Login, Register templates, 3D assets, nav links, and role login."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_public_liquid.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            WTF_CSRF_ENABLED = False
            SECRET_KEY = "test-public-liquid-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(upload_path)

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def test_home_and_roles_pages_render_liquid_metal_ui_and_links(self) -> None:
        home_res = self.client.get("/")
        self.assertEqual(home_res.status_code, 200)
        home_html = home_res.get_data(as_text=True)

        for token in (
            "parkcare-public-body",
            "public_liquid.css",
            "liquid_metal_bg.js",
            "parkcareLiquidCanvas",
            "Together, Let's Keep Our",
            "Parks Beautiful.",
            "Explore ParkCare",
            "Report an Issue",
            "About ParkCare",
            "How ParkCare Works",
            "Our Connected Roles",
            "Park Maintenance Features",
            "Why ParkCare Matters",
            'href="/roles"',
            'href="/login"',
            'href="/register"',
        ):
            self.assertIn(token, home_html)

        roles_res = self.client.get("/roles")
        self.assertEqual(roles_res.status_code, 200)
        roles_html = roles_res.get_data(as_text=True)

        for token in (
            "parkcare-public-body",
            "Manage parks, monitor complaints, assign workers and oversee maintenance operations.",
            "View assigned maintenance tasks, update work progress and report completed repairs.",
            "Report park issues, upload photos and track complaint resolution.",
            "Admin Login",
            "Worker Login",
            "Citizen Login",
            "/login?role=admin",
            "/login?role=worker",
            "/login?role=citizen",
        ):
            self.assertIn(token, roles_html)

    def test_login_and_register_pages_render_and_authenticate_all_roles(self) -> None:
        login_res = self.client.get("/login?role=admin")
        self.assertEqual(login_res.status_code, 200)
        login_html = login_res.get_data(as_text=True)
        for token in (
            "parkcare-public-body",
            "Sign In",
            "Back to Home",
            "Register",
            "Selected Portal: Admin",
            "toggle-password",
        ):
            self.assertIn(token, login_html)

        reg_res = self.client.get("/register")
        self.assertEqual(reg_res.status_code, 200)
        reg_html = reg_res.get_data(as_text=True)
        for token in (
            "parkcare-public-body",
            "Full Name",
            "Email Address",
            "Account Role",
            "Password",
            "Confirm Password",
            "Create Account",
            "Back to Home",
        ):
            self.assertIn(token, reg_html)

        # Register & login Citizen, Worker, Admin
        role_targets = (
            ("citizen", "/citizen/dashboard"),
            ("worker", "/worker/dashboard"),
            ("admin", "/admin/dashboard"),
        )
        for idx, (role, expected_dash) in enumerate(role_targets):
            email = f"liquid_{role}_{idx}@example.com"
            post_reg = self.client.post(
                "/register",
                data={
                    "full_name": f"Liquid {role.title()}",
                    "email": email,
                    "role": role,
                    "password": "LiquidPass123",
                    "confirm_password": "LiquidPass123",
                },
                follow_redirects=False,
            )
            self.assertEqual(post_reg.status_code, 302)

            post_login = self.client.post(
                "/login",
                data={"email": email, "password": "LiquidPass123"},
                follow_redirects=False,
            )
            self.assertEqual(post_login.status_code, 302)
            self.assertTrue(post_login.headers["Location"].endswith(expected_dash))

            dash_res = self.client.get(expected_dash)
            self.assertEqual(dash_res.status_code, 200)
            self.client.post("/logout", follow_redirects=False)
