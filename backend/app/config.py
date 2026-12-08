from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parents[2] / ".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_name: str = "Telegram AI Video Editor"
    api_prefix: str = "/api/v1"
    frontend_origin: str = "http://localhost:5173"
    database_url: str = "sqlite:///./editor.db"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-this-development-secret-before-deploying"
    jwt_ttl_minutes: int = 10080
    telegram_bot_token: str = ""
    telegram_bot_in_api: bool = False
    web_app_url: str = ""
    telegram_auth_max_age_seconds: int = 86400
    groq_api_key: str = ""
    groq_transcription_model: str = "whisper-large-v3-turbo"
    whisper_backend: str = "groq"
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_cpu_threads: int = 4
    whisper_cache_dir: str = "./models"
    groq_edit_model: str = "qwen/qwen3.8-27b"
    storage_backend: str = "local"
    storage_root: str = "./storage"
    s3_endpoint_url: str = ""
    s3_region: str = "us-east-1"
    s3_bucket: str = "telegram-video-editor"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_addressing_style: str = "path"
    s3_public_endpoint: str = "http://localhost:9000"
    max_upload_bytes: int = 500 * 1024 * 1024
    min_video_seconds: int = 15
    max_video_seconds: int = 3600
    upload_url_ttl_seconds: int = 3600
    celery_task_time_limit: int = 10800


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.app_env == "production":
        required = {
            "JWT_SECRET": len(settings.jwt_secret) >= 32 and settings.jwt_secret not in {"change-this-development-secret-before-deploying", "replace-with-a-long-random-secret"},
            "TELEGRAM_BOT_TOKEN": not settings.telegram_bot_in_api or bool(settings.telegram_bot_token),
            "GROQ_API_KEY": bool(settings.groq_api_key),
            "S3_ACCESS_KEY": len(settings.s3_access_key) >= 12 and not settings.s3_access_key.startswith("replace-with-"),
            "S3_SECRET_KEY": len(settings.s3_secret_key) >= 20 and not settings.s3_secret_key.startswith("replace-with-"),
        }
        missing = [key for key, configured in required.items() if not configured]
        if missing:
            raise RuntimeError(f"Production configuration is missing: {', '.join(missing)}")
    if settings.storage_backend not in {"local", "s3"}:
        raise RuntimeError("STORAGE_BACKEND must be 'local' or 's3'.")
    if settings.s3_addressing_style not in {"path", "virtual"}:
        raise RuntimeError("S3_ADDRESSING_STYLE must be 'path' or 'virtual'.")
    if settings.whisper_backend not in {"local", "groq"}:
        raise RuntimeError("WHISPER_BACKEND must be 'local' or 'groq'.")
    return settings
