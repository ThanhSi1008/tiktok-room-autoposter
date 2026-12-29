"""Dependency container wiring settings, DB, security cipher, TikTok clients, notifier, and scheduler."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import Request

from app.config import Settings, get_settings
from app.db.session import DatabaseManager
from app.notifications.notifier import Notifier
from app.scheduler.worker import SchedulerWorker
from app.security.crypto import TokenCipher
from app.tiktok.client import TikTokContentPostingClient
from app.tiktok.oauth import AccountTokenManager, PKCEStateStore, TikTokOAuthClient


@dataclass
class AppContainer:
    settings: Settings
    db: DatabaseManager
    cipher: TokenCipher
    pkce_store: PKCEStateStore
    oauth_client: TikTokOAuthClient
    token_manager: AccountTokenManager
    tiktok_client: TikTokContentPostingClient
    notifier: Notifier
    worker: SchedulerWorker


def build_container(
    settings: Settings | None = None,
    db_path: Path | str | None = None,
) -> AppContainer:
    cfg = settings or get_settings()
    cfg.ensure_directories()

    db = DatabaseManager(db_path if db_path is not None else cfg.db_path)
    db.create_all()

    cipher = TokenCipher(
        key=cfg.token_encryption_key or None,
        key_file=cfg.fernet_key_file,
    )
    pkce_store = PKCEStateStore(ttl_seconds=600)
    oauth_client = TikTokOAuthClient(
        client_key=cfg.tiktok_client_key,
        client_secret=cfg.tiktok_client_secret,
        redirect_uri=cfg.tiktok_redirect_uri,
        api_base_url=cfg.tiktok_api_base_url,
        auth_base_url=cfg.tiktok_auth_base_url,
    )
    token_manager = AccountTokenManager(
        session_factory=db.session_factory,
        oauth_client=oauth_client,
        cipher=cipher,
    )
    tiktok_client = TikTokContentPostingClient(api_base_url=cfg.tiktok_api_base_url)
    notifier = Notifier(
        telegram_bot_token=cfg.telegram_bot_token,
        telegram_chat_id=cfg.telegram_chat_id,
        webhook_url=cfg.webhook_url,
    )
    worker = SchedulerWorker(
        settings=cfg,
        session_factory=db.session_factory,
        token_manager=token_manager,
        tiktok_client=tiktok_client,
        notifier=notifier,
    )
    return AppContainer(
        settings=cfg,
        db=db,
        cipher=cipher,
        pkce_store=pkce_store,
        oauth_client=oauth_client,
        token_manager=token_manager,
        tiktok_client=tiktok_client,
        notifier=notifier,
        worker=worker,
    )


def get_container(request: Request) -> AppContainer:
    return request.app.state.container
