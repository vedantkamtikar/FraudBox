import io
import os
import socket
import time
import logging
from pathlib import Path
from typing import Any, Optional
from minio import Minio
from minio.error import S3Error
from src.config import settings

logger = logging.getLogger(__name__)

LOCAL_STORAGE_DIR = Path(__file__).resolve().parent.parent / "data" / "artifacts"
_MINIO_AVAIL_CACHE = {"ts": 0.0, "val": False}


def get_local_storage_dir() -> Path:
    """Resolve artifact directory, supporting FRAUDBOX_ARTIFACTS_DIR override for tests."""
    override = os.getenv("FRAUDBOX_ARTIFACTS_DIR", "").strip()
    return Path(override) if override else LOCAL_STORAGE_DIR


def is_minio_available() -> bool:
    """Check if MinIO server is reachable using a fast TCP probe (cached 30s)."""
    now = time.monotonic()
    if now - _MINIO_AVAIL_CACHE["ts"] < 30.0:
        return _MINIO_AVAIL_CACHE["val"]

    avail = False
    try:
        host_port = settings.minio_endpoint.replace("http://", "").replace("https://", "")
        host, _, port_str = host_port.partition(":")
        port = int(port_str) if port_str else (443 if settings.minio_secure else 9000)
        with socket.create_connection((host, port), timeout=0.3):
            pass
        client = Minio(
            endpoint=settings.minio_endpoint,
            access_key=settings.minio_root_user,
            secret_key=settings.minio_root_password,
            secure=settings.minio_secure,
        )
        client.bucket_exists(settings.minio_bucket)
        avail = True
    except Exception:
        avail = False

    _MINIO_AVAIL_CACHE["ts"] = now
    _MINIO_AVAIL_CACHE["val"] = avail
    return avail


def get_minio_client() -> Minio:
    """Initialize and return a MinIO client instance."""
    return Minio(
        endpoint=settings.minio_endpoint,
        access_key=settings.minio_root_user,
        secret_key=settings.minio_root_password,
        secure=settings.minio_secure,
    )


def ensure_bucket_exists(bucket_name: str = None) -> bool:
    """Ensure the target bucket exists in MinIO or local artifact store."""
    bucket = bucket_name or settings.minio_bucket
    if is_minio_available():
        client = get_minio_client()
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
        return True
    else:
        bucket_dir = get_local_storage_dir() / bucket
        bucket_dir.mkdir(parents=True, exist_ok=True)
        return True


def store_artifact(
    object_name: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    bucket_name: str = None,
) -> str:
    """Store raw artifact bytes in MinIO or local fallback and return the S3 reference path."""
    bucket = bucket_name or settings.minio_bucket
    if is_minio_available():
        client = get_minio_client()
        stream = io.BytesIO(data)
        client.put_object(
            bucket_name=bucket,
            object_name=object_name,
            data=stream,
            length=len(data),
            content_type=content_type,
        )
        return f"s3://{bucket}/{object_name}"
    else:
        file_path = get_local_storage_dir() / bucket / object_name
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "wb") as f:
            f.write(data)
        return f"s3://{bucket}/{object_name}"


def get_artifact(object_name: str, bucket_name: str = None) -> bytes:
    """Retrieve raw artifact bytes from MinIO or local fallback."""
    bucket = bucket_name or settings.minio_bucket
    if is_minio_available():
        client = get_minio_client()
        response = client.get_object(bucket_name=bucket, object_name=object_name)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()
    else:
        file_path = LOCAL_STORAGE_DIR / bucket / object_name
        with open(file_path, "rb") as f:
            return f.read()


def store_raw_entry_artifact(prefix: str, title: str, payload: Any, ext: str = "json", content_type: str = "application/json") -> Optional[str]:
    """Safely persist a raw collector payload under a sanitized slug key, returning the URI or None."""
    try:
        raw_bytes = payload.encode("utf-8") if isinstance(payload, str) else str(payload).encode("utf-8")
        safe_slug = "".join(c for c in (title or "untitled")[:40] if c.isalnum() or c in ("-", "_")).strip() or "item"
        return store_artifact(f"{prefix}/{safe_slug}.{ext}", raw_bytes, content_type=content_type)
    except Exception as e:
        logger.warning(f"Could not store raw {prefix} artifact: {e}")
        return None
