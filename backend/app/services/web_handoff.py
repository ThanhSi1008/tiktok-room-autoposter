"""PC Web Studio Handoff (Cách 2) helpers: window validation, caption bundling, safe OS reveal, and 3-phase prep."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from app.antispam.caption_linter import lint_caption
from app.antispam.video_normalizer import normalize_video_for_tiktok
from app.config import Settings
from app.db.models import (
    JobStatus,
    PostJob,
    PublishEvent,
    PublishMode,
    QAStatus,
    Room,
    RoomStatus,
    TikTokAccount,
    VideoAsset,
)
from app.scheduler.circuit_breaker import evaluate_account_health
from app.scheduler.planner import ScheduledSlotInfo, plan_next_slot


_video_locks_guard = threading.Lock()
_video_locks: dict[str, list] = {}


@contextmanager
def video_job_lock(video_asset_id: str):
    with _video_locks_guard:
        entry = _video_locks.get(video_asset_id)
        if entry is None:
            lock = threading.Lock()
            _video_locks[video_asset_id] = [lock, 1]
        else:
            lock = entry[0]
            entry[1] += 1
    try:
        with lock:
            yield
    finally:
        with _video_locks_guard:
            entry = _video_locks.get(video_asset_id)
            if entry is not None:
                entry[1] -= 1
                if entry[1] <= 0:
                    _video_locks.pop(video_asset_id, None)


def as_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive UTC datetimes or aware datetimes to UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def validate_web_schedule_window(
    target_utc: datetime,
    now_utc: datetime,
    min_minutes: int = 15,
    max_days: int = 10,
) -> tuple[bool, str]:
    """Verify target schedule timestamp fits TikTok Studio Web Everyone window [now+min_minutes, now+max_days]."""
    now_u = as_utc(now_utc)
    target_u = as_utc(target_utc)
    min_dt = now_u + timedelta(minutes=min_minutes)
    max_dt = now_u + timedelta(days=max_days)
    if target_u < min_dt:
        return (
            False,
            f"Thời điểm hẹn lịch phải cách hiện tại ít nhất {min_minutes} phút theo quy định TikTok Studio Web.",
        )
    if target_u > max_dt:
        return (
            False,
            f"Thời điểm hẹn lịch vượt quá giới hạn tối đa +{max_days} ngày của TikTok Studio Web (Everyone).",
        )
    return (
        True,
        f"Hợp lệ trong khung TikTok Studio Web (tối thiểu +{min_minutes} phút, tối đa +{max_days} ngày).",
    )


def build_full_caption(caption_text: str, hashtags: list[str]) -> str:
    """Combine caption text and hashtags with case-insensitive deduplication."""
    base = (caption_text or "").strip()
    existing_tags = {m.lower() for m in re.findall(r"#[^\s#,.;!?]+", base)}
    missing: list[str] = []
    for raw_tag in hashtags:
        tag = (raw_tag or "").strip()
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = f"#{tag}"
        tag_l = tag.lower()
        if tag_l not in existing_tags:
            existing_tags.add(tag_l)
            missing.append(tag)
    if not missing:
        return base
    if not base:
        return " ".join(missing)
    return f"{base}\n\n{' '.join(missing)}"


def resolve_safe_job_video_path(video: VideoAsset, data_dir: Path) -> tuple[Path, bool]:
    """
    Resolve video file path strictly confined inside data_dir.
    Returns (resolved_path, is_normalized_ready). Raises ValueError on path traversal.
    """
    data_root = data_dir.resolve()
    if video.normalized_path:
        norm_candidate = Path(video.normalized_path).resolve()
        if not norm_candidate.is_relative_to(data_root):
            raise ValueError(f"Đường dẫn video chuẩn hóa nằm ngoài thư mục dữ liệu cho phép: {video.normalized_path}")
        if norm_candidate.exists() and norm_candidate.is_file():
            return norm_candidate, True

    if not video.raw_path:
        raise ValueError("VideoAsset không có đường dẫn file hợp lệ.")
    raw_candidate = Path(video.raw_path).resolve()
    if not raw_candidate.is_relative_to(data_root):
        raise ValueError(f"Đường dẫn video gốc nằm ngoài thư mục dữ liệu cho phép: {video.raw_path}")
    return raw_candidate, False


def reveal_file_in_os(target_path: Path, *, allow_os_open: bool = True) -> dict:
    """
    Open OS file manager selecting target_path, guarded against test environments and unsafe paths.
    Never spawns OS windows when allow_os_open=False or TESTING=1.
    """
    base_payload = {
        "ok": True,
        "opened": False,
        "simulated_in_test": False,
        "file_path": str(target_path),
        "folder_path": str(target_path.parent),
        "filename": target_path.name,
    }
    if not allow_os_open or os.getenv("TESTING", "0") == "1":
        base_payload["simulated_in_test"] = True
        return base_payload

    path_str = os.fspath(target_path)
    if any(ch in path_str for ch in ('"', "\r", "\n", "\0")):
        base_payload["error"] = "Đường dẫn chứa ký tự không an toàn để mở trình quản lý tệp."
        return base_payload

    try:
        if sys.platform == "win32":
            subprocess.Popen(
                f'explorer.exe /select,"{path_str}"',
                shell=False,
                close_fds=True,
            )
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path_str], close_fds=True)
        else:
            subprocess.Popen(["xdg-open", os.fspath(target_path.parent)], close_fds=True)
        base_payload["opened"] = True
        return base_payload
    except OSError as exc:
        base_payload["error"] = str(exc)
        return base_payload


def recompute_room_last_posted_at(session: Session, room: Room) -> None:
    """Deterministically recompute room.last_posted_at across PUBLISHED and SCHEDULED_ON_WEB jobs."""
    # Session uses autoflush=False, so flush pending in-memory PostJob updates before querying.
    session.flush()
    jobs = list(
        session.scalars(
            select(PostJob)
            .join(VideoAsset, PostJob.video_asset_id == VideoAsset.id)
            .where(VideoAsset.room_id == room.id)
            .where(PostJob.status.in_([JobStatus.PUBLISHED.value, JobStatus.SCHEDULED_ON_WEB.value]))
        ).all()
    )
    timestamps: list[datetime] = []
    for job in jobs:
        if job.status == JobStatus.PUBLISHED.value:
            ts = job.published_at or job.uploaded_at or job.scheduled_at
        else:
            ts = job.web_scheduled_at or job.scheduled_at
        if ts is not None:
            timestamps.append(as_utc(ts))
    room.last_posted_at = max(timestamps) if timestamps else None


def build_web_handoff_bundle(
    job: PostJob,
    account: TikTokAccount,
    video: VideoAsset,
    room: Room,
    cfg: Settings,
    *,
    now_utc: datetime | None = None,
) -> dict:
    """Construct complete copyable & actionable bundle for PC TikTok Studio Web."""
    now = as_utc(now_utc or datetime.now(timezone.utc))
    tz = ZoneInfo(cfg.app_timezone)
    hashtags = json.loads(job.hashtags_json or "[]")
    full_caption = build_full_caption(job.caption_text, hashtags)

    video_path, normalized_ready = resolve_safe_job_video_path(video, cfg.data_dir)
    file_exists = video_path.exists() and video_path.is_file()
    file_size_bytes = video_path.stat().st_size if file_exists else video.file_size_bytes

    rec_utc = as_utc(job.web_scheduled_at or job.recommended_web_scheduled_at or job.scheduled_at)
    rec_local = rec_utc.astimezone(tz)
    window_valid, window_note = validate_web_schedule_window(
        rec_utc,
        now,
        min_minutes=cfg.web_studio_min_schedule_minutes,
        max_days=cfg.web_studio_max_schedule_days,
    )

    return {
        "job_id": job.id,
        "status": job.status,
        "publish_mode": job.publish_mode,
        "account_nickname": account.nickname,
        "room_code": room.room_code,
        "room_district": room.district,
        "room_price_vnd": room.price_vnd,
        "caption_text": job.caption_text,
        "hashtags": hashtags,
        "full_caption": full_caption,
        "video_file_path": str(video_path),
        "video_folder_path": str(video_path.parent),
        "video_filename": video_path.name,
        "normalized_ready": normalized_ready,
        "file_exists": file_exists,
        "file_size_bytes": file_size_bytes,
        "duration_sec": video.duration_sec,
        "recommended_web_scheduled_at_utc": rec_utc.isoformat(),
        "recommended_web_scheduled_at_local": rec_local.isoformat(),
        "recommended_local_date": rec_local.strftime("%Y-%m-%d"),
        "recommended_local_time": rec_local.strftime("%H:%M"),
        "window_valid": window_valid,
        "window_note": window_note,
        "studio_upload_url": cfg.web_studio_upload_url,
        "recommended_privacy": "PUBLIC_TO_EVERYONE",
        "recommended_privacy_label": "Everyone (Công khai)",
        "checklist": [
            "1. Kéo thả file MP4 đã chuẩn hóa sạch từ cửa sổ Explorer vào TikTok Studio Web.",
            "2. Dán caption & hashtag đã copy (đã qua bộ lọc Anti-Spam 5 lớp).",
            "3. Chọn quyền xem Everyone (Công khai) và đặt lịch Schedule đúng khung giờ đề xuất.",
            "4. Quay lại Studio bấm 'Đã hẹn lịch trên TikTok Studio' hoặc 'Đã đăng ngay' để cập nhật Cooldown & Daily Cap.",
        ],
    }


@dataclass
class PrepareWebHandoffOutcome:
    ok: bool
    status: str
    reason: str = ""
    message: str = ""
    recommended_web_scheduled_at: datetime | None = None
    recommended_local_time_iso: str = ""
    account_nickname: str = ""
    room_code: str = ""
    room_district: str = ""
    caption_text: str = ""
    video_filename: str = ""


@dataclass
class _PhaseANormalizePlan:
    raw_path: Path
    output_path: Path
    has_audio: bool
    timeout_sec: int


def _phase_a_preflight(
    session_factory: sessionmaker[Session],
    job_id: str,
    cfg: Settings,
    now: datetime,
    *,
    auto_cancel_rented: bool = True,
) -> tuple[PrepareWebHandoffOutcome | None, _PhaseANormalizePlan | None]:
    with session_factory() as session:
        job = session.get(PostJob, job_id)
        if job is None:
            return PrepareWebHandoffOutcome(ok=False, status="NOT_FOUND", reason="job_not_found"), None
        if job.publish_mode != PublishMode.WEB_STUDIO_HANDOFF.value:
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="unsupported_publish_mode",
                    message=f"Job không dùng chế độ WEB_STUDIO_HANDOFF ({job.publish_mode}).",
                ),
                None,
            )
        if job.status == JobStatus.READY_FOR_WEB_STUDIO.value:
            return (
                PrepareWebHandoffOutcome(
                    ok=True,
                    status=job.status,
                    reason="already_prepared",
                    recommended_web_scheduled_at=job.recommended_web_scheduled_at,
                ),
                None,
            )
        if job.status != JobStatus.QUEUED.value:
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason=f"invalid_status:{job.status}",
                    message=f"Job đang ở trạng thái {job.status}, không thể chuẩn bị bàn giao.",
                ),
                None,
            )

        account = session.get(TikTokAccount, job.account_id)
        video = session.get(VideoAsset, job.video_asset_id)
        room = session.get(Room, video.room_id) if video else None
        if not account or not video or not room:
            job.status = JobStatus.FAILED.value
            job.error_code = "missing_reference"
            job.error_message = "Thiếu dữ liệu account, video hoặc phòng."
            session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="ERROR", message=job.error_message))
            session.commit()
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="missing_reference",
                    message=job.error_message,
                ),
                None,
            )

        if room.status != RoomStatus.AVAILABLE.value:
            msg = "Phòng đã đánh dấu Đã thuê trước giờ chuẩn bị bàn giao; không thể đăng."
            if auto_cancel_rented:
                job.status = JobStatus.CANCELLED.value
                job.error_code = "room_already_rented"
                job.error_message = "Phòng đã đánh dấu Đã thuê trước giờ chuẩn bị bàn giao; tự động hủy job."
                session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="WARN", message=job.error_message))
                session.commit()
                return (
                    PrepareWebHandoffOutcome(
                        ok=False,
                        status=job.status,
                        reason="room_already_rented",
                        message=job.error_message,
                    ),
                    None,
                )
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="room_already_rented",
                    message=msg,
                ),
                None,
            )

        if video.qa_status == QAStatus.BLOCK.value:
            job.status = JobStatus.FAILED.value
            job.error_code = "video_qa_blocked"
            job.error_message = "Video bị Anti-Spam Scorecard chặn (BLOCK); không thể chuẩn bị bàn giao."
            session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="ERROR", message=job.error_message))
            session.commit()
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="video_qa_blocked",
                    message=job.error_message,
                ),
                None,
            )

        health = evaluate_account_health(account, now=now)
        if not health.allowed:
            session.add(
                PublishEvent(
                    job_id=job.id,
                    stage="CIRCUIT_BREAKER",
                    level="WARN",
                    message=f"Bỏ qua tạm thời: {health.reason}",
                )
            )
            session.commit()
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status="PAUSED",
                    reason="account_paused",
                    message=health.reason,
                ),
                None,
            )

        recent_captions = [
            j.caption_text
            for j in session.scalars(
                select(PostJob)
                .where(PostJob.account_id == account.id)
                .where(PostJob.id != job.id)
                .order_by(desc(PostJob.created_at))
                .limit(30)
            ).all()
        ]
        lint = lint_caption(
            job.caption_text,
            recent_captions=recent_captions,
            expected_district=room.district,
            similarity_block=cfg.caption_similarity_block,
            similarity_warn=cfg.caption_similarity_warn,
        )
        if lint.status == "BLOCK":
            reasons = "; ".join(i.message for i in lint.issues if i.severity == "BLOCK")
            job.status = JobStatus.FAILED.value
            job.error_code = "caption_blocked"
            job.error_message = f"Caption bị chặn chống spam: {reasons}"
            session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="ERROR", message=job.error_message))
            session.commit()
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="caption_blocked",
                    message=job.error_message,
                ),
                None,
            )

        try:
            resolved_path, is_normalized = resolve_safe_job_video_path(video, cfg.data_dir)
        except ValueError as exc:
            job.status = JobStatus.FAILED.value
            job.error_code = "unsafe_video_path"
            job.error_message = str(exc)
            session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="ERROR", message=job.error_message))
            session.commit()
            return (
                PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="unsafe_video_path",
                    message=job.error_message,
                ),
                None,
            )

        if not is_normalized:
            if not resolved_path.exists() or not resolved_path.is_file():
                job.status = JobStatus.FAILED.value
                job.error_code = "video_file_missing"
                job.error_message = f"Không tìm thấy file video tại {resolved_path}"
                session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="ERROR", message=job.error_message))
                session.commit()
                return (
                    PrepareWebHandoffOutcome(
                        ok=False,
                        status=job.status,
                        reason="video_file_missing",
                        message=job.error_message,
                    ),
                    None,
                )
            norm_output = cfg.normalized_videos_dir.resolve() / f"{video.id}.mp4"
            return (
                None,
                _PhaseANormalizePlan(
                    raw_path=resolved_path,
                    output_path=norm_output,
                    has_audio=video.has_audio,
                    timeout_sec=int(getattr(cfg, "ffmpeg_timeout_sec", 300)),
                ),
            )

        return None, None


def _phase_b_normalize(plan: _PhaseANormalizePlan) -> tuple[bool, str, str, Path | None, int]:
    try:
        out_path = normalize_video_for_tiktok(
            input_path=plan.raw_path,
            output_path=plan.output_path,
            has_audio=plan.has_audio,
            timeout_sec=plan.timeout_sec,
        )
        size = out_path.stat().st_size if out_path.exists() else 0
        return True, "", "", out_path, size
    except FileNotFoundError as exc:
        return False, "video_file_missing", str(exc), None, 0
    except Exception as exc:
        return False, "ffmpeg_normalize_failed", f"Chuẩn hóa FFmpeg thất bại: {exc}", None, 0


def _phase_c_commit(
    session_factory: sessionmaker[Session],
    job_id: str,
    cfg: Settings,
    now: datetime,
    *,
    norm_ok: bool = True,
    norm_err_code: str = "",
    norm_err_msg: str = "",
    normalized_path: Path | None = None,
    normalized_size: int = 0,
    auto_cancel_rented: bool = True,
) -> PrepareWebHandoffOutcome:
    with session_factory() as session:
        if session.bind is not None and session.bind.dialect.name == "sqlite" and not session.in_transaction():
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        job = session.get(PostJob, job_id)
        if job is None:
            return PrepareWebHandoffOutcome(ok=False, status="NOT_FOUND", reason="job_not_found")
        account = session.get(TikTokAccount, job.account_id)
        video = session.get(VideoAsset, job.video_asset_id)
        room = session.get(Room, video.room_id) if video else None
        if not account or not video or not room:
            return PrepareWebHandoffOutcome(
                ok=False,
                status=JobStatus.FAILED.value,
                reason="missing_reference",
                message="Thiếu dữ liệu account, video hoặc phòng.",
            )

        if not norm_ok:
            job.status = JobStatus.FAILED.value
            job.error_code = norm_err_code
            job.error_message = norm_err_msg[:500]
            session.add(PublishEvent(job_id=job.id, stage="FFMPEG", level="ERROR", message=job.error_message))
            session.commit()
            return PrepareWebHandoffOutcome(
                ok=False,
                status=job.status,
                reason=norm_err_code,
                message=job.error_message,
            )

        if job.status != JobStatus.QUEUED.value:
            return PrepareWebHandoffOutcome(
                ok=False,
                status=job.status,
                reason=f"invalid_status:{job.status}",
                message=f"Job đã chuyển trạng thái {job.status} trong lúc chuẩn bị.",
            )
        if room.status != RoomStatus.AVAILABLE.value:
            if auto_cancel_rented:
                job.status = JobStatus.CANCELLED.value
                job.error_code = "room_already_rented"
                job.error_message = "Phòng đã đánh dấu Đã thuê trong lúc chuẩn bị bàn giao; tự động hủy job."
                session.add(PublishEvent(job_id=job.id, stage="PREFLIGHT", level="WARN", message=job.error_message))
                session.commit()
            return PrepareWebHandoffOutcome(
                ok=False,
                status=job.status,
                reason="room_already_rented",
                message="Phòng gắn với video đã chuyển trạng thái Đã thuê.",
            )

        if normalized_path is not None and normalized_path.exists():
            video.normalized_path = str(normalized_path)
            if normalized_size > 0:
                video.file_size_bytes = normalized_size

        sched_utc = as_utc(job.scheduled_at)
        min_dt = now + timedelta(minutes=cfg.web_studio_min_schedule_minutes)
        max_dt = now + timedelta(days=cfg.web_studio_max_schedule_days)
        tz = ZoneInfo(cfg.app_timezone)

        if sched_utc > max_dt:
            return PrepareWebHandoffOutcome(
                ok=False,
                status=job.status,
                reason="outside_10d_web_studio_window",
                message=(
                    f"Lịch đăng dự kiến ({sched_utc.astimezone(tz).strftime('%Y-%m-%d %H:%M')}) "
                    f"vượt quá giới hạn +{cfg.web_studio_max_schedule_days} ngày của TikTok Studio Web."
                ),
            )

        if sched_utc < min_dt:
            all_jobs = list(session.scalars(select(PostJob)).all())
            slot_infos = [
                ScheduledSlotInfo(
                    account_id=j.account_id,
                    scheduled_at=j.scheduled_at,
                    status=j.status,
                    uploaded_at=j.uploaded_at,
                    published_at=j.published_at,
                    recommended_web_scheduled_at=j.recommended_web_scheduled_at,
                    web_scheduled_at=j.web_scheduled_at,
                )
                for j in all_jobs
                if j.id != job.id
            ]
            lead_offset_min = max(0, cfg.web_studio_lead_buffer_minutes - 20)
            try:
                plan = plan_next_slot(
                    account_id=account.id,
                    warmup_stage=account.warmup_stage,
                    daily_post_cap=account.daily_post_cap,
                    min_gap_minutes=account.min_gap_minutes,
                    publish_mode=PublishMode.WEB_STUDIO_HANDOFF.value,
                    existing_jobs=slot_infos,
                    multi_account_stagger_minutes=cfg.multi_account_stagger_minutes,
                    tz_name=cfg.app_timezone,
                    earliest_utc=now + timedelta(minutes=lead_offset_min),
                    max_search_days=cfg.web_studio_max_schedule_days,
                )
            except RuntimeError as exc:
                return PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="no_slot_in_10d_window",
                    message=str(exc),
                )

            ok_win, win_msg = validate_web_schedule_window(
                plan.scheduled_at_utc,
                now,
                min_minutes=cfg.web_studio_min_schedule_minutes,
                max_days=cfg.web_studio_max_schedule_days,
            )
            if not ok_win:
                return PrepareWebHandoffOutcome(
                    ok=False,
                    status=job.status,
                    reason="no_slot_in_10d_window",
                    message=win_msg,
                )
            rec_utc = plan.scheduled_at_utc
            job.scheduled_at = rec_utc
        else:
            rec_utc = sched_utc

        rec_local = rec_utc.astimezone(tz)
        job.recommended_web_scheduled_at = rec_utc
        job.handoff_prepared_at = now
        job.status = JobStatus.READY_FOR_WEB_STUDIO.value
        job.error_code = ""
        job.error_message = ""
        session.add(
            PublishEvent(
                job_id=job.id,
                stage="WEB_HANDOFF_READY",
                level="INFO",
                message=(
                    f"Đã chuẩn bị gói bàn giao PC TikTok Studio Web. "
                    f"Khung giờ hẹn đề xuất: {rec_local.strftime('%Y-%m-%d %H:%M')} ({cfg.app_timezone})."
                ),
            )
        )
        resolved_path, _ = resolve_safe_job_video_path(video, cfg.data_dir)
        account_nickname = account.nickname
        room_code = room.room_code
        room_district = room.district
        caption_text = build_full_caption(job.caption_text, json.loads(job.hashtags_json or "[]"))
        video_filename = resolved_path.name
        session.commit()

        return PrepareWebHandoffOutcome(
            ok=True,
            status=JobStatus.READY_FOR_WEB_STUDIO.value,
            recommended_web_scheduled_at=rec_utc,
            recommended_local_time_iso=rec_local.isoformat(),
            account_nickname=account_nickname,
            room_code=room_code,
            room_district=room_district,
            caption_text=caption_text,
            video_filename=video_filename,
        )


def prepare_web_handoff_job(
    session_factory: sessionmaker[Session],
    job_id: str,
    cfg: Settings,
    *,
    now_utc: datetime | None = None,
    auto_cancel_rented: bool = True,
    normalizer_fn: Callable[[_PhaseANormalizePlan], tuple[bool, str, str, Path | None, int]] | None = None,
) -> PrepareWebHandoffOutcome:
    """Synchronous 3-phase Web Studio handoff preparation (never holds SQLite lock across FFmpeg)."""
    now = as_utc(now_utc or datetime.now(timezone.utc))
    early, norm_plan = _phase_a_preflight(
        session_factory,
        job_id,
        cfg,
        now,
        auto_cancel_rented=auto_cancel_rented,
    )
    if early is not None:
        return early

    norm_ok = True
    norm_err_code = ""
    norm_err_msg = ""
    norm_path: Path | None = None
    norm_size = 0
    if norm_plan is not None:
        fn = normalizer_fn or _phase_b_normalize
        norm_ok, norm_err_code, norm_err_msg, norm_path, norm_size = fn(norm_plan)

    return _phase_c_commit(
        session_factory,
        job_id,
        cfg,
        now,
        norm_ok=norm_ok,
        norm_err_code=norm_err_code,
        norm_err_msg=norm_err_msg,
        normalized_path=norm_path,
        normalized_size=norm_size,
        auto_cancel_rented=auto_cancel_rented,
    )


async def prepare_web_handoff_job_async(
    session_factory: sessionmaker[Session],
    job_id: str,
    cfg: Settings,
    *,
    now_utc: datetime | None = None,
    auto_cancel_rented: bool = True,
) -> PrepareWebHandoffOutcome:
    """Async 3-phase Web Studio handoff preparation (offloads FFmpeg via asyncio.to_thread)."""
    now = as_utc(now_utc or datetime.now(timezone.utc))
    early, norm_plan = _phase_a_preflight(
        session_factory,
        job_id,
        cfg,
        now,
        auto_cancel_rented=auto_cancel_rented,
    )
    if early is not None:
        return early

    norm_ok = True
    norm_err_code = ""
    norm_err_msg = ""
    norm_path: Path | None = None
    norm_size = 0
    if norm_plan is not None:
        norm_ok, norm_err_code, norm_err_msg, norm_path, norm_size = await asyncio.to_thread(
            _phase_b_normalize,
            norm_plan,
        )

    return _phase_c_commit(
        session_factory,
        job_id,
        cfg,
        now,
        norm_ok=norm_ok,
        norm_err_code=norm_err_code,
        norm_err_msg=norm_err_msg,
        normalized_path=norm_path,
        normalized_size=norm_size,
        auto_cancel_rented=auto_cancel_rented,
    )


def prepare_web_handoff_job_locked(
    session_factory: sessionmaker[Session],
    job_id: str,
    video_asset_id: str,
    cfg: Settings,
    *,
    now_utc: datetime | None = None,
    auto_cancel_rented: bool = True,
) -> PrepareWebHandoffOutcome:
    """Thread-safe 3-phase Web Studio handoff preparation guarded by per-video_asset_id lock."""
    with video_job_lock(video_asset_id):
        return prepare_web_handoff_job(
            session_factory,
            job_id,
            cfg,
            now_utc=now_utc,
            auto_cancel_rented=auto_cancel_rented,
        )
