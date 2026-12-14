from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class CameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    location: str | None = Field(default=None, max_length=255)
    source_url: str | None = None


class CameraUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    location: str | None = Field(default=None, max_length=255)
    source_url: str | None = None
    status: Literal["online", "offline", "error"] | None = None