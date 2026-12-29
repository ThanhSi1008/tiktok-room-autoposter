"""Tests for TikTok Desktop OAuth v2 PKCE (hex SHA-256) and serialized refresh token rotation."""

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from app.config import Settings
from app.db.models import ChannelHealthLog, TikTokAccount, WarmupStage
from app.db.session import DatabaseManager
from app.main import create_app
from app.security.crypto import TokenCipher
from app.tiktok.client import TikTokAPIError
from app.tiktok.oauth import (
    AccountTokenManager,
    PKCEStateStore,
    TikTokOAuthClient,
    generate_pkce_pair,
)
from fastapi.testclient import TestClient
from sqlalchemy import select


def test_pkce_uses_hex_sha256_per_tiktok_desktop_spec() -> None:
    verifier, challenge = generate_pkce_pair(64)
    assert len(verifier) == 64
    # Hex-encoded SHA-256 is always 64 lowercase hex chars
    assert len(challenge) == 64
    assert all(ch in "0123456789abcdef" for ch in challenge)
    assert challenge == hashlib.sha256(verifier.encode("ascii")).hexdigest()


def test_pkce_state_store_single_use() -> None:
    store = PKCEStateStore(ttl_seconds=60)
    state, challenge = store.create(publish_mode="INBOX_DRAFT", district_focus="Quận 7")
    assert len(challenge) == 64
    first = store.pop(state)
    assert first is not None
    assert first.publish_mode == "INBOX_DRAFT"
    assert store.pop(state) is None


@pytest.mark.asyncio
async def test_concurrent_refresh_rotates_token_exactly_once(tmp_path) -> None:
    db = DatabaseManager(tmp_path / "oauth_test.db")
    db.create_all()
    cipher = TokenCipher()

    with db.session_factory() as session:
        acc = TikTokAccount(
            open_id="open_test_1",
            nickname="Review Phòng Bình Thạnh",
            encrypted_access_token=cipher.encrypt("old_access"),
            encrypted_refresh_token=cipher.encrypt("old_refresh_v1"),
            token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        )
        session.add(acc)
        session.commit()
        account_id = acc.id

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post("https://open.tiktokapis.com/v2/oauth/token/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "open_id": "open_test_1",
                    "scope": "user.info.basic,video.upload",
                    "access_token": "fresh_access_v2",
                    "expires_in": 86400,
                    "refresh_token": "rotated_refresh_v2",
                    "refresh_expires_in": 31536000,
                    "token_type": "Bearer",
                },
            )
        )

        async with httpx.AsyncClient() as http_client:
            oauth_client = TikTokOAuthClient(
                client_key="test_key",
                client_secret="test_secret",
                redirect_uri="http://127.0.0.1:8000/callback",
                http_client=http_client,
            )
            manager = AccountTokenManager(
                session_factory=db.session_factory,
                oauth_client=oauth_client,
                cipher=cipher,
            )

            # Fire 6 concurrent token requests for the same expired account
            tokens = await asyncio.gather(
                *(manager.get_valid_access_token(account_id) for _ in range(6))
            )

        assert all(t == "fresh_access_v2" for t in tokens)
        assert route.call_count == 1

    # Confirm rotated refresh_token is encrypted and persisted in SQLite
    with db.session_factory() as session:
        refreshed = session.get(TikTokAccount, account_id)
        assert refreshed is not None
        assert refreshed.encrypted_refresh_token != "rotated_refresh_v2"
        assert cipher.decrypt(refreshed.encrypted_refresh_token) == "rotated_refresh_v2"
        assert cipher.decrypt(refreshed.encrypted_access_token) == "fresh_access_v2"


def test_pkce_bounds_and_store_capacity_and_expiry() -> None:
    with pytest.raises(ValueError):
        generate_pkce_pair(42)
    with pytest.raises(ValueError):
        generate_pkce_pair(129)

    store = PKCEStateStore(ttl_seconds=60, max_items=3)
    s1, _ = store.create()
    s2, _ = store.create()
    s3, _ = store.create()
    s4, _ = store.create()
    assert store.pop(s1) is None  # evicted oldest when max_items=3
    assert store.pop(s2) is not None
    assert store.pop(s3) is not None
    assert store.pop(s4) is not None

    expired_store = PKCEStateStore(ttl_seconds=-1, max_items=10)
    s_exp, _ = expired_store.create()
    assert expired_store.pop(s_exp) is None


@pytest.mark.asyncio
async def test_oauth_http_400_invalid_grant_raises_structured_tiktok_error(tmp_path) -> None:
    db = DatabaseManager(tmp_path / "oauth_err.db")
    db.create_all()
    cipher = TokenCipher()

    with db.session_factory() as session:
        acc_bad = TikTokAccount(
            open_id="open_err_1",
            nickname="Err Channel",
            encrypted_access_token=cipher.encrypt("old_access"),
            encrypted_refresh_token=cipher.encrypt("revoked_refresh"),
            token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        acc_empty = TikTokAccount(
            open_id="open_err_2",
            nickname="No Refresh Channel",
            encrypted_access_token="",
            encrypted_refresh_token="",
        )
        session.add_all([acc_bad, acc_empty])
        session.commit()
        id_bad, id_empty = acc_bad.id, acc_empty.id

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/oauth/token/").mock(
            return_value=httpx.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": "Refresh token expired or revoked",
                },
            )
        )
        mock_router.get("https://open.tiktokapis.com/v2/user/info/").mock(
            return_value=httpx.Response(
                401,
                json={
                    "error": {"code": "access_token_invalid", "message": "Invalid token"},
                },
            )
        )

        async with httpx.AsyncClient() as http_client:
            oauth_client = TikTokOAuthClient(
                client_key="test_key",
                client_secret="test_secret",
                redirect_uri="http://127.0.0.1:8000/callback",
                http_client=http_client,
            )
            manager = AccountTokenManager(
                session_factory=db.session_factory,
                oauth_client=oauth_client,
                cipher=cipher,
            )

            with pytest.raises(TikTokAPIError) as exc_info:
                await manager.get_valid_access_token(id_bad)
            assert exc_info.value.error_code == "invalid_grant"
            assert exc_info.value.is_auth_error is True

            with pytest.raises(TikTokAPIError) as exc_empty:
                await manager.get_valid_access_token(id_empty)
            assert exc_empty.value.error_code == "access_token_invalid"
            assert exc_empty.value.is_auth_error is True

            with pytest.raises(TikTokAPIError) as exc_profile:
                await oauth_client.fetch_user_profile("bad_tok")
            assert exc_profile.value.error_code == "access_token_invalid"
            assert exc_profile.value.is_auth_error is True


def test_oauth_callback_redirects_cleanly_and_resumes_only_auth_pauses(tmp_path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        tiktok_client_key="ck",
        tiktok_client_secret="cs",
        tiktok_redirect_uri="http://127.0.0.1:8000/api/auth/tiktok/callback",
    )
    app = create_app(settings=settings, db_path=tmp_path / "cb.db", start_scheduler=False)
    container = app.state.container
    client = TestClient(app)

    # Seed two PAUSED accounts: one paused for auth error, one paused for spam_risk
    with container.db.session_factory() as session:
        acc_auth = TikTokAccount(
            open_id="reauth_auth_1",
            nickname="Auth Paused",
            warmup_stage=WarmupStage.PAUSED.value,
            pause_reason="Lỗi xác thực: [access_token_invalid] Token expired",
            paused_until=datetime.now(timezone.utc) + timedelta(hours=24),
            consecutive_failures=2,
        )
        acc_spam = TikTokAccount(
            open_id="reauth_spam_1",
            nickname="Spam Paused",
            warmup_stage=WarmupStage.PAUSED.value,
            pause_reason="TikTok spam_risk: spam_risk_too_many_posts",
            paused_until=datetime.now(timezone.utc) + timedelta(hours=48),
            consecutive_failures=1,
        )
        session.add_all([acc_auth, acc_spam])
        session.commit()
        auth_id, spam_id = acc_auth.id, acc_spam.id

    # 1. Error param from TikTok is URL-encoded into redirect (no 500)
    r_err = client.get(
        "/api/auth/tiktok/callback",
        params={"error": "access_denied", "error_description": "user cancelled & closed"},
        follow_redirects=False,
    )
    assert r_err.status_code in (302, 307)
    assert "oauth_error=access_denied" in r_err.headers["location"]
    assert "user+cancelled" in r_err.headers["location"] or "user%20cancelled" in r_err.headers["location"]

    # 2. Token exchange failure redirects cleanly to /?oauth_error=... instead of 500
    s_fail, _ = container.pkce_store.create()
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://open.tiktokapis.com/v2/oauth/token/").mock(
            return_value=httpx.Response(400, json={"error": "invalid_grant", "error_description": "bad code"})
        )
        r_ex_fail = client.get(
            "/api/auth/tiktok/callback",
            params={"code": "bad_code", "state": s_fail},
            follow_redirects=False,
        )
    assert r_ex_fail.status_code in (302, 307)
    assert "oauth_error=invalid_grant" in r_ex_fail.headers["location"]

    # 3. Successful re-auth unlocks auth-paused account, keeps spam_risk account locked
    for oid in ("reauth_auth_1", "reauth_spam_1"):
        st, _ = container.pkce_store.create()
        with respx.mock(assert_all_called=True) as mock_router:
            mock_router.post("https://open.tiktokapis.com/v2/oauth/token/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "open_id": oid,
                        "scope": "user.info.basic,video.upload",
                        "access_token": f"new_acc_{oid}",
                        "expires_in": 86400,
                        "refresh_token": f"new_ref_{oid}",
                        "refresh_expires_in": 31536000,
                    },
                )
            )
            mock_router.get("https://open.tiktokapis.com/v2/user/info/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": {"user": {"open_id": oid, "display_name": f"Name {oid}", "avatar_url": ""}},
                        "error": {"code": "ok"},
                    },
                )
            )
            r_ok = client.get(
                "/api/auth/tiktok/callback",
                params={"code": "good_code", "state": st},
                follow_redirects=False,
            )
        assert r_ok.status_code in (302, 307)
        assert r_ok.headers["location"] == "/?connected=1"

    with container.db.session_factory() as session:
        a_auth = session.get(TikTokAccount, auth_id)
        a_spam = session.get(TikTokAccount, spam_id)
        assert a_auth is not None and a_spam is not None
        assert a_auth.warmup_stage == WarmupStage.ESTABLISHED.value
        assert a_auth.consecutive_failures == 0
        assert a_auth.pause_reason == ""
        assert a_spam.warmup_stage == WarmupStage.PAUSED.value
        assert "spam_risk" in a_spam.pause_reason
        logs = list(
            session.scalars(select(ChannelHealthLog).where(ChannelHealthLog.account_id == auth_id)).all()
        )
        assert any(l.event_type == "OAUTH_REAUTH_RESUME" for l in logs)
