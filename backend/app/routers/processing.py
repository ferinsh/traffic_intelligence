from pathlib import Path
import json
import logging
from datetime import date, datetime, time, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response

from app.auth import get_current_user
from app.services.video_processing import (
    ALLOWED_VIDEO_SUFFIXES,
    MAX_UPLOAD_BYTES,
    OUTPUT_DIR,
    UPLOAD_DIR,
    _make_browser_compatible_video,
    create_processing_session,
    get_owned_processing_session,
    mark_processing_session_failed,
    supabase,
    video_processing_manager,
)


router = APIRouter(prefix="/processing", tags=["Video Processing"])
logger = logging.getLogger(__name__)


def _owned_session(session_id: UUID, user):
    session = get_owned_processing_session(session_id, user.id)
    if session is None:
        raise HTTPException(status_code=404, detail="Processing session not found")
    return session


def _get_owned_camera(camera_id: UUID, owner_id: str):
    return (
        supabase.table("cameras")
        .select("id, name, source_url")
        .eq("id", str(camera_id))
        .eq("owner_id", owner_id)
        .execute()
    )


@router.post("/cameras/{camera_id}/start", status_code=status.HTTP_202_ACCEPTED)
async def start_camera_processing(camera_id: UUID, user=Depends(get_current_user)):
    camera_response = await run_in_threadpool(
        _get_owned_camera,
        camera_id,
        str(user.id),
    )
    if not camera_response.data:
        raise HTTPException(status_code=404, detail="Camera not found")

    camera = camera_response.data[0]
    source_url = (camera.get("source_url") or "").strip()
    if not source_url:
        raise HTTPException(
            status_code=400,
            detail="Set a stream URL or webcam index on this camera first",
        )

    try:
        session = await run_in_threadpool(
            create_processing_session,
            str(user.id),
            camera_id,
            "video",
        )
    except Exception as exc:
        logger.exception("Could not create live camera processing session")
        raise HTTPException(
            status_code=500,
            detail="Could not create camera processing session",
        ) from exc
    session_id = UUID(session["id"])
    try:
        video_processing_manager.start_camera(
            session_id,
            str(user.id),
            camera_id,
            source_url,
        )
    except RuntimeError as exc:
        await run_in_threadpool(
            mark_processing_session_failed,
            session_id,
            str(user.id),
            str(exc),
        )
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not queue live camera processing")
        await run_in_threadpool(
            mark_processing_session_failed,
            session_id,
            str(user.id),
            "The backend could not start this camera stream.",
        )
        raise HTTPException(
            status_code=500,
            detail="Could not start camera processing",
        ) from exc

    return {
        **_session_response(session),
        "camera_name": camera.get("name"),
    }


@router.post("/cameras/{camera_id}/stop")
def stop_camera_processing(camera_id: UUID, user=Depends(get_current_user)):
    session_id = video_processing_manager.stop_camera(camera_id, str(user.id))
    if session_id is None:
        raise HTTPException(status_code=404, detail="No active session for this camera")
    return {"session_id": session_id, "status": "stop_requested"}


@router.get("/queue")
def get_processing_queue(user=Depends(get_current_user)):
    return video_processing_manager.queue_snapshot(str(user.id))


@router.post("/sessions/{session_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_video_processing(session_id: UUID, user=Depends(get_current_user)):
    session = _owned_session(session_id, user)
    camera_session_marker = OUTPUT_DIR / str(session_id) / "camera_session"
    if camera_session_marker.is_file():
        raise HTTPException(
            status_code=409,
            detail="Use the camera stop control to end a live camera session",
        )
    if session["status"] not in {"pending", "processing"}:
        raise HTTPException(status_code=409, detail="This video session is no longer active")

    cancel_result = video_processing_manager.cancel_video(session_id, str(user.id))
    if cancel_result is None:
        raise HTTPException(status_code=409, detail="This video is not in the local processing queue")
    if cancel_result == "too_late":
        raise HTTPException(
            status_code=409,
            detail="Video processing has finished and its results are being saved",
        )
    if cancel_result == "cancelled":
        mark_processing_session_failed(session_id, str(user.id), "Cancelled by user.")
    return {"session_id": str(session_id), "status": cancel_result}


def _session_response(session):
    session_id = session["id"]
    session_output_dir = OUTPUT_DIR / str(session_id)
    camera_output_marker = session_output_dir / "camera_session"
    cancelled = session["status"] == "failed" and (session_output_dir / "cancelled").is_file()
    response_status = "cancelled" if cancelled else session["status"]
    response = {
        "session_id": session_id,
        "camera_id": session.get("camera_id"),
        "source_type": (
            "camera" if camera_output_marker.is_file() else session["source_type"]
        ),
        "status": response_status,
        "cancellation_requested": (
            session["status"] in {"pending", "processing"}
            and (session_output_dir / "cancel.requested").is_file()
        ),
        "started_at": session.get("started_at"),
        "ended_at": session.get("ended_at"),
        "total_vehicles": session.get("total_vehicles", 0),
        "error": session.get("error_message"),
    }
    if response_status == "completed":
        response["output_video_url"] = f"/processing/sessions/{session_id}/video"
        response["analytics_url"] = f"/processing/sessions/{session_id}/analytics"
        response["traffic_flow_url"] = f"/processing/jobs/{session_id}/traffic-flow"
        response["vehicle_events_url"] = f"/processing/jobs/{session_id}/vehicle-events"
        response["congestion_url"] = f"/processing/jobs/{session_id}/congestion"
    return response


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
async def submit_video(
    request: Request,
    filename: str,
    camera_id: UUID | None = None,
    user=Depends(get_current_user),
):
    """Upload raw video bytes and queue an owned Supabase processing session."""
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_VIDEO_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail="Supported video formats are MP4, AVI, MOV, and MKV",
        )

    if camera_id is not None:
        camera_response = await run_in_threadpool(
            _get_owned_camera,
            camera_id,
            str(user.id),
        )
        if not camera_response.data:
            raise HTTPException(status_code=404, detail="Camera not found")

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length")
        if declared_size > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Video exceeds the 2 GB limit")

    session_id = uuid4()
    created_session = None
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    input_path = UPLOAD_DIR / f"{session_id}{suffix}"
    bytes_written = 0
    try:
        with input_path.open("wb") as video_file:
            async for chunk in request.stream():
                bytes_written += len(chunk)
                if bytes_written > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Video exceeds the 2 GB limit",
                    )
                video_file.write(chunk)
        if bytes_written == 0:
            raise HTTPException(status_code=400, detail="Uploaded video is empty")

        session = await run_in_threadpool(
            create_processing_session,
            str(user.id),
            camera_id,
        )
        created_session = session
        session_id = UUID(session["id"])
        video_processing_manager.submit(session_id, str(user.id), input_path)
    except HTTPException:
        input_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        logger.exception("Could not create or queue video processing session")
        input_path.unlink(missing_ok=True)
        if created_session is not None:
            try:
                await run_in_threadpool(
                    mark_processing_session_failed,
                    session_id,
                    str(user.id),
                    "The backend could not queue this video for processing.",
                )
            except Exception:
                logger.exception("Could not mark unqueued session as failed")
        raise HTTPException(
            status_code=500,
            detail="Could not create or queue the processing session",
        ) from exc

    return {
        **_session_response(session),
        "input_filename": Path(filename).name,
    }


@router.get("/jobs/{session_id}")
def get_processing_job(session_id: UUID, user=Depends(get_current_user)):
    return _session_response(_owned_session(session_id, user))


@router.get("/sessions")
def list_processing_sessions(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    date_from: date | None = None,
    date_to: date | None = None,
    camera_id: UUID | None = None,
    completed_only: bool = False,
    user=Depends(get_current_user),
):
    """Return a page of processing sessions owned by the authenticated user."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=400, detail="date_from must be on or before date_to")

    query = (
        supabase.table("processing_sessions")
        .select(
            "id, camera_id, source_type, started_at, ended_at, status, "
            "total_vehicles, error_message"
        )
        .eq("owner_id", str(user.id))
    )
    if completed_only:
        query = query.eq("status", "completed")
    if camera_id:
        query = query.eq("camera_id", str(camera_id))
    if date_from:
        start = datetime.combine(date_from, time.min, tzinfo=timezone.utc).isoformat()
        query = query.gte("started_at", start)
    if date_to:
        end = datetime.combine(date_to, time.max, tzinfo=timezone.utc).isoformat()
        query = query.lte("started_at", end)
    response = query.order("started_at", desc=True).range(offset, offset + limit).execute()
    rows = response.data or []
    sessions = [_session_response(row) for row in rows[:limit]]
    return {
        "sessions": sessions,
        "limit": limit,
        "offset": offset,
        "has_more": len(rows) > limit,
    }


@router.get("/sessions/{session_id}")
def get_processing_session(session_id: UUID, user=Depends(get_current_user)):
    return _session_response(_owned_session(session_id, user))


@router.get("/sessions/{session_id}/analytics")
def get_session_analytics(
    session_id: UUID,
    limit: int = Query(default=1000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    user=Depends(get_current_user),
):
    session = _owned_session(session_id, user)
    if session["status"] != "completed":
        raise HTTPException(status_code=409, detail="Processing session is not complete")

    events = (
        supabase.table("vehicle_events")
        .select(
            "id, tracking_id, vehicle_type, confidence, video_time_seconds, occurred_at"
        )
        .eq("session_id", str(session_id))
        .order("video_time_seconds")
        .range(offset, offset + limit - 1)
        .execute()
    )
    statistics = (
        supabase.table("traffic_statistics")
        .select(
            "id, video_time_seconds, visible_vehicles, cars, motorcycles, buses, "
            "trucks, congestion_level, recorded_at"
        )
        .eq("session_id", str(session_id))
        .order("video_time_seconds")
        .range(offset, offset + limit - 1)
        .execute()
    )
    return {
        "session_id": str(session_id),
        "offset": offset,
        "limit": limit,
        "vehicle_events": events.data,
        "traffic_statistics": statistics.data,
    }


@router.get("/sessions/{session_id}/live-analytics")
def get_live_session_analytics(session_id: UUID, user=Depends(get_current_user)):
    session = _owned_session(session_id, user)
    camera_session_marker = OUTPUT_DIR / str(session_id) / "camera_session"
    if not camera_session_marker.is_file():
        raise HTTPException(
            status_code=409,
            detail="Live analytics are only available for camera sessions",
        )
    if session["status"] not in {"pending", "processing"}:
        raise HTTPException(
            status_code=409,
            detail="Live analytics are only available while the session is active",
        )

    progress_path = OUTPUT_DIR / str(session_id) / "live_progress.json"
    progress = {
        "video_time_seconds": 0,
        "total_vehicles": 0,
        "vehicle_counts": {"car": 0, "motorcycle": 0, "bus": 0, "truck": 0},
        "visible_vehicles": 0,
        "congestion_level": "Low",
        "high_congestion_samples": 0,
        "vehicle_events": [],
        "traffic_statistics": [],
    }
    if progress_path.is_file():
        try:
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.exception("Could not read live analytics for session %s", session_id)
            raise HTTPException(
                status_code=503,
                detail="Live analytics are temporarily unavailable",
            ) from exc

    return {"session_id": str(session_id), "status": session["status"], **progress}


@router.get("/sessions/{session_id}/live-frame")
def get_live_session_frame(session_id: UUID, user=Depends(get_current_user)):
    session = _owned_session(session_id, user)
    camera_session_marker = OUTPUT_DIR / str(session_id) / "camera_session"
    if not camera_session_marker.is_file():
        raise HTTPException(
            status_code=409,
            detail="Live frames are only available for camera sessions",
        )
    if session["status"] not in {"pending", "processing"}:
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    frame_path = OUTPUT_DIR / str(session_id) / "live_frame.jpg"
    if not frame_path.is_file():
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    try:
        frame_bytes = frame_path.read_bytes()
    except FileNotFoundError:
        # The counter may replace the frame between the existence check and read.
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(
        content=frame_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


def _completed_output(session_id: UUID, user, filename: str):
    session = _owned_session(session_id, user)
    if session["status"] != "completed":
        raise HTTPException(status_code=409, detail="Processing session is not complete")
    path = OUTPUT_DIR / str(session_id) / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Processing output not found")
    return path


@router.get("/sessions/{session_id}/video")
@router.get("/jobs/{session_id}/video")
def get_processed_video(session_id: UUID, user=Depends(get_current_user)):
    path = _completed_output(session_id, user, "automatic_counted_traffic.mp4")
    _make_browser_compatible_video(path)
    return FileResponse(path, media_type="video/mp4", filename=path.name)


@router.get("/jobs/{session_id}/traffic-flow")
def get_traffic_flow(session_id: UUID, user=Depends(get_current_user)):
    path = _completed_output(session_id, user, "traffic_flow.csv")
    return FileResponse(path, media_type="text/csv", filename=path.name)


@router.get("/jobs/{session_id}/vehicle-events")
def get_vehicle_events(session_id: UUID, user=Depends(get_current_user)):
    path = _completed_output(session_id, user, "vehicle_events.csv")
    return FileResponse(path, media_type="text/csv", filename=path.name)


@router.get("/jobs/{session_id}/congestion")
def get_congestion(session_id: UUID, user=Depends(get_current_user)):
    path = _completed_output(session_id, user, "congestion_analysis.csv")
    return FileResponse(path, media_type="text/csv", filename=path.name)
