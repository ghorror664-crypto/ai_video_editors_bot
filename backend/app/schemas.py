from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(min_length=1, max_length=8192)


class SessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict


class ProjectCreate(BaseModel):
    title: str = Field(min_length=1, max_length=180)


class ProjectResponse(BaseModel):
    id: str
    title: str
    created_at: datetime
    asset_count: int = 0
    job_count: int = 0


class UploadInit(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: Literal["video/mp4", "video/quicktime", "video/webm"]
    size_bytes: int = Field(gt=0)


class UploadInitResponse(BaseModel):
    upload_id: str
    upload_url: str
    method: str = "PUT"
    headers: dict[str, str] = Field(default_factory=dict)
    fields: dict[str, str] = Field(default_factory=dict)
    expires_in: int = 3600


class UploadCompleteResponse(BaseModel):
    id: str
    original_name: str
    size_bytes: int
    duration_seconds: float
    width: int | None
    height: int | None
    has_audio: bool


class JobCreate(BaseModel):
    targets: list[Literal["long", "shorts"]] = Field(min_length=1, max_length=2)
    style: Literal["clean", "energetic"] = "clean"


class OutputResponse(BaseModel):
    id: str
    target: str
    duration_seconds: float
    download_url: str
    preview_url: str


class JobResponse(BaseModel):
    id: str
    status: str
    progress: int
    stage: str
    error: str | None
    created_at: datetime
    outputs: list[OutputResponse]
