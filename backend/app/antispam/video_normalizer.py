"""Clean FFmpeg normalization to TikTok-compliant H.264 / yuv420p / AAC / faststart MP4."""

from __future__ import annotations

import subprocess
from pathlib import Path


def normalize_video_for_tiktok(
    input_path: Path,
    output_path: Path,
    has_audio: bool = True,
    target_width: int = 1080,
    target_height: int = 1920,
    target_fps: int = 30,
    crf: int = 20,
    timeout_sec: int = 300,
) -> Path:
    """Transcode video into clean TikTok MP4 with moov atom at front and stripped third-party tags."""
    if not input_path.exists():
        raise FileNotFoundError(f"Input video not found: {input_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
        f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2:black,"
        "setsar=1"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-map_metadata",
        "-1",
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-preset",
        "medium",
        "-crf",
        str(crf),
        "-maxrate",
        "8M",
        "-bufsize",
        "16M",
        "-pix_fmt",
        "yuv420p",
        "-vf",
        vf,
        "-r",
        str(target_fps),
    ]

    if has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-ar", "44100"])
    else:
        cmd.append("-an")

    cmd.extend(["-movflags", "+faststart", str(output_path)])

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as exc:
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg normalization timed out after {timeout_sec}s") from exc

    if proc.returncode != 0 or not output_path.exists():
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg normalization failed: {proc.stderr[-800:]}")
    return output_path
