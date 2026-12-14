from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr

from app.supabase_client import auth_client

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


@router.post("/login")
def login(credentials: LoginRequest):

    try:
        response = auth_client.auth.sign_in_with_password({
            "email": credentials.email,
            "password": credentials.password
        })

        return {
            "access_token": response.session.access_token,
            "token_type": "bearer",
            "user": {
                "id": response.user.id,
                "email": response.user.email
            }
        }

    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password"
        )