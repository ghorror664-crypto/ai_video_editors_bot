import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable


class VideoError(RuntimeError):
    pass


def _run(command: list[str], timeout: int = 300) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise VideoError(result.stderr[-4000:] or "FFmpeg command failed.")
    return result.stdout


def probe(path: str | Path) -> dict:
    data = json.loads(_run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]))
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), None)
    audio = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "audio"), None)
    if video is None:
        raise VideoError("Uploaded file does not contain a video stream.")
    duration = float(video.get("duration") or data.get("format", {}).get("duration") or 0)
    return {
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "video_codec": video.get("codec_name"),
        "has_audio": audio is not None,
        "audio_codec": audio.get("codec_name") if audio else None,
    }


def extract_audio(source: str | Path, output: str | Path) -> None:
    _run(["ffmpeg", "-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", "-f", "mp3", str(output)], timeout=1800)


def sample_frames(source: str | Path, directory: str | Path, duration: float, max_frames: int = 3) -> list[tuple[float, Path]]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    frames = []
    if duration <= 0:
        return frames
    ratios = (0.08, 0.5, 0.92)
    scale = "scale=384:216:force_original_aspect_ratio=decrease,pad=384:216:(ow-iw)/2:(oh-ih)/2"
    for index, ratio in enumerate(ratios[:max(1, min(3, max_frames))], start=1):
        timestamp = min(duration * ratio, max(0.0, duration - 0.5))
        path = directory / f"frame-{index:03d}.jpg"
        _run([
            "ffmpeg", "-y", "-ss", f"{timestamp:.3f}", "-i", str(source), "-frames:v", "1",
            "-vf", scale, "-q:v", "7", str(path),
        ], timeout=300)
        if path.exists() and path.stat().st_size:
            frames.append((timestamp, path))
    return frames


def _escape_ass(path: str | Path) -> str:
    value = str(Path(path).resolve()).replace("\\", "/")
    value = value.replace(":", r"\:").replace("'", r"\'")
    return value


def _ass_time(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    whole, fraction = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{whole:02d}.{fraction:02d}"


def _write_ass(path: Path, segments: list[dict], duration: float, target: str) -> None:
    play_x, play_y, font_size, margin_bottom = (1920, 1080, 56, 72) if target == "long" else (1080, 1920, 54, 185)
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {play_x}", f"PlayResY: {play_y}", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Arial,{font_size},&H00FFFFFF,&H0000FFFF,&H00101010,&H90000000,1,0,0,0,100,100,0,0,1,4,1,2,90,90,{margin_bottom},1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for segment in segments:
        start, end = float(segment.get("start", 0)), float(segment.get("end", 0))
        start, end = max(0.0, start), min(duration, end)
        text = re.sub(r"\s+", " ", str(segment.get("text", ""))).strip().replace("{", r"\{").replace("}", r"\}")
        if not text or end <= start:
            continue
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{text}")
    path.write_text("\n".join(lines), encoding="utf-8")


def _kept_intervals(duration: float, cuts: list[dict]) -> tuple[list[tuple[float, float]], list[tuple[float, float, float]]]:
    intervals = []
    shifts = []
    cursor, output_cursor = 0.0, 0.0
    for cut in cuts:
        start, end = max(cursor, float(cut["start"])), min(duration, float(cut["end"]))
        if start > cursor:
            intervals.append((cursor, start))
            shifts.append((cursor, start, output_cursor))
            output_cursor += start - cursor
        cursor = max(cursor, end)
    if cursor < duration:
        intervals.append((cursor, duration))
        shifts.append((cursor, duration, output_cursor))
    if not intervals:
        intervals, shifts = [(0.0, duration)], [(0.0, duration, 0.0)]
    return intervals, shifts


def _render(
    source: Path,
    destination: Path,
    target: str,
    start: float,
    end: float,
    has_audio: bool,
    subtitle_segments: list[dict],
    crop_anchor: tuple[float, float] = (0.5, 0.5),
    progress: Callable[[float], None] | None = None,
) -> float:
    duration = end - start
    destination.parent.mkdir(parents=True, exist_ok=True)
    ass = destination.with_suffix(".ass")
    _write_ass(ass, subtitle_segments, duration, target)
    ass_filter = f"subtitles=filename='{_escape_ass(ass)}'"
    if target == "long":
        scale = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1"
        vf = f"{scale},{ass_filter}"
    else:
        anchor_x, anchor_y = min(1.0, max(0.0, crop_anchor[0])), min(1.0, max(0.0, crop_anchor[1]))
        scale = f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920:(iw-ow)*{anchor_x:.4f}:(ih-oh)*{anchor_y:.4f},setsar=1"
        vf = f"{scale},{ass_filter}"
    cmd = ["ffmpeg", "-y", "-ss", f"{start:.3f}", "-i", str(source)]
    if not has_audio:
        cmd += ["-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    cmd += ["-t", f"{duration:.3f}", "-vf", vf, "-map", "0:v:0"]
    if has_audio:
        cmd += ["-map", "0:a:0", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    else:
        cmd += ["-map", "1:a:0"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(destination)]
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    assert process.stdout is not None and process.stderr is not None
    stderr_buffer: list[str] = []
    stderr_reader = threading.Thread(target=lambda: stderr_buffer.append(process.stderr.read()), daemon=True)
    stderr_reader.start()
    for line in process.stdout:
        if line.startswith("out_time_us=") and progress and duration > 0:
            try:
                fraction = min(1.0, int(line.split("=", 1)[1]) / (duration * 1_000_000))
                progress(fraction)
            except ValueError:
                pass
    try:
        process.wait(timeout=10800)
    except subprocess.TimeoutExpired as exc:
        process.kill()
        process.wait()
        stderr_reader.join(timeout=10)
        ass.unlink(missing_ok=True)
        raise VideoError("FFmpeg render exceeded the three-hour job timeout.") from exc
    stderr_reader.join(timeout=10)
    stderr = "".join(stderr_buffer)
    ass.unlink(missing_ok=True)
    if process.returncode:
        raise VideoError(stderr[-4000:] or "Rendering failed.")
    if not destination.exists() or destination.stat().st_size == 0:
        raise VideoError("FFmpeg reported success but produced an empty output.")
    return duration


def render_long(source: str | Path, output: str | Path, duration: float, has_audio: bool, cuts: list[dict], subtitles: list[dict], progress=None) -> float:
    intervals, shifts = _kept_intervals(duration, cuts)
    work_dir = Path(output).parent / "segments"
    segments = []
    total = sum(end - start for start, end in intervals)
    completed = 0.0
    for index, (start, end) in enumerate(intervals):
        path = work_dir / f"long-{index:03d}.mp4"
        local_subtitles = [
            {"start": max(start, item["start"]) - start, "end": min(end, item["end"]) - start, "text": item["text"]}
            for item in subtitles if item["end"] > start and item["start"] < end
        ]
        def update(fraction: float, base=completed):
            if progress:
                progress(min(1.0, (base + (end - start) * fraction) / max(total, 0.01)))
        _render(Path(source), path, "long", start, end, has_audio, local_subtitles, progress=update)
        segments.append(path)
        completed += end - start
    if len(segments) == 1:
        segments[0].replace(output)
        return total
    concat_file = work_dir / "concat.txt"
    concat_file.write_text("\n".join(f"file '{str(path.resolve()).replace(chr(92), '/')}'" for path in segments), encoding="utf-8")
    # The already normalized parts are concatenated without another lossy encode.
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", "-movflags", "+faststart", str(output)], timeout=3600)
    return total


def render_shorts(source: str | Path, output_dir: str | Path, has_audio: bool, highlights: list[dict], subtitles: list[dict], progress=None) -> list[tuple[Path, str, float]]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for index, highlight in enumerate(highlights[:3], start=1):
        start, end = float(highlight["start"]), float(highlight["end"])
        if end <= start:
            continue
        clip_subtitles = [
            {"start": max(0.0, item["start"] - start), "end": min(end - start, item["end"] - start), "text": item["text"]}
            for item in subtitles if item["end"] > start and item["start"] < end
        ]
        output = output_dir / f"short-{index:02d}.mp4"
        def update(fraction: float, current=index):
            if progress:
                progress(((current - 1) + fraction) / min(3, len(highlights)))
        _render(Path(source), output, "shorts", start, end, has_audio, clip_subtitles, (float(highlight.get("crop_x", 0.5)), float(highlight.get("crop_y", 0.5))), update)
        results.append((output, str(highlight.get("title") or f"Short {index}"), end - start))
    return results
