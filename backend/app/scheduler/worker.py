"""APScheduler background worker that executes due TikTok posting jobs safely."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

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
from app.notifications.notifier import Notifier
from app.scheduler.circuit_breaker import (
    evaluate_account_health,
    record_job_failure,
    record_job_success,
)
from app.scheduler.planner import ScheduledSlotInfo, plan_next_slot
from app.services.web_handoff import prepare_web_handoff_job_locked
from app.tiktok.adapter import PublishRequest, get_publisher_adapter
from app.tiktok.client import (
    AUTH_ERROR_CODES,
    SPAM_RISK_CODES,
    TikTokAPIError,
    TikTokContentPostingClient,
)
from app.tiktok.oauth import AccountTokenManager

logger = logging.getLogger(__name__)


class SchedulerWorker:
    """Polls due QUEUED PostJobs and executes them through the official TikTok Content Posting API."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        token_manager: AccountTokenManager,
        tiktok_client: TikTokContentPostingClient,
        notifier: Notifier,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._token_manager = token_manager
        self._tiktok_client = tiktok_client
        self._notifier = notifier
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._running_jobs: set[str] = set()

    def start(self) -> None:
        recovered = self.recover_stuck_jobs()
        if recovered:
            logger.warning("Recovered %d stuck job(s) during worker startup", recovered)
        if not self._scheduler.running:
            self._scheduler.add_job(
                self.poll_due_jobs,
                trigger="interval",
                seconds=self._settings.scheduler_poll_seconds,
                id="poll_due_tiktok_jobs",
                replace_existing=True,
                max_instances=1,
            )
            self._scheduler.start()
            logger.info("SchedulerWorker started (poll interval=%ss)", self._settings.scheduler_poll_seconds)

    def recover_stuck_jobs(self) -> int:
        """Recover or cleanly fail UPLOADING/POLLING jobs left behind by a crash or restart."""
        now = datetime.now(timezone.utc)
        recovered = 0
        with self._session_factory() as session:
            stuck_jobs = list(
                session.scalars(
                    select(PostJob).where(
                        PostJob.status.in_([JobStatus.UPLOADING.value, JobStatus.POLLING.value])
                    )
                ).all()
            )
            for job in stuck_jobs:
                if job.id in self._running_jobs:
                    continue
                if job.status == JobStatus.UPLOADING.value and not job.tiktok_publish_id:
                    account = session.get(TikTokAccount, job.account_id)
                    video = session.get(VideoAsset, job.video_asset_id)
                    room = session.get(Room, video.room_id) if video else None
                    if not account or not video or not room:
                        job.status = JobStatus.FAILED.value
                        job.error_code = "missing_reference"
                        job.error_message = "Thiếu dữ liệu account, video hoặc phòng khi khôi phục job."
                        self._log_event(session, job.id, "RECOVERY", "ERROR", job.error_message)
                    elif room.status != RoomStatus.AVAILABLE.value:
                        job.status = JobStatus.CANCELLED.value
                        job.error_code = "room_already_rented"
                        job.error_message = "Phòng đã đánh dấu Đã thuê trong lúc hệ thống khởi động lại; tự động hủy job."
                        self._log_event(session, job.id, "RECOVERY", "WARN", job.error_message)
                    elif video.qa_status == QAStatus.BLOCK.value:
                        job.status = JobStatus.FAILED.value
                        job.error_code = "video_qa_blocked"
                        job.error_message = "Video bị QA BLOCK; không thể khôi phục về hàng đợi."
                        self._log_event(session, job.id, "RECOVERY", "WARN", job.error_message)
                    elif not evaluate_account_health(account, now=now).allowed:
                        job.status = JobStatus.FAILED.value
                        job.error_code = "account_paused_on_recovery"
                        job.error_message = "Kênh đang bị tạm dừng khi khôi phục job bị kẹt ở UPLOADING."
                        self._log_event(session, job.id, "RECOVERY", "WARN", job.error_message)
                    else:
                        job.status = JobStatus.QUEUED.value
                        job.error_code = ""
                        job.error_message = ""
                        self._log_event(
                            session,
                            job.id,
                            "RECOVERY",
                            "INFO",
                            "Khôi phục job bị kẹt ở UPLOADING (chưa có publish_id) về hàng đợi QUEUED.",
                        )
                else:
                    job.status = JobStatus.FAILED.value
                    job.error_code = "interrupted_during_polling"
                    pub_note = f" (publish_id={job.tiktok_publish_id})" if job.tiktok_publish_id else ""
                    job.error_message = (
                        f"Tiến trình bị gián đoạn khi đang tải/kiểm tra trạng thái TikTok{pub_note}. "
                        "Hãy kiểm tra TikTok App trước khi bấm Retry."
                    )
                    self._log_event(session, job.id, "RECOVERY", "WARN", job.error_message)
                recovered += 1
            if recovered:
                session.commit()
        return recovered

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            logger.info("SchedulerWorker stopped")

    async def poll_due_jobs(self) -> int:
        now = datetime.now(timezone.utc)
        with self._session_factory() as session:
            stmt = (
                select(PostJob.id)
                .where(PostJob.status == JobStatus.QUEUED.value)
                .where(PostJob.scheduled_at <= now)
                .order_by(PostJob.scheduled_at.asc())
                .limit(5)
            )
            due_ids = list(session.scalars(stmt).all())

        executed = 0
        for job_id in due_ids:
            if job_id in self._running_jobs:
                continue
            await self.execute_job(job_id)
            executed += 1
        return executed

    async def execute_job(self, job_id: str) -> str:
        """Execute a single queued job end-to-end with room availability, circuit-breaker, and draft-cap checks."""
        if job_id in self._running_jobs:
            return "ALREADY_RUNNING"
        self._running_jobs.add(job_id)
        try:
            now = datetime.now(timezone.utc)
            with self._session_factory() as session:
                job = session.get(PostJob, job_id)
                if job is None:
                    return "NOT_FOUND"
                if job.status != JobStatus.QUEUED.value:
                    return job.status

                account = session.get(TikTokAccount, job.account_id)
                video = session.get(VideoAsset, job.video_asset_id)
                room = session.get(Room, video.room_id) if video else None
                if not account or not video or not room:
                    job.status = JobStatus.FAILED.value
                    job.error_code = "missing_reference"
                    job.error_message = "Thiếu dữ liệu account, video hoặc phòng."
                    session.commit()
                    return job.status

                # 1. Pre-publish room availability guard
                if room.status != RoomStatus.AVAILABLE.value:
                    job.status = JobStatus.CANCELLED.value
                    job.error_code = "room_already_rented"
                    job.error_message = "Phòng đã đánh dấu Đã thuê trước giờ đăng; hệ thống tự động hủy job."
                    self._log_event(session, job.id, "PREFLIGHT", "WARN", job.error_message)
                    session.commit()
                    return job.status

                # 1b. Pre-publish QA guard
                if video.qa_status == QAStatus.BLOCK.value:
                    job.status = JobStatus.FAILED.value
                    job.error_code = "video_qa_blocked"
                    job.error_message = "Video bị Anti-Spam Scorecard chặn (BLOCK); không thể thực thi."
                    self._log_event(session, job.id, "PREFLIGHT", "ERROR", job.error_message)
                    session.commit()
                    return job.status

                # 2. Circuit breaker check
                health = evaluate_account_health(account, now=now)
                if not health.allowed:
                    self._log_event(session, job.id, "CIRCUIT_BREAKER", "WARN", f"Bỏ qua tạm thời: {health.reason}")
                    session.commit()
                    return "PAUSED"

                is_web_handoff = job.publish_mode == PublishMode.WEB_STUDIO_HANDOFF.value
                web_video_asset_id = video.id

            # 2b. PC Web Studio Handoff (must run BEFORE sandbox_ and TikTok API, never trip Circuit Breaker)
            if is_web_handoff:
                try:
                    outcome = await asyncio.to_thread(
                        prepare_web_handoff_job_locked,
                        self._session_factory,
                        job_id,
                        web_video_asset_id,
                        self._settings,
                        now_utc=now,
                        auto_cancel_rented=True,
                    )
                    if outcome.ok:
                        if (
                            outcome.status == JobStatus.READY_FOR_WEB_STUDIO.value
                            and outcome.recommended_local_time_iso
                        ):
                            await self._notifier.notify_web_handoff_ready(
                                account_nickname=outcome.account_nickname,
                                room_code=outcome.room_code,
                                district=outcome.room_district,
                                recommended_local_time=outcome.recommended_local_time_iso,
                                caption_text=outcome.caption_text,
                                video_filename=outcome.video_filename,
                            )
                        return outcome.status

                    if outcome.status in {"PAUSED", JobStatus.CANCELLED.value, JobStatus.FAILED.value, "NOT_FOUND"}:
                        return outcome.status

                    # Due job could not fit 10d window or failed preparation: mark FAILED without tripping Circuit Breaker
                    with self._session_factory() as fail_session:
                        fail_job = fail_session.get(PostJob, job_id)
                        if fail_job is not None and fail_job.status == JobStatus.QUEUED.value:
                            fail_job.status = JobStatus.FAILED.value
                            fail_job.error_code = outcome.reason or "web_handoff_failed"
                            fail_job.error_message = (outcome.message or "Không thể chuẩn bị bàn giao TikTok Studio Web.")[:500]
                            self._log_event(
                                fail_session,
                                fail_job.id,
                                "WEB_HANDOFF_FAILED",
                                "ERROR",
                                fail_job.error_message,
                            )
                            fail_session.commit()
                    return JobStatus.FAILED.value
                except Exception as exc:
                    logger.exception("Unexpected local error preparing WEB_STUDIO_HANDOFF job %s", job_id)
                    with self._session_factory() as fail_session:
                        fail_job = fail_session.get(PostJob, job_id)
                        if fail_job is not None:
                            fail_job.status = JobStatus.FAILED.value
                            fail_job.error_code = "web_handoff_local_error"
                            fail_job.error_message = str(exc)[:500]
                            self._log_event(
                                fail_session,
                                fail_job.id,
                                "WEB_HANDOFF_FAILED",
                                "ERROR",
                                f"[web_handoff_local_error] {str(exc)[:300]}",
                            )
                            fail_session.commit()
                    return JobStatus.FAILED.value

            with self._session_factory() as session:
                job = session.get(PostJob, job_id)
                if job is None:
                    return "NOT_FOUND"
                if job.status != JobStatus.QUEUED.value:
                    return job.status
                account = session.get(TikTokAccount, job.account_id)
                video = session.get(VideoAsset, job.video_asset_id)
                room = session.get(Room, video.room_id) if video else None
                if not account or not video or not room:
                    return "NOT_FOUND"

                # 3. Inbox Draft pending cap check (< 5/24h TikTok rule)
                if job.publish_mode == PublishMode.INBOX_DRAFT.value:
                    since = now - timedelta(hours=24)
                    pending_drafts = session.scalars(
                        select(PostJob.id)
                        .where(PostJob.account_id == account.id)
                        .where(PostJob.status == JobStatus.INBOX_READY.value)
                        .where(PostJob.uploaded_at >= since)
                    ).all()
                    if len(pending_drafts) >= self._settings.max_pending_inbox_drafts_24h:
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
                        plan = plan_next_slot(
                            account_id=account.id,
                            warmup_stage=account.warmup_stage,
                            daily_post_cap=account.daily_post_cap,
                            min_gap_minutes=account.min_gap_minutes,
                            publish_mode=job.publish_mode,
                            existing_jobs=slot_infos,
                            pending_inbox_drafts_24h=len(pending_drafts),
                            max_pending_inbox_drafts_24h=self._settings.max_pending_inbox_drafts_24h,
                            multi_account_stagger_minutes=self._settings.multi_account_stagger_minutes,
                            tz_name=self._settings.app_timezone,
                            earliest_utc=now + timedelta(hours=2),
                        )
                        job.scheduled_at = plan.scheduled_at_utc
                        self._log_event(
                            session,
                            job.id,
                            "DRAFT_CAP_DEFER",
                            "WARN",
                            (
                                f"Đang có {len(pending_drafts)} bản nháp chưa xác nhận trong 24h; "
                                f"hoãn lịch sang khung giờ hợp lệ {plan.local_time_iso}."
                            ),
                        )
                        session.commit()
                        return "DEFERRED"

                # 3b. Sandbox accounts execute local simulation without OAuth tokens
                if account.open_id.startswith("sandbox_"):
                    done_at = datetime.now(timezone.utc)
                    job.uploaded_at = done_at
                    job.tiktok_publish_id = f"sandbox_{uuid.uuid4().hex[:12]}"
                    job.error_code = ""
                    job.error_message = ""
                    if job.publish_mode == PublishMode.INBOX_DRAFT.value:
                        job.status = JobStatus.INBOX_READY.value
                        msg = "Mô phỏng Sandbox: đã đẩy video vào Hộp thư Nháp (chưa gọi TikTok thật vì là kênh Sandbox)."
                    else:
                        job.status = JobStatus.PUBLISHED.value
                        job.published_at = done_at
                        room.last_posted_at = done_at
                        msg = "Mô phỏng Sandbox: đã hoàn tất Direct Post (chưa gọi TikTok thật vì là kênh Sandbox)."
                    record_job_success(session, account)
                    self._log_event(session, job.id, "SANDBOX_SIM", "INFO", msg)
                    account_nickname = account.nickname
                    room_code = room.room_code
                    room_district = room.district
                    caption_text = job.caption_text
                    publish_id = job.tiktok_publish_id
                    final_status = job.status
                    session.commit()
                    if final_status == JobStatus.INBOX_READY.value:
                        await self._notifier.notify_inbox_draft_ready(
                            account_nickname=account_nickname,
                            room_code=room_code,
                            district=room_district,
                            caption_text=caption_text,
                            publish_id=publish_id,
                        )
                    return final_status

                # Verify normalized video file exists
                video_path = Path(video.normalized_path or video.raw_path)
                if not video_path.exists():
                    job.status = JobStatus.FAILED.value
                    job.error_code = "video_file_missing"
                    job.error_message = f"Không tìm thấy file video tại {video_path}"
                    self._log_event(session, job.id, "PREFLIGHT", "ERROR", job.error_message)
                    session.commit()
                    return job.status

                # Lock into UPLOADING
                job.status = JobStatus.UPLOADING.value
                self._log_event(session, job.id, "UPLOAD_START", "INFO", f"Bắt đầu đẩy video ({job.publish_mode}).")
                session.commit()

                # Snapshot scalar values needed outside session
                account_id = account.id
                account_nickname = account.nickname
                room_code = room.room_code
                room_district = room.district
                publish_mode = job.publish_mode
                caption_text = job.caption_text
                duration_sec = video.duration_sec
                privacy_level = job.privacy_level
                disable_comment = job.disable_comment
                disable_duet = job.disable_duet
                disable_stitch = job.disable_stitch
                is_commercial = job.is_commercial_content
                brand_organic = job.brand_organic_toggle
                brand_content = job.brand_content_toggle

            # 4. Execute OAuth refresh + TikTok API chunk upload + poll
            access_token = await self._token_manager.get_valid_access_token(account_id)
            adapter = get_publisher_adapter(
                publish_mode=publish_mode,
                client=self._tiktok_client,
                direct_post_audited=self._settings.tiktok_direct_post_audited,
            )

            async def _on_polling(publish_id: str) -> None:
                with self._session_factory() as poll_session:
                    poll_job = poll_session.get(PostJob, job_id)
                    if poll_job is not None:
                        poll_job.status = JobStatus.POLLING.value
                        poll_job.tiktok_publish_id = publish_id
                        self._log_event(
                            poll_session,
                            poll_job.id,
                            "POLLING",
                            "INFO",
                            f"Đã tải xong video, đang kiểm tra trạng thái xử lý TikTok (publish_id={publish_id}).",
                        )
                        poll_session.commit()

            result = await adapter.publish(
                PublishRequest(
                    account_id=account_id,
                    access_token=access_token,
                    video_path=video_path,
                    duration_sec=duration_sec,
                    caption_text=caption_text,
                    privacy_level=privacy_level,
                    disable_comment=disable_comment,
                    disable_duet=disable_duet,
                    disable_stitch=disable_stitch,
                    is_commercial_content=is_commercial,
                    brand_organic_toggle=brand_organic,
                    brand_content_toggle=brand_content,
                ),
                on_polling=_on_polling,
            )

            # 5. Persist terminal outcome
            with self._session_factory() as session:
                job = session.get(PostJob, job_id)
                account = session.get(TikTokAccount, account_id)
                room = session.get(Room, job.video_asset.room_id) if job and job.video_asset else None
                if not job or not account:
                    return "NOT_FOUND"

                job.tiktok_publish_id = result.publish_id
                done_at = datetime.now(timezone.utc)

                if result.terminal_status == "SEND_TO_USER_INBOX":
                    job.status = JobStatus.INBOX_READY.value
                    job.uploaded_at = done_at
                    job.error_code = ""
                    job.error_message = ""
                    record_job_success(session, account)
                    self._log_event(
                        session,
                        job.id,
                        "INBOX_READY",
                        "INFO",
                        f"Video đã tới Hộp thư Nháp TikTok (publish_id={result.publish_id}).",
                    )
                    session.commit()
                    await self._notifier.notify_inbox_draft_ready(
                        account_nickname=account_nickname,
                        room_code=room_code,
                        district=room_district,
                        caption_text=caption_text,
                        publish_id=result.publish_id,
                    )
                    return job.status

                if result.terminal_status == "PUBLISH_COMPLETE":
                    job.status = JobStatus.PUBLISHED.value
                    job.uploaded_at = done_at
                    job.published_at = done_at
                    job.error_code = ""
                    job.error_message = ""
                    if room is not None:
                        room.last_posted_at = done_at
                    record_job_success(session, account)
                    self._log_event(
                        session,
                        job.id,
                        "PUBLISHED",
                        "INFO",
                        f"Đăng công khai thành công qua Direct Post (publish_id={result.publish_id}).",
                    )
                    session.commit()
                    await self._notifier.send_alert(
                        title="TikTok Direct Post Published",
                        message=f"Đã đăng thành công phòng {room_code} ({room_district}) lên kênh {account_nickname}.",
                        severity="INFO",
                    )
                    return job.status

                # FAILED or timed-out processing
                normalized_reason = (result.fail_reason or "").strip().lower()
                if result.terminal_status == "FAILED":
                    if (
                        normalized_reason in SPAM_RISK_CODES
                        or normalized_reason in AUTH_ERROR_CODES
                        or normalized_reason.startswith("spam_risk")
                    ):
                        fail_code = normalized_reason
                    else:
                        fail_code = "tiktok_publish_failed"
                else:
                    fail_code = "poll_timeout"
                fail_msg = result.fail_reason or f"Trạng thái cuối chưa hoàn tất: {result.terminal_status}"
                job.status = JobStatus.FAILED.value
                job.error_code = fail_code
                job.error_message = fail_msg
                tripped = record_job_failure(
                    session,
                    account,
                    error_code=fail_code,
                    error_message=fail_msg,
                    failure_threshold=self._settings.circuit_breaker_failure_threshold,
                    pause_hours=self._settings.circuit_breaker_pause_hours,
                    spam_pause_hours=self._settings.circuit_breaker_spam_pause_hours,
                )
                self._log_event(session, job.id, "FAILED", "ERROR", fail_msg)
                session.commit()
                if tripped:
                    await self._notifier.notify_circuit_breaker(account_nickname, fail_msg)
                return job.status

        except TikTokAPIError as exc:
            return await self._handle_exception(job_id, exc.error_code, exc.error_message)
        except Exception as exc:
            logger.exception("Unexpected error executing job %s", job_id)
            return await self._handle_exception(job_id, "unexpected_error", str(exc))
        finally:
            self._running_jobs.discard(job_id)

    async def _handle_exception(self, job_id: str, error_code: str, error_message: str) -> str:
        account_nickname = ""
        tripped = False
        with self._session_factory() as session:
            job = session.get(PostJob, job_id)
            if not job:
                return "NOT_FOUND"
            account = session.get(TikTokAccount, job.account_id)
            job.status = JobStatus.FAILED.value
            job.error_code = error_code
            job.error_message = error_message[:500]
            self._log_event(session, job.id, "ERROR", "ERROR", f"[{error_code}] {error_message[:300]}")
            if account:
                account_nickname = account.nickname
                tripped = record_job_failure(
                    session,
                    account,
                    error_code=error_code,
                    error_message=error_message,
                    failure_threshold=self._settings.circuit_breaker_failure_threshold,
                    pause_hours=self._settings.circuit_breaker_pause_hours,
                    spam_pause_hours=self._settings.circuit_breaker_spam_pause_hours,
                )
            session.commit()

        if tripped and account_nickname:
            await self._notifier.notify_circuit_breaker(account_nickname, f"[{error_code}] {error_message}")
        return JobStatus.FAILED.value

    @staticmethod
    def _log_event(session: Session, job_id: str, stage: str, level: str, message: str) -> None:
        session.add(PublishEvent(job_id=job_id, stage=stage, level=level, message=message))
