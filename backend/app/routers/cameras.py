from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import get_current_user
from app.models import CameraCreate, CameraUpdate
from app.supabase_client import supabase

router = APIRouter(
    prefix="/cameras",
    tags=["Cameras"]
)


@router.get("/")
def get_cameras(user=Depends(get_current_user)):

    response = (
        supabase
        .table("cameras")
        .select("id, name, location, status, created_at")
        .eq("owner_id", user.id)
        .execute()
    )

    return {
        "success": True,
        "count": len(response.data),
        "cameras": response.data
    }


@router.get("/{camera_id}")
def get_camera(
    camera_id: UUID,
    user=Depends(get_current_user)
):

    response = (
        supabase
        .table("cameras")
        .select("id, name, location, status, created_at")
        .eq("id", str(camera_id))
        .eq("owner_id", user.id)
        .execute()
    )

    if not response.data:
        raise HTTPException(
            status_code=404,
            detail="Camera not found"
        )

    return response.data[0]


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_camera(
    camera: CameraCreate,
    user=Depends(get_current_user)
):

    camera_data = camera.model_dump()

    camera_data["owner_id"] = user.id
    camera_data["status"] = "offline"

    response = (
        supabase
        .table("cameras")
        .insert(camera_data)
        .execute()
    )

    return {
        "success": True,
        "camera": response.data[0]
    }


@router.put("/{camera_id}")
def update_camera(
    camera_id: UUID,
    camera: CameraUpdate,
    user=Depends(get_current_user)
):

    update_data = camera.model_dump(exclude_unset=True)

    if not update_data:
        raise HTTPException(
            status_code=400,
            detail="No fields provided for update"
        )

    response = (
        supabase
        .table("cameras")
        .update(update_data)
        .eq("id", str(camera_id))
        .eq("owner_id", user.id)
        .execute()
    )

    if not response.data:
        raise HTTPException(
            status_code=404,
            detail="Camera not found"
        )

    return {
        "success": True,
        "camera": response.data[0]
    }


@router.delete("/{camera_id}")
def delete_camera(
    camera_id: UUID,
    user=Depends(get_current_user)
):

    response = (
        supabase
        .table("cameras")
        .delete()
        .eq("id", str(camera_id))
        .eq("owner_id", user.id)
        .execute()
    )

    if not response.data:
        raise HTTPException(
            status_code=404,
            detail="Camera not found"
        )

    return {
        "success": True,
        "message": "Camera deleted successfully"
    }