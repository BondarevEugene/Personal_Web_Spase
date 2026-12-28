"""Bounded Food_Porn commerce policy. Identical contract on the runtime."""
from __future__ import annotations

import json
import re
from decimal import Decimal

PATH = "/internal/owned-bots/food-porn/commerce/v1"
DOMAIN = b"BOT-COMMERCE-V1\n"
RECEIPT = b"BOT-COMMERCE-RECEIPT-V1\n"
SIGNATURE_HEADER = "X-Commerce-Signature"
MAX_PAYLOAD = 4096
MAX_RECEIPT = 2048
MODES = ("local", "override", "pause")


def empty_content():
    return {"menu_wayforpay": {"mode": "local", "price_uah": None}}


def amount(value):
    if type(value) is not str or not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})\.[0-9]{2}", value):
        raise ValueError("Use a positive decimal amount with two places")
    if not Decimal("0.01") <= Decimal(value) <= Decimal("100000.00"):
        raise ValueError("Price outside allowed range")
    return value


def validate_content(value):
    if type(value) is not dict or set(value) != {"menu_wayforpay"}:
        raise ValueError("Unsupported commerce resource")
    item = value["menu_wayforpay"]
    if type(item) is not dict or set(item) != {"mode", "price_uah"}:
        raise ValueError("Invalid commerce policy")
    mode, price = item["mode"], item["price_uah"]
    if type(mode) is not str or mode not in MODES:
        raise ValueError("Invalid mode")
    if mode == "override":
        amount(price)
    elif price is not None:
        raise ValueError("Only override carries a price")
    return {"menu_wayforpay": {"mode": mode, "price_uah": price}}


def empty_inventory():
    return {"opted_in": False, "gateway": "unknown", "default_uah": None}


def validate_inventory(value):
    if type(value) is not dict or set(value) != set(empty_inventory()):
        raise ValueError("Invalid inventory")
    if type(value["opted_in"]) is not bool or value["gateway"] not in ("unknown", "missing", "test", "configured"):
        raise ValueError("Invalid gateway readiness")
    if value["default_uah"] is not None:
        amount(value["default_uah"])
    return dict(value)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def decode_release(raw):
    if len(raw) > MAX_PAYLOAD:
        raise ValueError("Payload too large")
    value = json.loads(raw)
    if type(value) is not dict or set(value) != {"version", "content"}:
        raise ValueError("Invalid release")
    version = value["version"]
    if type(version) is not int or not 0 <= version < 2**31:
        raise ValueError("Invalid version")
    policy = validate_content(value["content"])
    if version == 0 and policy != empty_content():
        raise ValueError("Version zero reserved")
    return version, policy
