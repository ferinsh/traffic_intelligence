import json
import os
import sys
import tempfile
import unittest
import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from fastapi import HTTPException


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")

from app.routers import processing  # noqa: E402


SESSION_ID = UUID("12345678-1234-5678-1234-567812345678")
USER = SimpleNamespace(id="user-123")


class FakeQuery:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def __getattr__(self, name):
        if name in {"select", "eq", "gte", "lte", "order", "range", "limit", "in_"}:
            def record(*args, **kwargs):
                self.calls.append((name, args, kwargs))
                return self
            return record
        raise AttributeError(name)

    def execute(self):
        return SimpleNamespace(data=self.response)


class FakeSupabase:
    def __init__(self, tables=None):
        self.tables = tables or {}
        self.queries = []

    def table(self, name):
        query = FakeQuery(self.tables.get(name, []))
        self.queries.append((name, query))
        return query


class ByteRequest:
    def __init__(self, body=b"", headers=None):
        self._body = body
        self.headers = headers or {}

    async def stream(self):
        yield self._body


class ProcessingRouteUnitTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.output_root = Path(self.temp_dir.name)
        self.output_patch = patch.object(processing, "OUTPUT_DIR", self.output_root)
        self.output_patch.start()
        self.addCleanup(self.output_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def session(self, status="processing", source_type="video", **overrides):
        return {
            "id": str(SESSION_ID),
            "owner_id": USER.id,
            "camera_id": None,
            "source_type": source_type,
            "status": status,
            "started_at": "2026-12-15T00:00:00+00:00",
            "ended_at": None,
            "total_vehicles": 0,
            "error_message": None,
            **overrides,
        }

    def test_session_response_omits_outputs_until_completed(self):
        result = processing._session_response(self.session())
        self.assertEqual(result["status"], "processing")
        self.assertNotIn("output_video_url", result)

    def test_session_response_includes_download_urls_when_completed(self):
        result = processing._session_response(self.session(status="completed"))
        self.assertEqual(result["output_video_url"], f"/processing/sessions/{SESSION_ID}/video")
        self.assertIn("analytics_url", result)
        self.assertIn("traffic_flow_url", result)
        self.assertIn("vehicle_events_url", result)
        self.assertIn("congestion_url", result)

    def test_session_response_exposes_cancelled_status_from_marker(self):
        (self.output_root / str(SESSION_ID)).mkdir(parents=True)
        (self.output_root / str(SESSION_ID) / "cancelled").touch()
        result = processing._session_response(self.session(status="failed", error_message="Cancelled by user."))
        self.assertEqual(result["status"], "cancelled")
        self.assertNotIn("output_video_url", result)

    def test_processing_queue_is_owner_scoped_through_manager(self):
        manager = SimpleNamespace(queue_snapshot=lambda owner_id: {"owner": owner_id, "jobs": []})
        with patch.object(processing, "video_processing_manager", manager):
            result = processing.get_processing_queue(USER)
        self.assertEqual(result, {"owner": USER.id, "jobs": []})

    def test_cancel_video_requests_manager_cancel_for_owned_active_session(self):
        manager = SimpleNamespace(cancel_video=lambda session_id, owner_id: "cancellation_requested")
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            patch.object(processing, "video_processing_manager", manager),
        ):
            result = processing.cancel_video_processing(SESSION_ID, USER)
        self.assertEqual(result, {"session_id": str(SESSION_ID), "status": "cancellation_requested"})

    def test_cancel_queued_video_marks_session_cancelled(self):
        manager = SimpleNamespace(cancel_video=lambda session_id, owner_id: "cancelled")
        with (
            patch.object(processing, "_owned_session", return_value=self.session(status="pending")),
            patch.object(processing, "video_processing_manager", manager),
            patch.object(processing, "mark_processing_session_failed") as mark_failed,
        ):
            result = processing.cancel_video_processing(SESSION_ID, USER)
        self.assertEqual(result["status"], "cancelled")
        mark_failed.assert_called_once_with(SESSION_ID, USER.id, "Cancelled by user.")

    def test_cancel_video_rejects_camera_sessions(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            self.assertRaises(HTTPException) as raised,
        ):
            processing.cancel_video_processing(SESSION_ID, USER)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("camera stop", raised.exception.detail)

    def test_cancel_video_rejects_non_active_session(self):
        with (
            patch.object(processing, "_owned_session", return_value=self.session(status="completed")),
            self.assertRaises(HTTPException) as raised,
        ):
            processing.cancel_video_processing(SESSION_ID, USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_cancel_video_reports_too_late(self):
        manager = SimpleNamespace(cancel_video=lambda session_id, owner_id: "too_late")
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            patch.object(processing, "video_processing_manager", manager),
            self.assertRaises(HTTPException) as raised,
        ):
            processing.cancel_video_processing(SESSION_ID, USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_session_response_maps_camera_marker_to_camera_type(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        result = processing._session_response(self.session(source_type="video"))
        self.assertEqual(result["source_type"], "camera")

    def test_owned_session_hides_missing_or_unowned_session(self):
        with patch.object(processing, "get_owned_processing_session", return_value=None):
            with self.assertRaises(HTTPException) as raised:
                processing._owned_session(SESSION_ID, USER)
        self.assertEqual(raised.exception.status_code, 404)

    def test_owned_session_returns_session_for_owner(self):
        expected = self.session()
        with patch.object(processing, "get_owned_processing_session", return_value=expected):
            self.assertIs(processing._owned_session(SESSION_ID, USER), expected)

    def test_list_sessions_scopes_to_owner_orders_newest_and_fetches_extra_row(self):
        rows = [
            self.session(status="completed", id=str(UUID(int=i)))
            for i in range(4, 1, -1)
        ]
        fake = FakeSupabase({"processing_sessions": rows})
        with patch.object(processing, "supabase", fake):
            result = processing.list_processing_sessions(limit=2, offset=3, user=USER)
        self.assertEqual(len(result["sessions"]), 2)
        self.assertTrue(result["has_more"])
        self.assertEqual(result["offset"], 3)
        self.assertEqual(result["limit"], 2)
        _, query = fake.queries[0]
        self.assertIn(("eq", ("owner_id", USER.id), {}), query.calls)
        self.assertIn(("order", ("started_at",), {"desc": True}), query.calls)
        self.assertIn(("range", (3, 5), {}), query.calls)

    def test_list_sessions_reports_no_more_pages_for_short_page(self):
        fake = FakeSupabase({"processing_sessions": [self.session(status="failed")]})
        with patch.object(processing, "supabase", fake):
            result = processing.list_processing_sessions(limit=25, offset=0, user=USER)
        self.assertEqual(result["sessions"][0]["status"], "failed")
        self.assertFalse(result["has_more"])

    def test_list_sessions_handles_empty_database_result(self):
        fake = FakeSupabase({"processing_sessions": None})
        with patch.object(processing, "supabase", fake):
            result = processing.list_processing_sessions(limit=25, offset=0, user=USER)
        self.assertEqual(result["sessions"], [])
        self.assertFalse(result["has_more"])

    def test_list_sessions_applies_date_camera_and_completed_filters(self):
        fake = FakeSupabase({"processing_sessions": []})
        camera_id = UUID(int=22)
        with patch.object(processing, "supabase", fake):
            result = processing.list_processing_sessions(
                limit=25,
                offset=0,
                date_from=date(2026, 5, 1),
                date_to=date(2026, 5, 31),
                camera_id=camera_id,
                completed_only=True,
                user=USER,
            )
        self.assertEqual(result["sessions"], [])
        _, query = fake.queries[0]
        self.assertIn(("eq", ("owner_id", USER.id), {}), query.calls)
        self.assertIn(("eq", ("camera_id", str(camera_id)), {}), query.calls)
        self.assertIn(("eq", ("status", "completed"), {}), query.calls)
        self.assertIn(("gte", ("started_at", "2026-05-01T00:00:00+00:00"), {}), query.calls)
        self.assertIn(("lte", ("started_at", "2026-05-31T23:59:59.999999+00:00"), {}), query.calls)

    def test_list_sessions_rejects_reversed_date_range(self):
        with self.assertRaises(HTTPException) as raised:
            processing.list_processing_sessions(
                date_from=date(2026, 6, 2),
                date_to=date(2026, 6, 1),
                user=USER,
            )
        self.assertEqual(raised.exception.status_code, 400)

    def test_analytics_rejects_incomplete_session(self):
        with patch.object(processing, "_owned_session", return_value=self.session()):
            with self.assertRaises(HTTPException) as raised:
                processing.get_session_analytics(SESSION_ID, user=USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_analytics_returns_ordered_paginated_records(self):
        events = [{"tracking_id": 7}]
        stats = [{"visible_vehicles": 4}]
        fake = FakeSupabase({"vehicle_events": events, "traffic_statistics": stats})
        with (
            patch.object(processing, "_owned_session", return_value=self.session(status="completed")),
            patch.object(processing, "supabase", fake),
        ):
            result = processing.get_session_analytics(
                SESSION_ID, limit=25, offset=50, user=USER
            )
        self.assertEqual(result["vehicle_events"], events)
        self.assertEqual(result["traffic_statistics"], stats)
        for _, query in fake.queries:
            self.assertIn(("range", (50, 74), {}), query.calls)
            self.assertIn(("order", ("video_time_seconds",), {}), query.calls)

    def test_live_analytics_requires_camera_session_marker(self):
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            self.assertRaises(HTTPException) as raised,
        ):
            processing.get_live_session_analytics(SESSION_ID, user=USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_live_analytics_rejects_finished_session(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        with (
            patch.object(processing, "_owned_session", return_value=self.session(status="completed")),
            self.assertRaises(HTTPException) as raised,
        ):
            processing.get_live_session_analytics(SESSION_ID, user=USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_live_analytics_returns_defaults_before_first_snapshot(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        with patch.object(processing, "_owned_session", return_value=self.session()):
            result = processing.get_live_session_analytics(SESSION_ID, user=USER)
        self.assertEqual(result["vehicle_counts"]["car"], 0)
        self.assertEqual(result["congestion_level"], "Low")
        self.assertEqual(result["vehicle_events"], [])

    def test_live_analytics_reads_snapshot(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        progress = {"total_vehicles": 12, "visible_vehicles": 5}
        (session_dir / "live_progress.json").write_text(json.dumps(progress), encoding="utf-8")
        with patch.object(processing, "_owned_session", return_value=self.session()):
            result = processing.get_live_session_analytics(SESSION_ID, user=USER)
        self.assertEqual(result["total_vehicles"], 12)
        self.assertEqual(result["visible_vehicles"], 5)
        self.assertEqual(result["session_id"], str(SESSION_ID))

    def test_live_analytics_reports_malformed_snapshot_as_503(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        (session_dir / "live_progress.json").write_text("{", encoding="utf-8")
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            self.assertRaises(HTTPException) as raised,
            self.assertLogs(processing.logger, level="ERROR"),
        ):
            processing.get_live_session_analytics(SESSION_ID, user=USER)
        self.assertEqual(raised.exception.status_code, 503)

    def test_live_frame_requires_camera_marker(self):
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            self.assertRaises(HTTPException) as raised,
        ):
            processing.get_live_session_frame(SESSION_ID, user=USER)
        self.assertEqual(raised.exception.status_code, 409)

    def test_live_frame_returns_no_content_when_missing_or_session_ended(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        with patch.object(processing, "_owned_session", return_value=self.session()):
            missing = processing.get_live_session_frame(SESSION_ID, user=USER)
        self.assertEqual(missing.status_code, 204)
        (session_dir / "live_frame.jpg").write_bytes(b"jpeg")
        with patch.object(processing, "_owned_session", return_value=self.session(status="completed")):
            ended = processing.get_live_session_frame(SESSION_ID, user=USER)
        self.assertEqual(ended.status_code, 204)

    def test_live_frame_returns_jpeg_bytes_without_file_response(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        (session_dir / "live_frame.jpg").write_bytes(b"jpeg bytes")
        with patch.object(processing, "_owned_session", return_value=self.session()):
            result = processing.get_live_session_frame(SESSION_ID, user=USER)
        self.assertEqual(result.body, b"jpeg bytes")
        self.assertEqual(result.media_type, "image/jpeg")
        self.assertEqual(result.headers["cache-control"], "no-store, max-age=0")

    def test_live_frame_handles_file_disappearing_between_check_and_read(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        (session_dir / "camera_session").touch()
        frame_path = session_dir / "live_frame.jpg"
        frame_path.touch()
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            patch.object(Path, "read_bytes", side_effect=FileNotFoundError),
        ):
            result = processing.get_live_session_frame(SESSION_ID, user=USER)
        self.assertEqual(result.status_code, 204)

    def test_completed_output_rejects_incomplete_session(self):
        with (
            patch.object(processing, "_owned_session", return_value=self.session()),
            self.assertRaises(HTTPException) as raised,
        ):
            processing._completed_output(SESSION_ID, USER, "video.mp4")
        self.assertEqual(raised.exception.status_code, 409)

    def test_completed_output_returns_404_when_artifact_is_missing(self):
        with (
            patch.object(processing, "_owned_session", return_value=self.session(status="completed")),
            self.assertRaises(HTTPException) as raised,
        ):
            processing._completed_output(SESSION_ID, USER, "video.mp4")
        self.assertEqual(raised.exception.status_code, 404)

    def test_completed_output_returns_existing_artifact(self):
        session_dir = self.output_root / str(SESSION_ID)
        session_dir.mkdir()
        artifact = session_dir / "video.mp4"
        artifact.touch()
        with patch.object(processing, "_owned_session", return_value=self.session(status="completed")):
            result = processing._completed_output(SESSION_ID, USER, "video.mp4")
        self.assertEqual(result, artifact)

    def test_submit_video_rejects_unsupported_extension(self):
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(processing.submit_video(ByteRequest(b"video"), "clip.wmv", user=USER))
        self.assertEqual(raised.exception.status_code, 415)

    def test_submit_video_rejects_malformed_content_length(self):
        request = ByteRequest(b"video", {"content-length": "not-a-number"})
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(processing.submit_video(request, "clip.mp4", user=USER))
        self.assertEqual(raised.exception.status_code, 400)

    def test_submit_video_rejects_declared_oversize_before_writing(self):
        request = ByteRequest(b"video", {"content-length": "6"})
        with (
            patch.object(processing, "MAX_UPLOAD_BYTES", 5),
            patch.object(processing, "UPLOAD_DIR", self.output_root / "uploads"),
            self.assertRaises(HTTPException) as raised,
        ):
            asyncio.run(processing.submit_video(request, "clip.mp4", user=USER))
        self.assertEqual(raised.exception.status_code, 413)

    def test_submit_video_rejects_actual_oversize_even_without_length(self):
        upload_dir = self.output_root / "uploads"
        request = ByteRequest(b"123456")
        with (
            patch.object(processing, "MAX_UPLOAD_BYTES", 5),
            patch.object(processing, "UPLOAD_DIR", upload_dir),
            self.assertRaises(HTTPException) as raised,
        ):
            asyncio.run(processing.submit_video(request, "clip.mp4", user=USER))
        self.assertEqual(raised.exception.status_code, 413)
        self.assertEqual(list(upload_dir.iterdir()), [])

    def test_submit_video_rejects_empty_body(self):
        upload_dir = self.output_root / "uploads"
        with (
            patch.object(processing, "UPLOAD_DIR", upload_dir),
            self.assertRaises(HTTPException) as raised,
        ):
            asyncio.run(processing.submit_video(ByteRequest(), "clip.mp4", user=USER))
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(list(upload_dir.iterdir()), [])

    def test_submit_video_queues_bytes_and_returns_session(self):
        upload_dir = self.output_root / "uploads"
        session = {
            "id": str(SESSION_ID), "camera_id": None, "source_type": "video",
            "status": "pending", "total_vehicles": 0, "error_message": None,
        }
        manager = SimpleNamespace(submit=lambda *args: None)
        with (
            patch.object(processing, "UPLOAD_DIR", upload_dir),
            patch.object(processing, "OUTPUT_DIR", self.output_root / "outputs"),
            patch.object(processing, "create_processing_session", return_value=session),
            patch.object(manager, "submit", wraps=manager.submit) as submit,
            patch.object(processing, "video_processing_manager", manager),
        ):
            result = asyncio.run(
                processing.submit_video(ByteRequest(b"video-bytes"), "folder\\clip.MP4", user=USER)
            )
        self.assertEqual(result["session_id"], str(SESSION_ID))
        self.assertEqual(result["input_filename"], "clip.MP4")
        self.assertEqual(submit.call_count, 1)
        submitted_session, submitted_owner, submitted_path = submit.call_args.args
        self.assertEqual(submitted_session, SESSION_ID)
        self.assertEqual(submitted_owner, USER.id)
        self.assertEqual(submitted_path.read_bytes(), b"video-bytes")
        self.assertTrue(submitted_path.exists())

    def test_submit_video_can_associate_an_owned_camera(self):
        camera_response = SimpleNamespace(data=[{"id": "camera"}])
        session = {
            "id": str(SESSION_ID), "camera_id": "camera", "source_type": "video",
            "status": "pending", "total_vehicles": 0, "error_message": None,
        }
        manager = SimpleNamespace(submit=lambda *args: None)
        camera_id = UUID(int=12)
        with (
            patch.object(processing, "UPLOAD_DIR", self.output_root / "uploads"),
            patch.object(processing, "OUTPUT_DIR", self.output_root / "outputs"),
            patch.object(processing, "_get_owned_camera", return_value=camera_response) as get_camera,
            patch.object(processing, "create_processing_session", return_value=session) as create,
            patch.object(processing, "video_processing_manager", manager),
        ):
            result = asyncio.run(
                processing.submit_video(ByteRequest(b"data"), "clip.mkv", camera_id, USER)
            )
        self.assertEqual(result["camera_id"], "camera")
        get_camera.assert_called_once_with(camera_id, USER.id)
        self.assertEqual(create.call_args.args, (USER.id, camera_id))

    def test_submit_video_rejects_camera_not_owned_by_user(self):
        with (
            patch.object(processing, "_get_owned_camera", return_value=SimpleNamespace(data=[])),
            self.assertRaises(HTTPException) as raised,
        ):
            asyncio.run(
                processing.submit_video(ByteRequest(b"data"), "clip.mp4", UUID(int=12), USER)
            )
        self.assertEqual(raised.exception.status_code, 404)

    def test_submit_video_cleans_upload_when_session_creation_fails(self):
        upload_dir = self.output_root / "uploads"
        with (
            patch.object(processing, "UPLOAD_DIR", upload_dir),
            patch.object(processing, "create_processing_session", side_effect=RuntimeError("db error")),
            self.assertRaises(HTTPException) as raised,
            self.assertLogs(processing.logger, level="ERROR"),
        ):
            asyncio.run(processing.submit_video(ByteRequest(b"data"), "clip.mp4", user=USER))
        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(list(upload_dir.iterdir()), [])

    def test_submit_video_cleans_upload_and_marks_session_failed_if_queue_fails(self):
        upload_dir = self.output_root / "uploads"
        session = {
            "id": str(SESSION_ID), "camera_id": None, "source_type": "video",
            "status": "pending", "total_vehicles": 0, "error_message": None,
        }
        manager = SimpleNamespace(submit=lambda *args: (_ for _ in ()).throw(RuntimeError("queue down")))
        with (
            patch.object(processing, "UPLOAD_DIR", upload_dir),
            patch.object(processing, "create_processing_session", return_value=session),
            patch.object(processing, "video_processing_manager", manager),
            patch.object(processing, "mark_processing_session_failed") as mark_failed,
            self.assertRaises(HTTPException) as raised,
            self.assertLogs(processing.logger, level="ERROR"),
        ):
            asyncio.run(processing.submit_video(ByteRequest(b"data"), "clip.mp4", user=USER))
        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(list(upload_dir.iterdir()), [])
        mark_failed.assert_called_once()

    def test_start_camera_queues_session_and_returns_camera_name(self):
        camera_id = UUID(int=44)
        camera = {"id": str(camera_id), "name": "North", "source_url": "0"}
        session = {
            "id": str(SESSION_ID), "camera_id": str(camera_id), "source_type": "video",
            "status": "pending", "total_vehicles": 0, "error_message": None,
        }
        manager = SimpleNamespace(start_camera=lambda *args: None)
        with (
            patch.object(processing, "_get_owned_camera", return_value=SimpleNamespace(data=[camera])) as get_camera,
            patch.object(processing, "create_processing_session", return_value=session) as create,
            patch.object(processing, "video_processing_manager", manager),
            patch.object(processing, "OUTPUT_DIR", self.output_root),
        ):
            response = asyncio.run(processing.start_camera_processing(camera_id, USER))
        get_camera.assert_called_once_with(camera_id, USER.id)
        create.assert_called_once_with(USER.id, camera_id, "video")
        self.assertEqual(response["camera_name"], "North")
        self.assertEqual(response["session_id"], str(SESSION_ID))

    def test_start_camera_returns_404_for_unowned_camera(self):
        camera_id = UUID(int=44)
        with patch.object(processing, "_get_owned_camera", return_value=SimpleNamespace(data=[])):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(processing.start_camera_processing(camera_id, USER))
        self.assertEqual(raised.exception.status_code, 404)

    def test_start_camera_requires_source_url(self):
        camera_id = UUID(int=44)
        camera = {"id": str(camera_id), "name": "North", "source_url": "  "}
        with patch.object(processing, "_get_owned_camera", return_value=SimpleNamespace(data=[camera])):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(processing.start_camera_processing(camera_id, USER))
        self.assertEqual(raised.exception.status_code, 400)

    def test_start_camera_marks_session_failed_when_stream_is_already_active(self):
        camera_id = UUID(int=44)
        camera = {"id": str(camera_id), "name": "North", "source_url": "0"}
        session = {
            "id": str(SESSION_ID), "camera_id": str(camera_id), "source_type": "video",
            "status": "pending", "total_vehicles": 0, "error_message": None,
        }
        manager = SimpleNamespace(
            start_camera=lambda *args: (_ for _ in ()).throw(RuntimeError("A camera stream is already active"))
        )
        with (
            patch.object(processing, "_get_owned_camera", return_value=SimpleNamespace(data=[camera])),
            patch.object(processing, "create_processing_session", return_value=session),
            patch.object(processing, "video_processing_manager", manager),
            patch.object(processing, "mark_processing_session_failed") as mark_failed,
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(processing.start_camera_processing(camera_id, USER))
        self.assertEqual(raised.exception.status_code, 409)
        mark_failed.assert_called_once_with(SESSION_ID, USER.id, "A camera stream is already active")

    def test_start_camera_converts_session_creation_error_to_500(self):
        camera_id = UUID(int=44)
        camera = {"id": str(camera_id), "name": "North", "source_url": "0"}
        with (
            patch.object(processing, "_get_owned_camera", return_value=SimpleNamespace(data=[camera])),
            patch.object(processing, "create_processing_session", side_effect=RuntimeError("database down")),
            self.assertLogs(processing.logger, level="ERROR"),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(processing.start_camera_processing(camera_id, USER))
        self.assertEqual(raised.exception.status_code, 500)

    def test_stop_camera_returns_404_without_active_session(self):
        manager = SimpleNamespace(stop_camera=lambda camera_id, owner_id: None)
        with patch.object(processing, "video_processing_manager", manager):
            with self.assertRaises(HTTPException) as raised:
                processing.stop_camera_processing(UUID(int=44), USER)
        self.assertEqual(raised.exception.status_code, 404)

    def test_stop_camera_returns_stop_requested(self):
        manager = SimpleNamespace(stop_camera=lambda camera_id, owner_id: str(SESSION_ID))
        with patch.object(processing, "video_processing_manager", manager):
            result = processing.stop_camera_processing(UUID(int=44), USER)
        self.assertEqual(result, {"session_id": str(SESSION_ID), "status": "stop_requested"})


if __name__ == "__main__":
    unittest.main()
