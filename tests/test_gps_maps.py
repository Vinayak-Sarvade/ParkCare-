"""Unit and integration tests for Stage 7 GPS Map Integration across Citizen, Admin, and Worker."""

import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.extensions import db
from app.models.complaint import Complaint
from app.models.park import Park
from app.models.user import User
from app.utils.geo import build_google_maps_url, parse_and_validate_coordinates
from config import Config


class GpsMapIntegrationTests(unittest.TestCase):
    """Verify Citizen GPS selection, SQLite storage, Admin Complaint Map, Worker Task Map, and security."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_stage7.db"
        upload_path = Path(self.temp_dir.name) / "uploads"

        class TestConfig(Config):
            TESTING = True
            SECRET_KEY = "test-stage7-secret"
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

    def _get_first_park_id(self) -> int:
        with self.app.app_context():
            return Park.query.first().id

    def test_coordinate_validation_helper_and_google_maps_url(self) -> None:
        # Empty coordinates allowed (missing GPS permission fallback)
        self.assertEqual(parse_and_validate_coordinates("", ""), (None, None, None))

        # Valid coordinates rounded cleanly
        self.assertEqual(parse_and_validate_coordinates("40.7829123", "-73.9654321"), (40.782912, -73.965432, None))

        # Invalid coordinates rejected
        for lat_raw, lng_raw in (
            ("40.78", ""),
            ("", "-73.96"),
            ("abc", "-73.96"),
            ("nan", "-73.96"),
            ("95.5", "-73.96"),
            ("40.78", "-181.2"),
        ):
            lat, lng, err = parse_and_validate_coordinates(lat_raw, lng_raw)
            self.assertIsNone(lat)
            self.assertIsNone(lng)
            self.assertIsNotNone(err)

        self.assertEqual(
            build_google_maps_url(40.7829, -73.9654),
            "https://www.google.com/maps/dir/?api=1&destination=40.782900,-73.965400",
        )
        self.assertIsNone(build_google_maps_url(None, -73.9654))

    def test_citizen_location_selection_storage_and_missing_gps_handling(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        park_id = self._get_first_park_id()
        self._login("maya@example.com", "Secret123")

        # Citizen report form contains GPS preview, search, and zoom controls
        report_res = self.client.get("/citizen/report")
        self.assertEqual(report_res.status_code, 200)
        self.assertIn(b"selectedLocationPreview", report_res.data)
        self.assertIn(b"reportMapSearchInput", report_res.data)
        self.assertIn(b"reportMapZoomIn", report_res.data)

        # Invalid latitude rejected on backend
        bad_gps = self.client.post(
            "/citizen/report",
            data={
                "title": "Out of range GPS coordinates test",
                "park_id": str(park_id),
                "category": "Water Leakage",
                "description": "Testing invalid latitude range rejection on server.",
                "latitude": "120.5",
                "longitude": "-73.96",
            },
        )
        self.assertEqual(bad_gps.status_code, 400)
        self.assertIn(b"between -90 and 90", bad_gps.data)

        # Valid GPS coordinates saved in SQLite
        good_gps = self.client.post(
            "/citizen/report",
            data={
                "title": "Leaking park fountain valve",
                "park_id": str(park_id),
                "category": "Water Leakage",
                "description": "Water pooling around the east drinking fountain.",
                "latitude": "40.781234",
                "longitude": "-73.966789",
            },
            follow_redirects=False,
        )
        self.assertEqual(good_gps.status_code, 302)

        # Missing GPS permission (blank coordinates) also succeeds
        no_gps = self.client.post(
            "/citizen/report",
            data={
                "title": "Bench damage without GPS",
                "park_id": str(park_id),
                "category": "Damaged Benches",
                "description": "Wooden bench slat cracked near main meadow.",
                "latitude": "",
                "longitude": "",
                "location_note": "Near main meadow path",
            },
            follow_redirects=False,
        )
        self.assertEqual(no_gps.status_code, 302)

        with self.app.app_context():
            complaints = Complaint.query.order_by(Complaint.id.asc()).all()
            self.assertEqual(len(complaints), 2)
            self.assertEqual((complaints[0].latitude, complaints[0].longitude), (40.781234, -73.966789))
            self.assertIsNone(complaints[1].latitude)
            self.assertIsNone(complaints[1].longitude)
            c1_num = complaints[0].complaint_number

        # Citizen dashboard & park-map display interactive map and saved coordinates
        dash = self.client.get("/citizen/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"citizenDashboardMap", dash.data)
        self.assertIn(b"40.781234", dash.data)

        park_map = self.client.get("/citizen/park-map")
        self.assertEqual(park_map.status_code, 200)
        self.assertIn(c1_num.encode("utf-8"), park_map.data)
        self.assertIn(b"parkcare_map.js", park_map.data)

    def test_admin_complaint_map_and_worker_assigned_locations_isolation(self) -> None:
        self._create_user("Maya Citizen", "maya@example.com", "Secret123", "citizen")
        self._create_user("Ada Admin", "admin@example.com", "Secret123", "admin")
        w1_id = self._create_user("Worker One", "w1@example.com", "Secret123", "worker")
        w2_id = self._create_user("Worker Two", "w2@example.com", "Secret123", "worker")
        park_id = self._get_first_park_id()

        # Citizen submits 3 complaints: 2 with GPS, 1 without GPS
        self._login("maya@example.com", "Secret123")
        self.client.post(
            "/citizen/report",
            data={
                "title": "Worker One GPS Task",
                "park_id": str(park_id),
                "category": "Broken Streetlights",
                "description": "Streetlight out at north gate walkway.",
                "priority": "High",
                "latitude": "40.784100",
                "longitude": "-73.964200",
            },
        )
        self.client.post(
            "/citizen/report",
            data={
                "title": "Worker Two Secret GPS Task",
                "park_id": str(park_id),
                "category": "Playground Equipment",
                "description": "Swing chain loose in west playground.",
                "priority": "Critical",
                "latitude": "40.779900",
                "longitude": "-73.969900",
            },
        )
        self.client.post(
            "/citizen/report",
            data={
                "title": "Complaint Without GPS",
                "park_id": str(park_id),
                "category": "Dry Plants and Grass",
                "description": "Dry lawn patch near south pond.",
                "priority": "Low",
            },
        )
        self.client.post("/logout")

        with self.app.app_context():
            all_c = Complaint.query.order_by(Complaint.id.asc()).all()
            c1_id, c2_id, c3_id = all_c[0].id, all_c[1].id, all_c[2].id
            c1_num, c2_num, c3_num = all_c[0].complaint_number, all_c[1].complaint_number, all_c[2].complaint_number

        # Admin verifies & assigns c1 -> w1, c2 -> w2
        self._login("admin@example.com", "Secret123")
        self.client.post(f"/admin/complaints/{c1_id}/verify", data={"priority": "High"})
        self.client.post(f"/admin/complaints/{c1_id}/assign", data={"worker_id": str(w1_id)})

        self.client.post(f"/admin/complaints/{c2_id}/verify", data={"priority": "Critical"})
        self.client.post(f"/admin/complaints/{c2_id}/assign", data={"worker_id": str(w2_id)})

        # Admin Complaint Map shows both geotagged complaints (c1, c2) and excludes non-GPS c3
        admin_map = self.client.get("/admin/map")
        self.assertEqual(admin_map.status_code, 200)
        self.assertIn(c1_num.encode("utf-8"), admin_map.data)
        self.assertIn(c2_num.encode("utf-8"), admin_map.data)
        self.assertNotIn(c3_num.encode("utf-8"), admin_map.data)
        self.assertIn(b"All Geotagged Complaints (2)", admin_map.data)
        self.client.post("/logout")

        # Citizen cannot access Admin or Worker map routes
        self._login("maya@example.com", "Secret123")
        self.assertEqual(self.client.get("/admin/map").status_code, 403)
        self.assertEqual(self.client.get("/worker/map").status_code, 403)
        self.client.post("/logout")

        # Worker One sees ONLY c1 on /worker/map and /worker/dashboard, plus Google Maps link
        self._login("w1@example.com", "Secret123")
        self.assertEqual(self.client.get("/admin/map").status_code, 403)

        w1_map = self.client.get("/worker/map")
        self.assertEqual(w1_map.status_code, 200)
        self.assertIn(c1_num.encode("utf-8"), w1_map.data)
        self.assertNotIn(c2_num.encode("utf-8"), w1_map.data)
        self.assertNotIn(c3_num.encode("utf-8"), w1_map.data)
        self.assertIn(b"https://www.google.com/maps/dir/?api=1\\u0026destination=40.784100,-73.964200", w1_map.data)

        w1_dash = self.client.get("/worker/dashboard")
        self.assertEqual(w1_dash.status_code, 200)
        self.assertIn(b"workerDashboardMap", w1_dash.data)
        self.assertIn(b"https://www.google.com/maps/dir/?api=1&amp;destination=40.784100,-73.964200", w1_dash.data)

        w1_detail = self.client.get(f"/worker/complaints/{c1_id}")
        self.assertEqual(w1_detail.status_code, 200)
        self.assertIn(b"Navigate in Google Maps", w1_detail.data)


if __name__ == "__main__":
    unittest.main()
