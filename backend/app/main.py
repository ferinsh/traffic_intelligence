from fastapi import FastAPI

from app.routers import cameras, auth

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