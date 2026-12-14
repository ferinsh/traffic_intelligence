from concurrent.futures import ThreadPoolExecutor
import csv
import logging
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock
import time
from uuid import UUID

import imageio_ffmpeg

from app.supabase_client import supabase


logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[3]
UPLOAD_DIR = PROJECT_ROOT / "data" / "uploads"
OUTPUT_DIR = PROJECT_ROOT / "data" / "output" / "jobs"
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024
ALLOWED_VIDEO_SUFFIXES = {".mp4", ".avi", ".mov", ".mkv"}
DB_INSERT_BATCH_SIZE = 500
VIDEO_ENCODING_LOCK = Lock()


def _make_browser_compatible_video(video_path: Path):
    """Re-encode OpenCV's mp4v output as H.264 for browser playback."""
    marker_path = video_path.with_suffix(".h264-ready")
    compatible_path = video_path.with_name(
        f"{video_path.stem}.browser.tmp{video_path.suffix}"
    )
    with VIDEO_ENCODING_LOCK:
        if marker_path.is_file():
            return video_path

        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(compatible_path),
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            if result.returncode != 0 or not compatible_path.is_file():
                details = (result.stderr or "FFmpeg did not create an output file.").strip()
                raise RuntimeError(
                    f"Could not encode browser-compatible video: {details[-2000:]}"
                )
            compatible_path.replace(video_path)
            marker_path.touch()
        finally:
            compatible_path.unlink(missing_ok=True)
    return video_path


def create_processing_session(
    owner_id: str,
    camera_id: UUID | None = None,
    source_type: str = "video",
):
    session_data = {
        "owner_id": str(owner_id),
        "camera_id": str(camera_id) if camera_id else None,
        "source_type": source_type,
        "status": "pending",
        "total_vehicles": 0,
        "error_message": None,
    }
    response = (
        supabase.table("processing_sessions")
        .insert(session_data)
        .select("*")
        .execute()
    )
    if not response.data:
        raise RuntimeError("Supabase did not return the created processing session")
    return response.data[0]


def get_owned_processing_session(session_id: UUID, owner_id: str):
    response = (
        supabase.table("processing_sessions")
        .select(
            "id, owner_id, camera_id, source_type, started_at, ended_at, "
            "status, total_vehicles, error_message"
        )
        .eq("id", str(session_id))
        .eq("owner_id", str(owner_id))
        .execute()
    )
    return response.data[0] if response.data else None


def _update_session(session_id: str, owner_id: str, values: dict):
    response = (
        supabase.table("processing_sessions")
        .update(values)
        .eq("id", session_id)
        .eq("owner_id", owner_id)
        .select("id")
        .execute()
    )
    if not response.data:
        raise RuntimeError("Could not update the owned processing session")


def _update_camera_status(camera_id: str, owner_id: str, camera_status: str):
    response = (
        supabase.table("cameras")
        .update({"status": camera_status})
        .eq("id", camera_id)
        .eq("owner_id", owner_id)
        .execute()
    )
    if not response.data:
        raise RuntimeError("Could not update the owned camera status")


def mark_processing_session_failed(session_id: UUID, owner_id: str, message: str):
    _update_session(
        str(session_id),
        str(owner_id),
        {
            "status": "failed",
            "ended_at": _utc_now(),
            "error_message": message[-2000:],
        },
    )


def mark_interrupted_sessions_failed():
    """Mark jobs left pending by a backend restart as failed."""
    response = (
        supabase.table("processing_sessions")
        .select("id, camera_id, owner_id")
        .in_("status", ["pending", "processing"])
        .execute()
    )
    for row in response.data or []:
        supabase.table("processing_sessions").update(
            {
                "status": "failed",
                "ended_at": _utc_now(),
                "error_message": "Backend restarted before video processing completed.",
            }
        ).eq("id", row["id"]).execute()
        if row.get("camera_id") and row.get("owner_id"):
            supabase.table("cameras").update({"status": "offline"}).eq(
                "id", row["camera_id"]
            ).eq("owner_id", row["owner_id"]).execute()


def _utc_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _insert_batches(table_name: str, rows):
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) >= DB_INSERT_BATCH_SIZE:
            supabase.table(table_name).insert(batch).execute()
            batch = []
    if batch:
        supabase.table(table_name).insert(batch).execute()


def _persist_vehicle_events(session_id: str, events_path: Path):
    event_count = 0
    counts_by_type = {"car": 0, "motorcycle": 0, "bus": 0, "truck": 0}
    with events_path.open(newline="", encoding="utf-8") as events_file:
        rows = csv.DictReader(events_file)
        batch = []
        for event in rows:
            vehicle_type = event["vehicle_type"]
            record = {
                "session_id": session_id,
                "tracking_id": int(event["track_id"]),
                "vehicle_type": vehicle_type,
                "confidence": float(event["confidence"]),
                "video_time_seconds": float(event["video_time_seconds"]),
            }
            batch.append(record)
            event_count += 1
            if vehicle_type in counts_by_type:
                counts_by_type[vehicle_type] += 1
            if len(batch) >= DB_INSERT_BATCH_SIZE:
                supabase.table("vehicle_events").insert(batch).execute()
                batch = []
        if batch:
            supabase.table("vehicle_events").insert(batch).execute()
    return event_count, counts_by_type


def _persist_traffic_statistics(session_id: str, output_dir: Path):
    # The existing schema stores flow and congestion samples in the same table.
    # Flow rows have no congestion_level; density rows have it populated.
    with (output_dir / "traffic_flow.csv").open(
        newline="", encoding="utf-8"
    ) as flow_file:
        flow_rows = []
        for row in csv.DictReader(flow_file):
            flow_rows.append(
                {
                    "session_id": session_id,
                    "video_time_seconds": (int(row["minute"]) - 1) * 60,
                    "visible_vehicles": 0,
                    "cars": int(row["cars"]),
                    "motorcycles": int(row["motorcycles"]),
                    "buses": int(row["buses"]),
                    "trucks": int(row["trucks"]),
                    "congestion_level": None,
                }
            )
        _insert_batches("traffic_statistics", flow_rows)

    with (output_dir / "congestion_analysis.csv").open(
        newline="", encoding="utf-8"
    ) as congestion_file:
        congestion_rows = []
        for row in csv.DictReader(congestion_file):
            congestion_rows.append(
                {
                    "session_id": session_id,
                    "video_time_seconds": float(row["video_time_seconds"]),
                    "visible_vehicles": int(row["visible_vehicles"]),
                    "cars": 0,
                    "motorcycles": 0,
                    "buses": 0,
                    "trucks": 0,
                    "congestion_level": row["congestion_level"],
                }
            )
            if len(congestion_rows) >= DB_INSERT_BATCH_SIZE:
                supabase.table("traffic_statistics").insert(congestion_rows).execute()
                congestion_rows = []
        if congestion_rows:
            supabase.table("traffic_statistics").insert(congestion_rows).execute()


class VideoProcessingManager:
    """Serialize video jobs so only one inference process uses the GPU at a time."""

    def __init__(self):
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="traffic-video",
        )
        self._lock = Lock()
        self._active_camera_jobs = {}

    def submit(self, session_id: UUID, owner_id: str, input_path: Path):
        with self._lock:
            self._executor.submit(
                self._run_job,
                str(session_id),
                str(owner_id),
                input_path,
            )

    def start_camera(
        self,
        session_id: UUID,
        owner_id: str,
        camera_id: UUID,
        source_url: str,
    ):
        output_dir = OUTPUT_DIR / str(session_id)
        stop_path = output_dir / "stop.requested"
        with self._lock:
            if self._active_camera_jobs:
                raise RuntimeError("A camera stream is already active")
            output_dir.mkdir(parents=True, exist_ok=True)
            stop_path.unlink(missing_ok=True)
            (output_dir / "camera_session").touch()
            self._active_camera_jobs[str(camera_id)] = {
                "session_id": str(session_id),
                "owner_id": str(owner_id),
                "stop_path": stop_path,
            }
            try:
                self._executor.submit(
                    self._run_camera_job,
                    str(session_id),
                    str(owner_id),
                    str(camera_id),
                    source_url,
                    stop_path,
                )
            except Exception:
                self._active_camera_jobs.pop(str(camera_id), None)
                raise

    def stop_camera(self, camera_id: UUID, owner_id: str):
        with self._lock:
            job = self._active_camera_jobs.get(str(camera_id))
            if job is None or job["owner_id"] != str(owner_id):
                return None
            job["stop_path"].parent.mkdir(parents=True, exist_ok=True)
            job["stop_path"].touch()
            return job["session_id"]

    def stop_all_cameras(self):
        with self._lock:
            for job in self._active_camera_jobs.values():
                job["stop_path"].parent.mkdir(parents=True, exist_ok=True)
                job["stop_path"].touch()

    def _run_job(self, session_id: str, owner_id: str, input_path: Path):
        output_dir = OUTPUT_DIR / session_id
        try:
            _update_session(
                session_id,
                owner_id,
                {"status": "processing", "started_at": _utc_now()},
            )
            output_dir.mkdir(parents=True, exist_ok=True)
            output_paths = {
                "TRAFFIC_VIDEO_PATH": str(input_path),
                "TRAFFIC_OUTPUT_PATH": str(
                    output_dir / "automatic_counted_traffic.mp4"
                ),
                "TRAFFIC_FLOW_CSV_PATH": str(output_dir / "traffic_flow.csv"),
                "TRAFFIC_EVENTS_CSV_PATH": str(output_dir / "vehicle_events.csv"),
                "TRAFFIC_CONGESTION_CSV_PATH": str(
                    output_dir / "congestion_analysis.csv"
                ),
            }
            environment = os.environ.copy()
            environment.update(output_paths)
            log_path = output_dir / "processing.log"
            counter_script = (
                PROJECT_ROOT / "src" / "tracking" / "automatic_vehicle_counter.py"
            )
            with log_path.open("w", encoding="utf-8") as log_file:
                completed = subprocess.run(
                    [sys.executable, str(counter_script)],
                    cwd=PROJECT_ROOT,
                    env=environment,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
            if completed.returncode != 0:
                log_tail = log_path.read_text(
                    encoding="utf-8", errors="replace"
                )[-3000:]
                raise RuntimeError(f"Video processing failed. {log_tail.strip()}")

            processed_video = output_dir / "automatic_counted_traffic.mp4"
            if not processed_video.is_file():
                raise RuntimeError("The counter finished without creating its output video")
            _make_browser_compatible_video(processed_video)

            event_count, _ = _persist_vehicle_events(
                session_id,
                output_dir / "vehicle_events.csv",
            )
            _persist_traffic_statistics(session_id, output_dir)
            _update_session(
                session_id,
                owner_id,
                {
                    "status": "completed",
                    "ended_at": _utc_now(),
                    "total_vehicles": event_count,
                    "error_message": None,
                },
            )
        except Exception as exc:
            logger.exception("Video processing session %s failed", session_id)
            try:
                _update_session(
                    session_id,
                    owner_id,
                    {
                        "status": "failed",
                        "ended_at": _utc_now(),
                        "error_message": str(exc)[-2000:],
                    },
                )
            except Exception:
                logger.exception(
                    "Could not save failed status for session %s",
                    session_id,
                )

    def _run_camera_job(
        self,
        session_id: str,
        owner_id: str,
        camera_id: str,
        source_url: str,
        stop_path: Path,
    ):
        output_dir = OUTPUT_DIR / session_id
        try:
            _update_session(
                session_id,
                owner_id,
                {"status": "processing", "started_at": _utc_now()},
            )
            _update_camera_status(camera_id, owner_id, "online")
            output_dir.mkdir(parents=True, exist_ok=True)
            environment = os.environ.copy()
            environment.update(
                {
                    "TRAFFIC_VIDEO_PATH": source_url,
                    "TRAFFIC_OUTPUT_PATH": str(
                        output_dir / "automatic_counted_traffic.mp4"
                    ),
                    "TRAFFIC_FLOW_CSV_PATH": str(output_dir / "traffic_flow.csv"),
                    "TRAFFIC_EVENTS_CSV_PATH": str(
                        output_dir / "vehicle_events.csv"
                    ),
                    "TRAFFIC_CONGESTION_CSV_PATH": str(
                        output_dir / "congestion_analysis.csv"
                    ),
                    "TRAFFIC_STOP_FILE": str(stop_path),
                    "TRAFFIC_PROGRESS_PATH": str(
                        output_dir / "live_progress.json"
                    ),
                    "TRAFFIC_LIVE_FRAME_PATH": str(
                        output_dir / "live_frame.jpg"
                    ),
                }
            )
            log_path = output_dir / "processing.log"
            counter_script = (
                PROJECT_ROOT / "src" / "tracking" / "automatic_vehicle_counter.py"
            )
            with log_path.open("w", encoding="utf-8") as log_file:
                process = subprocess.Popen(
                    [sys.executable, str(counter_script)],
                    cwd=PROJECT_ROOT,
                    env=environment,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    creationflags=(
                        subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
                    ),
                )
                while process.poll() is None:
                    time.sleep(0.5)

            if process.returncode != 0:
                log_tail = log_path.read_text(
                    encoding="utf-8", errors="replace"
                )[-3000:]
                raise RuntimeError(f"Camera processing failed. {log_tail.strip()}")
            if not stop_path.is_file():
                raise RuntimeError("The camera stream ended unexpectedly")

            processed_video = output_dir / "automatic_counted_traffic.mp4"
            if not processed_video.is_file():
                raise RuntimeError("The counter did not create its output video")
            _make_browser_compatible_video(processed_video)
            event_count, _ = _persist_vehicle_events(
                session_id,
                output_dir / "vehicle_events.csv",
            )
            _persist_traffic_statistics(session_id, output_dir)
            _update_camera_status(camera_id, owner_id, "offline")
            _update_session(
                session_id,
                owner_id,
                {
                    "status": "completed",
                    "ended_at": _utc_now(),
                    "total_vehicles": event_count,
                    "error_message": None,
                },
            )
        except Exception as exc:
            logger.exception("Camera processing session %s failed", session_id)
            try:
                _update_session(
                    session_id,
                    owner_id,
                    {
                        "status": "failed",
                        "ended_at": _utc_now(),
                        "error_message": str(exc)[-2000:],
                    },
                )
                _update_camera_status(camera_id, owner_id, "error")
            except Exception:
                logger.exception(
                    "Could not save failed camera status for session %s",
                    session_id,
                )
        finally:
            with self._lock:
                job = self._active_camera_jobs.get(camera_id)
                if job and job["session_id"] == session_id:
                    self._active_camera_jobs.pop(camera_id, None)


video_processing_manager = VideoProcessingManager()
