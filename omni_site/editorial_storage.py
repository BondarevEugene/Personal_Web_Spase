"""Private editorial R2 object adapter with bounded, content-addressed uploads."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from threading import Lock

from botocore.exceptions import BotoCoreError, ClientError

from omni_site.editorial_media import MAX_IMAGE, read_blob

ENV = {
    "endpoint": "OMNI_MEDIA_S3_ENDPOINT",
    "bucket": "OMNI_MEDIA_S3_BUCKET",
    "access_key": "OMNI_MEDIA_S3_ACCESS_KEY",
    "secret_key": "OMNI_MEDIA_S3_SECRET_KEY",
    "region": "OMNI_MEDIA_S3_REGION",
}
PREFIX = "editorial/v1/"
MAX_PREFIX_BYTES = 300 * 1024 * 1024
MAX_PREFIX_OBJECTS = 2000
MAX_ENTRY_BYTES = 2 * 1024 * 1024
MAX_ENTRY_OBJECTS = 12
_ENDPOINT = re.compile(r"https://[0-9a-f]{32}\.r2\.cloudflarestorage\.com/?")
_BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
_KEY = re.compile(r"editorial/v1/[a-z0-9]+(?:-[a-z0-9]+)*/[0-9a-f]{64}\.jpg")
_WRITE_LOCK = Lock()
_PROVIDER_ERRORS = (BotoCoreError, ClientError, OSError, ValueError, TypeError, KeyError, ImportError)


class StorageUnavailable(RuntimeError):
    """Sanitized error; never disclose provider error objects or secret values."""


@dataclass(frozen=True)
class StorageConfig:
    endpoint: str
    bucket: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    region: str = "auto"


def _config() -> StorageConfig | None:
    values = {key: os.getenv(name, "").strip() for key, name in ENV.items()}
    if not any(values.values()):
        return None
    if not all(values.values()) or not (
        _ENDPOINT.fullmatch(values["endpoint"]) and _BUCKET.fullmatch(values["bucket"])
        and values["region"] == "auto"
        and 8 <= len(values["access_key"]) <= 256 and 8 <= len(values["secret_key"]) <= 256
        and all(not char.isspace() for key in ("access_key", "secret_key") for char in values[key])
    ):
        raise StorageUnavailable("Настройки R2 неполные или некорректные")
    return StorageConfig(**values)


@lru_cache(maxsize=1)
def _client(config: StorageConfig):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3", endpoint_url=config.endpoint.rstrip("/"),
        aws_access_key_id=config.access_key, aws_secret_access_key=config.secret_key,
        region_name=config.region,
        config=Config(
            signature_version="s3v4", s3={"addressing_style": "path"},
            connect_timeout=3, read_timeout=8,
            retries={"mode": "standard", "total_max_attempts": 2},
            request_checksum_calculation="when_required", response_checksum_validation="when_required",
        ),
    )


def _key(slug: str, digest: str) -> str:
    key = f"{PREFIX}{slug}/{digest}.jpg"
    if len(slug) > 80 or not _KEY.fullmatch(key):
        raise StorageUnavailable("Некорректный адрес медиафайла")
    return key


def _scan(client, bucket: str) -> tuple[list[tuple[str, int]], bool]:
    """List only this editorial prefix. Bound provider requests and result size."""
    result: list[tuple[str, int]] = []
    token = None
    for _ in range(2):
        args = {"Bucket": bucket, "Prefix": PREFIX, "MaxKeys": 1000}
        if token:
            args["ContinuationToken"] = token
        page = client.list_objects_v2(**args)
        objects = page.get("Contents", [])
        if not isinstance(objects, list) or len(objects) > 1000:
            raise StorageUnavailable("Некорректный ответ хранилища")
        for obj in objects:
            key, size = obj.get("Key"), obj.get("Size")
            if (
                not isinstance(key, str) or not key.startswith(PREFIX)
                or type(size) is not int or size < 0
            ):
                raise StorageUnavailable("Некорректный ответ хранилища")
            result.append((key, size))
        if not page.get("IsTruncated", False):
            return result, False
        next_token = page.get("NextContinuationToken")
        if not isinstance(next_token, str) or not next_token or next_token == token:
            raise StorageUnavailable("Некорректный ответ хранилища")
        token = next_token
    return result, True


def status(*, check: bool = False) -> dict:
    """No network call unless the authenticated operator explicitly checks."""
    result = {
        "state": "disabled", "label": "R2 не настроено · ограниченное хранение в БД",
        "count": None, "bytes": None, "truncated": False,
        "max_count": MAX_PREFIX_OBJECTS, "max_bytes": MAX_PREFIX_BYTES,
    }
    try:
        config = _config()
        if config is None:
            return result
        result.update(state="configured", label="R2 настроено · доступ не проверен")
        if check:
            records, truncated = _scan(_client(config), config.bucket)
            result.update(state="verified", label="R2: доступ на чтение подтверждён",
                          count=len(records), bytes=sum(size for _, size in records), truncated=truncated)
    except (StorageUnavailable, *_PROVIDER_ERRORS):
        result.update(state="unavailable", label="R2 недоступно или настройки неполные")
    return result


def _get(client, bucket: str, key: str, digest: str, size: int) -> bytes:
    response = client.get_object(Bucket=bucket, Key=key)
    body = response.get("Body")
    if body is None:
        raise StorageUnavailable("Изображение в хранилище недоступно")
    try:
        if response.get("ContentLength") != size or not 1 <= size <= MAX_IMAGE:
            raise StorageUnavailable("Размер изображения не соответствует метаданным")
        blob = body.read(MAX_IMAGE + 1)
    finally:
        body.close()
    if len(blob) != size or hashlib.sha256(blob).hexdigest() != digest:
        raise StorageUnavailable("Контрольная сумма изображения не совпадает")
    return blob


def persist(slug: str, item: dict, *, require_r2: bool = False) -> dict:
    """Write a verified immutable R2 object, then return metadata without bytes."""
    config = _config()
    if config is None:
        if require_r2:
            raise StorageUnavailable("Сначала настройте R2")
        return item  # Existing bounded mode is only used when *all* settings are absent.
    digest = item["sha256"]
    blob = read_blob(item, digest)
    if blob is None:
        raise StorageUnavailable("Не удалось проверить исходное изображение")
    key = _key(slug, digest)
    try:
        client = _client(config)
        # Serialize one process's quota check + write. Provider/account free limits
        # are independent; concurrent workers can race, so this is not a billing cap.
        with _WRITE_LOCK:
            objects, truncated = _scan(client, config.bucket)
            if truncated:
                raise StorageUnavailable("Достигнут лимит медиафайлов редакции")
            existing = dict(objects).get(key)
            if existing is not None:
                if existing != len(blob) or _get(client, config.bucket, key, digest, len(blob)) != blob:
                    raise StorageUnavailable("Существующий объект не соответствует изображению")
            else:
                related = [size for object_key, size in objects if object_key.startswith(f"{PREFIX}{slug}/")]
                if (
                    len(objects) >= MAX_PREFIX_OBJECTS
                    or sum(size for _, size in objects) + len(blob) > MAX_PREFIX_BYTES
                    or len(related) >= MAX_ENTRY_OBJECTS
                    or sum(related) + len(blob) > MAX_ENTRY_BYTES
                ):
                    raise StorageUnavailable("Достигнут лимит медиафайлов редакции")
                client.put_object(
                    Bucket=config.bucket, Key=key, Body=blob, ContentType="image/jpeg",
                    CacheControl="private, no-store", Metadata={"sha256": digest},
                    IfNoneMatch="*",
                )
                # Confirm actual bytes before a database snapshot can reference the object.
                _get(client, config.bucket, key, digest, len(blob))
    except StorageUnavailable:
        raise
    except _PROVIDER_ERRORS:
        raise StorageUnavailable("Не удалось сохранить или проверить изображение в R2") from None
    return {
        "storage": "r2", "key": key, "sha256": digest,
        "size": len(blob), "alt": item["alt"],
    }


def read(slug: str, item: dict, digest: str) -> bytes | None:
    if item.get("storage") != "r2":
        return read_blob(item, digest)
    if item.get("sha256") != digest:
        return None
    key = _key(slug, digest)
    if item.get("key") != key:
        return None
    config = _config()
    if config is None:
        raise StorageUnavailable("Хранилище опубликованного изображения не настроено")
    try:
        return _get(_client(config), config.bucket, key, digest, item["size"])
    except StorageUnavailable:
        raise
    except _PROVIDER_ERRORS:
        raise StorageUnavailable("Изображение временно недоступно") from None
