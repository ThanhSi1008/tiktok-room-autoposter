"""Fernet symmetric encryption for OAuth tokens stored at rest."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)


class TokenCipher:
    """Encrypts and decrypts OAuth access/refresh tokens using Fernet (AES-CBC + HMAC)."""

    def __init__(self, key: str | None = None, key_file: Path | None = None) -> None:
        resolved_key = self._resolve_key(key, key_file)
        try:
            self._fernet = Fernet(resolved_key)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid TOKEN_ENCRYPTION_KEY: {exc}") from exc

    @staticmethod
    def _resolve_key(key: str | None, key_file: Path | None) -> bytes:
        if key and key.strip():
            return key.strip().encode("utf-8")

        if key_file is not None:
            key_file.parent.mkdir(parents=True, exist_ok=True)
            if key_file.exists():
                existing = key_file.read_text(encoding="utf-8").strip()
                if existing:
                    return existing.encode("utf-8")
            generated = Fernet.generate_key()
            key_file.write_text(generated.decode("utf-8"), encoding="utf-8")
            if os.name == "posix":
                try:
                    os.chmod(key_file, 0o600)
                except OSError:
                    pass
            logger.warning(
                "TOKEN_ENCRYPTION_KEY not set in env; generated local key at %s",
                key_file,
            )
            return generated

        return Fernet.generate_key()

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Failed to decrypt stored token; check TOKEN_ENCRYPTION_KEY") from exc
