from celery import Celery

from app.config import get_settings

settings = get_settings()
celery_app = Celery("video_editor", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    include=["app.jobs"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    task_time_limit=settings.celery_task_time_limit,
    result_expires=3600,
    broker_connection_retry_on_startup=True,
    task_routes={"app.jobs.process_video": {"queue": "video"}},
)
