"""Adversarial & edge-case tests for anti-slideshow burst detection, FFmpeg timeouts, Frame OCR, and Scorecard."""

from __future__ import annotations

import builtins
import shutil
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.antispam.fingerprint import DuplicateCheckResult
from app.antispam.frame_ocr import FrameOCRResult, scan_frames_for_policy_risks
from app.antispam.media_inspector import MediaInspectionResult, inspect_video, probe_video_metadata
from app.antispam.scorecard import build_video_scorecard

has_ffmpeg = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@pytest.mark.skipif(not has_ffmpeg, reason="ffmpeg/ffprobe required")
def test_multi_photo_slideshow_2s_holds_triggers_block_while_motion_passes(tmp_path: Path) -> None:
    # Build 5 distinct 2-second static slides (total 10s) -> high delta across 2s boundaries, static within holds
    colors = [(220, 40, 40), (40, 180, 70), (40, 80, 220), (230, 190, 30), (160, 50, 200)]
    slide_list = tmp_path / "slides.txt"
    lines: list[str] = []
    for idx, color in enumerate(colors):
        img_path = tmp_path / f"slide_{idx}.png"
        img = Image.new("RGB", (720, 1280), color=color)
        draw = ImageDraw.Draw(img)
        draw.rectangle([80 + idx * 40, 200, 620, 900], fill=(255 - color[0], 255 - color[1], 255 - color[2]))
        img.save(img_path)
        lines.append(f"file '{img_path.as_posix()}'")
        lines.append("duration 2")
    # concat demuxer requires final file repeated without duration for last frame
    lines.append(f"file '{(tmp_path / 'slide_4.png').as_posix()}'")
    slide_list.write_text("\n".join(lines), encoding="utf-8")

    slideshow_mp4 = tmp_path / "multi_photo_slideshow.mp4"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(slide_list),
            "-vf",
            "fps=15,format=yuv420p",
            "-c:v",
            "libx264",
            "-t",
            "10",
            str(slideshow_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    insp_slide = inspect_video(slideshow_mp4, sample_count=10)
    assert insp_slide.static_pair_ratio >= 0.85

    sc_slide = build_video_scorecard(
        media=insp_slide,
        duplicate=DuplicateCheckResult(status="PASS", max_similarity=0.0),
        ocr=FrameOCRResult(enabled=False, available=False),
        room_last_posted_at=None,
        room_cooldown_days=14,
    )
    assert sc_slide.overall_status == "BLOCK"
    assert any(c.code == "STATIC_SLIDESHOW_BLOCK" for c in sc_slide.checks)

    # Now verify a genuine moving video passes burst & even motion checks
    motion_mp4 = tmp_path / "handheld_walkthrough.mp4"
    proc_motion = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=720x1280:r=15,geq=r='mod(X+T*240,255)':g='mod(Y+T*180,255)':b='mod(X+Y+T*150,255)'",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=10",
            "-t",
            "10",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(motion_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_motion.returncode == 0, proc_motion.stderr

    insp_motion = inspect_video(motion_mp4, sample_count=10)
    assert insp_motion.static_pair_ratio < 0.50
    sc_motion = build_video_scorecard(
        media=insp_motion,
        duplicate=DuplicateCheckResult(status="PASS", max_similarity=0.0),
        ocr=FrameOCRResult(enabled=False, available=False),
        room_last_posted_at=None,
        room_cooldown_days=14,
    )
    assert any(c.code == "MOTION_NATURAL_OK" for c in sc_motion.checks)


def test_probe_timeout_and_na_duration_and_float_rotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dummy = tmp_path / "dummy.mp4"
    dummy.write_bytes(b"1234")

    def _raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=1)

    monkeypatch.setattr("app.antispam.media_inspector.subprocess.run", _raise_timeout)
    with pytest.raises(RuntimeError, match="timed out"):
        probe_video_metadata(dummy, timeout_sec=1)

    # Mock probe returning "N/A" duration and float rotation "-90.0"
    monkeypatch.setattr(
        "app.antispam.media_inspector.probe_video_metadata",
        lambda *_a, **_kw: {
            "format": {"duration": "N/A", "tags": {"encoder": "CapCut 12.0"}},
            "streams": [
                {
                    "codec_type": "video",
                    "width": 1920,
                    "height": 1080,
                    "avg_frame_rate": "30/1",
                    "codec_name": "h264",
                    "pix_fmt": "yuv420p",
                    "side_data_list": [{"rotation": "-90.0"}],
                }
            ],
        },
    )
    res = inspect_video(dummy, sample_count=4)
    assert res.duration_sec == 0.0
    assert res.width == 1080
    assert res.height == 1920
    assert any("CapCut" in tag for tag in res.suspicious_metadata_tags)


def test_frame_ocr_disabled_missing_deps_and_mocked_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frame = tmp_path / "f1.jpg"
    Image.new("RGB", (100, 100), color="white").save(frame)

    # 1. Disabled
    off = scan_frames_for_policy_risks([frame], enabled=False)
    assert off.enabled is False
    assert off.available is False

    # 2. Missing optional OCR deps -> graceful unavailable result
    orig_import = builtins.__import__

    def _missing_ocr_import(name, *args, **kwargs):
        if name in {"cv2", "rapidocr_onnxruntime"}:
            raise ImportError(f"mock missing {name}")
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _missing_ocr_import)
    unavail = scan_frames_for_policy_risks([frame], enabled=True)
    assert unavail.enabled is True
    assert unavail.available is False
    monkeypatch.setattr(builtins, "__import__", orig_import)

    # 3. Mocked cv2 + RapidOCR detects QR, phone, contact, watermark, and caches RapidOCR instance
    init_counter = {"count": 0}

    class FakeQRDetector:
        def __init__(self) -> None:
            self._calls = 0

        def detectAndDecode(self, _img):
            self._calls += 1
            if self._calls == 1:
                return ("https://zalo.me/g/abc", None, None)
            return ("", None, None)

    fake_cv2 = types.ModuleType("cv2")
    fake_cv2.QRCodeDetector = FakeQRDetector  # type: ignore[attr-defined]
    fake_cv2.imread = lambda _p: object()  # type: ignore[attr-defined]

    class FakeRapidOCR:
        def __init__(self) -> None:
            init_counter["count"] += 1

        def __call__(self, path: str):
            if path.endswith("f1.jpg"):
                return ([[None, "Gọi O9O1 234 567", 0.99], [None, "Nhắn sđt ngay", 0.95]], None)
            return ([[None, "Edited with CapCut", 0.97]], None)

    fake_rapid = types.ModuleType("rapidocr_onnxruntime")
    fake_rapid.RapidOCR = FakeRapidOCR  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", fake_rapid)

    frame2 = tmp_path / "f2.jpg"
    Image.new("RGB", (100, 100), color="white").save(frame2)

    res1 = scan_frames_for_policy_risks([frame, frame2], enabled=True)
    res2 = scan_frames_for_policy_risks([frame2], enabled=True)

    assert init_counter["count"] == 1  # cached singleton RapidOCR
    assert res1.enabled is True and res1.available is True
    codes1 = {(f.code, f.severity) for f in res1.findings}
    assert ("QR_CODE_ON_FRAME", "BLOCK") in codes1
    assert ("PHONE_ON_FRAME", "BLOCK") in codes1
    assert ("WATERMARK_OR_CONTACT_ON_FRAME", "BLOCK") in codes1
    assert any(f.code == "WATERMARK_OR_CONTACT_ON_FRAME" and f.severity == "WARN" for f in res2.findings)


def test_scorecard_cooldown_duration_aspect_and_metadata_rules() -> None:
    now = datetime(2026, 5, 20, 12, 0, tzinfo=timezone.utc)
    # Posted 2 days + 1 hour ago with 14 day cooldown -> ceil(11d 23h) = 12 days remaining
    last_posted = now - timedelta(days=2, hours=1)
    media = MediaInspectionResult(
        file_size_bytes=5000,
        duration_sec=5.0,  # < min_duration 8s -> BLOCK
        width=1280,
        height=720,  # landscape -> WARN NON_VERTICAL_VIDEO
        fps=30.0,
        video_codec="h264",
        pix_fmt="yuv420p",
        has_audio=False,
        audio_codec="",
        suspicious_metadata_tags=["encoder: Lavf/CapCut"],
        keyframe_dhashes=["0" * 16, "f" * 16],
        avg_motion_score=10.0,
        static_pair_ratio=0.1,
    )
    sc = build_video_scorecard(
        media=media,
        duplicate=DuplicateCheckResult(status="PASS", max_similarity=0.0),
        ocr=FrameOCRResult(enabled=False, available=False),
        room_last_posted_at=last_posted,
        room_cooldown_days=14,
        room_status="AVAILABLE",
        now=now,
    )
    codes = {c.code: c for c in sc.checks}
    assert "ROOM_COOLDOWN_ACTIVE" in codes
    assert "12 ngày cooldown" in codes["ROOM_COOLDOWN_ACTIVE"].detail
    assert "DURATION_TOO_SHORT" in codes
    assert "NON_VERTICAL_VIDEO" in codes
    assert "NO_AUDIO_STREAM" in codes
    assert "THIRD_PARTY_METADATA_CLEANED" in codes
    assert sc.overall_status == "BLOCK"
    assert sc.can_schedule is False

    # Creator duration ceiling exceeded -> BLOCK
    media_long = MediaInspectionResult(
        file_size_bytes=5000,
        duration_sec=120.0,
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        pix_fmt="yuv420p",
        has_audio=True,
        audio_codec="aac",
        keyframe_dhashes=["0" * 16, "f" * 16],
        avg_motion_score=10.0,
        static_pair_ratio=0.1,
    )
    sc_long = build_video_scorecard(
        media=media_long,
        duplicate=DuplicateCheckResult(status="PASS", max_similarity=0.0),
        ocr=FrameOCRResult(enabled=False, available=False),
        room_last_posted_at=None,
        room_cooldown_days=14,
        room_status="RENTED",
        max_creator_duration_sec=60,
    )
    long_codes = {c.code for c in sc_long.checks}
    assert "ROOM_ALREADY_RENTED" in long_codes
    assert "DURATION_EXCEEDS_CREATOR_LIMIT" in long_codes
    assert sc_long.overall_status == "BLOCK"
