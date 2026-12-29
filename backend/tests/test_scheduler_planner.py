"""Tests for human-like cadence slot planner (warmup, spacing, prime windows, multi-account stagger, draft cap)."""

import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db.models import PublishMode, WarmupStage
from app.scheduler.planner import ScheduledSlotInfo, plan_next_slot


def test_warmup_enforces_one_post_per_day_and_prime_evening_window() -> None:
    tz = ZoneInfo("Asia/Ho_Chi_Minh")
    base = datetime(2026, 5, 10, 9, 0, tzinfo=tz).astimezone(timezone.utc)
    rng = random.Random(42)

    slot1 = plan_next_slot(
        account_id="acc-1",
        warmup_stage=WarmupStage.WARMUP.value,
        daily_post_cap=3,  # Warmup must override down to 1/day
        min_gap_minutes=210,
        publish_mode=PublishMode.INBOX_DRAFT.value,
        existing_jobs=[],
        earliest_utc=base,
        rng=rng,  # type: ignore[arg-type]
    )
    local1 = slot1.scheduled_at_utc.astimezone(tz)
    assert 18 <= local1.hour <= 21

    # Second slot on same warmup account must land on next calendar day (>= 20h later)
    slot2 = plan_next_slot(
        account_id="acc-1",
        warmup_stage=WarmupStage.WARMUP.value,
        daily_post_cap=3,
        min_gap_minutes=210,
        publish_mode=PublishMode.INBOX_DRAFT.value,
        existing_jobs=[ScheduledSlotInfo("acc-1", slot1.scheduled_at_utc, "QUEUED")],
        earliest_utc=base,
        rng=rng,  # type: ignore[arg-type]
    )
    local2 = slot2.scheduled_at_utc.astimezone(tz)
    assert local2.date() > local1.date()
    assert (slot2.scheduled_at_utc - slot1.scheduled_at_utc) >= timedelta(minutes=1200)


def test_established_spacing_and_multi_account_stagger() -> None:
    tz = ZoneInfo("Asia/Ho_Chi_Minh")
    base = datetime(2026, 5, 10, 8, 0, tzinfo=tz).astimezone(timezone.utc)
    rng = random.Random(7)

    # Existing post on acc-1 at 12:00 ICT, and another channel acc-2 at 18:00 ICT
    job_acc1 = ScheduledSlotInfo(
        "acc-1", datetime(2026, 5, 10, 12, 0, tzinfo=tz).astimezone(timezone.utc), "QUEUED"
    )
    job_acc2 = ScheduledSlotInfo(
        "acc-2", datetime(2026, 5, 10, 18, 0, tzinfo=tz).astimezone(timezone.utc), "QUEUED"
    )

    slot = plan_next_slot(
        account_id="acc-1",
        warmup_stage=WarmupStage.ESTABLISHED.value,
        daily_post_cap=2,
        min_gap_minutes=210,
        publish_mode=PublishMode.DIRECT_POST.value,
        existing_jobs=[job_acc1, job_acc2],
        multi_account_stagger_minutes=30,
        earliest_utc=base,
        rng=rng,  # type: ignore[arg-type]
    )
    # Respects >= 210 min from acc-1 and >= 30 min from acc-2
    assert abs((slot.scheduled_at_utc - job_acc1.scheduled_at).total_seconds()) >= 210 * 60
    assert abs((slot.scheduled_at_utc - job_acc2.scheduled_at).total_seconds()) >= 30 * 60
    # Never schedules in overnight window (00:00 - 07:00 ICT)
    assert 7 <= slot.scheduled_at_utc.astimezone(tz).hour <= 22


def test_inbox_draft_cap_defers_past_24h_with_warning() -> None:
    base = datetime(2026, 5, 10, 3, 0, tzinfo=timezone.utc)
    slot = plan_next_slot(
        account_id="acc-1",
        warmup_stage=WarmupStage.ESTABLISHED.value,
        daily_post_cap=2,
        min_gap_minutes=210,
        publish_mode=PublishMode.INBOX_DRAFT.value,
        existing_jobs=[],
        pending_inbox_drafts_24h=4,
        max_pending_inbox_drafts_24h=4,
        earliest_utc=base,
        rng=random.Random(1),  # type: ignore[arg-type]
    )
    assert slot.scheduled_at_utc >= base + timedelta(hours=24)
    assert len(slot.warnings) == 1


def test_planner_uses_actual_execution_time_after_run_now_and_avoids_overnight() -> None:
    tz = ZoneInfo("Asia/Ho_Chi_Minh")
    # Suppose a job was originally scheduled for May 12, but user clicked run-now on May 10 at 12:00 ICT
    may10_1200_utc = datetime(2026, 5, 10, 12, 0, tzinfo=tz).astimezone(timezone.utc)
    may12_1800_utc = datetime(2026, 5, 12, 18, 0, tzinfo=tz).astimezone(timezone.utc)
    executed_early = ScheduledSlotInfo(
        account_id="acc-1",
        scheduled_at=may12_1800_utc,
        status="INBOX_READY",
        uploaded_at=may10_1200_utc,
    )

    # For WARMUP (1/day), planning starting May 10 08:00 ICT must NOT schedule on May 10 (already uploaded May 10!)
    slot_warmup = plan_next_slot(
        account_id="acc-1",
        warmup_stage=WarmupStage.WARMUP.value,
        daily_post_cap=1,
        min_gap_minutes=210,
        publish_mode=PublishMode.INBOX_DRAFT.value,
        existing_jobs=[executed_early],
        earliest_utc=datetime(2026, 5, 10, 8, 0, tzinfo=tz).astimezone(timezone.utc),
        rng=random.Random(3),  # type: ignore[arg-type]
    )
    assert slot_warmup.scheduled_at_utc.astimezone(tz).date() > may10_1200_utc.astimezone(tz).date()

    # Overnight earliest_utc (01:30 ICT) must still land in daytime hours (07:00..22:45 ICT)
    overnight_base = datetime(2026, 5, 11, 1, 30, tzinfo=tz).astimezone(timezone.utc)
    slot_day = plan_next_slot(
        account_id="acc-2",
        warmup_stage=WarmupStage.ESTABLISHED.value,
        daily_post_cap=10,  # clamped <= 4
        min_gap_minutes=180,
        publish_mode=PublishMode.DIRECT_POST.value,
        existing_jobs=[],
        earliest_utc=overnight_base,
        rng=random.Random(5),  # type: ignore[arg-type]
    )
    local_hour = slot_day.scheduled_at_utc.astimezone(tz).hour
    assert 7 <= local_hour <= 22
