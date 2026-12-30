"""Optional Telegram Bot and generic Webhook notifier (for Inbox Draft mobile handoff & alerts)."""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)
TELEGRAM_MAX_MESSAGE_LENGTH = 4096


class Notifier:
    def __init__(
        self,
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        webhook_url: str = "",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.telegram_bot_token = telegram_bot_token.strip()
        self.telegram_chat_id = telegram_chat_id.strip()
        self.webhook_url = webhook_url.strip()
        self._external_client = http_client

    @property
    def is_configured(self) -> bool:
        return bool((self.telegram_bot_token and self.telegram_chat_id) or self.webhook_url)

    async def notify_inbox_draft_ready(
        self,
        account_nickname: str,
        room_code: str,
        district: str,
        caption_text: str,
        publish_id: str,
    ) -> None:
        message = (
            f"[TikTok Inbox Draft Sẵn Sàng]\n"
            f"Kênh: {account_nickname}\n"
            f"Phòng: {room_code} ({district})\n"
            f"Publish ID: {publish_id}\n\n"
            f"--- COPY CAPTION ---\n"
            f"{caption_text}\n"
            f"--------------------\n"
            f"Hướng dẫn: Mở App TikTok -> Hộp thư -> Chạm bản nháp mới -> Thêm nhạc trend (âm lượng 10-15%) -> Dán caption -> Đăng."
        )
        await self.send_alert(title="Inbox Draft Ready", message=message, severity="INFO")

    async def notify_web_handoff_ready(
        self,
        account_nickname: str,
        room_code: str,
        district: str,
        recommended_local_time: str,
        caption_text: str,
        video_filename: str,
    ) -> None:
        message = (
            f"[PC Web Studio Handoff Sẵn Sàng]\n"
            f"Kênh: {account_nickname}\n"
            f"Phòng: {room_code} ({district})\n"
            f"File MP4 sạch: {video_filename}\n"
            f"Giờ hẹn đề xuất: {recommended_local_time}\n\n"
            f"--- COPY CAPTION ---\n"
            f"{caption_text}\n"
            f"--------------------\n"
            f"Hướng dẫn: Mở TikTok Studio Web (tiktok.com/tiktokstudio/upload) -> Kéo thả MP4 -> Dán caption -> Chọn Everyone -> Schedule."
        )
        await self.send_alert(title="Web Studio Handoff Ready", message=message, severity="INFO")

    async def notify_circuit_breaker(self, account_nickname: str, reason: str) -> None:
        message = (
            f"[CẢNH BÁO NGẮT MẠCH KÊNH]\n"
            f"Kênh: {account_nickname}\n"
            f"Lý do: {reason}\n"
            f"Hành động: Hệ thống đã tự động tạm dừng lịch đăng của kênh này. Hãy mở Dashboard để kiểm tra trước khi bấm Resume."
        )
        await self.send_alert(title="Circuit Breaker Tripped", message=message, severity="CRITICAL")

    async def send_alert(self, title: str, message: str, severity: str = "INFO") -> None:
        if not self.is_configured:
            return

        async def _dispatch(client: httpx.AsyncClient) -> None:
            if self.telegram_bot_token and self.telegram_chat_id:
                url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
                if len(message) > TELEGRAM_MAX_MESSAGE_LENGTH:
                    suffix = "\n...(truncated)"
                    telegram_text = message[: TELEGRAM_MAX_MESSAGE_LENGTH - len(suffix)] + suffix
                else:
                    telegram_text = message
                try:
                    resp = await client.post(
                        url,
                        json={"chat_id": self.telegram_chat_id, "text": telegram_text},
                    )
                    if resp.status_code >= 400:
                        logger.warning(
                            "Telegram notification returned HTTP %s: %s",
                            resp.status_code,
                            resp.text[:300],
                        )
                except Exception as exc:
                    logger.warning("Telegram notification failed: %s", exc)

            if self.webhook_url:
                try:
                    resp = await client.post(
                        self.webhook_url,
                        json={"title": title, "severity": severity, "message": message},
                    )
                    if resp.status_code >= 400:
                        logger.warning(
                            "Webhook notification returned HTTP %s: %s",
                            resp.status_code,
                            resp.text[:300],
                        )
                except Exception as exc:
                    logger.warning("Webhook notification failed: %s", exc)

        if self._external_client is not None:
            await _dispatch(self._external_client)
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                await _dispatch(client)
