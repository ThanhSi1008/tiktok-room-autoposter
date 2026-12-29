"""PostJob scheduling, slot preview, manual trigger, Inbox confirmation, and FYP health feedback routes."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select

from app.antispam.caption_linter import lint_caption
from app.api.schemas import (
    JobFypWarningRequest,
    JobMetricsUpdate,
    PostJobCreate,
    SlotPlanRequest,
)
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
    utc_iso,
)
from app.deps import AppContainer, get_container
from app.scheduler.circuit_breaker import (
    evaluate_account_health,
    flag_fyp_warning,
    record_job_success,
)
from app.scheduler.planner import ScheduledSlotInfo, plan_next_slot

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

_video_locks_guard = threading.Lock()
_video_locks: dict[str, list] = {}


@contextmanager
def _video_job_lock(video_asset_id: str):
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


def _serialize_job(
    job: PostJob,
    account_map: dict[str, TikTokAccount],
    video_map: dict[str, VideoAsset],
    room_map: dict[str, Room],
    events: list[PublishEvent] | None = None,
) -> dict:
    acc = account_map.get(job.account_id)
    vid = video_map.get(job.video_asset_id)
    room = room_map.get(vid.room_id) if vid else None
    return {
        "id": job.id,
        "account_id": job.account_id,
        "account_nickname": acc.nickname if acc else "",
        "account_is_sandbox": acc.open_id.startswith("sandbox_") if acc else False,
        "video_asset_id": job.video_asset_id,
        "video_filename": vid.original_filename if vid else "",
        "thumbnail_url": f"/api/videos/{vid.id}/thumbnail" if (vid and vid.thumbnail_path) else "",
        "room_id": room.id if room else "",
        "room_code": room.room_code if room else "",
        "room_district": room.district if room else "",
        "room_price_vnd": room.price_vnd if room else 0,
        "caption_text": job.caption_text,
        "hashtags": json.loads(job.hashtags_json or "[]"),
        "review_angle": job.review_angle,
        "publish_mode": job.publish_mode,
        "privacy_level": job.privacy_level,
        "disable_comment": job.disable_comment,
        "disable_duet": job.disable_duet,
        "disable_stitch": job.disable_stitch,
        "is_commercial_content": job.is_commercial_content,
        "brand_organic_toggle": job.brand_organic_toggle,
        "brand_content_toggle": job.brand_content_toggle,
        "scheduled_at": utc_iso(job.scheduled_at),
        "status": job.status,
        "tiktok_publish_id": job.tiktok_publish_id,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "uploaded_at": utc_iso(job.uploaded_at),
        "published_at": utc_iso(job.published_at),
        "views_24h": job.views_24h,
        "fyp_warning_flagged": job.fyp_warning_flagged,
        "created_at": utc_iso(job.created_at),
        "events": [
            {
                "id": e.id,
                "stage": e.stage,
                "level": e.level,
                "message": e.message,
                "created_at": utc_iso(e.created_at),
            }
            for e in (events or [])
        ],
    }


def _compute_slot_for_account(session, account: TikTokAccount, cfg) -> tuple[datetime, str, str, list[str]]:
    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)
    all_jobs = list(session.scalars(select(PostJob)).all())
    slot_infos = [
        ScheduledSlotInfo(
            account_id=j.account_id,
            scheduled_at=j.scheduled_at,
            status=j.status,
            uploaded_at=j.uploaded_at,
            published_at=j.published_at,
        )
        for j in all_jobs
    ]
    pending_drafts = sum(
        1
        for j in all_jobs
        if j.account_id == account.id
        and j.status == JobStatus.INBOX_READY.value
        and j.uploaded_at is not None
        and (
            j.uploaded_at.replace(tzinfo=timezone.utc) if j.uploaded_at.tzinfo is None else j.uploaded_at
        )
        >= since_24h
    )
    plan = plan_next_slot(
        account_id=account.id,
        warmup_stage=account.warmup_stage,
        daily_post_cap=account.daily_post_cap,
        min_gap_minutes=account.min_gap_minutes,
        publish_mode=account.publish_mode,
        existing_jobs=slot_infos,
        pending_inbox_drafts_24h=pending_drafts,
        max_pending_inbox_drafts_24h=cfg.max_pending_inbox_drafts_24h,
        multi_account_stagger_minutes=cfg.multi_account_stagger_minutes,
        tz_name=cfg.app_timezone,
    )
    return plan.scheduled_at_utc, plan.local_time_iso, plan.rationale, plan.warnings


@router.get("")
def list_jobs(
    account_id: str | None = None,
    status: str | None = None,
    container: AppContainer = Depends(get_container),
) -> list[dict]:
    with container.db.session_factory() as session:
        stmt = select(PostJob).order_by(desc(PostJob.scheduled_at))
        if account_id:
            stmt = stmt.where(PostJob.account_id == account_id)
        if status:
            stmt = stmt.where(PostJob.status == status)
        jobs = list(session.scalars(stmt).all())
        accounts = {a.id: a for a in session.scalars(select(TikTokAccount)).all()}
        videos = {v.id: v for v in session.scalars(select(VideoAsset)).all()}
        rooms = {r.id: r for r in session.scalars(select(Room)).all()}
        events_all = list(session.scalars(select(PublishEvent).order_by(desc(PublishEvent.created_at))).all())

    events_by_job: dict[str, list[PublishEvent]] = {}
    for ev in events_all:
        events_by_job.setdefault(ev.job_id, []).append(ev)

    return [
        _serialize_job(j, accounts, videos, rooms, events_by_job.get(j.id, [])[:10])
        for j in jobs
    ]


@router.post("/plan-slot")
def preview_next_slot(
    body: SlotPlanRequest,
    container: AppContainer = Depends(get_container),
) -> dict:
    with container.db.session_factory() as session:
        account = session.get(TikTokAccount, body.account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")
        scheduled_utc, local_iso, rationale, warnings = _compute_slot_for_account(
            session, account, container.settings
        )
    return {
        "scheduled_at_utc": scheduled_utc.isoformat(),
        "local_time_iso": local_iso,
        "rationale": rationale,
        "warnings": warnings,
    }


@router.post("")
def create_post_job(
    body: PostJobCreate,
    container: AppContainer = Depends(get_container),
) -> dict:
    cfg = container.settings
    with _video_job_lock(body.video_asset_id):
        with container.db.session_factory() as session:
            if session.bind is not None and session.bind.dialect.name == "sqlite" and not session.in_transaction():
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            return _create_post_job_locked(session, body, cfg)


def _create_post_job_locked(session, body: PostJobCreate, cfg) -> dict:
    account = session.get(TikTokAccount, body.account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")
    video = session.get(VideoAsset, body.video_asset_id)
    if not video:
        raise HTTPException(status_code=404, detail="Không tìm thấy video.")
    room = session.get(Room, video.room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Không tìm thấy phòng gắn với video.")

    # 0. Prevent duplicate active jobs for the same video asset
    active_statuses = (
        JobStatus.QUEUED.value,
        JobStatus.UPLOADING.value,
        JobStatus.POLLING.value,
        JobStatus.INBOX_READY.value,
    )
    existing_active = session.scalar(
        select(PostJob.id)
        .where(PostJob.video_asset_id == video.id)
        .where(PostJob.status.in_(active_statuses))
    )
    if existing_active is not None:
        raise HTTPException(
            status_code=409,
            detail="Video này đang có lịch đăng hoặc bản nháp chờ xử lý; không thể tạo job trùng.",
        )

    # 1. Hard gate: Room must be AVAILABLE
    if room.status != RoomStatus.AVAILABLE.value:
        raise HTTPException(
            status_code=422,
            detail="Phòng này đang ở trạng thái Đã thuê; không thể xếp lịch đăng.",
        )

    # 2. Hard gate: Video QA must not be BLOCK
    if video.qa_status == QAStatus.BLOCK.value:
        raise HTTPException(
            status_code=422,
            detail="Video bị Anti-Spam Scorecard chặn (BLOCK). Hãy xử lý các lỗi đỏ trước khi xếp lịch.",
        )

    # 3. Hard gate: Account health / Circuit Breaker
    health = evaluate_account_health(account)
    if not health.allowed:
        raise HTTPException(
            status_code=422,
            detail=f"Kênh đang bị tạm dừng bảo vệ: {health.reason}",
        )

    # 4. Hard gate: Caption Policy Linter
    recent_captions = [
        j.caption_text
        for j in session.scalars(
            select(PostJob)
            .where(PostJob.account_id == account.id)
            .order_by(desc(PostJob.created_at))
            .limit(30)
        ).all()
    ]
    lint = lint_caption(
        body.caption_text,
        recent_captions=recent_captions,
        expected_district=room.district,
        similarity_block=cfg.caption_similarity_block,
        similarity_warn=cfg.caption_similarity_warn,
    )
    if lint.status == "BLOCK":
        reasons = "; ".join(i.message for i in lint.issues if i.severity == "BLOCK")
        raise HTTPException(status_code=422, detail=f"Caption bị chặn chống spam: {reasons}")

    # 5. Commercial content & TikTok UX Guidelines enforcement
    if body.is_commercial_content and not (body.brand_organic_toggle or body.brand_content_toggle):
        raise HTTPException(
            status_code=422,
            detail="Khi bật nội dung thương mại (Commercial Content), cần chọn ít nhất Your Brand hoặc Branded Content.",
        )
    if not body.is_commercial_content and (body.brand_organic_toggle or body.brand_content_toggle):
        raise HTTPException(
            status_code=422,
            detail="Không được bật Your Brand / Branded Content khi chưa bật Commercial Content.",
        )

    publish_mode = body.publish_mode or account.publish_mode
    if publish_mode not in {PublishMode.INBOX_DRAFT.value, PublishMode.DIRECT_POST.value}:
        raise HTTPException(status_code=422, detail=f"publish_mode không hợp lệ: {publish_mode}")

    if publish_mode == PublishMode.DIRECT_POST.value:
        if not body.privacy_level:
            raise HTTPException(
                status_code=422,
                detail="Chế độ Direct Post yêu cầu chọn tay mức quyền riêng tư (Privacy Level) theo TikTok UX Guidelines.",
            )
        if not body.music_consent_accepted:
            raise HTTPException(
                status_code=422,
                detail="Bạn cần xác nhận điều khoản sử dụng âm nhạc TikTok (Music Usage Consent).",
            )
        if body.brand_content_toggle and body.privacy_level == "SELF_ONLY":
            raise HTTPException(
                status_code=422,
                detail="Branded Content (nội dung tài trợ bên thứ 3) không thể chọn quyền riêng tư SELF_ONLY.",
            )
        if not cfg.tiktok_direct_post_audited and body.privacy_level != "SELF_ONLY":
            raise HTTPException(
                status_code=422,
                detail=(
                    "App chưa bật TIKTOK_DIRECT_POST_AUDITED=true nên Direct Post chỉ được chọn SELF_ONLY. "
                    "Để đăng lên kênh Public ngay, hãy chọn chế độ INBOX_DRAFT."
                ),
            )

        max_duration: int | None = None
        if account.open_id.startswith("sandbox_"):
            max_duration = 600
        elif account.creator_info_json:
            try:
                cached_info = json.loads(account.creator_info_json)
                if isinstance(cached_info, dict) and cached_info.get("max_video_post_duration_sec"):
                    max_duration = int(cached_info["max_video_post_duration_sec"])
            except (ValueError, TypeError):
                max_duration = None
        if max_duration is not None and max_duration > 0 and video.duration_sec > max_duration:
            raise HTTPException(
                status_code=422,
                detail=f"Thời lượng video ({video.duration_sec:.1f}s) vượt quá giới hạn tối đa của kênh ({max_duration}s).",
            )

    # 6. Allocate natural jittered slot if scheduled_at omitted
    slot_rationale = "Người dùng chọn khung giờ thủ công."
    if body.scheduled_at is None:
        scheduled_utc, _, slot_rationale, _ = _compute_slot_for_account(session, account, cfg)
    else:
        scheduled_utc = (
            body.scheduled_at.replace(tzinfo=timezone.utc)
            if body.scheduled_at.tzinfo is None
            else body.scheduled_at.astimezone(timezone.utc)
        )

    job = PostJob(
        account_id=account.id,
        video_asset_id=video.id,
        caption_text=body.caption_text.strip(),
        hashtags_json=json.dumps(body.hashtags, ensure_ascii=False),
        review_angle=body.review_angle,
        publish_mode=publish_mode,
        privacy_level=body.privacy_level,
        disable_comment=body.disable_comment,
        disable_duet=body.disable_duet,
        disable_stitch=body.disable_stitch,
        is_commercial_content=body.is_commercial_content,
        brand_organic_toggle=body.brand_organic_toggle,
        brand_content_toggle=body.brand_content_toggle,
        music_consent_accepted=body.music_consent_accepted,
        scheduled_at=scheduled_utc,
        status=JobStatus.QUEUED.value,
    )
    session.add(job)
    session.flush()
    session.add(
        PublishEvent(
            job_id=job.id,
            stage="SCHEDULED",
            level="INFO",
            message=f"Đã xếp lịch ({publish_mode}): {slot_rationale}",
        )
    )
    session.commit()
    session.refresh(job)
    events = list(session.scalars(select(PublishEvent).where(PublishEvent.job_id == job.id)).all())
    return _serialize_job(job, {account.id: account}, {video.id: video}, {room.id: room}, events)


@router.post("/{job_id}/run-now")
async def run_job_now(job_id: str, container: AppContainer = Depends(get_container)) -> dict:
    with container.db.session_factory() as session:
        job = session.get(PostJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        if job.status != JobStatus.QUEUED.value:
            raise HTTPException(
                status_code=409,
                detail=f"Chỉ chạy ngay được job đang ở trạng thái QUEUED (hiện tại: {job.status}).",
            )
        account = session.get(TikTokAccount, job.account_id)
        video = session.get(VideoAsset, job.video_asset_id)
        room = session.get(Room, video.room_id) if video else None
        if not account or not video or not room:
            raise HTTPException(status_code=404, detail="Thiếu dữ liệu kênh, video hoặc phòng của job.")
        if room.status != RoomStatus.AVAILABLE.value:
            raise HTTPException(
                status_code=422,
                detail="Phòng gắn với video này đang ở trạng thái Đã thuê; không thể chạy job.",
            )
        if video.qa_status == QAStatus.BLOCK.value:
            raise HTTPException(
                status_code=422,
                detail="Video đang bị chặn QA (BLOCK); không thể chạy job.",
            )
        health = evaluate_account_health(account)
        if not health.allowed:
            raise HTTPException(
                status_code=422,
                detail=f"Kênh đang bị tạm dừng bảo vệ: {health.reason}",
            )

        if account.open_id.startswith("sandbox_"):
            # Safe local simulation for sandbox accounts without real TikTok OAuth tokens
            now = datetime.now(timezone.utc)
            if job.publish_mode == PublishMode.INBOX_DRAFT.value:
                job.status = JobStatus.INBOX_READY.value
                job.uploaded_at = now
                job.tiktok_publish_id = f"sandbox_inbox_{job.id[:8]}"
                msg = "Mô phỏng Sandbox: đã đẩy video vào Hộp thư Nháp (chưa gọi TikTok thật vì là kênh Sandbox)."
            else:
                job.status = JobStatus.PUBLISHED.value
                job.uploaded_at = now
                job.published_at = now
                job.tiktok_publish_id = f"sandbox_direct_{job.id[:8]}"
                room.last_posted_at = now
                msg = "Mô phỏng Sandbox: đã hoàn tất Direct Post (chưa gọi TikTok thật vì là kênh Sandbox)."
            record_job_success(session, account)
            session.add(PublishEvent(job_id=job.id, stage="SANDBOX_SIM", level="INFO", message=msg))
            session.commit()
            return {"job_id": job.id, "status": job.status, "message": msg}

    final_status = await container.worker.execute_job(job_id)
    return {"job_id": job_id, "status": final_status}


@router.post("/{job_id}/confirm-published")
def confirm_inbox_job_published(
    job_id: str,
    container: AppContainer = Depends(get_container),
) -> dict:
    """Confirm that creator manually tapped Publish in TikTok App Inbox; updates room cooldown timestamp."""
    with container.db.session_factory() as session:
        job = session.get(PostJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        if job.status != JobStatus.INBOX_READY.value:
            raise HTTPException(status_code=400, detail="Chỉ xác nhận được job đang ở trạng thái INBOX_READY.")

        now = datetime.now(timezone.utc)
        job.status = JobStatus.PUBLISHED.value
        job.published_at = now
        video = session.get(VideoAsset, job.video_asset_id)
        if video:
            room = session.get(Room, video.room_id)
            if room:
                room.last_posted_at = now
        session.add(
            PublishEvent(
                job_id=job.id,
                stage="USER_CONFIRMED",
                level="INFO",
                message="Creator đã xác nhận bấm Đăng trên TikTok App. Đã bắt đầu tính cooldown phòng.",
            )
        )
        session.commit()
    return {"ok": True, "job_id": job_id, "status": JobStatus.PUBLISHED.value}


@router.post("/{job_id}/flag-fyp-warning")
def flag_job_fyp_warning(
    job_id: str,
    body: JobFypWarningRequest,
    container: AppContainer = Depends(get_container),
) -> dict:
    with container.db.session_factory() as session:
        job = session.get(PostJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        account = session.get(TikTokAccount, job.account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh.")
        flag_fyp_warning(
            session,
            account,
            job,
            reason=body.reason,
            auto_pause_hours=body.auto_pause_hours,
        )
        session.add(
            PublishEvent(
                job_id=job.id,
                stage="FYP_WARNING",
                level="WARN",
                message=f"Gắn cờ giảm reach/FYP: {body.reason}",
            )
        )
        session.commit()
    return {"ok": True, "job_id": job_id, "paused_hours": body.auto_pause_hours}


@router.patch("/{job_id}/metrics")
def update_job_metrics(
    job_id: str,
    body: JobMetricsUpdate,
    container: AppContainer = Depends(get_container),
) -> dict:
    with container.db.session_factory() as session:
        job = session.get(PostJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        if job.status != JobStatus.PUBLISHED.value:
            raise HTTPException(
                status_code=400,
                detail="Chỉ cập nhật lượt xem 24h cho job đã ở trạng thái PUBLISHED.",
            )
        job.views_24h = body.views_24h
        session.commit()
    tier = "WARNING_LOW_REACH" if body.views_24h < 50 else ("BASELINE" if body.views_24h < 300 else "HEALTHY_FYP")
    return {"ok": True, "job_id": job_id, "views_24h": body.views_24h, "reach_tier": tier}


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, container: AppContainer = Depends(get_container)) -> dict:
    with container.db.session_factory() as session:
        job = session.get(PostJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        if job.status not in {JobStatus.QUEUED.value, JobStatus.DRAFT.value, JobStatus.FAILED.value}:
            raise HTTPException(status_code=400, detail=f"Không thể hủy job đang ở trạng thái {job.status}.")
        job.status = JobStatus.CANCELLED.value
        session.add(PublishEvent(job_id=job.id, stage="CANCELLED", level="INFO", message="Người dùng hủy lịch đăng."))
        session.commit()
    return {"ok": True, "job_id": job_id, "status": JobStatus.CANCELLED.value}


@router.post("/{job_id}/retry")
def retry_failed_job(job_id: str, container: AppContainer = Depends(get_container)) -> dict:
    with container.db.session_factory() as session:
        job = session.get(PostJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy job.")
        if job.status != JobStatus.FAILED.value:
            raise HTTPException(status_code=400, detail="Chỉ thử lại được job có trạng thái FAILED.")
        account = session.get(TikTokAccount, job.account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh.")
        video = session.get(VideoAsset, job.video_asset_id)
        room = session.get(Room, video.room_id) if video else None
        if not video or not room:
            raise HTTPException(status_code=404, detail="Không tìm thấy video hoặc phòng gắn với job.")
        if room.status != RoomStatus.AVAILABLE.value:
            raise HTTPException(
                status_code=422,
                detail="Phòng này đang ở trạng thái Đã thuê; không thể thử lại job.",
            )
        if video.qa_status == QAStatus.BLOCK.value:
            raise HTTPException(
                status_code=422,
                detail="Video đang bị chặn QA (BLOCK); không thể thử lại job.",
            )
        health = evaluate_account_health(account)
        if not health.allowed:
            raise HTTPException(status_code=422, detail=f"Hãy bấm Resume kênh trước khi retry: {health.reason}")

        scheduled_utc, _, rationale, _ = _compute_slot_for_account(session, account, container.settings)
        job.status = JobStatus.QUEUED.value
        job.scheduled_at = scheduled_utc
        job.error_code = ""
        job.error_message = ""
        session.add(
            PublishEvent(
                job_id=job.id,
                stage="RETRY_QUEUED",
                level="INFO",
                message=f"Xếp lịch thử lại: {rationale}",
            )
        )
        session.commit()
    return {"ok": True, "job_id": job_id, "scheduled_at": scheduled_utc.isoformat()}
