"""Pydantic v2 request and response schemas for the REST API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class DemoAccountCreate(BaseModel):
    nickname: str = Field(..., min_length=2, max_length=80)
    district_focus: str = Field(default="Quận Bình Thạnh", max_length=120)
    publish_mode: str = Field(default="INBOX_DRAFT")
    warmup_stage: str = Field(default="WARMUP")
    is_local_web: bool = False

    @field_validator("nickname", mode="before")
    @classmethod
    def _strip_nickname(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class AccountUpdate(BaseModel):
    nickname: str | None = Field(default=None, min_length=1, max_length=128)
    district_focus: str | None = Field(default=None, max_length=128)
    publish_mode: str | None = None
    warmup_stage: str | None = None
    daily_post_cap: int | None = Field(default=None, ge=1, le=4)
    min_gap_minutes: int | None = Field(default=None, ge=180, le=2880)

    @field_validator("nickname", mode="before")
    @classmethod
    def _strip_nickname(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class AccountPauseRequest(BaseModel):
    hours: int = Field(default=24, ge=1, le=168)
    reason: str = Field(default="Tạm dừng thủ công để kiểm tra kênh.", max_length=240)


class RoomCreate(BaseModel):
    room_code: str = Field(..., min_length=1, max_length=64)
    title: str = Field(default="", max_length=200)
    district: str = Field(..., min_length=1, max_length=128)
    ward: str = Field(default="", max_length=128)
    room_type: str = Field(default="studio", max_length=64)
    price_vnd: int = Field(..., gt=0)
    area_m2: float = Field(default=25.0, gt=0, allow_inf_nan=False)
    amenities: list[str] = Field(default_factory=list)
    pros_text: str = Field(default="")
    cons_text: str = Field(default="")
    cooldown_days: int = Field(default=14, ge=1, le=90)

    @field_validator("room_code", "district", mode="before")
    @classmethod
    def _strip_required_strings(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class RoomUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    district: str | None = Field(default=None, min_length=1, max_length=128)
    ward: str | None = Field(default=None, max_length=128)
    room_type: str | None = Field(default=None, max_length=64)
    price_vnd: int | None = Field(default=None, gt=0)
    area_m2: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    amenities: list[str] | None = None
    pros_text: str | None = None
    cons_text: str | None = None
    status: str | None = None
    cooldown_days: int | None = Field(default=None, ge=1, le=90)

    @field_validator("district", mode="before")
    @classmethod
    def _strip_district(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class CaptionGenerateRequest(BaseModel):
    room_id: str
    account_id: str | None = None
    angle: str | None = None
    use_llm: bool = False


class CaptionLintRequest(BaseModel):
    caption: str
    account_id: str | None = None
    room_id: str | None = None
    expected_district: str = ""


class SlotPlanRequest(BaseModel):
    account_id: str
    publish_mode: str | None = None


class PostJobCreate(BaseModel):
    account_id: str
    video_asset_id: str
    caption_text: str = Field(..., min_length=1)
    hashtags: list[str] = Field(default_factory=list)
    review_angle: str = Field(default="HONEST_PROS_CONS")
    publish_mode: str | None = None
    privacy_level: str = Field(default="")
    disable_comment: bool = False
    disable_duet: bool = False
    disable_stitch: bool = False
    is_commercial_content: bool = False
    brand_organic_toggle: bool = False
    brand_content_toggle: bool = False
    music_consent_accepted: bool = False
    scheduled_at: datetime | None = None
    prepare_immediately: bool = False

    @model_validator(mode="after")
    def validate_commercial_disclosure(self) -> "PostJobCreate":
        if self.is_commercial_content and not (self.brand_organic_toggle or self.brand_content_toggle):
            raise ValueError(
                "Khi bật Nội dung thương mại (is_commercial_content=true), "
                "phải chọn ít nhất Your Brand hoặc Branded Content."
            )
        if not self.is_commercial_content and (self.brand_organic_toggle or self.brand_content_toggle):
            raise ValueError(
                "Không được bật brand_organic_toggle hoặc brand_content_toggle khi is_commercial_content=false."
            )
        return self


class JobFypWarningRequest(BaseModel):
    reason: str = Field(default="Video bị 0-50 view hoặc báo Không đủ điều kiện FYP", max_length=240)
    auto_pause_hours: int = Field(default=24, ge=0, le=168)


class JobMetricsUpdate(BaseModel):
    views_24h: int = Field(..., ge=0)


class WebHandoffPrepareRequest(BaseModel):
    account_id: str | None = None
    job_ids: list[str] | None = None
    horizon_days: int = Field(default=7, ge=1, le=10)


class WebHandoffConfirmRequest(BaseModel):
    outcome: Literal["SCHEDULED_ON_WEB", "PUBLISHED", "RETURN_TO_QUEUE"]
    web_scheduled_at: datetime | None = None
    note: str = Field(default="", max_length=500)


class GenericMessage(BaseModel):
    ok: bool = True
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
