"""Stage 10 production readiness, security hardening, WSGI, backup CLI, and config tests."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from werkzeug.datastructures import FileStorage

import wsgi
from app import create_app
from app.extensions import db
from app.models.complaint import Complaint
from app.models.media import UploadedMedia
from app.models.park import Park, seed_default_parks
from app.models.user import User
from app.services.upload_service import (
    save_validated_image,
    serve_uploaded_image_response,
    validate_uploaded_image,
)
from config import Config, normalize_database_url


class Stage10ProductionDeploymentTests(unittest.TestCase):
    """Verify production security config, WSGI entrypoint, health check, DB persistence, and backups."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "prod_test.db"
        self.upload_dir = Path(self.temp_dir.name) / "persistent_uploads"
        self.backup_dir = Path(self.temp_dir.name) / "backups"

        class ProdLikeConfig(Config):
            TESTING = True
            DEBUG = False
            IS_PRODUCTION = True
            SECRET_KEY = "prod-grade-unit-test-secret-key-value"
            SESSION_COOKIE_HTTPONLY = True
            SESSION_COOKIE_SAMESITE = "Lax"
            SESSION_COOKIE_SECURE = True
            SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.db_path}"
            UPLOAD_FOLDER = str(self.upload_dir)

        self.app = create_app(ProdLikeConfig)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def test_wsgi_entry_and_debug_disabled_by_default(self) -> None:
        self.assertIsNotNone(wsgi.app)
        self.assertIs(wsgi.application, wsgi.app)
        with patch.dict(os.environ, {"FLASK_DEBUG": ""}, clear=False):
            from config import _env_bool

            self.assertFalse(_env_bool("FLASK_DEBUG", default=False))

    def test_database_url_normalization_and_health_endpoint(self) -> None:
        self.assertEqual(
            normalize_database_url("postgres://user:pass@host:5432/parkcare"),
            "postgresql+psycopg://user:pass@host:5432/parkcare",
        )
        self.assertEqual(
            normalize_database_url("postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require"),
            "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb?sslmode=require",
        )
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        self.assertEqual(payload["status"], "healthy")
        self.assertEqual(payload["media_storage"], "database")
        self.assertTrue(payload["uploads_ready"])
        self.assertIn("ai_configured", payload)
        self.assertNotIn("AQ.", json.dumps(payload))
        self.assertNotIn("AIza", json.dumps(payload))

    def test_uploaded_media_compression_db_persistence_and_ephemeral_recovery(self) -> None:
        raw_buf = io.BytesIO()
        Image.new("RGB", (2400, 1800), (34, 139, 34)).save(raw_buf, format="JPEG", quality=95)
        original_bytes = raw_buf.getvalue()
        upload = FileStorage(stream=io.BytesIO(original_bytes), filename="park_photo.jpg")

        img_bytes, ext, _ = validate_uploaded_image(upload)
        with self.app.app_context():
            saved_name = save_validated_image(img_bytes, ext, str(self.upload_dir))
            media = UploadedMedia.query.filter_by(filename=saved_name).first()
            self.assertIsNotNone(media)
            self.assertLess(media.byte_size, len(original_bytes))
            self.assertEqual(media.mime_type, "image/jpeg")

            # Simulate Render Free ephemeral disk wipe: delete local file and verify DB still serves it
            local_file = self.upload_dir / saved_name
            if local_file.exists():
                local_file.unlink()
            self.assertFalse(local_file.exists())

            served = serve_uploaded_image_response(saved_name, str(self.upload_dir))
            self.assertEqual(served.status_code, 200)
            self.assertEqual(served.mimetype, "image/jpeg")
            self.assertEqual(served.get_data(), media.data)

            # Verify concurrent-safe seed_default_parks idempotency
            initial_parks = Park.query.count()
            seed_default_parks()
            self.assertEqual(Park.query.count(), initial_parks)

    def test_security_headers_https_proxy_and_error_handlers(self) -> None:
        res = self.client.get("/", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(res.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertIn("max-age=", res.headers.get("Strict-Transport-Security", ""))

        missing_page = self.client.get("/does-not-exist-stage10")
        self.assertEqual(missing_page.status_code, 404)
        self.assertIn(b"404", missing_page.data)

        missing_api = self.client.get("/api/does-not-exist")
        self.assertEqual(missing_api.status_code, 404)
        self.assertFalse(missing_api.get_json()["ok"])

    def test_db_backup_and_stats_preserve_existing_records(self) -> None:
        with self.app.app_context():
            citizen = User(full_name="Backup Citizen", email="backup@example.com", role="citizen")
            citizen.set_password("Secret123")
            db.session.add(citizen)
            db.session.flush()
            park = Park.query.first()
            db.session.add(
                Complaint(
                    complaint_number="PKC-BK-001",
                    user_id=citizen.id,
                    park_id=park.id,
                    park_name=park.name,
                    category="Garbage Overflow",
                    title="Backup verification ticket",
                    description="Verifying atomic SQLite hot backup and stats CLI.",
                    priority="Medium",
                    status="Submitted",
                )
            )
            db.session.commit()

        runner = self.app.test_cli_runner()
        stats_result = runner.invoke(args=["db-stats"])
        self.assertEqual(stats_result.exit_code, 0)
        stats_data = json.loads(stats_result.output)
        self.assertGreaterEqual(stats_data["users"], 1)
        self.assertGreaterEqual(stats_data["complaints"], 1)

        backup_result = runner.invoke(args=["db-backup", "--output-dir", str(self.backup_dir)])
        self.assertEqual(backup_result.exit_code, 0)
        db_backups = list(self.backup_dir.glob("parkcare_*.db"))
        json_backups = list(self.backup_dir.glob("parkcare_snapshot_*.json"))
        self.assertEqual(len(db_backups), 1)
        self.assertEqual(len(json_backups), 1)
        snapshot = json.loads(json_backups[0].read_text(encoding="utf-8"))
        self.assertEqual(snapshot["complaints"][0]["complaint_number"], "PKC-BK-001")


if __name__ == "__main__":
    unittest.main()
