"""Object storage adapter. Local filesystem for development; the same interface
(put/get/delete by key) maps onto S3/GCS/Azure Blob for production."""

import uuid
from pathlib import Path

from app.config import get_settings


def _root() -> Path:
    root = Path(get_settings().storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _path(key: str) -> Path:
    p = (_root() / key).resolve()
    if _root() not in p.parents:
        raise ValueError("invalid storage key")
    return p


def put(org_id: uuid.UUID, data: bytes, suffix: str = "") -> str:
    safe_suffix = "".join(ch for ch in suffix.lower() if ch.isalnum() or ch == ".")[:10]
    key = f"{org_id}/{uuid.uuid4().hex}{safe_suffix}"
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return key


def get(key: str) -> bytes:
    return _path(key).read_bytes()


def delete(key: str) -> None:
    try:
        _path(key).unlink(missing_ok=True)
    except ValueError:
        pass
