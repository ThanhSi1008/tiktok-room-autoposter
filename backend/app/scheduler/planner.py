"""Human-like cadence slot planner (warmup quotas, min gap, prime windows, jitter, multi-account stagger)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from app.db.models import PublishMode, WarmupStage

# Prime Vietnamese renter browsing windows (start_h, start_m, end_h, end_m) in ICT
ESTABLISHED_PRIME_WINDOWS = (
    (11, 15, 12, 45),
    (17, 30, 19, 30),
    (20, 15, 22, 0),
)
WARMUP_PRIME_WINDOWS = (
    (18, 0, 21, 0),
)

SAFE_DAYTIME_START_HOUR = 7
SAFE_DAYTIME_END_HOUR = 22
SAFE_DAYTIME_END_MINUTE = 45
HARD_DAILY_CAP_CEILING = 4


@dataclass
class ScheduledSlotInfo:
    account_id: str
    scheduled_at: datetime
    status: str
    uploaded_at: datetime | None = None
    published_at: datetime | None = None
    recommended_web_scheduled_at: datetime | None = None
    web_scheduled_at: datetime | None = None


@dataclass
class SlotPlanResult:
    scheduled_at_utc: datetime
    local_time_iso: str
    rationale: str
    warnings: list[str] = field(default_factory=list)


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _effective_slot_time(job: ScheduledSlotInfo) -> datetime:
    if job.status in {"INBOX_READY", "PUBLISHED"}:
        return _as_utc(job.published_at or job.uploaded_at or job.scheduled_at)
    if job.status == "SCHEDULED_ON_WEB":
        return _as_utc(job.web_scheduled_at or job.scheduled_at)
    if job.status == "READY_FOR_WEB_STUDIO":
        return _as_utc(job.recommended_web_scheduled_at or job.scheduled_at)
    return _as_utc(job.scheduled_at)


def plan_next_slot(
    account_id: str,
    warmup_stage: str,
    daily_post_cap: int,
    min_gap_minutes: int,
    publish_mode: str,
    existing_jobs: Iterable[ScheduledSlotInfo],
    pending_inbox_drafts_24h: int = 0,
    max_pending_inbox_drafts_24h: int = 4,
    multi_account_stagger_minutes: int = 30,
    tz_name: str = "Asia/Ho_Chi_Minh",
    earliest_utc: datetime | None = None,
    max_search_days: int = 21,
    rng: secrets.SystemRandom | None = None,
) -> SlotPlanResult:
    """
    Find the next natural, anti-spam posting timestamp for an account.
    Guarantees:
      - Daily cap respected (1/day during WARMUP, clamped <= 4/day when ESTABLISHED)
      - Minimum inter-post spacing on the same account (>= 20h warmup, >= max(180m, min_gap) established)
      - Randomized jitter inside prime Vietnamese renter hours (never 00:00-07:00)
      - Multi-account staggering (>= 30m away from other channels' jobs)
      - Inbox Draft safety cap (< 5 drafts per 24h)
    """
    random_gen = rng or secrets.SystemRandom()
    tz = ZoneInfo(tz_name)
    now_utc = _as_utc(earliest_utc or datetime.now(timezone.utc))
    warnings: list[str] = []

    is_warmup = warmup_stage == WarmupStage.WARMUP.value
    effective_cap = 1 if is_warmup else max(1, min(daily_post_cap, HARD_DAILY_CAP_CEILING))
    effective_min_gap = max(1200, min_gap_minutes) if is_warmup else max(180, min_gap_minutes)
    windows = WARMUP_PRIME_WINDOWS if is_warmup else ESTABLISHED_PRIME_WINDOWS

    # Protect TikTok's 5 pending inbox drafts / 24h ceiling (INBOX_DRAFT only)
    # and enforce >=20m lead buffer for TikTok Studio Web scheduling
    min_start_utc = now_utc + timedelta(minutes=5)
    if publish_mode == PublishMode.WEB_STUDIO_HANDOFF.value:
        min_start_utc = max(min_start_utc, now_utc + timedelta(minutes=20))
    if publish_mode == PublishMode.INBOX_DRAFT.value and pending_inbox_drafts_24h >= max_pending_inbox_drafts_24h:
        min_start_utc = max(min_start_utc, now_utc + timedelta(hours=24))
        warnings.append(
            f"Đã có {pending_inbox_drafts_24h} bản nháp chờ trong 24h (ngưỡng an toàn {max_pending_inbox_drafts_24h}); "
            "lịch được đẩy sang sau 24 giờ để tránh chạm giới hạn 5 draft/24h của TikTok."
        )

    active_statuses = {
        "QUEUED",
        "UPLOADING",
        "POLLING",
        "INBOX_READY",
        "READY_FOR_WEB_STUDIO",
        "SCHEDULED_ON_WEB",
        "PUBLISHED",
    }
    relevant_jobs = [j for j in existing_jobs if j.status in active_statuses]
    same_account_times = [_effective_slot_time(j) for j in relevant_jobs if j.account_id == account_id]
    other_account_times = [_effective_slot_time(j) for j in relevant_jobs if j.account_id != account_id]

    start_local = min_start_utc.astimezone(tz)

    for day_offset in range(max_search_days):
        candidate_date = (start_local + timedelta(days=day_offset)).date()

        # Check daily post count on that local calendar date
        day_count = sum(1 for ts in same_account_times if ts.astimezone(tz).date() == candidate_date)
        if day_count >= effective_cap:
            continue

        for sh, sm, eh, em in windows:
            win_start = datetime(candidate_date.year, candidate_date.month, candidate_date.day, sh, sm, tzinfo=tz)
            win_end = datetime(candidate_date.year, candidate_date.month, candidate_date.day, eh, em, tzinfo=tz)
            win_span_minutes = max(1, int((win_end - win_start).total_seconds() // 60))

            # Try multiple random jittered draws inside this prime window
            for _ in range(18):
                offset_min = random_gen.randint(0, win_span_minutes)
                jitter_sec = random_gen.randint(0, 59)
                cand_local = win_start + timedelta(minutes=offset_min, seconds=jitter_sec)

                # Guard safe daytime hours
                if cand_local.hour < SAFE_DAYTIME_START_HOUR or (
                    cand_local.hour > SAFE_DAYTIME_END_HOUR
                    or (cand_local.hour == SAFE_DAYTIME_END_HOUR and cand_local.minute > SAFE_DAYTIME_END_MINUTE)
                ):
                    continue

                cand_utc = cand_local.astimezone(timezone.utc)
                if cand_utc < min_start_utc:
                    continue

                # Check same-account minimum gap
                if any(
                    abs((cand_utc - prev).total_seconds()) < effective_min_gap * 60
                    for prev in same_account_times
                ):
                    continue

                # Check cross-account stagger window
                if any(
                    abs((cand_utc - other).total_seconds()) < multi_account_stagger_minutes * 60
                    for other in other_account_times
                ):
                    continue

                if publish_mode == PublishMode.WEB_STUDIO_HANDOFF.value and cand_utc > now_utc + timedelta(days=10):
                    warnings.append(
                        "Khung giờ trống gần nhất vượt quá giới hạn +10 ngày của TikTok Studio Web (Everyone). "
                        "Hãy giữ job ở trạng thái QUEUED và chuẩn bị bàn giao khi gần đến ngày đăng."
                    )

                stage_note = "chế độ Warmup (1 bài/ngày)" if is_warmup else f"kênh ổn định ({effective_cap} bài/ngày)"
                rationale = (
                    f"Xếp vào khung giờ vàng {sh:02d}:{sm:02d}–{eh:02d}:{em:02d} ({tz_name}) "
                    f"với jitter ngẫu nhiên ({stage_note}, giãn cách tối thiểu {effective_min_gap} phút)."
                )
                return SlotPlanResult(
                    scheduled_at_utc=cand_utc,
                    local_time_iso=cand_local.isoformat(),
                    rationale=rationale,
                    warnings=warnings,
                )

    raise RuntimeError(
        f"Không tìm được khung giờ trống hợp lệ trong {max_search_days} ngày tới; hãy kiểm tra lại hàng đợi."
    )
