"""Omnichannel presentation/diagnostic contract v1. Mirrored in Food_Porn."""
from __future__ import annotations

import json
import re
import unicodedata

PATH = "/internal/owned-bots/food-porn/channels/v1"
DOMAIN = b"BOT-CHANNELS-V1\n"
RECEIPT = b"BOT-CHANNELS-RECEIPT-V1\n"
SIGNATURE_HEADER = "X-Channels-Signature"
MAX_PAYLOAD = 32768
MAX_RECEIPT = 8192
LANGUAGES = ("uk", "ru", "en")
FIELDS = {"welcome": 240, "cta": 80}
CHANNELS = {
    "whatsapp": ("meta_verify", "meta_signature", "meta_version", "delivery_token", "destination", "signed_link"),
    "messenger": ("meta_verify", "meta_signature", "meta_version", "delivery_token", "signed_link"),
    "instagram": ("meta_verify", "meta_signature", "meta_version", "delivery_token", "destination", "signed_link"),
    "viber": ("shared_token", "sender_name", "signed_link"),
    "slack": ("signing_secret", "delivery_token", "signed_link"),
    "discord": ("interaction_key", "signed_link"),
}
DEFAULT_CTA = {
    "uk": "💛 Відкрийте майстерню Food Porn",
    "ru": "💛 Откройте мастерскую Food Porn",
    "en": "💛 Open the Food Porn gift studio",
}


def empty_content():
    return {
        "channels": {
            channel: {"fallback": "en", "locales": {lang: dict.fromkeys(FIELDS, "") for lang in LANGUAGES}}
            for channel in CHANNELS
        },
        "suppress_whatsapp_preview": False,
    }


def _copy(value, field):
    if type(value) is not str or value != value.strip() or len(value) > FIELDS[field]:
        raise ValueError("Invalid text length")
    if any(
        ch in "<>@" or (unicodedata.category(ch).startswith("C") and ch != "\u200d")
        for ch in value
    ):
        raise ValueError("Plain text only; no mentions or markup")
    if re.search(r"(://|\b(?:https?|ftp|file|tel|mailto|javascript|data):|\bwww\.|\b[\w-]+\.[\w-]*[^\W\d_][\w-]*\b)", value, re.IGNORECASE):
        raise ValueError("Only the runtime's signed Mini App link is allowed")
    return value


def validate_content(value):
    if type(value) is not dict or set(value) != {"channels", "suppress_whatsapp_preview"}:
        raise ValueError("Invalid content schema")
    if type(value["suppress_whatsapp_preview"]) is not bool:
        raise ValueError("Invalid preview flag")
    channels = value["channels"]
    if type(channels) is not dict or set(channels) != set(CHANNELS):
        raise ValueError("Invalid channel set")
    result = empty_content()
    for channel in CHANNELS:
        item = channels[channel]
        if type(item) is not dict or set(item) != {"fallback", "locales"} or item["fallback"] not in LANGUAGES:
            raise ValueError("Invalid channel settings")
        result["channels"][channel]["fallback"] = item["fallback"]
        locales = item["locales"]
        if type(locales) is not dict or set(locales) != set(LANGUAGES):
            raise ValueError("Exactly three locales required")
        for lang in LANGUAGES:
            row = locales[lang]
            if type(row) is not dict or set(row) != set(FIELDS):
                raise ValueError("Invalid field set")
            result["channels"][channel]["locales"][lang] = {
                field: _copy(row[field], field) for field in FIELDS
            }
    result["suppress_whatsapp_preview"] = value["suppress_whatsapp_preview"]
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


def empty_inventory():
    # Unknown is not equivalent to missing or unauthorized.
    return {
        channel: {"checks": dict.fromkeys(checks), "activity": {"state": "unknown", "at": None}}
        for channel, checks in CHANNELS.items()
    }


def validate_inventory(value):
    if type(value) is not dict or set(value) != set(CHANNELS):
        raise ValueError("Invalid channel inventory")
    result = {}
    for channel, checks in CHANNELS.items():
        item = value[channel]
        if type(item) is not dict or set(item) != {"checks", "activity"}:
            raise ValueError("Invalid inventory fields")
        flags = item["checks"]
        if type(flags) is not dict or set(flags) != set(checks):
            raise ValueError("Invalid readiness checks")
        if any(flag is not None and type(flag) is not bool for flag in flags.values()):
            raise ValueError("Invalid readiness result")
        activity = item["activity"]
        if type(activity) is not dict or set(activity) != {"state", "at"}:
            raise ValueError("Invalid activity status")
        state, at = activity["state"], activity["at"]
        if state not in ("unknown", "accepted", "handled", "error"):
            raise ValueError("Invalid activity state")
        if state == "unknown":
            if at is not None:
                raise ValueError("Unknown activity cannot have a timestamp")
        elif type(at) is not int or not 0 < at < 2**40 or at % 60:
            raise ValueError("Invalid observation time")
        result[channel] = {"checks": dict(flags), "activity": dict(activity)}
    return result
