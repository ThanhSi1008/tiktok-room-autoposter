"""SQLAlchemy ORM models for TikTok accounts, rental rooms, video assets, jobs, and health tracking."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None) -> str | None:
    """Serialize SQLite-stored UTC datetimes with an explicit +00:00 offset so browsers parse UTC accurately."""
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat()


def new_uuid() -> str:
    return str(uuid.uuid4())


class PublishMode(str, Enum):
    INBOX_DRAFT = "INBOX_DRAFT"
    DIRECT_POST = "DIRECT_POST"
    WEB_STUDIO_HANDOFF = "WEB_STUDIO_HANDOFF"


class WarmupStage(str, Enum):
    WARMUP = "WARMUP"
    ESTABLISHED = "ESTABLISHED"
    PAUSED = "PAUSED"


class RoomStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    RENTED = "RENTED"


class QAStatus(str, Enum):
    PENDING = "PENDING"
    PASS = "PASS"
    WARN = "WARN"
    BLOCK = "BLOCK"


class JobStatus(str, Enum):
    DRAFT = "DRAFT"
    QUEUED = "QUEUED"
    UPLOADING = "UPLOADING"
    POLLING = "POLLING"
    INBOX_READY = "INBOX_READY"
    READY_FOR_WEB_STUDIO = "READY_FOR_WEB_STUDIO"
    SCHEDULED_ON_WEB = "SCHEDULED_ON_WEB"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class TikTokAccount(Base):
    __tablename__ = "tiktok_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    open_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    nickname: Mapped[str] = mapped_column(String(128), nullable=False)
    avatar_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    district_focus: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    publish_mode: Mapped[str] = mapped_column(
        String(32), default=PublishMode.INBOX_DRAFT.value, nullable=False
    )
    warmup_stage: Mapped[str] = mapped_column(
        String(32), default=WarmupStage.WARMUP.value, nullable=False
    )
    warmup_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    daily_post_cap: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    min_gap_minutes: Mapped[int] = mapped_column(Integer, default=210, nullable=False)

    # Encrypted OAuth tokens
    encrypted_access_token: Mapped[str] = mapped_column(Text, default="", nullable=False)
    encrypted_refresh_token: Mapped[str] = mapped_column(Text, default="", nullable=False)
    token_scope: Mapped[str] = mapped_column(Text, default="", nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Cached creator_info snapshot
    creator_info_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    creator_info_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Circuit breaker state
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pause_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    jobs: Mapped[list["PostJob"]] = relationship(back_populates="account", cascade="all, delete-orphan")
    health_logs: Mapped[list["ChannelHealthLog"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    room_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    district: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    ward: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    room_type: Mapped[str] = mapped_column(String(64), default="studio", nullable=False)
    price_vnd: Mapped[int] = mapped_column(Integer, nullable=False)
    area_m2: Mapped[float] = mapped_column(Float, default=25.0, nullable=False)
    amenities_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    pros_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cons_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default=RoomStatus.AVAILABLE.value, nullable=False)
    last_posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    videos: Mapped[list["VideoAsset"]] = relationship(back_populates="room", cascade="all, delete-orphan")


class VideoAsset(Base):
    __tablename__ = "video_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    room_id: Mapped[str] = mapped_column(String(36), ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False, index=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_path: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_path: Mapped[str] = mapped_column(Text, default="", nullable=False)
    thumbnail_path: Mapped[str] = mapped_column(Text, default="", nullable=False)

    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    keyframe_dhashes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fps: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    avg_motion_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    static_pair_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    ocr_findings_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    qa_status: Mapped[str] = mapped_column(String(16), default=QAStatus.PENDING.value, nullable=False)
    qa_report_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    room: Mapped["Room"] = relationship(back_populates="videos")
    jobs: Mapped[list["PostJob"]] = relationship(back_populates="video_asset", cascade="all, delete-orphan")


class PostJob(Base):
    __tablename__ = "post_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tiktok_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    video_asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("video_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    caption_text: Mapped[str] = mapped_column(Text, nullable=False)
    hashtags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    review_angle: Mapped[str] = mapped_column(String(64), default="HONEST_PROS_CONS", nullable=False)

    # TikTok UX-compliant posting options
    publish_mode: Mapped[str] = mapped_column(
        String(32), default=PublishMode.INBOX_DRAFT.value, nullable=False, index=True
    )
    privacy_level: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    disable_comment: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    disable_duet: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    disable_stitch: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_commercial_content: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    brand_organic_toggle: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    brand_content_toggle: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    music_consent_accepted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), default=JobStatus.QUEUED.value, nullable=False, index=True)
    tiktok_publish_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    error_code: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)

    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handoff_prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recommended_web_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    web_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handoff_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    views_24h: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fyp_warning_flagged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    account: Mapped["TikTokAccount"] = relationship(back_populates="jobs")
    video_asset: Mapped["VideoAsset"] = relationship(back_populates="jobs")
    events: Mapped[list["PublishEvent"]] = relationship(back_populates="job", cascade="all, delete-orphan")


class PublishEvent(Base):
    __tablename__ = "publish_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("post_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(16), default="INFO", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped["PostJob"] = relationship(back_populates="events")


class ChannelHealthLog(Base):
    __tablename__ = "channel_health_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tiktok_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="INFO", nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    account: Mapped["TikTokAccount"] = relationship(back_populates="health_logs")
