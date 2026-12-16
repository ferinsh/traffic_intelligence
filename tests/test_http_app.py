import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")

from app.main import app  # noqa: E402
from app.auth import get_current_user  # noqa: E402
from app.routers import auth, cameras, processing  # noqa: E402


class FastAPIHttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        # Do not use TestClient as a context manager: application lifespan would
        # intentionally call the external database recovery hook.
        self.client = TestClient(app)

    def use_authenticated_user(self):
        previous = app.dependency_overrides.get(get_current_user)
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="http-owner")

        def restore():
            if previous is None:
                app.dependency_overrides.pop(get_current_user, None)
            else:
                app.dependency_overrides[get_current_user] = previous

        self.addCleanup(restore)

    def test_health_route_is_public(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"message": "Traffic Intelligence API is running"})

    def test_camera_route_requires_bearer_token(self):
        response = self.client.get("/cameras/")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "Not authenticated")

    def test_processing_route_requires_bearer_token(self):
        response = self.client.get(
            f"/processing/jobs/{UUID(int=4)}"
        )
        self.assertEqual(response.status_code, 401)

    def test_login_rejects_malformed_email_at_http_boundary(self):
        response = self.client.post(
            "/auth/login",
            json={"email": "not-an-email", "password": "secret"},
        )
        self.assertEqual(response.status_code, 422)

    def test_login_success_serializes_bearer_response(self):
        user = SimpleNamespace(id="http-user", email="person@example.com")
        response_data = SimpleNamespace(
            session=SimpleNamespace(
                access_token="http-token",
                refresh_token="http-refresh",
                token_type="bearer",
                expires_in=3600,
                expires_at=1900000000,
            ),
            user=user,
        )
        client = SimpleNamespace(
            auth=SimpleNamespace(sign_in_with_password=lambda payload: response_data)
        )
        with patch.object(auth, "auth_client", client):
            response = self.client.post(
                "/auth/login",
                json={"email": "person@example.com", "password": "secret"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "access_token": "http-token",
            "refresh_token": "http-refresh",
            "token_type": "bearer",
            "expires_in": 3600,
            "expires_at": 1900000000,
            "user": {"id": "http-user", "email": "person@example.com"},
        })

    def test_refresh_http_endpoint_returns_new_tokens(self):
        user = SimpleNamespace(id="http-user", email="person@example.com")
        response_data = SimpleNamespace(
            session=SimpleNamespace(
                access_token="rotated-access",
                refresh_token="rotated-refresh",
                token_type="bearer",
                expires_in=1800,
                expires_at=1900001800,
            ),
            user=user,
        )
        client = SimpleNamespace(
            auth=SimpleNamespace(refresh_session=lambda token: response_data)
        )
        with patch.object(auth, "auth_client", client):
            response = self.client.post(
                "/auth/refresh",
                json={"refresh_token": "current-refresh"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["access_token"], "rotated-access")
        self.assertEqual(response.json()["refresh_token"], "rotated-refresh")
        self.assertEqual(response.json()["expires_in"], 1800)

    def test_refresh_http_endpoint_rejects_empty_refresh_token(self):
        response = self.client.post("/auth/refresh", json={"refresh_token": ""})
        self.assertEqual(response.status_code, 422)

    def test_invalid_bearer_token_returns_401(self):
        db = SimpleNamespace(
            auth=SimpleNamespace(
                get_user=lambda token: (_ for _ in ()).throw(RuntimeError("bad token"))
            )
        )
        with patch("app.auth.supabase", db):
            response = self.client.get(
                "/cameras/",
                headers={"Authorization": "Bearer expired-token"},
            )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "Authentication failed")

    def test_authenticated_camera_request_scopes_database_query_to_user(self):
        user = SimpleNamespace(id="http-owner")
        auth_db = SimpleNamespace(
            auth=SimpleNamespace(get_user=lambda token: SimpleNamespace(user=user))
        )

        class Query:
            calls = []

            def select(self, value):
                self.calls.append(("select", value))
                return self

            def eq(self, key, value):
                self.calls.append(("eq", key, value))
                return self

            def execute(self):
                return SimpleNamespace(data=[])

        query = Query()
        camera_db = SimpleNamespace(table=lambda name: query)
        with (
            patch("app.auth.supabase", auth_db),
            patch.object(cameras, "supabase", camera_db),
        ):
            response = self.client.get(
                "/cameras/",
                headers={"Authorization": "Bearer valid-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"success": True, "count": 0, "cameras": []})
        self.assertIn(("eq", "owner_id", "http-owner"), query.calls)

    def test_analytics_endpoint_rejects_out_of_range_query_parameters(self):
        self.use_authenticated_user()
        session_id = UUID(int=8)
        for query in ("limit=0", "limit=5001", "offset=-1"):
            with self.subTest(query=query):
                response = self.client.get(
                    f"/processing/sessions/{session_id}/analytics?{query}"
                )
                self.assertEqual(response.status_code, 422)

    def test_analytics_endpoint_validates_session_uuid(self):
        self.use_authenticated_user()
        response = self.client.get("/processing/sessions/not-a-uuid/analytics")
        self.assertEqual(response.status_code, 422)

    def test_session_history_endpoint_rejects_invalid_pagination(self):
        self.use_authenticated_user()
        for query in ("limit=0", "limit=101", "offset=-1"):
            with self.subTest(query=query):
                response = self.client.get(f"/processing/sessions?{query}")
                self.assertEqual(response.status_code, 422)

    def test_session_history_http_endpoint_returns_owner_scoped_page(self):
        self.use_authenticated_user()
        record = {
            "id": str(UUID(int=90)),
            "camera_id": None,
            "source_type": "video",
            "status": "completed",
            "started_at": "2026-12-16T10:00:00+00:00",
            "ended_at": "2026-12-16T10:01:00+00:00",
            "total_vehicles": 16,
            "error_message": None,
        }

        class Query:
            def __init__(self):
                self.calls = []

            def select(self, value):
                self.calls.append(("select", value))
                return self

            def eq(self, key, value):
                self.calls.append(("eq", key, value))
                return self

            def order(self, field, **kwargs):
                self.calls.append(("order", field, kwargs))
                return self

            def range(self, start, end):
                self.calls.append(("range", start, end))
                return self

            def execute(self):
                return SimpleNamespace(data=[record])

        query = Query()
        database = SimpleNamespace(table=lambda name: query)
        with patch.object(processing, "supabase", database):
            response = self.client.get("/processing/sessions?limit=10&offset=20")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["limit"], 10)
        self.assertEqual(payload["offset"], 20)
        self.assertFalse(payload["has_more"])
        self.assertEqual(payload["sessions"][0]["total_vehicles"], 16)
        self.assertIn(("eq", "owner_id", "http-owner"), query.calls)
        self.assertIn(("order", "started_at", {"desc": True}), query.calls)
        self.assertIn(("range", 20, 30), query.calls)

    def test_analytics_endpoint_returns_conflict_until_session_is_complete(self):
        self.use_authenticated_user()
        session = {"id": str(UUID(int=8)), "status": "processing"}
        with patch.object(processing, "_owned_session", return_value=session):
            response = self.client.get(f"/processing/sessions/{UUID(int=8)}/analytics")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "Processing session is not complete")

    def test_analytics_endpoint_serializes_completed_session_data(self):
        self.use_authenticated_user()
        session = {"id": str(UUID(int=8)), "status": "completed"}

        class Query:
            def __init__(self, rows):
                self.rows = rows

            def select(self, fields):
                return self

            def eq(self, key, value):
                return self

            def order(self, field):
                return self

            def range(self, start, end):
                return self

            def execute(self):
                return SimpleNamespace(data=self.rows)

        table_rows = {
            "vehicle_events": [{"tracking_id": 9, "vehicle_type": "car"}],
            "traffic_statistics": [{"visible_vehicles": 3, "congestion_level": "Low"}],
        }
        database = SimpleNamespace(table=lambda name: Query(table_rows[name]))
        with (
            patch.object(processing, "_owned_session", return_value=session),
            patch.object(processing, "supabase", database),
        ):
            response = self.client.get(
                f"/processing/sessions/{UUID(int=8)}/analytics?limit=1&offset=2"
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["offset"], 2)
        self.assertEqual(payload["limit"], 1)
        self.assertEqual(payload["vehicle_events"][0]["tracking_id"], 9)
        self.assertEqual(payload["traffic_statistics"][0]["visible_vehicles"], 3)

    def test_video_download_endpoint_returns_mp4_file_response(self):
        with tempfile.TemporaryDirectory() as directory:
            video_path = Path(directory) / "automatic_counted_traffic.mp4"
            video_path.write_bytes(b"video")
            with (
                patch.object(processing, "_completed_output", return_value=video_path),
                patch.object(processing, "_make_browser_compatible_video") as make_compatible,
            ):
                response = processing.get_processed_video(UUID(int=1), SimpleNamespace(id="u"))
            self.assertEqual(Path(response.path), video_path)
            self.assertEqual(response.media_type, "video/mp4")
            make_compatible.assert_called_once_with(video_path)

    def test_csv_download_endpoints_return_expected_media_types(self):
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "events.csv"
            csv_path.write_text("tracking_id\n1\n", encoding="utf-8")
            with patch.object(processing, "_completed_output", return_value=csv_path):
                events = processing.get_vehicle_events(UUID(int=2), SimpleNamespace(id="u"))
                flow = processing.get_traffic_flow(UUID(int=2), SimpleNamespace(id="u"))
                congestion = processing.get_congestion(UUID(int=2), SimpleNamespace(id="u"))
            self.assertEqual(events.media_type, "text/csv")
            self.assertEqual(flow.media_type, "text/csv")
            self.assertEqual(congestion.media_type, "text/csv")


if __name__ == "__main__":
    unittest.main()
