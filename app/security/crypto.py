"""Encryption of merchant credentials at rest (Fernet). Tokens never leave the server."""
from __future__ import annotations

import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings
from app.errors import NotConfigured


def _fernet() -> Fernet:
    key = get_settings().secret_key
    if not key:
        raise NotConfigured("PRILAVOK_SECRET_KEY не задан: хранить токены магазинов нельзя")
    return Fernet(key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as e:  # key rotated or data corrupted
        raise NotConfigured("Не удалось расшифровать токен магазина") from e


def fingerprint(value: str) -> str:
    """Non-reversible short id of a token, safe to show in UI/logs."""
    return "tok_" + hashlib.sha256(value.encode()).hexdigest()[:10]
