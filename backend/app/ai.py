import base64
from functools import lru_cache
import json
import mimetypes
from pathlib import Path

import httpx

from app.config import get_settings


class AIConfigurationError(RuntimeError):
    pass


def validate_ai_config() -> None:
    _headers()


def _headers() -> dict[str, str]:
    key = get_settings().openai_api_key
    if not key:
        raise AIConfigurationError("OPENAI_API_KEY is not configured. Add it to .env to enable AI editing.")
    return {"Authorization": f"Bearer {key}"}


@lru_cache(maxsize=1)
def _local_whisper_model():
    from faster_whisper import WhisperModel

    settings = get_settings()
    Path(settings.whisper_cache_dir).mkdir(parents=True, exist_ok=True)
    return WhisperModel(
        settings.whisper_model,
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
        cpu_threads=settings.whisper_cpu_threads,
        download_root=settings.whisper_cache_dir,
    )


def transcribe(audio_path: str | Path) -> dict:
    settings = get_settings()
    if settings.whisper_backend == "local":
        segments, info = _local_whisper_model().transcribe(str(audio_path), beam_size=5, vad_filter=True)
        timed_segments = [
            {"start": float(segment.start), "end": float(segment.end), "text": segment.text.strip()}
            for segment in segments
            if segment.text.strip() and float(segment.end) > float(segment.start)
        ]
        return {"text": " ".join(item["text"] for item in timed_segments), "language": info.language, "segments": timed_segments}
    headers = _headers()
    path = Path(audio_path)
    with path.open("rb") as audio:
        response = httpx.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers=headers,
            data={"model": settings.openai_transcription_model, "response_format": "verbose_json", "timestamp_granularities[]": "segment"},
            files={"file": (path.name, audio, "audio/mpeg")},
            timeout=300,
        )
    response.raise_for_status()
    data = response.json()
    return {
        "text": data.get("text", ""),
        "language": data.get("language"),
        "segments": [
            {"start": float(x["start"]), "end": float(x["end"]), "text": x["text"].strip()}
            for x in data.get("segments", [])
            if x.get("text", "").strip() and float(x.get("end", 0)) > float(x.get("start", 0))
        ],
    }


def create_edit_plan(transcript: dict, frames: list[tuple[float, Path]], duration: float, style: str) -> dict:
    settings = get_settings()
    headers = _headers()
    parts: list[dict] = [{"type": "text", "text": f"Video duration: {duration:.2f} seconds. Editing style: {style}. Transcript JSON: {json.dumps(transcript, ensure_ascii=False)[:30000]}"}]
    for timestamp, image_path in frames:
        mime = mimetypes.guess_type(image_path.name)[0] or "image/jpeg"
        encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
        parts.append({"type": "text", "text": f"Frame at {timestamp:.2f} seconds"})
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}", "detail": "low"}})
    style_direction = "Use conservative trims and calm, natural highlight pacing." if style == "clean" else "Favor tighter pacing and energetic moments while keeping each clip coherent and avoiding context-breaking cuts."
    schema = {
        "name": "video_edit_plan",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "cuts": {"type": "array", "items": {"type": "object", "properties": {"start": {"type": "number"}, "end": {"type": "number"}, "reason": {"type": "string"}}, "required": ["start", "end", "reason"], "additionalProperties": False}},
                "highlights": {"type": "array", "items": {"type": "object", "properties": {"start": {"type": "number"}, "end": {"type": "number"}, "title": {"type": "string"}, "reason": {"type": "string"}, "crop_x": {"type": "number"}, "crop_y": {"type": "number"}}, "required": ["start", "end", "title", "reason", "crop_x", "crop_y"], "additionalProperties": False}},
            },
            "required": ["cuts", "highlights"],
            "additionalProperties": False,
        },
    }
    body = {
        "model": settings.openai_edit_model,
        "messages": [
            {"role": "system", "content": f"You are a careful video editor. {style_direction} Analyze both transcript and timestamped sampled frames. Work for arbitrary footage: speech, music, sports, gameplay, travel, events, nature, and mixed content. Recommend only defensible edits. Return timestamps in original video time. Remove only clearly unnecessary long pauses, repeated or irrelevant speech; never cut solely because a scene is quiet. Choose up to 3 self-contained highlights, each 15-60 seconds where source duration allows; use visual action as evidence for non-speech video. For each highlight, estimate the main subject's normalized crop_x and crop_y position from 0 to 1 across the sampled frames (0 is left/top, 0.5 center, 1 right/bottom); use 0.5 when uncertain. For clips shorter than 15 seconds, return the strongest available interval. Avoid overlapping highlights. If a full-length video has no obvious cuts, return an empty cuts array."},
            {"role": "user", "content": parts},
        ],
        "response_format": {"type": "json_schema", "json_schema": schema},
    }
    response = httpx.post("https://api.openai.com/v1/chat/completions", headers={**headers, "Content-Type": "application/json"}, json=body, timeout=180)
    response.raise_for_status()
    message = response.json()["choices"][0]["message"]
    if not message.get("content"):
        raise RuntimeError(message.get("refusal") or "The AI did not return an editing plan.")
    plan = json.loads(message["content"])
    return validate_plan(plan, duration)


def validate_plan(plan: dict, duration: float) -> dict:
    safe_cuts = []
    for item in plan.get("cuts", []):
        start, end = max(0.0, float(item["start"])), min(duration, float(item["end"]))
        if end - start >= 1.0:
            safe_cuts.append({"start": start, "end": end, "reason": str(item["reason"])[:240]})
    safe_cuts.sort(key=lambda item: item["start"])
    merged = []
    for cut in safe_cuts:
        if merged and cut["start"] <= merged[-1]["end"] + 0.2:
            merged[-1]["end"] = max(merged[-1]["end"], cut["end"])
        else:
            merged.append(cut)
    highlights = []
    for item in plan.get("highlights", []):
        start, end = max(0.0, float(item["start"])), min(duration, float(item["end"]))
        if duration >= 15 and end - start < 15:
            continue
        end = min(end, start + 60.0)
        if end > start:
            highlights.append({
                "start": start, "end": end, "title": str(item["title"])[:100], "reason": str(item["reason"])[:240],
                "crop_x": min(1.0, max(0.0, float(item.get("crop_x", 0.5)))),
                "crop_y": min(1.0, max(0.0, float(item.get("crop_y", 0.5)))),
            })
    highlights.sort(key=lambda item: (item["start"], -item["end"]))
    non_overlapping = []
    for item in highlights:
        if all(item["end"] <= old["start"] or item["start"] >= old["end"] for old in non_overlapping):
            non_overlapping.append(item)
        if len(non_overlapping) == 3:
            break
    if not non_overlapping and duration > 0:
        length = min(duration, 60.0)
        non_overlapping.append({"start": 0.0, "end": length, "title": "Highlight", "reason": "Only available segment.", "crop_x": 0.5, "crop_y": 0.5})
    return {"cuts": merged, "highlights": non_overlapping}
