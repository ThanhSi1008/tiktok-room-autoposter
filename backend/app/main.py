"""FastAPI application factory, lifespan scheduler hook, system status endpoint, and static SPA mount."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    routes_accounts,
    routes_auth,
    routes_captions,
    routes_jobs,
    routes_rooms,
    routes_videos,
)
from app.config import PROJECT_ROOT, Settings
from app.deps import AppContainer, build_container

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def create_app(
    settings: Settings | None = None,
    db_path: Path | str | None = None,
    start_scheduler: bool | None = None,
) -> FastAPI:
    container: AppContainer = build_container(settings=settings, db_path=db_path)
    should_start_scheduler = (
        start_scheduler if start_scheduler is not None else (os.getenv("TESTING", "0") != "1")
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if should_start_scheduler:
            container.worker.start()
        try:
            yield
        finally:
            container.worker.shutdown()
            container.db.engine.dispose()

    app = FastAPI(
        title="TikTok Room Review Auto-Poster Studio",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(routes_auth.router)
    app.include_router(routes_accounts.router)
    app.include_router(routes_rooms.router)
    app.include_router(routes_videos.router)
    app.include_router(routes_captions.router)
    app.include_router(routes_jobs.router)

    @app.get("/api/system/status")
    def system_status() -> dict:
        cfg = container.settings
        return {
            "status": "ok",
            "timezone": cfg.app_timezone,
            "ffmpeg_available": shutil.which("ffmpeg") is not None,
            "ffprobe_available": shutil.which("ffprobe") is not None,
            "tiktok_oauth_configured": bool(cfg.tiktok_client_key and cfg.tiktok_client_secret),
            "tiktok_direct_post_audited": cfg.tiktok_direct_post_audited,
            "frame_ocr_enabled": cfg.enable_frame_ocr,
            "notifier_configured": container.notifier.is_configured,
            "llm_configured": bool(cfg.llm_api_base_url and cfg.llm_api_key and cfg.llm_model),
            "max_upload_size_mb": cfg.max_upload_size_mb,
            "max_pending_inbox_drafts_24h": cfg.max_pending_inbox_drafts_24h,
            "web_studio_upload_url": cfg.web_studio_upload_url,
            "web_studio_min_schedule_minutes": cfg.web_studio_min_schedule_minutes,
            "web_studio_max_schedule_days": cfg.web_studio_max_schedule_days,
            "os_reveal_supported": (not cfg.disable_os_shell_open) and (sys.platform in {"win32", "darwin", "linux"}),
        }

    # Serve built Vite SPA in production single-port mode
    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        dist_root = dist_dir.resolve()

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            if full_path:
                candidate = (dist_root / full_path).resolve()
                if not candidate.is_relative_to(dist_root):
                    raise HTTPException(status_code=404, detail="Not found")
                if candidate.exists() and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(dist_root / "index.html")

    return app


app = create_app()
