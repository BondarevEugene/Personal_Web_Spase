"""Control Plane presentation contract v1. Mirrored in Food_Porn."""
from __future__ import annotations

import json
import unicodedata

PATH = "/internal/owned-bots/food-porn/presentation/v1"
DOMAIN = b"BOT-PRESENTATION-V1\n"
RECEIPT = b"BOT-PRESENTATION-RECEIPT-V1\n"
LANGUAGES = ("uk", "ru", "en")
FIELDS = {
    "home_menu": 48, "home_examples": 48, "home_gift": 48, "home_book": 48,
    "home_headline": 100, "home_intro": 450,
    "meal_title": 120, "mood_title": 120, "appearance_title": 120,
    "payment_card": 48,
}
MAX_PAYLOAD = 24_576


def empty_content():
    return {
        "locales": {lang: dict.fromkeys(FIELDS, "") for lang in LANGUAGES},
        "bold_headline": True,
        "wayforpay_first": False,
    }


def validate_content(value):
    if type(value) is not dict or set(value) != {"locales", "bold_headline", "wayforpay_first"}:
        raise ValueError("Invalid content schema")
    if any(type(value[key]) is not bool for key in ("bold_headline", "wayforpay_first")):
        raise ValueError("Invalid presentation flag")
    locales = value["locales"]
    if type(locales) is not dict or set(locales) != set(LANGUAGES):
        raise ValueError("Exactly three locales required")
    result = empty_content()
    for lang in LANGUAGES:
        row = locales[lang]
        if type(row) is not dict or set(row) != set(FIELDS):
            raise ValueError("Invalid field set")
        for field, max_length in FIELDS.items():
            item = row[field]
            if type(item) is not str or item != item.strip() or len(item) > max_length:
                raise ValueError(f"Invalid field: {lang}/{field}")
            # Plain copy only; actual renderer controls markup, callback, link and test labels.
            if any(
                (unicodedata.category(ch).startswith("C") and ch not in ("\u200d",)
                 and not (field == "home_intro" and ch == "\n"))
                or (ch in "<>") for ch in item
            ):
                raise ValueError(f"Unsupported characters: {lang}/{field}")
            result["locales"][lang][field] = item
    for key in ("bold_headline", "wayforpay_first"):
        result[key] = value[key]
    return result


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def decode_release(raw):
    if len(raw) > MAX_PAYLOAD:
        raise ValueError("Payload too large")
    value = json.loads(raw)
    if type(value) is not dict or set(value) != {"version", "content"}:
        raise ValueError("Invalid release")
    version = value["version"]
    if type(version) is not int or not 0 <= version < 2**31:
        raise ValueError("Invalid version")
    content = validate_content(value["content"])
    if not version and content != empty_content():
        raise ValueError("Version zero is reserved")
    return version, content


PROVIDERS = {
    "wayforpay": ("configured", "test", "missing", "unknown"),
    "mono": ("configured", "missing", "unknown"),
    "portmone": ("configured", "missing", "unknown"),
    "stars": ("local", "unknown"),
}


def validate_inventory(value):
    if type(value) is not dict or set(value) != set(PROVIDERS):
        raise ValueError("Invalid provider inventory")
    if any(type(value[key]) is not str or value[key] not in allowed for key, allowed in PROVIDERS.items()):
        raise ValueError("Invalid provider status")
    return dict(value)
