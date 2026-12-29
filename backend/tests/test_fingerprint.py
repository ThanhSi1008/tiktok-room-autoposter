"""Tests for FFmpeg video inspection, perceptual dHash duplicate detection, anti-slideshow check, and normalization."""

import shutil
import subprocess
from pathlib import Path

import pytest

from PIL import Image

from app.antispam.fingerprint import (
    ExistingVideoFingerprint,
    check_duplicates,
    compare_keyframe_hashes,
    compute_sha256,
    hamming_distance,
)
from app.antispam.frame_ocr import FrameOCRResult
from app.antispam.media_inspector import MediaInspectionResult, inspect_video, probe_video_metadata
from app.antispam.scorecard import build_video_scorecard
from app.antispam.video_normalizer import normalize_video_for_tiktok

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe required for media tests",
)


def _make_video(out_path: Path, vf_source: str, duration: int = 10, crf: int = 23) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        vf_source,
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return out_path


def test_perceptual_duplicate_blocks_reencoded_clip_and_passes_new_clip(tmp_path: Path) -> None:
    # Moving diagonal gradients simulate genuine walkthrough camera motion across the frame
    moving_a = "color=c=black:s=360x640:r=15,geq=r='mod(X+T*180,255)':g='mod(Y+T*120,255)':b='mod(X+Y+T*90,255)'"
    moving_b = "color=c=black:s=360x640:r=15,geq=r='mod(255-X+T*140,255)':g='mod(X*2+T*210,255)':b='mod(Y*3-T*160,255)'"

    vid_a = _make_video(tmp_path / "room_a.mp4", moving_a, duration=10, crf=20)
    # Re-encode identical visual content with heavier compression -> different SHA-256, same visual content
    vid_a_reencoded = _make_video(tmp_path / "room_a_reenc.mp4", moving_a, duration=10, crf=34)
    # Completely different visual pattern
    vid_b = _make_video(tmp_path / "room_b.mp4", moving_b, duration=10, crf=23)

    sha_a = compute_sha256(vid_a)
    sha_a_re = compute_sha256(vid_a_reencoded)
    sha_b = compute_sha256(vid_b)
    assert sha_a != sha_a_re
    assert sha_a != sha_b

    insp_a = inspect_video(vid_a, thumbnail_output_path=tmp_path / "thumb_a.jpg", sample_count=8)
    insp_a_re = inspect_video(vid_a_reencoded, sample_count=8)
    insp_b = inspect_video(vid_b, sample_count=8)

    assert (tmp_path / "thumb_a.jpg").exists()
    assert insp_a.width == 360
    assert insp_a.height == 640
    assert insp_a.has_audio is True
    assert insp_a.static_pair_ratio < 0.5  # moving pattern

    existing = [
        ExistingVideoFingerprint(
            video_id="vid-a",
            room_code="BT-101",
            sha256_hash=sha_a,
            keyframe_dhashes=insp_a.keyframe_dhashes,
        )
    ]

    # Re-encoded copy must still be BLOCKED perceptually
    dup_re = check_duplicates(sha_a_re, insp_a_re.keyframe_dhashes, existing)
    assert dup_re.status == "BLOCK"
    assert dup_re.matches[0].match_type == "PERCEPTUAL_KEYFRAME"

    # Distinct video must PASS
    dup_b = check_duplicates(sha_b, insp_b.keyframe_dhashes, existing)
    assert dup_b.status == "PASS"


def test_static_slideshow_video_triggers_block_and_normalizer_outputs_compliant_mp4(tmp_path: Path) -> None:
    # Pure static color frame simulates a zero-motion slideshow
    static_vid = _make_video(tmp_path / "static_slide.mp4", "color=c=navy:size=720x1280:rate=24", duration=10)
    insp = inspect_video(static_vid, sample_count=8)
    assert insp.static_pair_ratio >= 0.85

    scorecard = build_video_scorecard(
        media=insp,
        duplicate=check_duplicates("abc", insp.keyframe_dhashes, []),
        ocr=FrameOCRResult(enabled=False, available=False),
        room_last_posted_at=None,
        room_cooldown_days=14,
    )
    assert scorecard.overall_status == "BLOCK"
    assert any(c.code == "STATIC_SLIDESHOW_BLOCK" for c in scorecard.checks)

    # Verify FFmpeg normalization outputs clean 1080x1920 H.264 yuv420p AAC MP4
    norm_path = normalize_video_for_tiktok(static_vid, tmp_path / "norm.mp4", has_audio=True)
    meta = probe_video_metadata(norm_path)
    vstream = next(s for s in meta["streams"] if s["codec_type"] == "video")
    astream = next(s for s in meta["streams"] if s["codec_type"] == "audio")
    assert vstream["codec_name"] == "h264"
    assert vstream["pix_fmt"] == "yuv420p"
    assert int(vstream["width"]) == 1080
    assert int(vstream["height"]) == 1920
    assert astream["codec_name"] == "aac"


def test_mirrored_reencoded_clip_blocked_perceptually_and_thumbnail_resized(tmp_path: Path) -> None:
    # Asymmetric moving gradient so normal vs hflip differs strongly in direct dHash, caught via mirror_keyframe_dhashes
    asym_moving = (
        "color=c=black:s=720x1280:r=15,"
        "geq=r='clip(X*0.35 + T*40,0,255)':g='clip(Y*0.18 + (W-X)*0.1,0,255)':b='mod(X+Y*2+T*70,255)'"
    )
    orig = _make_video(tmp_path / "orig.mp4", asym_moving, duration=8, crf=22)
    mirrored = tmp_path / "mirrored.mp4"
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", str(orig), "-vf", "hflip", "-c:v", "libx264", "-crf", "26", "-c:a", "copy", str(mirrored)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    thumb_path = tmp_path / "thumb_resized.jpg"
    insp_orig = inspect_video(orig, thumbnail_output_path=thumb_path, sample_count=8)
    insp_mir = inspect_video(mirrored, sample_count=8)

    assert thumb_path.exists()
    with Image.open(thumb_path) as t_img:
        assert t_img.width <= 540
        assert t_img.height <= 960

    existing = [
        ExistingVideoFingerprint(
            video_id="orig-1",
            room_code="Q7-101",
            sha256_hash=compute_sha256(orig),
            keyframe_dhashes=insp_orig.keyframe_dhashes,
        )
    ]
    dup = check_duplicates(
        compute_sha256(mirrored),
        insp_mir.keyframe_dhashes,
        existing,
        candidate_mirror_dhashes=insp_mir.mirror_keyframe_dhashes,
    )
    assert dup.status == "BLOCK"
    assert dup.matches[0].match_type == "PERCEPTUAL_KEYFRAME"


def test_rotated_90_mobile_video_and_incomplete_inspection_guards(tmp_path: Path) -> None:
    # Landscape 640x360 with display_rotation=90 side_data -> must report vertical 360x640
    raw = _make_video(tmp_path / "land.mp4", "color=c=teal:s=640x360:r=15", duration=8)
    rotated = tmp_path / "rot90.mp4"
    proc = subprocess.run(
        ["ffmpeg", "-y", "-display_rotation:v:0", "90", "-i", str(raw), "-c", "copy", str(rotated)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    insp_rot = inspect_video(rotated, sample_count=6)
    assert insp_rot.width == 360
    assert insp_rot.height == 640

    # Safe hamming_distance and empty hash comparison
    assert hamming_distance("abcd", "1234567890abcdef") > 0
    assert hamming_distance("zzzz", "0000000000000000") > 0
    assert compare_keyframe_hashes([], ["0000000000000000"]) == 0.0
    empty_dup = check_duplicates("sha", [], [])
    assert empty_dup.status == "WARN"

    # Incomplete inspection (duration_sec == 0 or < 2 keyframes) must BLOCK, never falsely PASS
    broken_media = MediaInspectionResult(
        file_size_bytes=1234,
        duration_sec=0.0,
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        pix_fmt="yuv420p",
        has_audio=True,
        audio_codec="aac",
        keyframe_dhashes=[],
    )
    sc = build_video_scorecard(
        media=broken_media,
        duplicate=empty_dup,
        ocr=FrameOCRResult(enabled=False, available=False),
        room_last_posted_at=None,
        room_cooldown_days=14,
    )
    assert sc.overall_status == "BLOCK"
    assert sc.can_schedule is False
    codes = {c.code for c in sc.checks}
    assert "INSPECTION_INCOMPLETE" in codes
    assert "ORIGINALITY_HASH_OK" not in codes
    assert "MOTION_NATURAL_OK" not in codes
