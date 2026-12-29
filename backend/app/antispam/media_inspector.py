"""Video technical inspection via ffprobe and anti-slideshow motion/keyframe analysis."""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageChops, ImageOps, ImageStat

from app.antispam.fingerprint import compute_dhash_from_image

SUSPICIOUS_METADATA_KEYWORDS = (
    "capcut",
    "douyin",
    "tiktok",
    "snaptik",
    "ssstik",
    "tikmate",
    "musical.ly",
)


@dataclass
class MediaInspectionResult:
    file_size_bytes: int
    duration_sec: float
    width: int
    height: int
    fps: float
    video_codec: str
    pix_fmt: str
    has_audio: bool
    audio_codec: str
    suspicious_metadata_tags: list[str] = field(default_factory=list)
    keyframe_dhashes: list[str] = field(default_factory=list)
    mirror_keyframe_dhashes: list[str] = field(default_factory=list)
    avg_motion_score: float = 0.0
    static_pair_ratio: float = 0.0
    thumbnail_path: str = ""
    extracted_frame_paths: list[Path] = field(default_factory=list)


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            den_f = float(den)
            return round(float(num) / den_f, 2) if den_f > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 2)
    except ValueError:
        return 0.0


def probe_video_metadata(video_path: Path, timeout_sec: int = 30) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffprobe timed out after {timeout_sec}s for {video_path.name}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {video_path.name}: {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON for {video_path.name}") from exc


def _extract_frame(
    video_path: Path,
    timestamp_sec: float,
    output_img_path: Path,
    timeout_sec: int,
) -> bool:
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{timestamp_sec:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(output_img_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffmpeg frame extraction timed out after {timeout_sec}s for {video_path.name}") from exc
    return proc.returncode == 0 and output_img_path.exists()


def inspect_video(
    video_path: Path,
    thumbnail_output_path: Path | None = None,
    sample_count: int = 10,
    keep_frames_dir: Path | None = None,
    ffprobe_timeout_sec: int = 30,
    ffmpeg_timeout_sec: int = 300,
) -> MediaInspectionResult:
    """Inspect video technical specs, metadata tags, keyframe dHashes, and motion score."""
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    probe = probe_video_metadata(video_path, timeout_sec=ffprobe_timeout_sec)
    streams = probe.get("streams", [])
    fmt = probe.get("format", {})

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise ValueError("No video stream found in uploaded file")

    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    # Respect rotation metadata on mobile vertical recordings (90 / 270 deg)
    rotation = 0
    for side_data in video_stream.get("side_data_list", []):
        if "rotation" in side_data:
            try:
                rotation = abs(int(round(float(side_data["rotation"])))) % 360
            except (TypeError, ValueError):
                pass
    if "rotate" in (video_stream.get("tags") or {}):
        try:
            rotation = abs(int(round(float(video_stream["tags"]["rotate"])))) % 360
        except (TypeError, ValueError):
            pass
    if rotation in (90, 270):
        width, height = height, width

    duration_raw = fmt.get("duration") or video_stream.get("duration") or 0
    try:
        parsed_duration = float(duration_raw)
        duration_sec = round(parsed_duration, 2) if math.isfinite(parsed_duration) and parsed_duration > 0 else 0.0
    except (TypeError, ValueError):
        duration_sec = 0.0

    fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "0/0")
    video_codec = str(video_stream.get("codec_name") or "")
    pix_fmt = str(video_stream.get("pix_fmt") or "")
    has_audio = audio_stream is not None
    audio_codec = str(audio_stream.get("codec_name") or "") if audio_stream else ""

    # Inspect container and stream tags for third-party re-upload signatures
    all_tags: dict[str, str] = {}
    for src in (fmt.get("tags") or {}, video_stream.get("tags") or {}):
        for k, v in src.items():
            all_tags[str(k).lower()] = str(v)

    suspicious_tags: list[str] = []
    for k, v in all_tags.items():
        combined = f"{k}={v}".lower()
        for keyword in SUSPICIOUS_METADATA_KEYWORDS:
            if keyword in combined:
                suspicious_tags.append(f"{k}: {v}")
                break

    dhashes: list[str] = []
    mirror_dhashes: list[str] = []
    avg_motion = 0.0
    static_ratio = 0.0
    saved_thumb = ""
    extracted_paths: list[Path] = []

    if duration_sec > 0.2:
        if keep_frames_dir is not None:
            keep_frames_dir.mkdir(parents=True, exist_ok=True)
            work_dir = keep_frames_dir
            cleanup_ctx = None
        else:
            cleanup_ctx = tempfile.TemporaryDirectory(prefix="tt_inspect_")
            work_dir = Path(cleanup_ctx.name)

        try:
            timestamps = _sample_timestamps(duration_sec, sample_count)
            frame_images: list[Image.Image] = []

            for idx, ts in enumerate(timestamps):
                out_img = work_dir / f"frame_{idx:02d}.jpg"
                if _extract_frame(video_path, ts, out_img, timeout_sec=ffmpeg_timeout_sec):
                    extracted_paths.append(out_img)
                    with Image.open(out_img) as img:
                        rgb = img.convert("RGB")
                        dhashes.append(compute_dhash_from_image(rgb))
                        mirror_dhashes.append(compute_dhash_from_image(ImageOps.mirror(rgb)))
                        frame_images.append(rgb.resize((160, 284), Image.Resampling.BILINEAR))

            if thumbnail_output_path is not None and extracted_paths:
                mid_idx = len(extracted_paths) // 2
                thumbnail_output_path.parent.mkdir(parents=True, exist_ok=True)
                with Image.open(extracted_paths[mid_idx]) as mid_img:
                    thumb = mid_img.convert("RGB")
                    thumb.thumbnail((540, 960))
                    thumb.save(thumbnail_output_path, format="JPEG", quality=85)
                saved_thumb = str(thumbnail_output_path)

            even_diffs: list[float] = []
            evenly_spaced_ratio = 0.0
            if len(frame_images) >= 2:
                even_static = 0
                for i in range(len(frame_images) - 1):
                    diff_img = ImageChops.difference(
                        frame_images[i].convert("L"),
                        frame_images[i + 1].convert("L"),
                    )
                    mean_diff = ImageStat.Stat(diff_img).mean[0]  # 0..255
                    normalized_diff = (mean_diff / 255.0) * 100.0
                    even_diffs.append(normalized_diff)
                    # Static slideshow frames typically stay well below ~1.2% mean luminance delta
                    if normalized_diff < 1.2:
                        even_static += 1
                evenly_spaced_ratio = even_static / len(even_diffs)

            # Short-interval burst pairs (0.20s-0.25s) catch multi-photo slideshows with 2s holds
            burst_diffs: list[float] = []
            burst_ratio = 0.0
            if duration_sec >= 0.8:
                burst_gap = 0.22 if duration_sec >= 1.5 else max(0.12, round(duration_sec * 0.15, 3))
                burst_count = 10
                burst_starts = _sample_burst_starts(duration_sec, burst_count, burst_gap)
                burst_static = 0
                for b_idx, t0 in enumerate(burst_starts):
                    img_a_path = work_dir / f"burst_{b_idx:02d}_a.jpg"
                    img_b_path = work_dir / f"burst_{b_idx:02d}_b.jpg"
                    ok_a = _extract_frame(video_path, t0, img_a_path, timeout_sec=ffmpeg_timeout_sec)
                    ok_b = _extract_frame(video_path, t0 + burst_gap, img_b_path, timeout_sec=ffmpeg_timeout_sec)
                    if ok_a and ok_b:
                        with Image.open(img_a_path) as fa, Image.open(img_b_path) as fb:
                            la = fa.convert("RGB").resize((160, 284), Image.Resampling.BILINEAR).convert("L")
                            lb = fb.convert("RGB").resize((160, 284), Image.Resampling.BILINEAR).convert("L")
                            diff_img = ImageChops.difference(la, lb)
                            mean_diff = ImageStat.Stat(diff_img).mean[0]
                            normalized_diff = (mean_diff / 255.0) * 100.0
                            burst_diffs.append(normalized_diff)
                            if normalized_diff < 1.2:
                                burst_static += 1
                if burst_diffs:
                    burst_ratio = burst_static / len(burst_diffs)

            static_ratio = round(max(evenly_spaced_ratio, burst_ratio), 4)
            if even_diffs and burst_diffs:
                avg_even = sum(even_diffs) / len(even_diffs)
                avg_burst = sum(burst_diffs) / len(burst_diffs)
                avg_motion = round(min(avg_even, avg_burst), 2)
            elif even_diffs:
                avg_motion = round(sum(even_diffs) / len(even_diffs), 2)
        finally:
            if cleanup_ctx is not None:
                cleanup_ctx.cleanup()
                extracted_paths = []

    return MediaInspectionResult(
        file_size_bytes=video_path.stat().st_size,
        duration_sec=duration_sec,
        width=width,
        height=height,
        fps=fps,
        video_codec=video_codec,
        pix_fmt=pix_fmt,
        has_audio=has_audio,
        audio_codec=audio_codec,
        suspicious_metadata_tags=suspicious_tags,
        keyframe_dhashes=dhashes,
        mirror_keyframe_dhashes=mirror_dhashes,
        avg_motion_score=avg_motion,
        static_pair_ratio=static_ratio,
        thumbnail_path=saved_thumb,
        extracted_frame_paths=extracted_paths,
    )


def _sample_timestamps(duration_sec: float, count: int) -> list[float]:
    if count <= 1 or duration_sec <= 1.0:
        return [max(0.0, duration_sec * 0.5)]
    start = duration_sec * 0.05
    end = duration_sec * 0.95
    step = (end - start) / (count - 1)
    return [round(start + i * step, 3) for i in range(count)]


def _sample_burst_starts(duration_sec: float, count: int, gap_sec: float) -> list[float]:
    start = duration_sec * 0.04
    max_end = max(start, duration_sec - gap_sec - 0.08)
    end = min(duration_sec * 0.92, max_end)
    if count <= 1 or end <= start:
        return [round(start, 3)]
    step = (end - start) / (count - 1)
    return [round(start + i * step, 3) for i in range(count)]
