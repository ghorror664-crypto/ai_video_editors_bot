import json
import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete
import httpx

from app.ai import create_edit_plan, transcribe, validate_ai_config
from app.config import get_settings
from app.database import SessionLocal
from app.models import ProcessingJob, RenderedOutput
from app.storage import delete_object, download_object, upload_object
from app.video import extract_audio, probe, render_long, render_shorts, sample_frames
from app.worker import celery_app

logger = logging.getLogger(__name__)


def _update(job_id: str, **changes) -> None:
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if job:
            for key, value in changes.items():
                setattr(job, key, value)
            db.commit()


def _render_progress(job_id: str, base: int, span: int, last_written: list[int]):
    def update(fraction: float):
        progress = min(95, base + int(span * fraction))
        if progress > last_written[0]:
            last_written[0] = progress
            _update(job_id, progress=progress, updated_at=datetime.now(timezone.utc))
    return update


@celery_app.task(name="app.jobs.process_video", bind=True, max_retries=2, default_retry_delay=20)
def process_video(self, job_id: str):
    settings = get_settings()
    temp_dir = Path(tempfile.mkdtemp(prefix=f"video-job-{job_id[:8]}-"))
    output_keys = []
    try:
        with SessionLocal() as db:
            job = db.get(ProcessingJob, job_id)
            if job is None:
                return
            if job.status == "completed":
                return
            asset = job.asset
            object_key = asset.object_key
            duration = float(asset.duration_seconds)
            has_audio = bool(asset.has_audio)
            targets = json.loads(job.targets_json)
            style = job.style
            owner_id = job.project.user_id
        source = temp_dir / "source.mp4"
        validate_ai_config()
        download_object(object_key, source)
        metadata = probe(source)
        if metadata["duration"] < settings.min_video_seconds or metadata["duration"] > settings.max_video_seconds + 1:
            raise ValueError("Video duration must be between 15 seconds and 60 minutes.")

        _update(job_id, status="analyzing", progress=2, stage="Extracting audio and sampling scenes", error=None)
        transcript = {"text": "", "language": None, "segments": []}
        if metadata["has_audio"]:
            audio_path = temp_dir / "audio.mp3"
            extract_audio(source, audio_path)
            transcript = transcribe(audio_path)
        frames = sample_frames(source, temp_dir / "frames", duration)
        _update(job_id, stage="AI is reviewing speech and video scenes")
        plan = create_edit_plan(transcript, frames, duration, style)
        _update(
            job_id,
            status="editing",
            progress=22,
            stage="AI editing plan ready",
            transcript_json=json.dumps(transcript, ensure_ascii=False),
            edit_plan_json=json.dumps(plan, ensure_ascii=False),
        )

        outputs = []
        total_targets = max(1, len(targets))
        for target_index, target in enumerate(targets):
            base_progress = 22 + int(70 * target_index / total_targets)
            span = int(70 / total_targets)
            _update(job_id, status="rendering", stage=f"Rendering YouTube {target.title()}")
            if target == "long":
                output_path = temp_dir / "youtube-long.mp4"
                rendered_duration = render_long(
                    source, output_path, duration, metadata["has_audio"], plan["cuts"], transcript["segments"],
                    _render_progress(job_id, base_progress, span, [base_progress]),
                )
                key = f"users/{owner_id}/outputs/{job_id}/youtube-long.mp4"
                upload_object(output_path, key)
                output_keys.append(key)
                outputs.append(RenderedOutput(job_id=job_id, target="long", object_key=key, duration_seconds=rendered_duration))
            else:
                shorts_dir = temp_dir / "shorts"
                rendered = render_shorts(
                    source, shorts_dir, metadata["has_audio"], plan["highlights"], transcript["segments"],
                    _render_progress(job_id, base_progress, span, [base_progress]),
                )
                for index, (output_path, title, rendered_duration) in enumerate(rendered, start=1):
                    key = f"users/{owner_id}/outputs/{job_id}/short-{index:02d}.mp4"
                    upload_object(output_path, key)
                    output_keys.append(key)
                    outputs.append(RenderedOutput(job_id=job_id, target="shorts", object_key=key, duration_seconds=rendered_duration))
            with SessionLocal() as db:
                job_record = db.get(ProcessingJob, job_id)
                if job_record:
                    job_record.outputs.extend(outputs)
                    db.commit()
            outputs = []
        _update(job_id, status="completed", progress=100, stage="All requested videos are ready", error=None)
    except Exception as exc:
        logger.exception("Video processing job %s failed", job_id)
        for key in output_keys:
            try:
                delete_object(key)
            except Exception:
                logger.exception("Failed to remove partial output %s", key)
        with SessionLocal() as db:
            db.execute(delete(RenderedOutput).where(RenderedOutput.job_id == job_id))
            db.commit()
        detail = str(exc)
        if len(detail) > 2000:
            detail = detail[-2000:]
        _update(job_id, status="failed", stage="Processing failed", error=detail)
        transient = isinstance(exc, (ConnectionError, TimeoutError, httpx.TransportError)) or isinstance(exc, httpx.HTTPStatusError) and (exc.response.status_code == 429 or exc.response.status_code >= 500)
        if transient and self.request.retries < self.max_retries:
            _update(job_id, status="queued", stage="Retrying after a temporary service error", error=detail)
            raise self.retry(exc=exc)
    finally:
        import shutil
        shutil.rmtree(temp_dir, ignore_errors=True)
