"""TikTok Content Posting API v2 HTTP client with rate limiting, chunked upload, and status polling."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.tiktok.chunking import ChunkPlan

SPAM_RISK_CODES = frozenset(
    {
        "spam_risk_too_many_posts",
        "spam_risk_user_banned_from_posting",
        "spam_risk_too_many_pending_share",
        "reached_active_user_cap",
        "unaudited_client_can_only_post_to_private_accounts",
    }
)
AUTH_ERROR_CODES = frozenset({"access_token_invalid", "scope_not_authorized", "invalid_grant"})
RATE_LIMIT_CODES = frozenset({"rate_limit_exceeded"})
IDEMPOTENT_POST_PATHS = frozenset({"/v2/post/creator_info/query/", "/v2/post/publish/status/fetch/"})


class TikTokAPIError(RuntimeError):
    """Structured error returned by TikTok Content Posting API v2."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(f"[{code}] {message}")
        self.error_code = code
        self.error_message = message
        self.status_code = status_code

    @property
    def is_spam_risk(self) -> bool:
        return self.error_code in SPAM_RISK_CODES

    @property
    def is_auth_error(self) -> bool:
        return self.error_code in AUTH_ERROR_CODES or self.status_code == 401

    @property
    def is_rate_limit(self) -> bool:
        return self.error_code in RATE_LIMIT_CODES or self.status_code == 429


class SlidingWindowRateLimiter:
    """Per-(account_id, bucket) sliding window limiter keeping safely under TikTok's official per-minute caps."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    async def acquire(self, account_id: str, bucket: str, max_per_minute: int) -> None:
        key = (account_id, bucket)
        while True:
            now = time.monotonic()
            window = self._hits[key]
            while window and (now - window[0]) >= 60.0:
                window.popleft()
            if len(window) < max_per_minute:
                window.append(now)
                return
            sleep_for = max(0.25, 60.0 - (now - window[0]) + 0.1)
            await asyncio.sleep(sleep_for)


@dataclass
class CreatorInfo:
    creator_avatar_url: str
    creator_username: str
    creator_nickname: str
    privacy_level_options: list[str]
    comment_disabled: bool
    duet_disabled: bool
    stitch_disabled: bool
    max_video_post_duration_sec: int


@dataclass
class InitUploadResponse:
    publish_id: str
    upload_url: str
    initiated_monotonic: float


@dataclass
class PublishStatusResponse:
    status: str  # PROCESSING_UPLOAD | PROCESSING_DOWNLOAD | SEND_TO_USER_INBOX | PUBLISH_COMPLETE | FAILED
    fail_reason: str = ""
    publicaly_available_post_id: list[int] | None = None


class TikTokContentPostingClient:
    """Async client for TikTok Content Posting API v2."""

    UPLOAD_URL_MAX_AGE_SECONDS = 50 * 60  # Guard before TikTok's 60-min upload_url expiry

    def __init__(
        self,
        api_base_url: str = "https://open.tiktokapis.com",
        http_client: httpx.AsyncClient | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self._external_client = http_client
        self._limiter = rate_limiter or SlidingWindowRateLimiter()

    async def query_creator_info(self, access_token: str, account_id: str) -> CreatorInfo:
        await self._limiter.acquire(account_id, "creator_info", max_per_minute=15)
        data = await self._post_json(
            "/v2/post/creator_info/query/",
            access_token=access_token,
            payload={},
        )
        return CreatorInfo(
            creator_avatar_url=str(data.get("creator_avatar_url") or ""),
            creator_username=str(data.get("creator_username") or ""),
            creator_nickname=str(data.get("creator_nickname") or ""),
            privacy_level_options=list(data.get("privacy_level_options") or ["SELF_ONLY"]),
            comment_disabled=bool(data.get("comment_disabled", False)),
            duet_disabled=bool(data.get("duet_disabled", False)),
            stitch_disabled=bool(data.get("stitch_disabled", False)),
            max_video_post_duration_sec=int(data.get("max_video_post_duration_sec") or 600),
        )

    async def init_inbox_video_upload(
        self,
        access_token: str,
        account_id: str,
        chunk_plan: ChunkPlan,
    ) -> InitUploadResponse:
        await self._limiter.acquire(account_id, "init", max_per_minute=5)
        payload = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": chunk_plan.video_size,
                "chunk_size": chunk_plan.chunk_size,
                "total_chunk_count": chunk_plan.total_chunk_count,
            }
        }
        data = await self._post_json(
            "/v2/post/publish/inbox/video/init/",
            access_token=access_token,
            payload=payload,
        )
        return InitUploadResponse(
            publish_id=str(data["publish_id"]),
            upload_url=str(data["upload_url"]),
            initiated_monotonic=time.monotonic(),
        )

    async def init_direct_video_post(
        self,
        access_token: str,
        account_id: str,
        chunk_plan: ChunkPlan,
        post_info: dict,
    ) -> InitUploadResponse:
        await self._limiter.acquire(account_id, "init", max_per_minute=5)
        payload = {
            "post_info": post_info,
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": chunk_plan.video_size,
                "chunk_size": chunk_plan.chunk_size,
                "total_chunk_count": chunk_plan.total_chunk_count,
            },
        }
        data = await self._post_json(
            "/v2/post/publish/video/init/",
            access_token=access_token,
            payload=payload,
        )
        return InitUploadResponse(
            publish_id=str(data["publish_id"]),
            upload_url=str(data["upload_url"]),
            initiated_monotonic=time.monotonic(),
        )

    async def upload_video_chunks(
        self,
        upload_url: str,
        video_path: Path,
        chunk_plan: ChunkPlan,
        initiated_monotonic: float,
        content_type: str = "video/mp4",
    ) -> None:
        if not video_path.exists():
            raise FileNotFoundError(f"Normalized video missing: {video_path}")

        async def _upload_with_client(client: httpx.AsyncClient) -> None:
            with video_path.open("rb") as fh:
                for idx, (start, end) in enumerate(chunk_plan.ranges):
                    if (time.monotonic() - initiated_monotonic) > self.UPLOAD_URL_MAX_AGE_SECONDS:
                        raise TikTokAPIError(
                            "upload_url_expired",
                            "Upload URL exceeded 50-minute safe lifetime before completing transfer.",
                            status_code=408,
                        )
                    fh.seek(start)
                    chunk_bytes = fh.read((end - start) + 1)
                    headers = {
                        "Content-Type": content_type,
                        "Content-Length": str(len(chunk_bytes)),
                        "Content-Range": chunk_plan.format_content_range(idx),
                    }
                    await self._put_chunk_with_retry(client, upload_url, chunk_bytes, headers)

        if self._external_client is not None:
            await _upload_with_client(self._external_client)
        else:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0)) as client:
                await _upload_with_client(client)

    async def fetch_publish_status(
        self,
        access_token: str,
        account_id: str,
        publish_id: str,
    ) -> PublishStatusResponse:
        await self._limiter.acquire(account_id, "status", max_per_minute=25)
        data = await self._post_json(
            "/v2/post/publish/status/fetch/",
            access_token=access_token,
            payload={"publish_id": publish_id},
        )
        return PublishStatusResponse(
            status=str(data.get("status") or ""),
            fail_reason=str(data.get("fail_reason") or ""),
            publicaly_available_post_id=data.get("publicaly_available_post_id"),
        )

    async def poll_until_terminal(
        self,
        access_token: str,
        account_id: str,
        publish_id: str,
        max_attempts: int = 18,
        backoff_schedule: tuple[float, ...] = (4.0, 6.0, 10.0, 15.0, 20.0, 30.0),
        max_transient_errors: int = 3,
    ) -> PublishStatusResponse:
        terminal_states = {"PUBLISH_COMPLETE", "SEND_TO_USER_INBOX", "FAILED"}
        last_status = PublishStatusResponse(status="PROCESSING_UPLOAD")
        transient_errors = 0
        for attempt in range(max_attempts):
            try:
                last_status = await self.fetch_publish_status(access_token, account_id, publish_id)
                transient_errors = 0
            except TikTokAPIError as exc:
                is_transient = exc.status_code >= 500 or exc.error_code == "network_error"
                if is_transient and transient_errors < max_transient_errors:
                    transient_errors += 1
                    wait_sec = backoff_schedule[min(attempt, len(backoff_schedule) - 1)]
                    await asyncio.sleep(wait_sec)
                    continue
                raise
            except httpx.TransportError as exc:
                if transient_errors < max_transient_errors:
                    transient_errors += 1
                    wait_sec = backoff_schedule[min(attempt, len(backoff_schedule) - 1)]
                    await asyncio.sleep(wait_sec)
                    continue
                raise TikTokAPIError("network_error", str(exc), status_code=503) from exc

            if last_status.status in terminal_states:
                return last_status
            wait_sec = backoff_schedule[min(attempt, len(backoff_schedule) - 1)]
            await asyncio.sleep(wait_sec)
        return last_status

    async def _post_json(
        self,
        path: str,
        access_token: str,
        payload: dict,
        idempotent: bool | None = None,
        max_retries: int = 3,
    ) -> dict:
        url = f"{self.api_base_url}{path}"
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        allow_retry = (path in IDEMPOTENT_POST_PATHS) if idempotent is None else idempotent
        attempts = max_retries if allow_retry else 1

        for attempt in range(attempts):
            try:
                if self._external_client is not None:
                    resp = await self._external_client.post(url, json=payload, headers=headers)
                else:
                    async with httpx.AsyncClient(timeout=30.0) as client:
                        resp = await client.post(url, json=payload, headers=headers)
            except httpx.TransportError as exc:
                if allow_retry and attempt < attempts - 1:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise TikTokAPIError("network_error", str(exc), status_code=503) from exc

            if resp.status_code >= 500 and allow_retry and attempt < attempts - 1:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue

            body: dict = {}
            if resp.content:
                try:
                    parsed = resp.json()
                    if isinstance(parsed, dict):
                        body = parsed
                except ValueError:
                    body = {}

            err = body.get("error")
            if not isinstance(err, dict):
                err = {}
            err_code = str(err.get("code") or "ok")
            if resp.status_code >= 400 or (err_code and err_code.lower() != "ok"):
                raise TikTokAPIError(
                    code=err_code if (err_code and err_code.lower() != "ok") else f"http_{resp.status_code}",
                    message=str(err.get("message") or resp.text[:300] or f"HTTP {resp.status_code}"),
                    status_code=resp.status_code,
                )
            data = body.get("data")
            return data if isinstance(data, dict) else {}

        raise TikTokAPIError("http_503", "Request failed after retries", status_code=503)

    @staticmethod
    async def _put_chunk_with_retry(
        client: httpx.AsyncClient,
        upload_url: str,
        chunk_bytes: bytes,
        headers: dict[str, str],
        max_retries: int = 3,
    ) -> None:
        for attempt in range(max_retries):
            try:
                resp = await client.put(upload_url, content=chunk_bytes, headers=headers)
                if resp.status_code in (200, 201, 206):
                    return
                if resp.status_code >= 500 and attempt < max_retries - 1:
                    await asyncio.sleep(2.0 * (attempt + 1))
                    continue
                raise TikTokAPIError(
                    code=f"chunk_upload_http_{resp.status_code}",
                    message=resp.text[:300] or f"Chunk upload failed with HTTP {resp.status_code}",
                    status_code=resp.status_code,
                )
            except httpx.TransportError as exc:
                if attempt < max_retries - 1:
                    await asyncio.sleep(2.0 * (attempt + 1))
                    continue
                raise TikTokAPIError("chunk_network_error", str(exc), status_code=503) from exc
