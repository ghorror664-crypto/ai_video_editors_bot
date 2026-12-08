# Frame — Telegram AI Video Editor

Telegram Mini App for uploading videos, asking AI to review speech and sampled scenes, and rendering a YouTube Long MP4 and/or up to three Shorts MP4 clips.

## Implemented

- Telegram Mini App HMAC validation and JWT sessions, with Telegram user records stored in PostgreSQL.
- Project creation and ownership-scoped project history.
- Private S3-compatible uploads using short-lived signed PUT URLs; local disk upload mode is available for development.
- Upload validation for MP4, MOV, and WebM, from 15 seconds to 60 minutes and up to 500 MB.
- FFprobe metadata validation and a Redis/Celery background queue.
- Groq-hosted Whisper timestamped transcription, three representative scene frames, and structured AI editing plans for speech and non-speech video.
- FFmpeg rendering to H.264/AAC, 1920×1080 landscape and 1080×1920 portrait, styled subtitles, and normalized audio.
- Persistent job history, worker stage updates, real FFmpeg render progress, ownership-checked downloads, and failure states.
- Responsive Uzbek-language Mini App UI with upload progress, target selection, job monitoring, and output downloads.
- Linux Docker Compose deployment with PostgreSQL, Redis, MinIO, API, worker, bot, frontend, and optional Caddy HTTPS.

The AI selects timestamps and editing decisions. FFmpeg performs every actual cut, subtitle render, crop, audio normalization, and encode.

## Configuration

Copy `.env.example` to `.env` and configure a BotFather token, Groq API key, unique JWT/database/MinIO root and application credentials, and a public HTTPS domain before deployment. The default AI provider is Groq; local Faster Whisper transcription can be selected with `WHISPER_BACKEND=local`. The application reports missing AI keys instead of pretending to process a video. Production startup rejects an unset JWT secret or Telegram/Groq credentials.

## Run with Docker Compose

Install Docker Engine/Desktop, fill in `.env`, then start the stack:

```sh
docker compose up --build -d
docker compose --profile bot up --build -d bot
```

For public deployment, point DNS records for `APP_DOMAIN` and `storage.APP_DOMAIN` at the server and allow inbound ports 80 and 443. Caddy provisions HTTPS certificates:

```sh
docker compose --profile production up --build -d
```

Configure the bot's Mini App URL in BotFather to match `WEB_APP_URL`. The S3 bucket remains private; uploads and downloads use short-lived signed URLs. The `bot` profile starts the Telegram long-polling bot.

## Local development

Python dependencies are in `backend/requirements.txt`. Start PostgreSQL, Redis, and an S3-compatible object store, or use SQLite with `STORAGE_BACKEND=local` for file storage. Run `alembic upgrade head` from `backend/`, then `uvicorn app.main:app --reload`. Start the worker with `celery -A app.worker.celery_app worker -Q video --loglevel=INFO`. Run `npm install` and `npm run dev` from `frontend/`.

Telegram requires a public HTTPS Mini App URL. For local Telegram testing, expose the app through an HTTPS tunnel and update `WEB_APP_URL`, `FRONTEND_ORIGIN`, and `S3_PUBLIC_ENDPOINT`.

## Operational notes

- Uploading media through the Telegram Bot API is not used; the Mini App uploads to private S3-compatible storage.
- Groq receives extracted audio for transcription plus three low-resolution frames sampled across the full video and the complete transcript for editing decisions. The original video remains in private object storage and is rendered by FFmpeg on the worker. Groq's free transcription tier limits each audio file to 25 MB; a 60-minute audio track encoded as 48 kbps mono MP3 is about 21.6 MB. Set `GROQ_EDIT_MODEL` and `GROQ_TRANSCRIPTION_MODEL` to select supported models. Local Faster Whisper remains available with `WHISPER_BACKEND=local` where CTranslate2 can run.
- MinIO creates a separate application identity limited to object reads, writes, and deletes inside the private editor bucket; the MinIO root credentials stay with the initialization service.
- Long videos keep the source timeline except for AI-approved cuts. Shorts use AI-selected intervals and a vision-estimated subject position for portrait cropping.
- Upload limits are configurable with `MAX_UPLOAD_BYTES`, `MIN_VIDEO_SECONDS`, and `MAX_VIDEO_SECONDS`; upload URLs remain valid for `UPLOAD_URL_TTL_SECONDS`. The worker task limit is configurable with `CELERY_TASK_TIME_LIMIT`.
- Health endpoint: `/health`. API docs: `/docs`.
- Docker is required for the full local service stack. Docker was not installed in the authoring environment.

