import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")

from app.services import video_processing as service  # noqa: E402


class FakeQuery:
    def __init__(self, calls, table_name):
        self.calls = calls
        self.table_name = table_name
        self.response_data = [{"id": "row-1"}]

    def __getattr__(self, name):
        if name in {"insert", "update", "select", "eq", "in_"}:
            def record(*args, **kwargs):
                self.calls.append((self.table_name, name, args, kwargs))
                return self
            return record
        raise AttributeError(name)

    def execute(self):
        self.calls.append((self.table_name, "execute", (), {}))
        return SimpleNamespace(data=self.response_data)


class FakeSupabase:
    def __init__(self):
        self.calls = []

    def table(self, name):
        return FakeQuery(self.calls, name)


class FakeExecutor:
    def __init__(self):
        self.submissions = []

    def submit(self, function, *args):
        self.submissions.append((function, args))
        return FakeFuture()


class FakeFuture:
    def __init__(self, cancel_result=True, running=False, done=False):
        self.cancel_result = cancel_result
        self.is_running = running
        self.is_done = done

    def cancel(self):
        return self.cancel_result

    def running(self):
        return self.is_running

    def done(self):
        return self.is_done


class VideoProcessingServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.addCleanup(self.temp_dir.cleanup)

    def write_csv(self, path, headers, rows):
        with path.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)

    def test_create_processing_session_inserts_expected_defaults(self):
        fake = FakeSupabase()
        session = {"id": "session-1", "status": "pending"}
        fake_query = FakeQuery(fake.calls, "processing_sessions")
        fake_query.response_data = [session]
        with patch.object(service, "supabase", SimpleNamespace(table=lambda name: fake_query)):
            result = service.create_processing_session("owner", UUID(int=5))
        self.assertEqual(result, session)
        insert_call = next(call for call in fake.calls if call[1] == "insert")
        payload = insert_call[2][0]
        self.assertEqual(payload["owner_id"], "owner")
        self.assertEqual(payload["camera_id"], str(UUID(int=5)))
        self.assertEqual(payload["source_type"], "video")
        self.assertEqual(payload["status"], "pending")
        self.assertEqual(payload["total_vehicles"], 0)

    def test_create_processing_session_errors_when_database_returns_no_row(self):
        query = FakeQuery([], "processing_sessions")
        query.response_data = []
        with patch.object(service, "supabase", SimpleNamespace(table=lambda name: query)):
            with self.assertRaisesRegex(RuntimeError, "did not return"):
                service.create_processing_session("owner")

    def test_get_owned_processing_session_filters_by_id_and_owner(self):
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            result = service.get_owned_processing_session(UUID(int=8), "owner")
        self.assertEqual(result, {"id": "row-1"})
        self.assertIn(("processing_sessions", "eq", ("id", str(UUID(int=8))), {}), fake.calls)
        self.assertIn(("processing_sessions", "eq", ("owner_id", "owner"), {}), fake.calls)

    def test_get_owned_processing_session_returns_none_when_absent(self):
        query = FakeQuery([], "processing_sessions")
        query.response_data = []
        with patch.object(service, "supabase", SimpleNamespace(table=lambda name: query)):
            self.assertIsNone(service.get_owned_processing_session(UUID(int=8), "owner"))

    def test_update_session_raises_when_owned_update_matches_no_rows(self):
        query = FakeQuery([], "processing_sessions")
        query.response_data = []
        with patch.object(service, "supabase", SimpleNamespace(table=lambda name: query)):
            with self.assertRaisesRegex(RuntimeError, "Could not update"):
                service._update_session("s1", "owner", {"status": "completed"})

    def test_update_session_updates_only_matching_owner(self):
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            service._update_session("session-1", "owner-1", {"status": "processing"})
        self.assertIn(("processing_sessions", "update", ({"status": "processing"},), {}), fake.calls)
        self.assertIn(("processing_sessions", "eq", ("id", "session-1"), {}), fake.calls)
        self.assertIn(("processing_sessions", "eq", ("owner_id", "owner-1"), {}), fake.calls)

    def test_update_camera_status_scopes_change_to_owner(self):
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            service._update_camera_status("camera-1", "owner-1", "online")
        self.assertIn(("cameras", "update", ({"status": "online"},), {}), fake.calls)
        self.assertIn(("cameras", "eq", ("id", "camera-1"), {}), fake.calls)
        self.assertIn(("cameras", "eq", ("owner_id", "owner-1"), {}), fake.calls)

    def test_run_job_completes_and_persists_successful_counter_outputs(self):
        session_id = "session-success"
        input_path = self.root / "input.mp4"
        input_path.touch()
        output_root = self.root / "jobs"
        output_dir = output_root / session_id
        statuses = []

        def fake_popen(command, **kwargs):
            environment = kwargs["env"]
            Path(environment["TRAFFIC_OUTPUT_PATH"]).write_bytes(b"video")
            for name in (
                "TRAFFIC_FLOW_CSV_PATH",
                "TRAFFIC_EVENTS_CSV_PATH",
                "TRAFFIC_CONGESTION_CSV_PATH",
            ):
                Path(environment[name]).write_text("header\n", encoding="utf-8")
            return SimpleNamespace(poll=lambda: 0, returncode=0)

        def capture_update(_session_id, _owner, values):
            statuses.append(values)

        manager = service.VideoProcessingManager()
        with (
            patch.object(service, "OUTPUT_DIR", output_root),
            patch.object(service.subprocess, "Popen", side_effect=fake_popen),
            patch.object(service, "_update_session", side_effect=capture_update),
            patch.object(service, "_make_browser_compatible_video") as encode,
            patch.object(service, "_persist_vehicle_events", return_value=(6, {})) as persist_events,
            patch.object(service, "_persist_traffic_statistics") as persist_statistics,
            patch.object(service, "_utc_now", return_value="fixed-time"),
        ):
            manager._run_job(session_id, "owner", input_path)

        self.assertEqual([item.get("status") for item in statuses], ["processing", "completed"])
        self.assertEqual(statuses[-1]["total_vehicles"], 6)
        self.assertIsNone(statuses[-1]["error_message"])
        self.assertTrue((output_dir / "automatic_counted_traffic.mp4").is_file())
        encode.assert_called_once_with(output_dir / "automatic_counted_traffic.mp4")
        persist_events.assert_called_once()
        persist_statistics.assert_called_once_with(session_id, output_dir)

    def test_run_job_marks_session_failed_when_counter_exits_nonzero(self):
        session_id = "session-failure"
        input_path = self.root / "input.mp4"
        input_path.touch()
        output_root = self.root / "jobs"
        statuses = []

        with (
            patch.object(service, "OUTPUT_DIR", output_root),
            patch.object(service.subprocess, "Popen", return_value=SimpleNamespace(poll=lambda: 2, returncode=2)),
            patch.object(service, "_update_session", side_effect=lambda _s, _o, values: statuses.append(values)),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            service.VideoProcessingManager()._run_job(session_id, "owner", input_path)

        self.assertEqual([item.get("status") for item in statuses], ["processing", "failed"])
        self.assertIn("Video processing failed", statuses[-1]["error_message"])
        self.assertEqual(statuses[-1]["ended_at"], "fixed-time")

    def test_run_job_publishes_stop_file_and_finishes_as_cancelled(self):
        session_id = "session-cancelled"
        input_path = self.root / "input.mp4"
        input_path.touch()
        output_root = self.root / "cancelled-jobs"
        output_dir = output_root / session_id
        statuses = []

        def fake_popen(_command, **kwargs):
            environment = kwargs["env"]
            self.assertEqual(environment["TRAFFIC_STOP_FILE"], str(output_dir / "cancel.requested"))
            Path(environment["TRAFFIC_STOP_FILE"]).touch()
            return SimpleNamespace(poll=lambda: 0, returncode=0)

        with (
            patch.object(service, "OUTPUT_DIR", output_root),
            patch.object(service.subprocess, "Popen", side_effect=fake_popen),
            patch.object(service, "_update_session", side_effect=lambda _s, _o, values: statuses.append(values)),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            patch.object(service, "_persist_vehicle_events") as persist_events,
        ):
            service.VideoProcessingManager()._run_job(session_id, "owner", input_path)
        self.assertEqual([item["status"] for item in statuses], ["processing", "failed"])
        self.assertEqual(statuses[-1]["error_message"], "Cancelled by user.")
        self.assertTrue((output_dir / "cancelled").is_file())
        persist_events.assert_not_called()

    def test_run_job_marks_session_failed_when_output_video_is_missing(self):
        statuses = []
        input_path = self.root / "input.mp4"
        input_path.touch()
        with (
            patch.object(service, "OUTPUT_DIR", self.root / "missing-output-jobs"),
            patch.object(service.subprocess, "Popen", return_value=SimpleNamespace(poll=lambda: 0, returncode=0)),
            patch.object(service, "_update_session", side_effect=lambda _s, _o, values: statuses.append(values)),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            service.VideoProcessingManager()._run_job("missing-output", "owner", input_path)
        self.assertEqual(statuses[-1]["status"], "failed")
        self.assertIn("without creating its output video", statuses[-1]["error_message"])

    def test_run_job_marks_session_failed_when_analytics_persistence_raises(self):
        session_id = "session-persist-failure"
        input_path = self.root / "input.mp4"
        input_path.touch()
        output_root = self.root / "persist-failure-jobs"
        output_dir = output_root / session_id
        statuses = []

        def fake_popen(command, **kwargs):
            Path(kwargs["env"]["TRAFFIC_OUTPUT_PATH"]).write_bytes(b"video")
            return SimpleNamespace(poll=lambda: 0, returncode=0)

        with (
            patch.object(service, "OUTPUT_DIR", output_root),
            patch.object(service.subprocess, "Popen", side_effect=fake_popen),
            patch.object(service, "_update_session", side_effect=lambda _s, _o, values: statuses.append(values)),
            patch.object(service, "_make_browser_compatible_video"),
            patch.object(service, "_persist_vehicle_events", side_effect=RuntimeError("database insert failed")),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            service.VideoProcessingManager()._run_job(session_id, "owner", input_path)
        self.assertEqual(statuses[-1]["status"], "failed")
        self.assertIn("database insert failed", statuses[-1]["error_message"])
        self.assertTrue((output_dir / "automatic_counted_traffic.mp4").is_file())

    def test_mark_failed_limits_error_message_and_sets_end_time(self):
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake), patch.object(service, "_utc_now", return_value="now"):
            service.mark_processing_session_failed(UUID(int=2), "owner", "x" * 2500)
        update = next(call for call in fake.calls if call[1] == "update")
        self.assertEqual(len(update[2][0]["error_message"]), 2000)
        self.assertEqual(update[2][0]["status"], "failed")
        self.assertEqual(update[2][0]["ended_at"], "now")

    def test_recovery_marks_pending_sessions_and_cameras_offline(self):
        calls = []
        pending_rows = [
            {"id": "session-a", "camera_id": "camera-a", "owner_id": "owner-a"},
            {"id": "session-b", "camera_id": None, "owner_id": "owner-b"},
        ]

        class RecoveryQuery:
            def __init__(self, table):
                self.table_name = table
                self.data = pending_rows if table == "processing_sessions" and not any(
                    call[0] == "execute-select" for call in calls
                ) else []

            def __getattr__(self, name):
                if name in {"select", "in_", "update", "eq"}:
                    def record(*args, **kwargs):
                        calls.append((name, self.table_name, args, kwargs))
                        if name == "select":
                            calls.append(("select-start", self.table_name, args, kwargs))
                        return self
                    return record
                raise AttributeError(name)

            def execute(self):
                selected = any(call[0] == "select-start" for call in calls)
                calls.append(("execute-select" if selected else "execute-write", self.table_name, (), {}))
                data = self.data if selected else []
                # Only the initial SELECT returns the pending rows.
                if selected:
                    self.data = []
                return SimpleNamespace(data=data)

        class RecoveryDB:
            def table(self, name):
                return RecoveryQuery(name)

        with (
            patch.object(service, "supabase", RecoveryDB()),
            patch.object(service, "_utc_now", return_value="recovery-time"),
        ):
            service.mark_interrupted_sessions_failed()

        updates = [call for call in calls if call[0] == "update"]
        self.assertEqual(len(updates), 3)
        self.assertEqual(updates[0][1], "processing_sessions")
        self.assertEqual(updates[0][2][0]["status"], "failed")
        self.assertEqual(updates[0][2][0]["ended_at"], "recovery-time")
        self.assertEqual(updates[1][1], "cameras")
        self.assertEqual(updates[1][2][0], {"status": "offline"})
        self.assertEqual(updates[2][1], "processing_sessions")

    def test_insert_batches_splits_at_configured_size(self):
        fake = FakeSupabase()
        rows = [{"i": i} for i in range(5)]
        with (
            patch.object(service, "supabase", fake),
            patch.object(service, "DB_INSERT_BATCH_SIZE", 2),
        ):
            service._insert_batches("vehicle_events", rows)
        inserted = [call[2][0] for call in fake.calls if call[1] == "insert"]
        self.assertEqual([len(batch) for batch in inserted], [2, 2, 1])
        self.assertEqual([row for batch in inserted for row in batch], rows)

    def test_insert_batches_handles_empty_collection(self):
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            service._insert_batches("vehicle_events", [])
        self.assertEqual(fake.calls, [])

    def test_persist_vehicle_events_maps_csv_and_counts_categories(self):
        csv_path = self.root / "events.csv"
        self.write_csv(csv_path, ["track_id", "vehicle_type", "confidence", "video_time_seconds"], [
            {"track_id": "4", "vehicle_type": "car", "confidence": "0.93", "video_time_seconds": "3.5"},
            {"track_id": "9", "vehicle_type": "motorcycle", "confidence": "0.8", "video_time_seconds": "8"},
            {"track_id": "10", "vehicle_type": "unknown", "confidence": "0.5", "video_time_seconds": "9"},
        ])
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            count, categories = service._persist_vehicle_events("session", csv_path)
        inserted = next(call[2][0] for call in fake.calls if call[1] == "insert")
        self.assertEqual(count, 3)
        self.assertEqual(categories, {"car": 1, "motorcycle": 1, "bus": 0, "truck": 0})
        self.assertEqual(inserted[0], {
            "session_id": "session",
            "tracking_id": 4,
            "vehicle_type": "car",
            "confidence": 0.93,
            "video_time_seconds": 3.5,
        })

    def test_persist_vehicle_events_handles_header_only_file(self):
        csv_path = self.root / "empty-events.csv"
        self.write_csv(csv_path, ["track_id", "vehicle_type", "confidence", "video_time_seconds"], [])
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            count, categories = service._persist_vehicle_events("session", csv_path)
        self.assertEqual(count, 0)
        self.assertEqual(categories, {"car": 0, "motorcycle": 0, "bus": 0, "truck": 0})
        self.assertEqual(fake.calls, [])

    def test_persist_vehicle_events_rejects_invalid_numeric_values(self):
        csv_path = self.root / "invalid-events.csv"
        self.write_csv(csv_path, ["track_id", "vehicle_type", "confidence", "video_time_seconds"], [
            {"track_id": "not-an-id", "vehicle_type": "car", "confidence": "0.9", "video_time_seconds": "1"},
        ])
        with self.assertRaises(ValueError):
            service._persist_vehicle_events("session", csv_path)

    def test_persist_vehicle_events_requires_csv_file(self):
        with self.assertRaises(FileNotFoundError):
            service._persist_vehicle_events("session", self.root / "missing.csv")

    def test_persist_vehicle_events_inserts_in_multiple_batches(self):
        csv_path = self.root / "events.csv"
        self.write_csv(csv_path, ["track_id", "vehicle_type", "confidence", "video_time_seconds"], [
            {"track_id": str(i), "vehicle_type": "car", "confidence": "0.9", "video_time_seconds": str(i)}
            for i in range(5)
        ])
        fake = FakeSupabase()
        with (
            patch.object(service, "supabase", fake),
            patch.object(service, "DB_INSERT_BATCH_SIZE", 2),
        ):
            count, _ = service._persist_vehicle_events("session", csv_path)
        inserted = [call[2][0] for call in fake.calls if call[1] == "insert"]
        self.assertEqual(count, 5)
        self.assertEqual([len(batch) for batch in inserted], [2, 2, 1])

    def test_persist_traffic_statistics_maps_flow_and_density_rows(self):
        output_dir = self.root / "outputs"
        output_dir.mkdir()
        self.write_csv(output_dir / "traffic_flow.csv", ["minute", "cars", "motorcycles", "buses", "trucks"], [
            {"minute": "1", "cars": "4", "motorcycles": "2", "buses": "1", "trucks": "0"},
        ])
        self.write_csv(output_dir / "congestion_analysis.csv", ["video_time_seconds", "visible_vehicles", "congestion_level"], [
            {"video_time_seconds": "2.5", "visible_vehicles": "7", "congestion_level": "Moderate"},
        ])
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            service._persist_traffic_statistics("session", output_dir)
        inserted = [call[2][0][0] for call in fake.calls if call[1] == "insert"]
        self.assertEqual(len(inserted), 2)
        self.assertEqual(inserted[0]["video_time_seconds"], 0)
        self.assertEqual(inserted[0]["cars"], 4)
        self.assertIsNone(inserted[0]["congestion_level"])
        self.assertEqual(inserted[1]["video_time_seconds"], 2.5)
        self.assertEqual(inserted[1]["visible_vehicles"], 7)
        self.assertEqual(inserted[1]["congestion_level"], "Moderate")

    def test_persist_traffic_flow_converts_minute_number_to_zero_based_seconds(self):
        output_dir = self.root / "flow"
        output_dir.mkdir()
        self.write_csv(output_dir / "traffic_flow.csv", ["minute", "cars", "motorcycles", "buses", "trucks"], [
            {"minute": "2", "cars": "1", "motorcycles": "0", "buses": "0", "trucks": "2"},
        ])
        self.write_csv(output_dir / "congestion_analysis.csv", ["video_time_seconds", "visible_vehicles", "congestion_level"], [])
        fake = FakeSupabase()
        with patch.object(service, "supabase", fake):
            service._persist_traffic_statistics("session", output_dir)
        batch = next(call[2][0] for call in fake.calls if call[1] == "insert")
        self.assertEqual(batch[0]["video_time_seconds"], 60)
        self.assertEqual(batch[0]["trucks"], 2)

    def test_persist_traffic_statistics_rejects_invalid_csv_values(self):
        output_dir = self.root / "invalid-stats"
        output_dir.mkdir()
        self.write_csv(output_dir / "traffic_flow.csv", ["minute", "cars", "motorcycles", "buses", "trucks"], [
            {"minute": "one", "cars": "0", "motorcycles": "0", "buses": "0", "trucks": "0"},
        ])
        self.write_csv(output_dir / "congestion_analysis.csv", ["video_time_seconds", "visible_vehicles", "congestion_level"], [])
        with self.assertRaises(ValueError):
            service._persist_traffic_statistics("session", output_dir)

    def test_persist_traffic_statistics_batches_large_density_series(self):
        output_dir = self.root / "outputs"
        output_dir.mkdir()
        self.write_csv(output_dir / "traffic_flow.csv", ["minute", "cars", "motorcycles", "buses", "trucks"], [])
        self.write_csv(output_dir / "congestion_analysis.csv", ["video_time_seconds", "visible_vehicles", "congestion_level"], [
            {"video_time_seconds": str(i), "visible_vehicles": "2", "congestion_level": "Low"}
            for i in range(5)
        ])
        fake = FakeSupabase()
        with (
            patch.object(service, "supabase", fake),
            patch.object(service, "DB_INSERT_BATCH_SIZE", 2),
        ):
            service._persist_traffic_statistics("session", output_dir)
        inserted = [call[2][0] for call in fake.calls if call[1] == "insert"]
        self.assertEqual([len(batch) for batch in inserted], [2, 2, 1])

    def test_make_browser_compatible_video_reencodes_and_caches(self):
        video = self.root / "processed.mp4"
        video.write_bytes(b"original")

        def fake_run(command, **kwargs):
            Path(command[-1]).write_bytes(b"h264")
            return SimpleNamespace(returncode=0, stderr="")

        with (
            patch.object(service.imageio_ffmpeg, "get_ffmpeg_exe", return_value="ffmpeg"),
            patch.object(service.subprocess, "run", side_effect=fake_run) as run,
        ):
            result = service._make_browser_compatible_video(video)
            self.assertEqual(video.read_bytes(), b"h264")
            self.assertTrue(video.with_suffix(".h264-ready").is_file())
            service._make_browser_compatible_video(video)
        self.assertEqual(result, video)
        run.assert_called_once()

    def test_make_browser_compatible_video_skips_when_ready_marker_exists(self):
        video = self.root / "cached.mp4"
        video.write_bytes(b"already-encoded")
        video.with_suffix(".h264-ready").touch()
        with patch.object(service.subprocess, "run") as run:
            result = service._make_browser_compatible_video(video)
        self.assertEqual(result, video)
        run.assert_not_called()

    def test_make_browser_compatible_video_uses_browser_playback_flags(self):
        video = self.root / "processed.mp4"
        video.write_bytes(b"original")

        def fake_run(command, **kwargs):
            Path(command[-1]).write_bytes(b"encoded")
            return SimpleNamespace(returncode=0, stderr="")

        with (
            patch.object(service.imageio_ffmpeg, "get_ffmpeg_exe", return_value="ffmpeg"),
            patch.object(service.subprocess, "run", side_effect=fake_run) as run,
        ):
            service._make_browser_compatible_video(video)
        command = run.call_args.args[0]
        self.assertIn("libx264", command)
        self.assertIn("yuv420p", command)
        self.assertIn("+faststart", command)
        self.assertEqual(run.call_args.kwargs["check"], False)

    def test_make_browser_compatible_video_raises_on_ffmpeg_failure_and_cleans_temp(self):
        video = self.root / "processed.mp4"
        video.write_bytes(b"original")
        with (
            patch.object(service.imageio_ffmpeg, "get_ffmpeg_exe", return_value="ffmpeg"),
            patch.object(service.subprocess, "run", return_value=SimpleNamespace(returncode=1, stderr="bad input")),
        ):
            with self.assertRaisesRegex(RuntimeError, "bad input"):
                service._make_browser_compatible_video(video)
        self.assertEqual(video.read_bytes(), b"original")
        self.assertFalse((self.root / "processed.browser.tmp.mp4").exists())

    def test_make_browser_compatible_video_cleans_temp_when_subprocess_raises(self):
        video = self.root / "processed.mp4"
        video.write_bytes(b"original")
        with (
            patch.object(service.imageio_ffmpeg, "get_ffmpeg_exe", return_value="ffmpeg"),
            patch.object(service.subprocess, "run", side_effect=OSError("cannot launch ffmpeg")),
        ):
            with self.assertRaisesRegex(OSError, "cannot launch"):
                service._make_browser_compatible_video(video)
        self.assertEqual(video.read_bytes(), b"original")
        self.assertFalse((self.root / "processed.browser.tmp.mp4").exists())

    def test_processing_manager_serializes_jobs_and_passes_arguments(self):
        manager = service.VideoProcessingManager()
        executor = FakeExecutor()
        manager._executor = executor
        session_id = UUID(int=3)
        input_path = self.root / "input.mp4"
        with patch.object(service, "OUTPUT_DIR", self.root / "submitted-jobs"):
            manager.submit(session_id, "owner", input_path)
        self.assertEqual(len(executor.submissions), 1)
        function, args = executor.submissions[0]
        self.assertEqual(function, manager._run_job)
        self.assertEqual(args, (str(session_id), "owner", input_path))

    def test_manager_queue_snapshot_reports_position_and_scopes_job_details_to_owner(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        with patch.object(service, "OUTPUT_DIR", self.root / "queue-jobs"):
            manager.submit(UUID(int=51), "owner-a", self.root / "a.mp4")
            manager.submit(UUID(int=52), "owner-b", self.root / "b.mp4")
            manager.submit(UUID(int=53), "owner-a", self.root / "c.mp4")
            snapshot = manager.queue_snapshot("owner-a")
        self.assertEqual(snapshot["queued_count"], 3)
        self.assertEqual(snapshot["running_count"], 0)
        self.assertEqual([item["queue_position"] for item in snapshot["jobs"]], [1, 3])
        self.assertEqual([item["source_type"] for item in snapshot["jobs"]], ["video", "video"])

    def test_manager_cancels_queued_video_immediately(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        session_id = UUID(int=61)
        output_dir = self.root / "cancel-jobs"
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.submit(session_id, "owner", self.root / "clip.mp4")
            result = manager.cancel_video(session_id, "owner")
            snapshot = manager.queue_snapshot("owner")
        self.assertEqual(result, "cancelled")
        self.assertTrue((output_dir / str(session_id) / "cancel.requested").is_file())
        self.assertTrue((output_dir / str(session_id) / "cancelled").is_file())
        self.assertEqual(snapshot["jobs"], [])

    def test_manager_requests_graceful_cancel_for_running_video(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        session_id = UUID(int=62)
        output_dir = self.root / "cancel-running-jobs"
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.submit(session_id, "owner", self.root / "clip.mp4")
            job = manager._video_jobs[str(session_id)]
            job["future"] = FakeFuture(cancel_result=False, running=True)
            job["status"] = "processing"
            result = manager.cancel_video(session_id, "owner")
            snapshot = manager.queue_snapshot("owner")
        self.assertEqual(result, "cancellation_requested")
        self.assertTrue((output_dir / str(session_id) / "cancel.requested").is_file())
        self.assertEqual(snapshot["running_count"], 1)
        self.assertTrue(snapshot["jobs"][0]["cancellation_requested"])
        self.assertEqual(snapshot["jobs"][0]["queue_position"], 0)

    def test_manager_rejects_video_cancel_during_finalization(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        session_id = UUID(int=63)
        with patch.object(service, "OUTPUT_DIR", self.root / "finalizing-jobs"):
            manager.submit(session_id, "owner", self.root / "clip.mp4")
            manager._video_jobs[str(session_id)]["status"] = "finalizing"
            self.assertEqual(manager.cancel_video(session_id, "owner"), "too_late")

    def test_manager_queue_snapshot_includes_running_camera(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        camera_id = UUID(int=64)
        session_id = UUID(int=65)
        with patch.object(service, "OUTPUT_DIR", self.root / "camera-queue"):
            manager.start_camera(session_id, "owner", camera_id, "0")
            manager._active_camera_jobs[str(camera_id)]["status"] = "processing"
            snapshot = manager.queue_snapshot("owner")
        self.assertEqual(snapshot["running_count"], 1)
        self.assertEqual(snapshot["jobs"][0]["source_type"], "camera")
        self.assertEqual(snapshot["jobs"][0]["queue_position"], 0)

    def test_manager_camera_start_rejects_second_active_stream(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        output_dir = self.root / "jobs"
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.start_camera(UUID(int=1), "owner", UUID(int=11), "0")
            with self.assertRaisesRegex(RuntimeError, "already active"):
                manager.start_camera(UUID(int=2), "owner", UUID(int=12), "1")
        self.assertEqual(len(manager._executor.submissions), 1)

    def test_manager_start_camera_creates_marker_and_queues_worker(self):
        manager = service.VideoProcessingManager()
        executor = FakeExecutor()
        manager._executor = executor
        output_dir = self.root / "jobs"
        session_id = UUID(int=1)
        camera_id = UUID(int=11)
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.start_camera(session_id, "owner", camera_id, "0")
        self.assertTrue((output_dir / str(session_id) / "camera_session").is_file())
        function, args = executor.submissions[0]
        self.assertEqual(function, manager._run_camera_job)
        self.assertEqual(args[:4], (str(session_id), "owner", str(camera_id), "0"))
        self.assertTrue(args[4].name.endswith("stop.requested"))

    def test_manager_start_camera_removes_stale_stop_request(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        output_dir = self.root / "jobs"
        session_id = UUID(int=31)
        stop_path = output_dir / str(session_id) / "stop.requested"
        stop_path.parent.mkdir(parents=True)
        stop_path.touch()
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.start_camera(session_id, "owner", UUID(int=41), "0")
        self.assertFalse(stop_path.exists())

    def test_manager_start_camera_rolls_back_active_entry_if_queue_fails(self):
        manager = service.VideoProcessingManager()

        class BrokenExecutor:
            def submit(self, *args):
                raise RuntimeError("executor unavailable")

        manager._executor = BrokenExecutor()
        with patch.object(service, "OUTPUT_DIR", self.root / "jobs"):
            with self.assertRaisesRegex(RuntimeError, "executor unavailable"):
                manager.start_camera(UUID(int=1), "owner", UUID(int=11), "0")
        self.assertEqual(manager._active_camera_jobs, {})

    def test_manager_stop_camera_enforces_owner_and_requests_stop(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        output_dir = self.root / "jobs"
        session_id = UUID(int=1)
        camera_id = UUID(int=11)
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.start_camera(session_id, "owner", camera_id, "0")
            self.assertIsNone(manager.stop_camera(camera_id, "somebody-else"))
            self.assertFalse((output_dir / str(session_id) / "stop.requested").exists())
            self.assertEqual(manager.stop_camera(camera_id, "owner"), str(session_id))
        self.assertTrue((output_dir / str(session_id) / "stop.requested").is_file())

    def test_manager_stop_all_requests_stop_for_each_active_camera(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        output_dir = self.root / "jobs"
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.start_camera(UUID(int=1), "owner", UUID(int=11), "0")
            manager.stop_all_cameras()
        self.assertTrue((output_dir / str(UUID(int=1)) / "stop.requested").is_file())

    def test_manager_stop_all_requests_stop_for_every_stream(self):
        manager = service.VideoProcessingManager()
        manager._executor = FakeExecutor()
        output_dir = self.root / "jobs"
        with patch.object(service, "OUTPUT_DIR", output_dir):
            manager.start_camera(UUID(int=1), "owner", UUID(int=11), "0")
            # The public API intentionally prevents two active feeds, so seed a
            # second active worker to exercise shutdown's all-jobs behavior.
            second_stop = output_dir / str(UUID(int=2)) / "stop.requested"
            manager._active_camera_jobs[str(UUID(int=12))] = {
                "session_id": str(UUID(int=2)),
                "owner_id": "owner",
                "stop_path": second_stop,
            }
            manager.stop_all_cameras()
        self.assertTrue((output_dir / str(UUID(int=1)) / "stop.requested").is_file())
        self.assertTrue(second_stop.is_file())

    def test_run_camera_job_completes_and_resets_camera_status(self):
        session_id = str(UUID(int=201))
        camera_id = str(UUID(int=202))
        stop_path = self.root / "jobs" / session_id / "stop.requested"
        output_root = self.root / "jobs"
        updates = []

        class FinishedProcess:
            returncode = 0

            @staticmethod
            def poll():
                return 0

        def fake_popen(command, **kwargs):
            env = kwargs["env"]
            Path(env["TRAFFIC_OUTPUT_PATH"]).write_bytes(b"video")
            for key in (
                "TRAFFIC_FLOW_CSV_PATH",
                "TRAFFIC_EVENTS_CSV_PATH",
                "TRAFFIC_CONGESTION_CSV_PATH",
            ):
                Path(env[key]).write_text("header\n", encoding="utf-8")
            stop_path.touch()
            return FinishedProcess()

        manager = service.VideoProcessingManager()
        manager._active_camera_jobs[camera_id] = {
            "session_id": session_id,
            "owner_id": "owner",
            "stop_path": stop_path,
        }
        with (
            patch.object(service, "OUTPUT_DIR", output_root),
            patch.object(service.subprocess, "Popen", side_effect=fake_popen),
            patch.object(service, "_update_session", side_effect=lambda *args: updates.append(("session", args))),
            patch.object(service, "_update_camera_status", side_effect=lambda *args: updates.append(("camera", args))),
            patch.object(service, "_make_browser_compatible_video"),
            patch.object(service, "_persist_vehicle_events", return_value=(3, {})),
            patch.object(service, "_persist_traffic_statistics"),
            patch.object(service, "_utc_now", return_value="fixed-time"),
        ):
            manager._run_camera_job(session_id, "owner", camera_id, "0", stop_path)

        self.assertEqual([kind for kind, _ in updates], ["session", "camera", "camera", "session"])
        self.assertEqual(updates[1][1], (camera_id, "owner", "online"))
        self.assertEqual(updates[2][1], (camera_id, "owner", "offline"))
        self.assertEqual(updates[3][1][2]["status"], "completed")
        self.assertEqual(updates[3][1][2]["total_vehicles"], 3)
        self.assertNotIn(camera_id, manager._active_camera_jobs)

    def test_run_camera_job_marks_unexpected_stream_end_as_failed(self):
        session_id = str(UUID(int=211))
        camera_id = str(UUID(int=212))
        stop_path = self.root / "jobs" / session_id / "stop.requested"
        updates = []

        class FinishedProcess:
            returncode = 0

            @staticmethod
            def poll():
                return 0

        manager = service.VideoProcessingManager()
        manager._active_camera_jobs[camera_id] = {
            "session_id": session_id,
            "owner_id": "owner",
            "stop_path": stop_path,
        }
        with (
            patch.object(service, "OUTPUT_DIR", self.root / "jobs"),
            patch.object(service.subprocess, "Popen", return_value=FinishedProcess()),
            patch.object(service, "_update_session", side_effect=lambda *args: updates.append(("session", args))),
            patch.object(service, "_update_camera_status", side_effect=lambda *args: updates.append(("camera", args))),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            manager._run_camera_job(session_id, "owner", camera_id, "0", stop_path)

        self.assertEqual(updates[-2][0], "session")
        self.assertEqual(updates[-2][1][2]["status"], "failed")
        self.assertIn("ended unexpectedly", updates[-2][1][2]["error_message"])
        self.assertEqual(updates[-1], ("camera", (camera_id, "owner", "error")))
        self.assertNotIn(camera_id, manager._active_camera_jobs)

    def test_run_camera_job_marks_nonzero_process_as_failed(self):
        session_id = str(UUID(int=221))
        camera_id = str(UUID(int=222))
        stop_path = self.root / "jobs" / session_id / "stop.requested"
        updates = []

        class FailedProcess:
            returncode = 4

            @staticmethod
            def poll():
                return 4

        manager = service.VideoProcessingManager()
        with (
            patch.object(service, "OUTPUT_DIR", self.root / "jobs"),
            patch.object(service.subprocess, "Popen", return_value=FailedProcess()),
            patch.object(service, "_update_session", side_effect=lambda *args: updates.append(("session", args))),
            patch.object(service, "_update_camera_status", side_effect=lambda *args: updates.append(("camera", args))),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            manager._run_camera_job(session_id, "owner", camera_id, "0", stop_path)

        self.assertEqual(updates[-2][1][2]["status"], "failed")
        self.assertIn("Camera processing failed", updates[-2][1][2]["error_message"])
        self.assertEqual(updates[-1], ("camera", (camera_id, "owner", "error")))

    def test_run_camera_job_marks_session_failed_when_counter_output_is_missing(self):
        session_id = str(UUID(int=231))
        camera_id = str(UUID(int=232))
        stop_path = self.root / "jobs" / session_id / "stop.requested"
        updates = []

        class FinishedProcess:
            returncode = 0

            @staticmethod
            def poll():
                return 0

        def fake_popen(command, **kwargs):
            stop_path.touch()
            return FinishedProcess()

        manager = service.VideoProcessingManager()
        with (
            patch.object(service, "OUTPUT_DIR", self.root / "jobs"),
            patch.object(service.subprocess, "Popen", side_effect=fake_popen),
            patch.object(service, "_update_session", side_effect=lambda *args: updates.append(("session", args))),
            patch.object(service, "_update_camera_status", side_effect=lambda *args: updates.append(("camera", args))),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            manager._run_camera_job(session_id, "owner", camera_id, "0", stop_path)

        self.assertEqual(updates[-2][1][2]["status"], "failed")
        self.assertIn("did not create its output video", updates[-2][1][2]["error_message"])

    def test_run_camera_job_handles_process_launch_error_and_clears_active_state(self):
        session_id = str(UUID(int=241))
        camera_id = str(UUID(int=242))
        stop_path = self.root / "jobs" / session_id / "stop.requested"
        updates = []
        manager = service.VideoProcessingManager()
        manager._active_camera_jobs[camera_id] = {
            "session_id": session_id,
            "owner_id": "owner",
            "stop_path": stop_path,
        }
        with (
            patch.object(service, "OUTPUT_DIR", self.root / "jobs"),
            patch.object(service.subprocess, "Popen", side_effect=OSError("camera process cannot start")),
            patch.object(service, "_update_session", side_effect=lambda *args: updates.append(("session", args))),
            patch.object(service, "_update_camera_status", side_effect=lambda *args: updates.append(("camera", args))),
            patch.object(service, "_utc_now", return_value="fixed-time"),
            self.assertLogs(service.logger, level="ERROR"),
        ):
            manager._run_camera_job(session_id, "owner", camera_id, "0", stop_path)
        self.assertEqual(updates[-2][1][2]["status"], "failed")
        self.assertIn("camera process cannot start", updates[-2][1][2]["error_message"])
        self.assertEqual(updates[-1], ("camera", (camera_id, "owner", "error")))
        self.assertNotIn(camera_id, manager._active_camera_jobs)


if __name__ == "__main__":
    unittest.main()
