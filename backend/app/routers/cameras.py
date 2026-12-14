from fastapi import APIRouter, HTTPException
from app.supabase_client import supabase

router = APIRouter(
    prefix="/cameras",
    tags=["Cameras"]
)


@router.get("/")
def get_cameras():
    try:
        response = (
            supabase
            .table("cameras")
            .select("id, name, location, status, created_at")
            .execute()
        )

        return {
            "success": True,
            "count": len(response.data),
            "cameras": response.data
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=str(error)
        )