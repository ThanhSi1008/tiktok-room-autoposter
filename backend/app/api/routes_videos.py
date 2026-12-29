"""Video upload, FFmpeg clean normalization, duplicate fingerprinting, and Anti-Spam Scorecard routes."""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import desc, select

from app.antispam.fingerprint import (
    ExistingVideoFingerprint,
    check_duplicates,
    compute_sha256,
)
from app.antispam.frame_ocr import scan_frames_for_policy_risks
from app.antispam.media_inspector import inspect_video
from app.antispam.scorecard import build_video_scorecard
from app.antispam.video_normalizer import normalize_video_for_tiktok
from app.db.models import JobStatus, PostJob, QAStatus, Room, VideoAsset, utc_iso
from app.deps import AppContainer, get_container

router = APIRouter(prefix="/api/videos", tags=["videos"])

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}


def _serialize_video(video: VideoAsset, room_code: str = "", district: str = "") -> dict:
    return {
        "id": video.id,
        "room_id": video.room_id,
        "room_code": room_code,
        "district": district,
        "original_filename": video.original_filename,
        "file_size_bytes": video.file_size_bytes,
        "duration_sec": video.duration_sec,
        "width": video.width,
        "height": video.height,
        "fps": video.fps,
        "has_audio": video.has_audio,
        "avg_motion_score": video.avg_motion_score,
        "static_pair_ratio": video.static_pair_ratio,
        "sha256_hash": video.sha256_hash,
        "normalized_ready": bool(video.normalized_path and Path(video.normalized_path).exists()),
        "thumbnail_url": f"/api/videos/{video.id}/thumbnail" if video.thumbnail_path else "",
        "ocr_findings": json.loads(video.ocr_findings_json or "[]"),
        "qa_status": video.qa_status,
        "qa_report": json.loads(video.qa_report_json or "{}"),
        "created_at": utc_iso(video.created_at),
    }


@router.get("")
def list_videos(
    room_id: str | None = None,
    container: AppContainer = Depends(get_container),
) -> list[dict]:
    with container.db.session_factory() as session:
        stmt = select(VideoAsset).order_by(desc(VideoAsset.created_at))
        if room_id:
            stmt = stmt.where(VideoAsset.room_id == room_id)
        videos = list(session.scalars(stmt).all())
        rooms = {r.id: r for r in session.scalars(select(Room)).all()}

    return [
        _serialize_video(
            v,
            room_code=rooms[v.room_id].room_code if v.room_id in rooms else "",
            district=rooms[v.room_id].district if v.room_id in rooms else "",
        )
        for v in videos
    ]


def _analyze_and_normalize_sync(
    *,
    raw_path: Path,
    thumb_path: Path,
    normalized_path: Path,
    skip_normalize: bool,
    existing_fps: list[ExistingVideoFingerprint],
    room_last_posted: datetime | None,
    room_cooldown_days: int,
    room_status: str,
    cfg,
):
    ffprobe_timeout_sec = int(getattr(cfg, "ffprobe_timeout_sec", 30))
    ffmpeg_timeout_sec = int(getattr(cfg, "ffmpeg_timeout_sec", 300))

    sha256_hash = compute_sha256(raw_path)

    ocr_temp_ctx = tempfile.TemporaryDirectory(prefix="tt_ocr_") if cfg.enable_frame_ocr else None
    try:
        frames_dir = Path(ocr_temp_ctx.name) if ocr_temp_ctx else None
        inspection = inspect_video(
            video_path=raw_path,
            thumbnail_output_path=thumb_path,
            sample_count=10,
            keep_frames_dir=frames_dir,
            ffprobe_timeout_sec=ffprobe_timeout_sec,
            ffmpeg_timeout_sec=ffmpeg_timeout_sec,
        )
        ocr_result = scan_frames_for_policy_risks(
            inspection.extracted_frame_paths,
            enabled=cfg.enable_frame_ocr,
        )
    finally:
        if ocr_temp_ctx is not None:
            ocr_temp_ctx.cleanup()

    dup_result = check_duplicates(
        candidate_sha256=sha256_hash,
        candidate_dhashes=inspection.keyframe_dhashes,
        existing_records=existing_fps,
        block_ratio=cfg.duplicate_keyframe_block_ratio,
        warn_ratio=cfg.duplicate_keyframe_warn_ratio,
        hamming_threshold=cfg.duplicate_hamming_threshold,
        candidate_mirror_dhashes=inspection.mirror_keyframe_dhashes,
    )

    scorecard = build_video_scorecard(
        media=inspection,
        duplicate=dup_result,
        ocr=ocr_result,
        room_last_posted_at=room_last_posted,
        room_cooldown_days=room_cooldown_days,
        room_status=room_status,
        min_duration_sec=cfg.min_video_duration_sec,
        optimal_min_sec=cfg.optimal_min_duration_sec,
        optimal_max_sec=cfg.optimal_max_duration_sec,
        slideshow_block_ratio=cfg.slideshow_static_ratio_block,
        slideshow_warn_ratio=cfg.slideshow_static_ratio_warn,
    )

    final_norm_path = ""
    final_size = inspection.file_size_bytes
    if not skip_normalize and scorecard.can_schedule:
        normalize_video_for_tiktok(
            input_path=raw_path,
            output_path=normalized_path,
            has_audio=inspection.has_audio,
            timeout_sec=ffmpeg_timeout_sec,
        )
        final_norm_path = str(normalized_path)
        final_size = normalized_path.stat().st_size

    return sha256_hash, inspection, ocr_result, scorecard, final_norm_path, final_size


@router.post("/upload")
async def upload_and_analyze_video(
    room_id: str = Form(...),
    skip_normalize: bool = Form(default=False),
    file: UploadFile = File(...),
    container: AppContainer = Depends(get_container),
) -> dict:
    """Upload a rental room video, run 5-layer Media/Originality/OCR QA, and clean-normalize with FFmpeg."""
    cfg = container.settings
    raw_name = (file.filename or "room_review.mp4").strip()
    safe_filename = Path(raw_name).name or "room_review.mp4"
    ext = Path(safe_filename).suffix.lower() or ".mp4"
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng '{ext}' không hỗ trợ. Chỉ chấp nhận: {', '.join(sorted(ALLOWED_VIDEO_EXTENSIONS))}.",
        )

    with container.db.session_factory() as session:
        room = session.get(Room, room_id)
        if not room:
            raise HTTPException(status_code=404, detail="Không tìm thấy phòng trọ được chọn.")
        room_code = room.room_code
        room_district = room.district
        room_status = room.status
        room_last_posted = room.last_posted_at
        room_cooldown_days = room.cooldown_days

        # Load non-BLOCKed fingerprints from last 90 days across all rooms & channels
        cutoff_90d = datetime.now(timezone.utc) - timedelta(days=90)
        past_videos = list(
            session.scalars(
                select(VideoAsset)
                .where(VideoAsset.created_at >= cutoff_90d)
                .where(VideoAsset.qa_status != QAStatus.BLOCK.value)
            ).all()
        )
        rooms_map = {r.id: r.room_code for r in session.scalars(select(Room)).all()}

    video_id = str(uuid.uuid4())
    raw_path = cfg.raw_videos_dir / f"{video_id}{ext}"
    thumb_path = cfg.thumbnails_dir / f"{video_id}.jpg"
    normalized_path = cfg.normalized_videos_dir / f"{video_id}.mp4"

    max_upload_size_mb = int(getattr(cfg, "max_upload_size_mb", 512))
    max_bytes = max_upload_size_mb * 1024 * 1024
    chunk_size = 1024 * 1024

    try:
        total_bytes = 0
        with raw_path.open("wb") as out_fh:
            while True:
                chunk = await file.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    out_fh.close()
                    raw_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"Dung lượng video vượt giới hạn cho phép ({max_upload_size_mb} MB).",
                    )
                out_fh.write(chunk)

        if total_bytes == 0:
            raw_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="File video rỗng (0 byte).")

        existing_fps = [
            ExistingVideoFingerprint(
                video_id=v.id,
                room_code=rooms_map.get(v.room_id, ""),
                sha256_hash=v.sha256_hash,
                keyframe_dhashes=json.loads(v.keyframe_dhashes_json or "[]"),
            )
            for v in past_videos
        ]

        sha256_hash, inspection, ocr_result, scorecard, final_norm_path, final_size = await asyncio.to_thread(
            _analyze_and_normalize_sync,
            raw_path=raw_path,
            thumb_path=thumb_path,
            normalized_path=normalized_path,
            skip_normalize=skip_normalize,
            existing_fps=existing_fps,
            room_last_posted=room_last_posted,
            room_cooldown_days=room_cooldown_days,
            room_status=room_status,
            cfg=cfg,
        )

        with container.db.session_factory() as session:
            asset = VideoAsset(
                id=video_id,
                room_id=room_id,
                original_filename=safe_filename,
                raw_path=str(raw_path),
                normalized_path=final_norm_path,
                thumbnail_path=inspection.thumbnail_path,
                sha256_hash=sha256_hash,
                keyframe_dhashes_json=json.dumps(inspection.keyframe_dhashes),
                file_size_bytes=final_size,
                duration_sec=inspection.duration_sec,
                width=inspection.width,
                height=inspection.height,
                fps=inspection.fps,
                has_audio=inspection.has_audio,
                avg_motion_score=inspection.avg_motion_score,
                static_pair_ratio=inspection.static_pair_ratio,
                ocr_findings_json=json.dumps([asdict(f) for f in ocr_result.findings], ensure_ascii=False),
                qa_status=scorecard.overall_status,
                qa_report_json=json.dumps(scorecard.to_dict(), ensure_ascii=False),
            )
            session.add(asset)
            session.commit()
            session.refresh(asset)
            return _serialize_video(asset, room_code=room_code, district=room_district)
    except HTTPException:
        raise
    except Exception as exc:
        for artifact in (raw_path, thumb_path, normalized_path):
            artifact.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"Không thể phân tích video: {exc}") from exc


@router.get("/{video_id}/thumbnail")
def get_video_thumbnail(video_id: str, container: AppContainer = Depends(get_container)):
    with container.db.session_factory() as session:
        video = session.get(VideoAsset, video_id)
        if not video or not video.thumbnail_path:
            raise HTTPException(status_code=404, detail="Không có thumbnail.")
        thumb = Path(video.thumbnail_path)
    if not thumb.exists():
        raise HTTPException(status_code=404, detail="File thumbnail không tồn tại.")
    return FileResponse(thumb, media_type="image/jpeg")


@router.delete("/{video_id}")
def delete_video(video_id: str, container: AppContainer = Depends(get_container)) -> dict:
    with container.db.session_factory() as session:
        video = session.get(VideoAsset, video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Không tìm thấy video.")
        active_job = session.scalar(
            select(PostJob)
            .where(PostJob.video_asset_id == video_id)
            .where(PostJob.status.in_([JobStatus.UPLOADING.value, JobStatus.POLLING.value]))
        )
        if active_job:
            raise HTTPException(
                status_code=409,
                detail="Không thể xóa video đang trong quá trình tải lên hoặc chờ TikTok xử lý (UPLOADING/POLLING).",
            )
        paths = [video.raw_path, video.normalized_path, video.thumbnail_path]
        session.delete(video)
        session.commit()

    for p in paths:
        if p:
            Path(p).unlink(missing_ok=True)
    return {"ok": True, "deleted_id": video_id}
