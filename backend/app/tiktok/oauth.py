"""TikTok OAuth v2 PKCE (hex SHA-256) and atomic refresh token rotation manager."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import TikTokAccount
from app.security.crypto import TokenCipher
from app.tiktok.client import TikTokAPIError

PKCE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"


def generate_pkce_pair(length: int = 64) -> tuple[str, str]:
    """
    Generate (code_verifier, code_challenge) per TikTok Desktop OAuth v2 spec.
    NOTE: TikTok Desktop PKCE uses hex-encoded SHA-256 (not Base64URL).
    """
    if not (43 <= length <= 128):
        raise ValueError("PKCE code_verifier length must be between 43 and 128")
    rng = secrets.SystemRandom()
    verifier = "".join(rng.choice(PKCE_ALPHABET) for _ in range(length))
    challenge = hashlib.sha256(verifier.encode("ascii")).hexdigest()
    return verifier, challenge


@dataclass
class PendingAuthState:
    code_verifier: str
    publish_mode: str
    district_focus: str
    created_monotonic: float


class PKCEStateStore:
    """Short-lived, thread-safe, bounded in-memory CSRF state + PKCE verifier store."""

    def __init__(self, ttl_seconds: int = 600, max_items: int = 1000) -> None:
        self._ttl = ttl_seconds
        self._max_items = max(1, max_items)
        self._items: dict[str, PendingAuthState] = {}
        self._lock = threading.Lock()

    def create(self, publish_mode: str = "INBOX_DRAFT", district_focus: str = "") -> tuple[str, str]:
        state = secrets.token_urlsafe(24)
        verifier, challenge = generate_pkce_pair()
        entry = PendingAuthState(
            code_verifier=verifier,
            publish_mode=publish_mode,
            district_focus=district_focus,
            created_monotonic=time.monotonic(),
        )
        with self._lock:
            self._prune_unlocked()
            while len(self._items) >= self._max_items:
                oldest_key = min(self._items, key=lambda k: self._items[k].created_monotonic)
                self._items.pop(oldest_key, None)
            self._items[state] = entry
        return state, challenge

    def pop(self, state: str) -> PendingAuthState | None:
        with self._lock:
            self._prune_unlocked()
            return self._items.pop(state, None)

    def _prune(self) -> None:
        with self._lock:
            self._prune_unlocked()

    def _prune_unlocked(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._items.items() if now - v.created_monotonic > self._ttl]
        for k in expired:
            self._items.pop(k, None)


@dataclass
class TokenBundle:
    open_id: str
    scope: str
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


@dataclass
class TikTokUserProfile:
    open_id: str
    display_name: str
    avatar_url: str


class TikTokOAuthClient:
    """Handles TikTok OAuth v2 authorization URL, token exchange, refresh rotation, and user info."""

    def __init__(
        self,
        client_key: str,
        client_secret: str,
        redirect_uri: str,
        api_base_url: str = "https://open.tiktokapis.com",
        auth_base_url: str = "https://www.tiktok.com/v2/auth/authorize/",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.client_key = client_key
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.api_base_url = api_base_url.rstrip("/")
        self.auth_base_url = auth_base_url
        self._external_client = http_client

    def build_authorize_url(
        self,
        state: str,
        code_challenge: str,
        scopes: list[str] | None = None,
    ) -> str:
        chosen_scopes = scopes or ["user.info.basic", "video.upload"]
        params = {
            "client_key": self.client_key,
            "scope": ",".join(chosen_scopes),
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{self.auth_base_url}?{urlencode(params)}"

    async def exchange_code(self, code: str, code_verifier: str) -> TokenBundle:
        payload = {
            "client_key": self.client_key,
            "client_secret": self.client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": self.redirect_uri,
            "code_verifier": code_verifier,
        }
        return await self._post_token(payload)

    async def refresh_tokens(self, refresh_token: str) -> TokenBundle:
        payload = {
            "client_key": self.client_key,
            "client_secret": self.client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        return await self._post_token(payload)

    async def fetch_user_profile(self, access_token: str) -> TikTokUserProfile:
        url = f"{self.api_base_url}/v2/user/info/"
        params = {"fields": "open_id,avatar_url,display_name"}
        headers = {"Authorization": f"Bearer {access_token}"}

        if self._external_client is not None:
            resp = await self._external_client.get(url, params=params, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(url, params=params, headers=headers)

        data: dict = {}
        if resp.content:
            try:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    data = parsed
            except ValueError:
                data = {}

        err = data.get("error")
        if isinstance(err, dict):
            err_code = str(err.get("code") or "")
            if err_code and err_code.lower() != "ok":
                raise TikTokAPIError(
                    code=err_code,
                    message=str(err.get("message") or resp.text[:300] or f"HTTP {resp.status_code}"),
                    status_code=resp.status_code,
                )

        if resp.status_code >= 400:
            raise TikTokAPIError(
                code=f"http_{resp.status_code}",
                message=resp.text[:300] or f"HTTP {resp.status_code}",
                status_code=resp.status_code,
            )

        user = (data.get("data") or {}).get("user") or {}
        return TikTokUserProfile(
            open_id=str(user.get("open_id") or ""),
            display_name=str(user.get("display_name") or "TikTok Creator"),
            avatar_url=str(user.get("avatar_url") or ""),
        )

    async def _post_token(self, payload: dict[str, str]) -> TokenBundle:
        url = f"{self.api_base_url}/v2/oauth/token/"
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        if self._external_client is not None:
            resp = await self._external_client.post(url, data=payload, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(url, data=payload, headers=headers)

        body: dict = {}
        if resp.content:
            try:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    body = parsed
            except ValueError:
                body = {}

        err_val = body.get("error")
        if isinstance(err_val, str) and err_val:
            raise TikTokAPIError(
                code=err_val,
                message=str(body.get("error_description") or body.get("message") or resp.text[:300]),
                status_code=resp.status_code,
            )
        if isinstance(err_val, dict):
            err_code = str(err_val.get("code") or "")
            if err_code and err_code.lower() != "ok":
                raise TikTokAPIError(
                    code=err_code,
                    message=str(err_val.get("message") or resp.text[:300]),
                    status_code=resp.status_code,
                )

        if resp.status_code >= 400:
            raise TikTokAPIError(
                code=f"http_{resp.status_code}",
                message=resp.text[:300] or f"HTTP {resp.status_code}",
                status_code=resp.status_code,
            )

        if not body.get("access_token") or not body.get("refresh_token"):
            raise TikTokAPIError(
                code="invalid_oauth_response",
                message="TikTok OAuth response missing access_token or refresh_token.",
                status_code=resp.status_code,
            )

        return TokenBundle(
            open_id=str(body.get("open_id") or ""),
            scope=str(body.get("scope") or ""),
            access_token=str(body["access_token"]),
            expires_in=int(body.get("expires_in") or 86400),
            refresh_token=str(body["refresh_token"]),
            refresh_expires_in=int(body.get("refresh_expires_in") or 31536000),
        )


class AccountTokenManager:
    """
    Guarantees safe, serialized OAuth refresh token rotation per account_id.
    Prevents concurrent scheduler jobs from invalidating TikTok's single-use refresh_token.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        oauth_client: TikTokOAuthClient,
        cipher: TokenCipher,
        refresh_buffer_seconds: int = 300,
    ) -> None:
        self._session_factory = session_factory
        self._oauth = oauth_client
        self._cipher = cipher
        self._refresh_buffer_seconds = refresh_buffer_seconds
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, account_id: str) -> asyncio.Lock:
        lock = self._locks.get(account_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[account_id] = lock
        return lock

    async def get_valid_access_token(self, account_id: str) -> str:
        # Fast path without lock if token still has ample lifetime
        token = self._try_read_fresh_token(account_id)
        if token is not None:
            return token

        async with self._lock_for(account_id):
            # Double-check after acquiring lock in case another coroutine just refreshed it
            token = self._try_read_fresh_token(account_id)
            if token is not None:
                return token

            with self._session_factory() as session:
                account = session.get(TikTokAccount, account_id)
                if account is None:
                    raise ValueError(f"TikTokAccount not found: {account_id}")
                refresh_token = self._cipher.decrypt(account.encrypted_refresh_token)
                if not refresh_token:
                    raise TikTokAPIError(
                        "access_token_invalid",
                        f"No refresh_token stored for account {account.nickname}",
                        status_code=401,
                    )

            refreshed = await self._oauth.refresh_tokens(refresh_token)
            now = datetime.now(timezone.utc)

            with self._session_factory() as session:
                account = session.get(TikTokAccount, account_id)
                if account is None:
                    raise ValueError(f"TikTokAccount disappeared during refresh: {account_id}")
                account.encrypted_access_token = self._cipher.encrypt(refreshed.access_token)
                account.encrypted_refresh_token = self._cipher.encrypt(refreshed.refresh_token)
                account.token_scope = refreshed.scope or account.token_scope
                account.token_expires_at = now + timedelta(seconds=refreshed.expires_in)
                account.refresh_expires_at = now + timedelta(seconds=refreshed.refresh_expires_in)
                session.commit()

            return refreshed.access_token

    def _try_read_fresh_token(self, account_id: str) -> str | None:
        with self._session_factory() as session:
            account = session.get(TikTokAccount, account_id)
            if account is None:
                raise ValueError(f"TikTokAccount not found: {account_id}")
            if not account.encrypted_access_token or account.token_expires_at is None:
                return None
            expires_at = (
                account.token_expires_at.replace(tzinfo=timezone.utc)
                if account.token_expires_at.tzinfo is None
                else account.token_expires_at
            )
            cutoff = datetime.now(timezone.utc) + timedelta(seconds=self._refresh_buffer_seconds)
            if expires_at > cutoff:
                return self._cipher.decrypt(account.encrypted_access_token)
            return None
