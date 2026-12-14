import logging

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from app.routers import cameras, auth, processing
from app.services.video_processing import mark_interrupted_sessions_failed


logger = logging.getLogger(__name__)

app = FastAPI(
    title="Traffic Intelligence API",
    description="Backend API for the Traffic Intelligence System",
    version="1.0.0"
)


@app.get("/")
def home():
    return {
        "message": "Traffic Intelligence API is running"
    }


app.include_router(auth.router)
app.include_router(cameras.router)
app.include_router(processing.router)


@app.on_event("startup")
async def recover_interrupted_processing_sessions():
    try:
        await run_in_threadpool(mark_interrupted_sessions_failed)
    except Exception:
        logger.exception("Could not recover interrupted processing sessions")


@app.on_event("shutdown")
async def stop_live_camera_jobs():
    try:
        await run_in_threadpool(video_processing_manager.stop_all_cameras)
    except Exception:
        logger.exception("Could not request live camera shutdown")
