"""Pluggable publisher adapters (TikTok Inbox Draft, TikTok Direct Post, and future Partner API)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from app.db.models import PublishMode
from app.tiktok.chunking import build_chunk_plan
from app.tiktok.client import TikTokAPIError, TikTokContentPostingClient

OnPollingCallback = Callable[[str], Awaitable[None]]


@dataclass
class PublishRequest:
    account_id: str
    access_token: str
    video_path: Path
    duration_sec: float
    caption_text: str
    privacy_level: str
    disable_comment: bool = False
    disable_duet: bool = False
    disable_stitch: bool = False
    is_commercial_content: bool = False
    brand_organic_toggle: bool = False
    brand_content_toggle: bool = False


@dataclass
class PublishResult:
    publish_id: str
    terminal_status: str  # "SEND_TO_USER_INBOX" | "PUBLISH_COMPLETE" | "FAILED" | "PROCESSING_UPLOAD"
    fail_reason: str = ""
    public_post_ids: list[int] | None = None


class PublisherAdapter(ABC):
    @abstractmethod
    async def publish(
        self,
        request: PublishRequest,
        on_polling: OnPollingCallback | None = None,
    ) -> PublishResult:
        """Upload media and poll until terminal publish state."""


class TikTokInboxAdapter(PublisherAdapter):
    """Mode A: Uploads video directly to creator's TikTok App Inbox as a draft (works on Public accounts pre-audit)."""

    def __init__(self, client: TikTokContentPostingClient) -> None:
        self._client = client

    async def publish(
        self,
        request: PublishRequest,
        on_polling: OnPollingCallback | None = None,
    ) -> PublishResult:
        video_size = request.video_path.stat().st_size
        chunk_plan = build_chunk_plan(video_size)

        init_resp = await self._client.init_inbox_video_upload(
            access_token=request.access_token,
            account_id=request.account_id,
            chunk_plan=chunk_plan,
        )
        await self._client.upload_video_chunks(
            upload_url=init_resp.upload_url,
            video_path=request.video_path,
            chunk_plan=chunk_plan,
            initiated_monotonic=init_resp.initiated_monotonic,
        )
        if on_polling is not None:
            await on_polling(init_resp.publish_id)
        final = await self._client.poll_until_terminal(
            access_token=request.access_token,
            account_id=request.account_id,
            publish_id=init_resp.publish_id,
        )
        return PublishResult(
            publish_id=init_resp.publish_id,
            terminal_status=final.status,
            fail_reason=final.fail_reason,
            public_post_ids=final.publicaly_available_post_id,
        )


class TikTokDirectPostAdapter(PublisherAdapter):
    """Mode B: Full Direct Post via TikTok video.publish scope (enforces creator_info pre-flight & audit safety)."""

    def __init__(self, client: TikTokContentPostingClient, direct_post_audited: bool = False) -> None:
        self._client = client
        self._audited = direct_post_audited

    async def publish(
        self,
        request: PublishRequest,
        on_polling: OnPollingCallback | None = None,
    ) -> PublishResult:
        privacy = request.privacy_level
        if not privacy:
            raise TikTokAPIError("missing_privacy_level", "User must explicitly select privacy_level.")
        if request.is_commercial_content and not (request.brand_organic_toggle or request.brand_content_toggle):
            raise TikTokAPIError(
                "invalid_commercial_content",
                "Commercial content disclosure requires at least one of brand_organic_toggle or brand_content_toggle.",
            )
        if not request.is_commercial_content and (request.brand_organic_toggle or request.brand_content_toggle):
            raise TikTokAPIError(
                "invalid_commercial_content",
                "Brand toggles cannot be enabled when is_commercial_content is false.",
            )
        if request.brand_content_toggle and privacy == "SELF_ONLY":
            raise TikTokAPIError(
                "brand_content_privacy_conflict",
                "Branded content (paid partnership) cannot use SELF_ONLY privacy level.",
            )
        if not self._audited and privacy != "SELF_ONLY":
            raise TikTokAPIError(
                "unaudited_app_privacy_blocked",
                "Unaudited TikTok app can only Direct Post with SELF_ONLY. Enable TIKTOK_DIRECT_POST_AUDITED=true after TikTok approves audit, or switch account to INBOX_DRAFT mode.",
            )

        creator_info = await self._client.query_creator_info(
            access_token=request.access_token,
            account_id=request.account_id,
        )
        if request.duration_sec > creator_info.max_video_post_duration_sec:
            raise TikTokAPIError(
                "video_duration_exceeds_limit",
                f"Video duration {request.duration_sec}s exceeds creator max {creator_info.max_video_post_duration_sec}s.",
            )
        if creator_info.privacy_level_options and privacy not in creator_info.privacy_level_options:
            raise TikTokAPIError(
                "invalid_privacy_level",
                f"Privacy level '{privacy}' is not allowed by creator account ({creator_info.privacy_level_options}).",
            )

        post_info: dict = {
            "title": request.caption_text[:2200],
            "privacy_level": privacy,
            "disable_comment": request.disable_comment or creator_info.comment_disabled,
            "disable_duet": request.disable_duet or creator_info.duet_disabled,
            "disable_stitch": request.disable_stitch or creator_info.stitch_disabled,
        }
        if request.is_commercial_content:
            post_info["brand_organic_toggle"] = request.brand_organic_toggle
            post_info["brand_content_toggle"] = request.brand_content_toggle

        video_size = request.video_path.stat().st_size
        chunk_plan = build_chunk_plan(video_size)

        init_resp = await self._client.init_direct_video_post(
            access_token=request.access_token,
            account_id=request.account_id,
            chunk_plan=chunk_plan,
            post_info=post_info,
        )
        await self._client.upload_video_chunks(
            upload_url=init_resp.upload_url,
            video_path=request.video_path,
            chunk_plan=chunk_plan,
            initiated_monotonic=init_resp.initiated_monotonic,
        )
        if on_polling is not None:
            await on_polling(init_resp.publish_id)
        final = await self._client.poll_until_terminal(
            access_token=request.access_token,
            account_id=request.account_id,
            publish_id=init_resp.publish_id,
        )
        return PublishResult(
            publish_id=init_resp.publish_id,
            terminal_status=final.status,
            fail_reason=final.fail_reason,
            public_post_ids=final.publicaly_available_post_id,
        )


def get_publisher_adapter(
    publish_mode: str,
    client: TikTokContentPostingClient,
    direct_post_audited: bool = False,
) -> PublisherAdapter:
    if publish_mode == PublishMode.DIRECT_POST.value:
        return TikTokDirectPostAdapter(client, direct_post_audited=direct_post_audited)
    return TikTokInboxAdapter(client)
