import shutil
import subprocess

import pytest

from app.ai import validate_plan
from app.video import probe, render_long, render_shorts


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg integration is unavailable")
def test_ffmpeg_renders_youtube_profiles(tmp_path):
    source = tmp_path / "source.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=8:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
    ], check=True, capture_output=True)
    long_path = tmp_path / "long.mp4"
    short_dir = tmp_path / "shorts"
    transcript = [{"start": 0.2, "end": 1.5, "text": "A sample subtitle"}]
    render_long(source, long_path, 2, True, [], transcript)
    shorts = render_shorts(source, short_dir, True, [{"start": 0.0, "end": 1.5, "title": "Sample"}], transcript)
    long_info = probe(long_path)
    short_info = probe(shorts[0][0])
    assert (long_info["width"], long_info["height"]) == (1920, 1080)
    assert (short_info["width"], short_info["height"]) == (1080, 1920)
    assert long_info["has_audio"] and short_info["has_audio"]
    assert long_info["video_codec"] == short_info["video_codec"] == "h264"
    assert long_info["audio_codec"] == short_info["audio_codec"] == "aac"


def test_edit_plan_intervals_are_clamped_and_short_highlights_added():
    plan = validate_plan({"cuts": [{"start": -4, "end": 2, "reason": "silence"}], "highlights": []}, 10)
    assert plan["cuts"] == [{"start": 0, "end": 2, "reason": "silence"}]
    assert plan["highlights"][0]["end"] == 10
