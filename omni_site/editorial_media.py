"""Bounded image data in the isolated editorial snapshot, never active content."""
from __future__ import annotations

import base64
import hashlib
import io
import re

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD = 5 * 1024 * 1024
MAX_IMAGE = 160 * 1024
MAX_IMAGES = 3
MAX_PIXELS = 12_000_000
MIMES = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
_HASH = re.compile(r"[a-f0-9]{64}")
_B64 = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_MAX_B64 = 4 * ((MAX_IMAGE + 2) // 3)
_R2_KEY = re.compile(r"editorial/v1/[a-z0-9]+(?:-[a-z0-9]+)*/[0-9a-f]{64}\.jpg")


def _alt(value: str) -> str:
    if not isinstance(value, str) or not 5 <= len(value.strip()) <= 180 or any(ord(c) < 32 for c in value):
        raise ValueError("Опишите изображение (5–180 символов)")
    return value.strip()


def validate_media(media: dict) -> dict:
    if not isinstance(media, dict) or len(media) > MAX_IMAGES:
        raise ValueError("До трёх изображений на материал")
    for slot, item in media.items():
        if not (
            isinstance(slot, str) and len(slot) == 1 and slot in "012345678"
            and isinstance(item, dict) and isinstance(item.get("sha256"), str) and _HASH.fullmatch(item["sha256"])
        ):
            raise ValueError("Недопустимые данные изображения")
        if set(item) == {"alt", "data", "sha256"}:
            valid = (
                isinstance(item["data"], str) and len(item["data"]) <= _MAX_B64
                and _B64.fullmatch(item["data"])
            )
        else:
            valid = (
                set(item) == {"alt", "storage", "key", "size", "sha256"}
                and item.get("storage") == "r2" and isinstance(item.get("key"), str)
                and len(item["key"]) <= 180 and _R2_KEY.fullmatch(item["key"])
                and item["key"].endswith("/" + item["sha256"] + ".jpg")
                and type(item.get("size")) is int and 1 <= item["size"] <= MAX_IMAGE
            )
        if not valid:
            raise ValueError("Недопустимые данные изображения")
        _alt(item["alt"])
    return media


def normalise(data: bytes, content_type: str, alt: str) -> dict:
    alt = _alt(alt)
    if not data or len(data) > MAX_UPLOAD:
        raise ValueError("Файл должен быть не больше 5 МБ")
    if content_type not in MIMES:
        raise ValueError("Поддерживаются JPG, PNG и WebP")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if (
                image.format != MIMES[content_type] or image.width * image.height > MAX_PIXELS
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError("Недопустимый формат, размер или анимация изображения")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image)
            image.load()
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                canvas = Image.new("RGB", rgba.size, "white")
                canvas.paste(rgba, mask=rgba.getchannel("A"))
            else:
                canvas = image.convert("RGB")
            # Re-encode without original EXIF, metadata or active payload.
            canvas.thumbnail((1440, 1440))
            for size, quality in ((1440, 82), (1080, 78), (840, 70), (640, 62), (480, 55)):
                canvas.thumbnail((size, size))
                output = io.BytesIO()
                canvas.save(output, format="JPEG", quality=quality, optimize=True)
                blob = output.getvalue()
                if len(blob) <= MAX_IMAGE:
                    return {
                        "alt": alt, "data": base64.b64encode(blob).decode("ascii"),
                        "sha256": hashlib.sha256(blob).hexdigest(),
                    }
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("Не удалось прочитать изображение") from exc
    raise ValueError("Изображение не удалось безопасно сжать")


def read_blob(item: dict, digest: str) -> bytes | None:
    try:
        if item["sha256"] != digest:
            return None
        data = base64.b64decode(item["data"], validate=True)
        if len(data) > MAX_IMAGE or hashlib.sha256(data).hexdigest() != digest:
            return None
        return data
    except (KeyError, TypeError, ValueError):
        return None


def public_links(slug: str, media: dict) -> dict:
    return {
        int(slot): (f"/journal/{slug}/media/{slot}/{item['sha256']}", item["alt"])
        for slot, item in media.items()
    }


def preview_links(slug: str, media: dict) -> dict:
    return {
        int(slot): (f"/support/content/entries/{slug}/media/{slot}/{item['sha256']}", item["alt"])
        for slot, item in media.items()
    }
