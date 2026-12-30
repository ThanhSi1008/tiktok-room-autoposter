"""TikTok OAuth v2 PKCE authorization routes and local sandbox channel helper."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app.api.schemas import DemoAccountCreate
from app.db.models import ChannelHealthLog, PublishMode, TikTokAccount, WarmupStage
from app.deps import AppContainer, get_container
from app.tiktok.client import TikTokAPIError

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/tiktok/start")
async def start_tiktok_oauth(
    publish_mode: str = Query(default=PublishMode.INBOX_DRAFT.value),
    district_focus: str = Query(default=""),
    container: AppContainer = Depends(get_container),
) -> dict:
    cfg = container.settings
    if not cfg.tiktok_client_key or not cfg.tiktok_client_secret:
        raise HTTPException(
            status_code=400,
            detail=(
                "Chưa cấu hình TIKTOK_CLIENT_KEY và TIKTOK_CLIENT_SECRET trong file .env. "
                "Hãy tạo App tại https://developers.tiktok.com/ hoặc dùng nút 'Tạo kênh Sandbox cục bộ' để trải nghiệm ngay."
            ),
        )

    mode = PublishMode.DIRECT_POST.value if publish_mode == PublishMode.DIRECT_POST.value else PublishMode.INBOX_DRAFT.value
    scopes = ["user.info.basic", "video.upload"]
    if mode == PublishMode.DIRECT_POST.value:
        scopes.append("video.publish")

    state, code_challenge = container.pkce_store.create(
        publish_mode=mode,
        district_focus=district_focus,
    )
    authorize_url = container.oauth_client.build_authorize_url(
        state=state,
        code_challenge=code_challenge,
        scopes=scopes,
    )
    return {"authorize_url": authorize_url, "state": state, "scopes": scopes}


@router.get("/tiktok/callback")
async def tiktok_oauth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    container: AppContainer = Depends(get_container),
):
    if error:
        query = urlencode({"oauth_error": error, "detail": error_description or ""})
        return RedirectResponse(url=f"/?{query}")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Thiếu tham số code hoặc state từ TikTok callback.")

    pending = container.pkce_store.pop(state)
    if pending is None:
        raise HTTPException(status_code=400, detail="OAuth state không hợp lệ hoặc đã hết hạn (10 phút).")

    try:
        tokens = await container.oauth_client.exchange_code(code=code, code_verifier=pending.code_verifier)
        profile = await container.oauth_client.fetch_user_profile(tokens.access_token)
    except (TikTokAPIError, httpx.HTTPError, RuntimeError, ValueError) as exc:
        err_code = exc.error_code if isinstance(exc, TikTokAPIError) else "oauth_exchange_failed"
        err_detail = exc.error_message if isinstance(exc, TikTokAPIError) else str(exc)
        query = urlencode({"oauth_error": err_code, "detail": err_detail[:240]})
        return RedirectResponse(url=f"/?{query}")

    open_id = tokens.open_id or profile.open_id
    if not open_id:
        raise HTTPException(status_code=502, detail="TikTok không trả về open_id hợp lệ.")

    now = datetime.now(timezone.utc)
    with container.db.session_factory() as session:
        existing = session.scalar(select(TikTokAccount).where(TikTokAccount.open_id == open_id))
        if existing is None:
            account = TikTokAccount(
                open_id=open_id,
                nickname=profile.display_name,
                avatar_url=profile.avatar_url,
                district_focus=pending.district_focus,
                publish_mode=pending.publish_mode,
                warmup_stage=WarmupStage.WARMUP.value,
                daily_post_cap=1,
                min_gap_minutes=210,
                encrypted_access_token=container.cipher.encrypt(tokens.access_token),
                encrypted_refresh_token=container.cipher.encrypt(tokens.refresh_token),
                token_scope=tokens.scope,
                token_expires_at=now + timedelta(seconds=tokens.expires_in),
                refresh_expires_at=now + timedelta(seconds=tokens.refresh_expires_in),
            )
            session.add(account)
        else:
            existing.nickname = profile.display_name or existing.nickname
            existing.avatar_url = profile.avatar_url or existing.avatar_url
            existing.publish_mode = pending.publish_mode
            existing.encrypted_access_token = container.cipher.encrypt(tokens.access_token)
            existing.encrypted_refresh_token = container.cipher.encrypt(tokens.refresh_token)
            existing.token_scope = tokens.scope or existing.token_scope
            existing.token_expires_at = now + timedelta(seconds=tokens.expires_in)
            existing.refresh_expires_at = now + timedelta(seconds=tokens.refresh_expires_in)
            auth_pause_markers = ("access_token_invalid", "scope_not_authorized", "invalid_grant")
            is_auth_pause = any(marker in existing.pause_reason for marker in auth_pause_markers)
            is_spam_pause = "spam_risk" in existing.pause_reason
            if existing.warmup_stage == WarmupStage.PAUSED.value and is_auth_pause and not is_spam_pause:
                existing.warmup_stage = WarmupStage.ESTABLISHED.value
                existing.paused_until = None
                existing.pause_reason = ""
                existing.consecutive_failures = 0
                session.add(
                    ChannelHealthLog(
                        account_id=existing.id,
                        event_type="OAUTH_REAUTH_RESUME",
                        severity="INFO",
                        detail="Đã cấp lại token OAuth mới, tự động mở khóa kênh sau lỗi xác thực.",
                    )
                )
        session.commit()

    return RedirectResponse(url="/?connected=1")


@router.post("/demo-account")
def create_local_sandbox_account(
    body: DemoAccountCreate,
    container: AppContainer = Depends(get_container),
) -> dict:
    """Create a local offline/sandbox or $0 PC Web Studio Handoff TikTok channel profile without OAuth keys."""
    if body.publish_mode in {m.value for m in PublishMode}:
        mode = body.publish_mode
    else:
        mode = PublishMode.INBOX_DRAFT.value

    is_local_web = mode == PublishMode.WEB_STUDIO_HANDOFF.value or body.is_local_web
    stage = (
        WarmupStage.ESTABLISHED.value
        if body.warmup_stage == WarmupStage.ESTABLISHED.value
        else WarmupStage.WARMUP.value
    )
    open_id = f"webstudio_{secrets.token_hex(6)}" if is_local_web else f"sandbox_{secrets.token_hex(6)}"
    token_scope = "web.studio.handoff" if is_local_web else "sandbox.local"

    with container.db.session_factory() as session:
        account = TikTokAccount(
            open_id=open_id,
            nickname=body.nickname.strip(),
            avatar_url="",
            district_focus=body.district_focus.strip(),
            publish_mode=mode,
            warmup_stage=stage,
            daily_post_cap=1 if stage == WarmupStage.WARMUP.value else 2,
            min_gap_minutes=210,
            token_scope=token_scope,
        )
        session.add(account)
        session.commit()
        session.refresh(account)
        return {
            "id": account.id,
            "open_id": account.open_id,
            "nickname": account.nickname,
            "district_focus": account.district_focus,
            "publish_mode": account.publish_mode,
            "warmup_stage": account.warmup_stage,
            "is_sandbox": not is_local_web,
            "is_local_web": is_local_web,
        }
