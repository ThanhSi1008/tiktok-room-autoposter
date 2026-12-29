"""Circuit breaker protecting TikTok accounts from repeated errors, rate-limit bursts, and spam flags."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.db.models import ChannelHealthLog, PostJob, TikTokAccount, WarmupStage
from app.tiktok.client import AUTH_ERROR_CODES, SPAM_RISK_CODES


@dataclass
class HealthCheckDecision:
    allowed: bool
    reason: str = ""


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def evaluate_account_health(account: TikTokAccount, now: datetime | None = None) -> HealthCheckDecision:
    current = now or datetime.now(timezone.utc)
    if account.warmup_stage == WarmupStage.PAUSED.value:
        if account.paused_until is not None and _as_utc(account.paused_until) <= current:
            # Cooldown expired; caller may resume or require manual review
            return HealthCheckDecision(
                allowed=False,
                reason=f"Kênh đang ở trạng thái PAUSED ({account.pause_reason or 'Circuit breaker'}). Hãy kiểm tra và bấm Resume thủ công.",
            )
        return HealthCheckDecision(
            allowed=False,
            reason=account.pause_reason or "Kênh đang bị tạm dừng.",
        )

    if account.paused_until is not None and _as_utc(account.paused_until) > current:
        return HealthCheckDecision(
            allowed=False,
            reason=f"Kênh đang tạm ngưng tới {_as_utc(account.paused_until).isoformat()} ({account.pause_reason}).",
        )
    return HealthCheckDecision(allowed=True)


def record_job_success(session: Session, account: TikTokAccount) -> None:
    account.consecutive_failures = 0
    session.add(
        ChannelHealthLog(
            account_id=account.id,
            event_type="PUBLISH_SUCCESS",
            severity="INFO",
            detail="Job thực thi thành công, reset bộ đếm lỗi liên tiếp về 0.",
        )
    )


def record_job_failure(
    session: Session,
    account: TikTokAccount,
    error_code: str,
    error_message: str,
    failure_threshold: int = 2,
    pause_hours: int = 24,
    spam_pause_hours: int = 48,
    now: datetime | None = None,
) -> bool:
    """
    Update failure counter and trip circuit breaker when spam/auth errors or consecutive threshold hit.
    Returns True if the circuit breaker tripped and paused the account.
    """
    current = now or datetime.now(timezone.utc)
    account.consecutive_failures += 1

    is_critical = (
        error_code in SPAM_RISK_CODES
        or error_code in AUTH_ERROR_CODES
        or error_code.startswith("spam_risk")
    )
    tripped = is_critical or account.consecutive_failures >= failure_threshold

    if tripped:
        hours = spam_pause_hours if is_critical else pause_hours
        account.warmup_stage = WarmupStage.PAUSED.value
        account.paused_until = current + timedelta(hours=hours)
        account.pause_reason = f"[{error_code}] {error_message[:240]}"
        session.add(
            ChannelHealthLog(
                account_id=account.id,
                event_type="CIRCUIT_BREAKER_TRIPPED",
                severity="CRITICAL",
                detail=f"Tự ngắt kênh {hours}h do lỗi '{error_code}' (fail liên tiếp={account.consecutive_failures}): {error_message[:240]}",
            )
        )
    else:
        session.add(
            ChannelHealthLog(
                account_id=account.id,
                event_type="PUBLISH_FAILURE",
                severity="WARN",
                detail=f"Lỗi lần {account.consecutive_failures}/{failure_threshold} [{error_code}]: {error_message[:240]}",
            )
        )
    return tripped


def flag_fyp_warning(
    session: Session,
    account: TikTokAccount,
    job: PostJob,
    reason: str,
    auto_pause_hours: int = 24,
    now: datetime | None = None,
) -> None:
    """Record user-reported 0-view / Not Eligible for FYP flag and optionally pause account for audit."""
    current = now or datetime.now(timezone.utc)
    job.fyp_warning_flagged = True
    if auto_pause_hours > 0:
        account.warmup_stage = WarmupStage.PAUSED.value
        account.paused_until = current + timedelta(hours=auto_pause_hours)
        account.pause_reason = f"FYP/0-view warning flagged: {reason[:200]}"
    session.add(
        ChannelHealthLog(
            account_id=account.id,
            event_type="FYP_WARNING_FLAGGED",
            severity="CRITICAL" if auto_pause_hours > 0 else "WARN",
            detail=f"Job {job.id} bị gắn cờ giảm phân phối/FYP: {reason}",
        )
    )
