"""Application configuration loaded from environment variables and .env."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # TikTok OAuth & Content Posting API v2
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_redirect_uri: str = "http://127.0.0.1:8000/api/auth/tiktok/callback"
    tiktok_direct_post_audited: bool = False
    tiktok_api_base_url: str = "https://open.tiktokapis.com"
    tiktok_auth_base_url: str = "https://www.tiktok.com/v2/auth/authorize/"

    # Security
    token_encryption_key: str = ""

    # Server
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    app_timezone: str = "Asia/Ho_Chi_Minh"

    # Storage paths
    data_dir: Path = PROJECT_ROOT / "data"
    max_upload_size_mb: int = 512
    ffmpeg_timeout_sec: int = 300
    ffprobe_timeout_sec: int = 30

    # Anti-Spam policy defaults
    default_room_cooldown_days: int = 14
    duplicate_keyframe_block_ratio: float = 0.70
    duplicate_keyframe_warn_ratio: float = 0.40
    duplicate_hamming_threshold: int = 8
    caption_similarity_block: float = 0.70
    caption_similarity_warn: float = 0.50
    min_video_duration_sec: float = 8.0
    optimal_min_duration_sec: float = 15.0
    optimal_max_duration_sec: float = 60.0
    slideshow_static_ratio_block: float = 0.85
    slideshow_static_ratio_warn: float = 0.70
    enable_frame_ocr: bool = False

    # Scheduler & Circuit Breaker
    scheduler_poll_seconds: int = 30
    multi_account_stagger_minutes: int = 30
    max_pending_inbox_drafts_24h: int = 4  # Safety margin under TikTok's 5/24h cap
    circuit_breaker_failure_threshold: int = 2
    circuit_breaker_pause_hours: int = 24
    circuit_breaker_spam_pause_hours: int = 48

    # PC Web Studio Handoff (Cách 2: $0 official TikTok Studio Web)
    web_studio_upload_url: str = "https://www.tiktok.com/tiktokstudio/upload"
    web_studio_min_schedule_minutes: int = 15
    web_studio_lead_buffer_minutes: int = 20
    web_studio_max_schedule_days: int = 10
    disable_os_shell_open: bool = False

    # Notifications
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    webhook_url: str = ""

    # Optional LLM polish (OpenAI-compatible)
    llm_api_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def raw_videos_dir(self) -> Path:
        return self.data_dir / "raw_videos"

    @property
    def normalized_videos_dir(self) -> Path:
        return self.data_dir / "normalized_videos"

    @property
    def thumbnails_dir(self) -> Path:
        return self.data_dir / "thumbnails"

    @property
    def fernet_key_file(self) -> Path:
        return self.data_dir / ".fernet.key"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.raw_videos_dir.mkdir(parents=True, exist_ok=True)
        self.normalized_videos_dir.mkdir(parents=True, exist_ok=True)
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
