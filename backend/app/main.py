import asyncio
import json
import logging
import re
import secrets
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import current_user, issue_session, validate_init_data
from app.bot import run as run_telegram_bot
from app.config import get_settings
from app.database import get_db
from app.jobs import process_video
from app.models import MediaAsset, ProcessingJob, Project, RenderedOutput, UploadIntent, User
from app.schemas import JobCreate, JobResponse, OutputResponse, ProjectCreate, ProjectResponse, SessionResponse, TelegramAuthRequest, UploadCompleteResponse, UploadInit, UploadInitResponse
from app.storage import delete_object, download_object, download_url, ensure_bucket, local_path, object_size, preview_url, upload_instructions
from app.video import probe

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_bucket()
    bot_task = (
        asyncio.create_task(run_telegram_bot(), name="telegram-bot")
        if settings.telegram_bot_in_api and settings.telegram_bot_token and settings.web_app_url.startswith("https://")
        else None
    )
    try:
        yield
    finally:
        if bot_task is not None:
            bot_task.cancel()
            try:
                await bot_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Upload-Id"],
)


def _owned_project(db: Session, project_id: str, user: User) -> Project:
    project = db.scalar(select(Project).where(Project.id == project_id, Project.user_id == user.id))
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project


def _safe_filename(filename: str) -> str:
    clean = Path(filename.replace("\\", "/")).name
    clean = re.sub(r"[^A-Za-z0-9._ -]", "_", clean).strip(" .")
    return (clean or "video.mp4")[:255]


def _upload_expired(intent: UploadIntent) -> bool:
    expires_at = intent.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < datetime.now(timezone.utc)


def _job_payload(job: ProcessingJob) -> JobResponse:
    outputs = []
    for output in job.outputs:
        signed = download_url(output.object_key)
        outputs.append(OutputResponse(
            id=output.id,
            target=output.target,
            duration_seconds=output.duration_seconds,
            download_url=signed or f"{settings.api_prefix}/outputs/{output.id}/download",
            preview_url=preview_url(output.object_key) or f"{settings.api_prefix}/outputs/{output.id}/preview",
        ))
    return JobResponse(id=job.id, status=job.status, progress=job.progress, stage=job.stage, error=job.error, created_at=job.created_at, outputs=outputs)


@app.get("/health")
def health():
    return {"status": "ok", "environment": settings.app_env}


@app.post(f"{settings.api_prefix}/auth/telegram", response_model=SessionResponse)
def telegram_auth(body: TelegramAuthRequest, db: Session = Depends(get_db)):
    telegram_user = validate_init_data(body.init_data)
    user = db.scalar(select(User).where(User.telegram_id == telegram_user["id"]))
    if user is None:
        user = User(telegram_id=telegram_user["id"])
        db.add(user)
    user.username = telegram_user.get("username")
    user.first_name = telegram_user.get("first_name") or "Telegram user"
    user.last_name = telegram_user.get("last_name")
    user.photo_url = telegram_user.get("photo_url")
    db.commit()
    db.refresh(user)
    return SessionResponse(access_token=issue_session(user), user={"id": user.id, "telegram_id": user.telegram_id, "first_name": user.first_name, "username": user.username, "photo_url": user.photo_url})


@app.get(f"{settings.api_prefix}/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "telegram_id": user.telegram_id, "first_name": user.first_name, "username": user.username, "photo_url": user.photo_url}


@app.get(f"{settings.api_prefix}/projects", response_model=list[ProjectResponse])
def list_projects(db: Session = Depends(get_db), user: User = Depends(current_user)):
    projects = db.scalars(select(Project).where(Project.user_id == user.id).order_by(Project.created_at.desc())).all()
    return [ProjectResponse(id=p.id, title=p.title, created_at=p.created_at, asset_count=len(p.assets), job_count=len(p.jobs)) for p in projects]


@app.post(f"{settings.api_prefix}/projects", response_model=ProjectResponse, status_code=201)
def create_project(body: ProjectCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = Project(user_id=user.id, title=body.title.strip())
    db.add(project)
    db.commit()
    db.refresh(project)
    return ProjectResponse(id=project.id, title=project.title, created_at=project.created_at)


@app.get(f"{settings.api_prefix}/projects/{{project_id}}")
def project_detail(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = _owned_project(db, project_id, user)
    return {
        "id": project.id,
        "title": project.title,
        "created_at": project.created_at,
        "assets": [{"id": asset.id, "name": asset.original_name, "size_bytes": asset.size_bytes, "duration_seconds": asset.duration_seconds, "width": asset.width, "height": asset.height, "has_audio": asset.has_audio} for asset in project.assets],
        "jobs": [_job_payload(job).model_dump(mode="json") for job in sorted(project.jobs, key=lambda item: item.created_at, reverse=True)],
    }


@app.post(f"{settings.api_prefix}/projects/{{project_id}}/uploads", response_model=UploadInitResponse)
def init_upload(project_id: str, body: UploadInit, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _owned_project(db, project_id, user)
    if body.size_bytes > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="File is larger than the 500 MB upload limit.")
    if not body.filename.lower().endswith((".mp4", ".mov", ".webm")):
        raise HTTPException(status_code=415, detail="Supported file extensions are MP4, MOV, and WebM.")
    upload_id = secrets.token_urlsafe(32)
    key = f"users/{user.id}/uploads/{uuid4()}"
    intent = UploadIntent(
        id=upload_id,
        user_id=user.id,
        project_id=project_id,
        object_key=key,
        original_name=_safe_filename(body.filename),
        content_type=body.content_type,
        expected_size=body.size_bytes,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=settings.upload_url_ttl_seconds),
    )
    db.add(intent)
    db.commit()
    url, method, headers, fields = upload_instructions(key, body.content_type, settings.max_upload_bytes)
    return UploadInitResponse(
        upload_id=upload_id,
        upload_url=url or f"{settings.api_prefix}/uploads/{upload_id}",
        method=method,
        headers=headers,
        fields=fields,
        expires_in=settings.upload_url_ttl_seconds,
    )


@app.put(f"{settings.api_prefix}/uploads/{{upload_id}}")
async def receive_local_upload(upload_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if settings.storage_backend != "local":
        raise HTTPException(status_code=404, detail="This upload endpoint is available only with local storage.")
    intent = db.get(UploadIntent, upload_id)
    if intent is None or intent.user_id != user.id or intent.completed:
        raise HTTPException(status_code=404, detail="Upload session not found.")
    if _upload_expired(intent):
        raise HTTPException(status_code=410, detail="Upload session expired. Start the upload again.")
    if request.headers.get("content-type", "").split(";")[0] != intent.content_type:
        raise HTTPException(status_code=415, detail="Uploaded content type does not match the upload session.")
    length = int(request.headers.get("content-length", "0"))
    if length != intent.expected_size:
        raise HTTPException(status_code=400, detail="Uploaded size does not match the declared size.")
    path = local_path(intent.object_key)
    total = 0
    try:
        with path.open("wb") as output:
            async for chunk in request.stream():
                total += len(chunk)
                if total > settings.max_upload_bytes or total > intent.expected_size:
                    raise HTTPException(status_code=413, detail="Upload exceeds the allowed size.")
                output.write(chunk)
        if total != intent.expected_size:
            path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Upload was incomplete. Try again.")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return Response(status_code=204)


@app.post(f"{settings.api_prefix}/uploads/{{upload_id}}/complete", response_model=UploadCompleteResponse, status_code=201)
def complete_upload(upload_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    intent = db.get(UploadIntent, upload_id)
    if intent is None or intent.user_id != user.id or intent.completed:
        raise HTTPException(status_code=404, detail="Upload session not found.")
    if _upload_expired(intent):
        raise HTTPException(status_code=410, detail="Upload session expired.")
    try:
        size = object_size(intent.object_key)
        if size != intent.expected_size or size > settings.max_upload_bytes:
            delete_object(intent.object_key)
            intent.completed = True
            db.commit()
            raise HTTPException(status_code=400, detail="Stored file size does not match the upload request.")
        with tempfile.TemporaryDirectory(prefix="video-probe-") as temp:
            staged = Path(temp) / intent.original_name
            download_object(intent.object_key, staged)
            metadata = probe(staged)
        if metadata["duration"] < settings.min_video_seconds or metadata["duration"] > settings.max_video_seconds:
            delete_object(intent.object_key)
            intent.completed = True
            db.commit()
            raise HTTPException(status_code=422, detail="Video duration must be between 15 seconds and 60 minutes.")
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Upload validation failed")
        try:
            delete_object(intent.object_key)
            intent.completed = True
            db.commit()
        except Exception:
            logger.exception("Failed to clean up rejected upload")
        raise HTTPException(status_code=422, detail="The uploaded file is not a valid video. Upload an MP4, MOV, or WebM file.") from exc
    asset = MediaAsset(
        project_id=intent.project_id,
        object_key=intent.object_key,
        original_name=intent.original_name,
        content_type=intent.content_type,
        size_bytes=size,
        duration_seconds=metadata["duration"],
        width=metadata["width"],
        height=metadata["height"],
        has_audio=metadata["has_audio"],
    )
    intent.completed = True
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return UploadCompleteResponse(id=asset.id, original_name=asset.original_name, size_bytes=asset.size_bytes, duration_seconds=asset.duration_seconds, width=asset.width, height=asset.height, has_audio=asset.has_audio)


@app.post(f"{settings.api_prefix}/assets/{{asset_id}}/jobs", response_model=JobResponse, status_code=202)
def create_job(asset_id: str, body: JobCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    asset = db.scalar(select(MediaAsset).join(Project).where(MediaAsset.id == asset_id, Project.user_id == user.id))
    if asset is None:
        raise HTTPException(status_code=404, detail="Video asset not found.")
    active_jobs = db.scalar(
        select(func.count(ProcessingJob.id))
        .join(Project, ProcessingJob.project_id == Project.id)
        .where(Project.user_id == user.id, ProcessingJob.status.in_(["pending", "queued", "analyzing", "editing", "rendering"]))
    ) or 0
    if active_jobs >= 2:
        raise HTTPException(status_code=429, detail="You already have two videos processing. Wait for one to finish before starting another.")
    if len(set(body.targets)) != len(body.targets):
        raise HTTPException(status_code=422, detail="Choose each output format once.")
    job = ProcessingJob(project_id=asset.project_id, asset_id=asset.id, targets_json=json.dumps(body.targets), style=body.style)
    job.status = "queued"
    job.stage = "Waiting for a video worker"
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        process_video.delay(job.id)
    except Exception as exc:
        job.status = "failed"
        job.stage = "Worker queue is unavailable"
        job.error = "Start Redis and the video worker, then try again."
        db.commit()
        logger.exception("Unable to enqueue video job")
        raise HTTPException(status_code=503, detail=job.error) from exc
    db.refresh(job)
    return _job_payload(job)


@app.get(f"{settings.api_prefix}/jobs")
def list_jobs(db: Session = Depends(get_db), user: User = Depends(current_user)):
    jobs = db.scalars(select(ProcessingJob).join(Project).where(Project.user_id == user.id).order_by(ProcessingJob.created_at.desc()).limit(100)).all()
    return [_job_payload(job) for job in jobs]


@app.post(f"{settings.api_prefix}/jobs/{{job_id}}/retry", response_model=JobResponse, status_code=202)
def retry_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    failed = db.scalar(select(ProcessingJob).join(Project).where(ProcessingJob.id == job_id, Project.user_id == user.id))
    if failed is None:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    if failed.status != "failed":
        raise HTTPException(status_code=409, detail="Only failed video jobs can be retried.")
    active_jobs = db.scalar(
        select(func.count(ProcessingJob.id))
        .join(Project, ProcessingJob.project_id == Project.id)
        .where(Project.user_id == user.id, ProcessingJob.status.in_(["pending", "queued", "analyzing", "editing", "rendering"]))
    ) or 0
    if active_jobs >= 2:
        raise HTTPException(status_code=429, detail="You already have two videos processing. Wait for one to finish before starting another.")
    job = ProcessingJob(
        project_id=failed.project_id,
        asset_id=failed.asset_id,
        targets_json=failed.targets_json,
        style=failed.style,
        status="queued",
        stage="Waiting for a video worker",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        process_video.delay(job.id)
    except Exception as exc:
        job.status = "failed"
        job.stage = "Worker queue is unavailable"
        job.error = "Start Redis and the video worker, then try again."
        db.commit()
        logger.exception("Unable to enqueue retried video job")
        raise HTTPException(status_code=503, detail=job.error) from exc
    db.refresh(job)
    return _job_payload(job)


@app.get(f"{settings.api_prefix}/jobs/{{job_id}}", response_model=JobResponse)
def get_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    job = db.scalar(select(ProcessingJob).join(Project).where(ProcessingJob.id == job_id, Project.user_id == user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    return _job_payload(job)


@app.get(f"{settings.api_prefix}/outputs/{{output_id}}/download")
def download_output(output_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    output = db.scalar(select(RenderedOutput).join(ProcessingJob).join(Project).where(RenderedOutput.id == output_id, Project.user_id == user.id))
    if output is None:
        raise HTTPException(status_code=404, detail="Output not found.")
    url = download_url(output.object_key)
    if url:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url, status_code=307)
    return FileResponse(local_path(output.object_key), media_type="video/mp4", filename=f"youtube-{output.target}-{output.id[:8]}.mp4")


@app.get(f"{settings.api_prefix}/outputs/{{output_id}}/preview")
def preview_output(output_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    output = db.scalar(select(RenderedOutput).join(ProcessingJob).join(Project).where(RenderedOutput.id == output_id, Project.user_id == user.id))
    if output is None:
        raise HTTPException(status_code=404, detail="Output not found.")
    url = preview_url(output.object_key)
    if url:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url, status_code=307)
    return FileResponse(local_path(output.object_key), media_type="video/mp4")

