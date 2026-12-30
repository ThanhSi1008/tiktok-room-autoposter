"""TikTok account management, creator_info pre-flight, health logs, and pause/resume endpoints."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, select

from app.api.schemas import AccountPauseRequest, AccountUpdate
from app.db.models import (
    ChannelHealthLog,
    JobStatus,
    PostJob,
    PublishMode,
    TikTokAccount,
    WarmupStage,
    utc_iso,
)
from app.deps import AppContainer, get_container
from app.scheduler.circuit_breaker import evaluate_account_health
from app.tiktok.client import TikTokAPIError

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


def _serialize_account(account: TikTokAccount, today_posts: int, pending_drafts_24h: int) -> dict:
    health = evaluate_account_health(account)
    is_sandbox = account.open_id.startswith("sandbox_")
    is_local_web = account.open_id.startswith("webstudio_")
    return {
        "id": account.id,
        "open_id": account.open_id,
        "nickname": account.nickname,
        "avatar_url": account.avatar_url,
        "district_focus": account.district_focus,
        "publish_mode": account.publish_mode,
        "warmup_stage": account.warmup_stage,
        "warmup_started_at": utc_iso(account.warmup_started_at),
        "daily_post_cap": account.daily_post_cap,
        "min_gap_minutes": account.min_gap_minutes,
        "token_scope": account.token_scope,
        "token_expires_at": utc_iso(account.token_expires_at),
        "paused_until": utc_iso(account.paused_until),
        "pause_reason": account.pause_reason,
        "consecutive_failures": account.consecutive_failures,
        "health_allowed": health.allowed,
        "health_reason": health.reason,
        "today_posts": today_posts,
        "pending_drafts_24h": pending_drafts_24h,
        "is_sandbox": is_sandbox,
        "is_local_web": is_local_web,
        "created_at": utc_iso(account.created_at),
    }


_ACTIVE_TODAY_STATUSES = frozenset(
    {
        JobStatus.QUEUED.value,
        JobStatus.UPLOADING.value,
        JobStatus.POLLING.value,
        JobStatus.INBOX_READY.value,
        JobStatus.READY_FOR_WEB_STUDIO.value,
        JobStatus.SCHEDULED_ON_WEB.value,
        JobStatus.PUBLISHED.value,
    }
)


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _effective_job_time(job: PostJob) -> datetime:
    if job.status in {JobStatus.INBOX_READY.value, JobStatus.PUBLISHED.value}:
        ts = job.published_at or job.uploaded_at or job.scheduled_at
    elif job.status == JobStatus.SCHEDULED_ON_WEB.value:
        ts = job.web_scheduled_at or job.scheduled_at
    elif job.status == JobStatus.READY_FOR_WEB_STUDIO.value:
        ts = job.recommended_web_scheduled_at or job.scheduled_at
    else:
        ts = job.scheduled_at
    return _as_utc(ts)


def _count_account_activity(
    acc_jobs: list[PostJob],
    tz: ZoneInfo,
    now_utc: datetime,
) -> tuple[int, int]:
    today_local = now_utc.astimezone(tz).date()
    since_24h = now_utc - timedelta(hours=24)
    today_count = sum(
        1
        for j in acc_jobs
        if j.status in _ACTIVE_TODAY_STATUSES
        and _effective_job_time(j).astimezone(tz).date() == today_local
    )
    pending_drafts = sum(
        1
        for j in acc_jobs
        if j.status == JobStatus.INBOX_READY.value
        and j.uploaded_at is not None
        and _as_utc(j.uploaded_at) >= since_24h
    )
    return today_count, pending_drafts


def _get_account_counters(session, account_id: str, tz_name: str) -> tuple[int, int]:
    tz = ZoneInfo(tz_name)
    now_utc = datetime.now(timezone.utc)
    acc_jobs = list(session.scalars(select(PostJob).where(PostJob.account_id == account_id)).all())
    return _count_account_activity(acc_jobs, tz, now_utc)


@router.get("")
def list_accounts(container: AppContainer = Depends(get_container)) -> list[dict]:
    tz = ZoneInfo(container.settings.app_timezone)
    now_utc = datetime.now(timezone.utc)

    with container.db.session_factory() as session:
        accounts = list(session.scalars(select(TikTokAccount).order_by(TikTokAccount.created_at.asc())).all())
        jobs = list(session.scalars(select(PostJob)).all())

    jobs_by_account: dict[str, list[PostJob]] = {}
    for job in jobs:
        jobs_by_account.setdefault(job.account_id, []).append(job)

    result = []
    for acc in accounts:
        today_count, pending_drafts = _count_account_activity(
            jobs_by_account.get(acc.id, []),
            tz,
            now_utc,
        )
        result.append(_serialize_account(acc, today_count, pending_drafts))
    return result


@router.patch("/{account_id}")
def update_account(
    account_id: str,
    body: AccountUpdate,
    container: AppContainer = Depends(get_container),
) -> dict:
    with container.db.session_factory() as session:
        acc = session.get(TikTokAccount, account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")

        if body.nickname is not None:
            acc.nickname = body.nickname.strip()
        if body.district_focus is not None:
            acc.district_focus = body.district_focus.strip()
        if body.publish_mode is not None:
            if body.publish_mode not in {m.value for m in PublishMode}:
                raise HTTPException(status_code=400, detail="publish_mode không hợp lệ.")
            acc.publish_mode = body.publish_mode
        if body.warmup_stage is not None:
            if body.warmup_stage not in {s.value for s in WarmupStage}:
                raise HTTPException(status_code=400, detail="warmup_stage không hợp lệ.")
            if acc.warmup_stage == WarmupStage.PAUSED.value and body.warmup_stage != WarmupStage.PAUSED.value:
                raise HTTPException(
                    status_code=400,
                    detail="Không thể bỏ trạng thái PAUSED qua PATCH; hãy gọi POST /api/accounts/{account_id}/resume để giữ lịch sử kiểm tra.",
                )
            acc.warmup_stage = body.warmup_stage
        if body.daily_post_cap is not None:
            acc.daily_post_cap = body.daily_post_cap
        elif body.warmup_stage == WarmupStage.WARMUP.value:
            acc.daily_post_cap = 1
        elif body.warmup_stage == WarmupStage.ESTABLISHED.value:
            acc.daily_post_cap = max(2, acc.daily_post_cap)
        if body.min_gap_minutes is not None:
            acc.min_gap_minutes = body.min_gap_minutes

        session.commit()
        session.refresh(acc)
        today_posts, pending_drafts_24h = _get_account_counters(
            session, acc.id, container.settings.app_timezone
        )
        return _serialize_account(acc, today_posts, pending_drafts_24h)


@router.post("/{account_id}/pause")
def pause_account(
    account_id: str,
    body: AccountPauseRequest,
    container: AppContainer = Depends(get_container),
) -> dict:
    with container.db.session_factory() as session:
        acc = session.get(TikTokAccount, account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")
        acc.warmup_stage = WarmupStage.PAUSED.value
        acc.paused_until = datetime.now(timezone.utc) + timedelta(hours=body.hours)
        acc.pause_reason = body.reason
        session.add(
            ChannelHealthLog(
                account_id=acc.id,
                event_type="MANUAL_PAUSE",
                severity="WARN",
                detail=f"Người dùng tạm dừng kênh {body.hours}h: {body.reason}",
            )
        )
        session.commit()
        session.refresh(acc)
        today_posts, pending_drafts_24h = _get_account_counters(
            session, acc.id, container.settings.app_timezone
        )
        return _serialize_account(acc, today_posts, pending_drafts_24h)


@router.post("/{account_id}/resume")
def resume_account(
    account_id: str,
    target_stage: str | None = None,
    container: AppContainer = Depends(get_container),
) -> dict:
    if target_stage is not None and target_stage not in {
        WarmupStage.WARMUP.value,
        WarmupStage.ESTABLISHED.value,
    }:
        raise HTTPException(
            status_code=400,
            detail="target_stage không hợp lệ (chỉ nhận WARMUP hoặc ESTABLISHED).",
        )
    with container.db.session_factory() as session:
        acc = session.get(TikTokAccount, account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")
        if target_stage is None:
            stage = (
                WarmupStage.WARMUP.value
                if acc.daily_post_cap <= 1
                else WarmupStage.ESTABLISHED.value
            )
        else:
            stage = target_stage
        acc.warmup_stage = stage
        if stage == WarmupStage.WARMUP.value:
            acc.daily_post_cap = 1
        else:
            acc.daily_post_cap = max(2, acc.daily_post_cap)
        acc.paused_until = None
        acc.pause_reason = ""
        acc.consecutive_failures = 0
        session.add(
            ChannelHealthLog(
                account_id=acc.id,
                event_type="MANUAL_RESUME",
                severity="INFO",
                detail=f"Người dùng kích hoạt lại kênh ở trạng thái {stage} ({acc.daily_post_cap} bài/ngày).",
            )
        )
        session.commit()
        session.refresh(acc)
        today_posts, pending_drafts_24h = _get_account_counters(
            session, acc.id, container.settings.app_timezone
        )
        return _serialize_account(acc, today_posts, pending_drafts_24h)


@router.get("/{account_id}/creator-info")
async def get_creator_info(
    account_id: str,
    force_refresh: bool = False,
    container: AppContainer = Depends(get_container),
) -> dict:
    """
    Query TikTok /v2/post/creator_info/query/ (5-min cache) to satisfy TikTok UX Guidelines:
    displays live creator avatar/nickname, dynamic privacy options, interaction flags, and max duration.
    """
    with container.db.session_factory() as session:
        acc = session.get(TikTokAccount, account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")

        is_sandbox = acc.open_id.startswith("sandbox_")
        is_local_web = acc.open_id.startswith("webstudio_")
        if is_sandbox or is_local_web:
            audited = container.settings.tiktok_direct_post_audited
            return {
                "creator_avatar_url": acc.avatar_url,
                "creator_username": acc.open_id,
                "creator_nickname": acc.nickname,
                "privacy_level_options": (
                    ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"]
                    if (audited or is_local_web)
                    else ["SELF_ONLY"]
                ),
                "comment_disabled": False,
                "duet_disabled": False,
                "stitch_disabled": False,
                "max_video_post_duration_sec": 600,
                "direct_post_audited": audited,
                "source": "local_web_preview" if is_local_web else "sandbox_preview",
            }

        now = datetime.now(timezone.utc)
        if not force_refresh and acc.creator_info_synced_at and acc.creator_info_json:
            synced = (
                acc.creator_info_synced_at.replace(tzinfo=timezone.utc)
                if acc.creator_info_synced_at.tzinfo is None
                else acc.creator_info_synced_at
            )
            if (now - synced) < timedelta(minutes=5):
                cached = json.loads(acc.creator_info_json)
                if cached:
                    cached["direct_post_audited"] = container.settings.tiktok_direct_post_audited
                    cached["source"] = "cache"
                    return cached

    try:
        access_token = await container.token_manager.get_valid_access_token(account_id)
        info = await container.tiktok_client.query_creator_info(access_token, account_id)
    except TikTokAPIError as exc:
        status_code = 400 if exc.is_auth_error else 502
        raise HTTPException(
            status_code=status_code,
            detail=f"Không thể lấy Creator Info từ TikTok ({exc.error_code}): {exc.error_message}",
        ) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Kênh chưa sẵn sàng truy vấn Creator Info: {exc}",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Lỗi kết nối tới TikTok API khi lấy Creator Info: {exc}",
        ) from exc
    info_dict = asdict(info)

    with container.db.session_factory() as session:
        acc = session.get(TikTokAccount, account_id)
        if acc:
            acc.creator_info_json = json.dumps(info_dict, ensure_ascii=False)
            acc.creator_info_synced_at = datetime.now(timezone.utc)
            if info.creator_nickname:
                acc.nickname = info.creator_nickname
            if info.creator_avatar_url:
                acc.avatar_url = info.creator_avatar_url
            session.commit()

    info_dict["direct_post_audited"] = container.settings.tiktok_direct_post_audited
    info_dict["source"] = "live_tiktok_api"
    return info_dict


@router.get("/{account_id}/health-logs")
def get_account_health_logs(
    account_id: str,
    limit: int = Query(30, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> list[dict]:
    with container.db.session_factory() as session:
        logs = list(
            session.scalars(
                select(ChannelHealthLog)
                .where(ChannelHealthLog.account_id == account_id)
                .order_by(desc(ChannelHealthLog.created_at))
                .limit(limit)
            ).all()
        )
    return [
        {
            "id": log.id,
            "event_type": log.event_type,
            "severity": log.severity,
            "detail": log.detail,
            "created_at": utc_iso(log.created_at),
        }
        for log in logs
    ]


@router.delete("/{account_id}")
def delete_account(
    account_id: str,
    container: AppContainer = Depends(get_container),
) -> dict:
    with container.db.session_factory() as session:
        acc = session.get(TikTokAccount, account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="Không tìm thấy kênh TikTok.")
        active_job = session.scalar(
            select(PostJob.id)
            .where(PostJob.account_id == account_id)
            .where(PostJob.status.in_([JobStatus.UPLOADING.value, JobStatus.POLLING.value]))
        )
        if active_job:
            raise HTTPException(
                status_code=409,
                detail="Không thể xóa kênh khi đang có job ở trạng thái UPLOADING hoặc POLLING.",
            )
        session.delete(acc)
        session.commit()
    return {"ok": True, "deleted_id": account_id}
