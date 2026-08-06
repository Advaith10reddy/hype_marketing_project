"""Where uploaded media lives.

The hard requirement (`04-EXTERNAL-INTEGRATIONS.md`): **Meta and TikTok pull media from a public URL** —
neither accepts a file upload. So every stored object must end up at a stable, publicly reachable
address. That is what the GCS bucket plus CDN domain from Phase 0 is for.

Behind an interface so local development works with no cloud credentials at all.
"""

from __future__ import annotations

import logging
import re
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_object_name(organization_id: uuid.UUID, filename: str | None) -> str:
    """A collision-proof, path-traversal-proof object key.

    Never trust the client's filename: it is attacker-controlled and routinely contains `../`,
    spaces, or 300 characters of Unicode.
    """
    stem = Path(filename or "upload").name
    cleaned = _UNSAFE.sub("-", stem).strip("-.") or "upload"
    if len(cleaned) > 120:
        cleaned = cleaned[-120:]
    stamp = datetime.now(tz=UTC).strftime("%Y/%m")
    return f"{organization_id}/{stamp}/{uuid.uuid4().hex[:12]}-{cleaned}"


class MediaStorage(ABC):
    """Interface for storing publishable media."""

    @abstractmethod
    async def save(self, object_name: str, data: bytes, content_type: str | None) -> str:
        """Store the bytes and return the public URL platforms will fetch."""

    @abstractmethod
    async def delete(self, object_name: str) -> None: ...

    @abstractmethod
    def public_url(self, object_name: str) -> str: ...


class LocalMediaStorage(MediaStorage):
    """Development storage: writes under `MEDIA_LOCAL_DIR`, served by this service at `/media`.

    Not suitable for anything deployed — the URLs are only reachable from wherever the API runs, and
    a Cloud Run container's disk is ephemeral.
    """

    def __init__(self, root: Path, base_url: str) -> None:
        self._root = root
        self._base_url = base_url.rstrip("/")

    async def save(self, object_name: str, data: bytes, content_type: str | None) -> str:
        target = self._root / object_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return self.public_url(object_name)

    async def delete(self, object_name: str) -> None:
        target = self._root / object_name
        target.unlink(missing_ok=True)

    def public_url(self, object_name: str) -> str:
        return f"{self._base_url}/{object_name}"


class GcsMediaStorage(MediaStorage):
    """Google Cloud Storage. Objects are public-read via bucket IAM set in Terraform, not per-object
    ACLs — the bucket uses uniform bucket-level access."""

    def __init__(self, bucket_name: str, base_url: str | None = None) -> None:
        self._bucket_name = bucket_name
        self._base_url = (base_url or f"https://storage.googleapis.com/{bucket_name}").rstrip("/")

    @property
    def _bucket(self):  # type: ignore[no-untyped-def]  # google-cloud-storage is untyped
        from google.cloud import storage  # imported lazily: not needed for local dev or tests

        return storage.Client().bucket(self._bucket_name)

    async def save(self, object_name: str, data: bytes, content_type: str | None) -> str:
        import anyio

        def _upload() -> None:
            blob = self._bucket.blob(object_name)
            blob.cache_control = "public, max-age=86400"
            blob.upload_from_string(data, content_type=content_type or "application/octet-stream")

        # The GCS client is synchronous; keep it off the event loop.
        await anyio.to_thread.run_sync(_upload)
        return self.public_url(object_name)

    async def delete(self, object_name: str) -> None:
        import anyio

        def _delete() -> None:
            self._bucket.blob(object_name).delete()

        await anyio.to_thread.run_sync(_delete)

    def public_url(self, object_name: str) -> str:
        return f"{self._base_url}/{object_name}"


def build_storage(settings: Settings) -> MediaStorage:
    if settings.media_bucket and not settings.is_local:
        return GcsMediaStorage(settings.media_bucket, settings.media_base_url)
    if settings.media_bucket and settings.media_base_url:
        # Local dev pointed at a real bucket — useful for verifying platform reachability early.
        return GcsMediaStorage(settings.media_bucket, settings.media_base_url)

    root = Path(settings.media_local_dir).resolve()
    base_url = settings.media_base_url or "http://localhost:8080/media"
    logger.warning("using_local_media_storage", extra={"path": str(root)})
    return LocalMediaStorage(root, base_url)


@lru_cache(maxsize=1)
def get_storage() -> MediaStorage:
    return build_storage(get_settings())
