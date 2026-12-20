"""Encryption at rest for data-source credentials.

Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from NEXUS_SECRET_KEY via HKDF.
Decrypted secrets live only in memory inside app.connectors and are never logged,
returned by the API, or placed in prompts. In production, swap this module for a KMS /
secrets-manager adapter (the interface is encrypt/decrypt of a dict).
"""

import base64
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import get_settings


@lru_cache
def _fernet() -> Fernet:
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=b"nexusai-credentials-v1", info=b"connection-secrets"
    ).derive(get_settings().secret_key.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(data: dict) -> bytes:
    return _fernet().encrypt(json.dumps(data).encode())


def decrypt_secret(blob: bytes | None) -> dict:
    if not blob:
        return {}
    try:
        return json.loads(_fernet().decrypt(blob))
    except InvalidToken as exc:  # key rotated or data corrupted
        raise RuntimeError("Stored credentials could not be decrypted") from exc
