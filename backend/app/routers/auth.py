from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr, Field
import time

from app.supabase_client import auth_client

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


def _session_payload(response):
    session = response.session
    if session is None or response.user is None:
        raise RuntimeError("Supabase did not return a signed-in session")
    expires_in = session.expires_in
    return {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "token_type": session.token_type,
        "expires_in": expires_in,
        "expires_at": session.expires_at or int(time.time()) + expires_in,
        "user": {
            "id": response.user.id,
            "email": response.user.email,
        },
    }


@router.post("/login")
def login(credentials: LoginRequest):

    try:
        response = auth_client.auth.sign_in_with_password({
            "email": credentials.email,
            "password": credentials.password
        })

        return _session_payload(response)

    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password"
        )


@router.post("/refresh")
def refresh_session(credentials: RefreshRequest):
    try:
        response = auth_client.auth.refresh_session(credentials.refresh_token)
        return _session_payload(response)
    except Exception:
        raise HTTPException(
            status_code=401,
            detail="The session has expired. Sign in again.",
        )
