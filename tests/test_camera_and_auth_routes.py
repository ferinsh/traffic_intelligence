import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError


PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")

from app.models import CameraCreate, CameraUpdate  # noqa: E402
from app.auth import get_current_user  # noqa: E402
from app.routers import auth, cameras  # noqa: E402


USER = SimpleNamespace(id="owner-1", email="owner@example.com")
CAMERA_ID = UUID("11111111-1111-1111-1111-111111111111")


class Query:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __getattr__(self, name):
        if name in {"select", "insert", "update", "delete", "eq", "in_", "limit"}:
            def record(*args, **kwargs):
                self.calls.append((name, args, kwargs))
                return self
            return record
        raise AttributeError(name)

    def execute(self):
        response = self.responses.pop(0) if self.responses else []
        return SimpleNamespace(data=response)


class SupabaseStub:
    def __init__(self, responses):
        self.query = Query(list(responses))

    def table(self, name):
        self.table_name = name
        return self.query


class CameraRouteTests(unittest.TestCase):
    def test_list_cameras_is_scoped_to_user_and_returns_count(self):
        data = [{"id": "c1"}, {"id": "c2"}]
        db = SupabaseStub([data])
        with patch.object(cameras, "supabase", db):
            response = cameras.get_cameras(USER)
        self.assertTrue(response["success"])
        self.assertEqual(response["count"], 2)
        self.assertEqual(response["cameras"], data)
        self.assertIn(("eq", ("owner_id", USER.id), {}), db.query.calls)

    def test_get_camera_returns_404_for_unowned_or_missing_camera(self):
        db = SupabaseStub([[]])
        with patch.object(cameras, "supabase", db):
            with self.assertRaises(HTTPException) as raised:
                cameras.get_camera(CAMERA_ID, USER)
        self.assertEqual(raised.exception.status_code, 404)
        self.assertIn(("eq", ("owner_id", USER.id), {}), db.query.calls)

    def test_get_camera_returns_record(self):
        camera = {"id": str(CAMERA_ID), "name": "North"}
        with patch.object(cameras, "supabase", SupabaseStub([[camera]])):
            self.assertEqual(cameras.get_camera(CAMERA_ID, USER), camera)

    def test_create_camera_assigns_owner_and_offline_status(self):
        created = {"id": str(CAMERA_ID), "name": "North"}
        db = SupabaseStub([[created]])
        with patch.object(cameras, "supabase", db):
            response = cameras.create_camera(CameraCreate(name="North"), USER)
        payload = next(args[0] for name, args, _ in db.query.calls if name == "insert")
        self.assertEqual(payload["owner_id"], USER.id)
        self.assertEqual(payload["status"], "offline")
        self.assertEqual(response["camera"], created)

    def test_update_camera_rejects_empty_patch(self):
        with self.assertRaises(HTTPException) as raised:
            cameras.update_camera(CAMERA_ID, CameraUpdate(), USER)
        self.assertEqual(raised.exception.status_code, 400)

    def test_update_stream_source_rejects_active_session(self):
        db = SupabaseStub([[{"id": "active"}]])
        with patch.object(cameras, "supabase", db):
            with self.assertRaises(HTTPException) as raised:
                cameras.update_camera(
                    CAMERA_ID, CameraUpdate(source_url="new-source"), USER
                )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn(("eq", ("owner_id", USER.id), {}), db.query.calls)

    def test_update_non_stream_fields_does_not_query_active_sessions(self):
        camera = {"id": str(CAMERA_ID), "name": "Updated"}
        db = SupabaseStub([[camera]])
        with patch.object(cameras, "supabase", db):
            result = cameras.update_camera(CAMERA_ID, CameraUpdate(name="Updated"), USER)
        self.assertEqual(result["camera"], camera)
        self.assertEqual(len(db.query.calls), 3)
        self.assertIn(("update", ({"name": "Updated"},), {}), db.query.calls)

    def test_update_camera_returns_404_when_update_matches_no_record(self):
        db = SupabaseStub([[]])
        with patch.object(cameras, "supabase", db):
            with self.assertRaises(HTTPException) as raised:
                cameras.update_camera(CAMERA_ID, CameraUpdate(name="Updated"), USER)
        self.assertEqual(raised.exception.status_code, 404)

    def test_delete_camera_rejects_active_processing(self):
        db = SupabaseStub([[{"id": "active"}]])
        with patch.object(cameras, "supabase", db):
            with self.assertRaises(HTTPException) as raised:
                cameras.delete_camera(CAMERA_ID, USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_delete_camera_requires_owned_record(self):
        db = SupabaseStub([[], []])
        with patch.object(cameras, "supabase", db):
            with self.assertRaises(HTTPException) as raised:
                cameras.delete_camera(CAMERA_ID, USER)
        self.assertEqual(raised.exception.status_code, 404)
        self.assertIn(("eq", ("owner_id", USER.id), {}), db.query.calls)

    def test_delete_camera_succeeds_when_inactive(self):
        db = SupabaseStub([[], [{"id": str(CAMERA_ID)}]])
        with patch.object(cameras, "supabase", db):
            result = cameras.delete_camera(CAMERA_ID, USER)
        self.assertTrue(result["success"])
        self.assertIn("deleted", result["message"])


class AuthenticationRouteTests(unittest.TestCase):
    def test_login_returns_bearer_token_and_user_identity(self):
        session = SimpleNamespace(
            access_token="token-abc",
            refresh_token="refresh-abc",
            token_type="bearer",
            expires_in=3600,
            expires_at=1900000000,
        )
        response = SimpleNamespace(session=session, user=USER)
        auth_client = SimpleNamespace(
            auth=SimpleNamespace(sign_in_with_password=lambda payload: response)
        )
        with patch.object(auth, "auth_client", auth_client):
            result = auth.login(auth.LoginRequest(email="owner@example.com", password="pw"))
        self.assertEqual(result["access_token"], "token-abc")
        self.assertEqual(result["refresh_token"], "refresh-abc")
        self.assertEqual(result["token_type"], "bearer")
        self.assertEqual(result["expires_in"], 3600)
        self.assertEqual(result["expires_at"], 1900000000)
        self.assertEqual(result["user"], {"id": USER.id, "email": USER.email})

    def test_refresh_returns_rotated_session_tokens(self):
        session = SimpleNamespace(
            access_token="new-access",
            refresh_token="new-refresh",
            token_type="bearer",
            expires_in=3600,
            expires_at=1900003600,
        )
        response = SimpleNamespace(session=session, user=USER)
        client = SimpleNamespace(
            auth=SimpleNamespace(refresh_session=lambda token: response)
        )
        with patch.object(auth, "auth_client", client):
            result = auth.refresh_session(auth.RefreshRequest(refresh_token="old-refresh"))
        self.assertEqual(result["access_token"], "new-access")
        self.assertEqual(result["refresh_token"], "new-refresh")
        self.assertEqual(result["expires_at"], 1900003600)

    def test_refresh_maps_invalid_refresh_token_to_401(self):
        client = SimpleNamespace(
            auth=SimpleNamespace(
                refresh_session=lambda token: (_ for _ in ()).throw(RuntimeError("expired"))
            )
        )
        with patch.object(auth, "auth_client", client):
            with self.assertRaises(HTTPException) as raised:
                auth.refresh_session(auth.RefreshRequest(refresh_token="invalid"))
        self.assertEqual(raised.exception.status_code, 401)

    def test_refresh_request_rejects_empty_token(self):
        with self.assertRaises(ValidationError):
            auth.RefreshRequest(refresh_token="")

    def test_session_payload_derives_expiry_when_supabase_omits_absolute_time(self):
        session = SimpleNamespace(
            access_token="access",
            refresh_token="refresh",
            token_type="bearer",
            expires_in=3600,
            expires_at=None,
        )
        response = SimpleNamespace(session=session, user=USER)
        with patch.object(auth.time, "time", return_value=1000):
            result = auth._session_payload(response)
        self.assertEqual(result["expires_at"], 4600)

    def test_login_converts_provider_error_to_401(self):
        auth_client = SimpleNamespace(
            auth=SimpleNamespace(
                sign_in_with_password=lambda payload: (_ for _ in ()).throw(RuntimeError("offline"))
            )
        )
        with patch.object(auth, "auth_client", auth_client):
            with self.assertRaises(HTTPException) as raised:
                auth.login(auth.LoginRequest(email="owner@example.com", password="bad"))
        self.assertEqual(raised.exception.status_code, 401)

    def test_login_request_rejects_invalid_email(self):
        with self.assertRaises(ValidationError):
            auth.LoginRequest(email="not-an-email", password="pw")

    def test_bearer_auth_returns_supabase_user(self):
        credentials = SimpleNamespace(credentials="valid-token")
        supabase = SimpleNamespace(
            auth=SimpleNamespace(get_user=lambda token: SimpleNamespace(user=USER))
        )
        with patch("app.auth.supabase", supabase):
            self.assertIs(get_current_user(credentials), USER)

    def test_bearer_auth_rejects_empty_supabase_user(self):
        credentials = SimpleNamespace(credentials="expired-token")
        supabase = SimpleNamespace(
            auth=SimpleNamespace(get_user=lambda token: SimpleNamespace(user=None))
        )
        with patch("app.auth.supabase", supabase):
            with self.assertRaises(HTTPException) as raised:
                get_current_user(credentials)
        self.assertEqual(raised.exception.status_code, 401)

    def test_bearer_auth_maps_provider_exception_to_401(self):
        credentials = SimpleNamespace(credentials="invalid-token")
        supabase = SimpleNamespace(
            auth=SimpleNamespace(
                get_user=lambda token: (_ for _ in ()).throw(RuntimeError("provider down"))
            )
        )
        with patch("app.auth.supabase", supabase):
            with self.assertRaises(HTTPException) as raised:
                get_current_user(credentials)
        self.assertEqual(raised.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
