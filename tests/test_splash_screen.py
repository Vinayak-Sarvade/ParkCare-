"""Verification tests for the LUMOUR startup splash screen integration."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from config import Config


class LumourSplashTests(unittest.TestCase):
    """Verify LUMOUR splash markup, static assets, and zero impact on existing routes."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_splash.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-splash-secret"
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}"
            UPLOAD_FOLDER = str(upload_path)

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def test_splash_markup_and_static_assets_present(self) -> None:
        home_res = self.client.get("/")
        self.assertEqual(home_res.status_code, 200)
        body = home_res.data.decode("utf-8")

        self.assertIn('id="lumourSplash"', body)
        self.assertIn("LUMOUR", body)
        self.assertIn("STARTING UP...", body)
        self.assertIn("lumour_splash.css", body)
        self.assertIn("lumour_splash.js", body)
        self.assertIn("lumour_splash_seen", body)

        css_res = self.client.get("/static/css/lumour_splash.css")
        try:
            self.assertEqual(css_res.status_code, 200)
            css_text = css_res.data.decode("utf-8")
            self.assertIn("#0B0F17", css_text)
            self.assertIn("#00D4FF", css_text)
            self.assertIn("#00F5D4", css_text)
            self.assertIn("lumourOrbGlide", css_text)
            self.assertIn("lumourLockupExit", css_text)
            self.assertIn("lumourOverlayFade", css_text)
        finally:
            css_res.close()

        js_res = self.client.get("/static/js/lumour_splash.js")
        try:
            self.assertEqual(js_res.status_code, 200)
            self.assertIn(b"3000", js_res.data)
        finally:
            js_res.close()


if __name__ == "__main__":
    unittest.main()
