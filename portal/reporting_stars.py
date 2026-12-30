"""Read-only treasury observations. Never create orders, transfers or withdrawals."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import httpx

from portal.bot_finance import source_configuration

STARS_PATH = "/internal/omni/v1/stars?scope=balance"
BALANCE = "/api/v4/main-account/balance"
HISTORY = "/api/v4/main-account/history"
RATE_USD = Decimal("0.013")
MAX_BYTES = 512 * 1024
_lock = threading.Lock()
_last_nonce = 0


def decimal(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise TypeError("Invalid amount")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError("Invalid amount") from None
    if not result.is_finite() or abs(result) > Decimal(1000000000000000):
        raise ValueError("Invalid amount")
    return result


def estimate(stars, usd_uah):
    return (decimal(stars) * RATE_USD * decimal(usd_uah)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def read_json(client, method, url, **kwargs):
    with client.stream(method, url, **kwargs) as response:
        response.raise_for_status()
        if response.headers.get("content-type", "").split(";")[0] != "application/json":
            raise ValueError("Invalid response")
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("Response too large")
        return json.loads(data)


def read_bot(client, source):
    result = {"title": source.title, "key": source.bot_key, "state": "unavailable"}
    try:
        stamp = str(int(time.time()))
        message = f"{stamp}.GET.{STARS_PATH}".encode("ascii")
        headers = {
            "X-Omni-Timestamp": stamp,
            "X-Omni-Signature": hmac.new(source.read_key.encode("ascii"), message, hashlib.sha256).hexdigest(),
        }
        data = read_json(client, "GET", source.origin + STARS_PATH, headers=headers)
        if data["version"] != 1 or data["bot_key"] != source.bot_key:
            raise ValueError("Wrong source")
        generated = datetime.fromisoformat(data["generated_at"])
        if generated.tzinfo is None or abs(datetime.now(UTC) - generated) > timedelta(minutes=5):
            raise ValueError("Stale source")
        rows = data["transactions"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("Invalid history")
        clean = []
        for row in rows:
            direction = row["direction"]
            if direction not in ("in", "out"):
                raise ValueError("Invalid direction")
            amount = decimal(row["amount"])
            if amount < 0:
                raise ValueError("Invalid amount")
            at = datetime.fromtimestamp(row["date"], UTC)
            clean.append({
                "date": at, "direction": direction, "amount": amount,
                "kind": str(row["kind"])[:40], "state": str(row.get("state", ""))[:24],
                "id": str(row["id"])[:128],
                "earliest_review": at + timedelta(days=21) if direction == "in" and row["kind"] == "invoice_payment" else None,
            })
        result.update(state="ok", balance=decimal(data["balance"]), transactions=clean,
                      generated=generated, truncated=data.get("truncated", True) is not False)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError, OSError):
        pass
    return result


def nonce():
    global _last_nonce
    with _lock:
        _last_nonce = max(time.time_ns() // 1_000_000, _last_nonce + 1)
        return _last_nonce


def wb_read(client, path, key, secret, **params):
    if path not in (BALANCE, HISTORY):
        raise ValueError("Only read endpoints are supported")
    body = json.dumps({"request": path, "nonce": nonce(), **params}, separators=(",", ":")).encode()
    payload = base64.b64encode(body)
    headers = {
        "Content-Type": "application/json",
        "X-TXC-APIKEY": key,
        "X-TXC-PAYLOAD": payload.decode(),
        "X-TXC-SIGNATURE": hmac.new(secret.encode(), payload, hashlib.sha512).hexdigest(),
    }
    return read_json(client, "POST", "https://whitebit.com" + path, headers=headers, content=body)


def whitebit_configured():
    return bool(os.getenv("OMNI_WHITEBIT_READ_KEY", "").strip() and
                os.getenv("OMNI_WHITEBIT_READ_SECRET", "").strip())


def read_whitebit(client):
    key = os.getenv("OMNI_WHITEBIT_READ_KEY", "").strip()
    secret = os.getenv("OMNI_WHITEBIT_READ_SECRET", "").strip()
    if not key or not secret:
        return {"state": "not_configured"}
    result = {"state": "unavailable"}
    try:
        data = wb_read(client, BALANCE, key, secret)
        balances = {asset: decimal(data[asset]["main_balance"]) if asset in data else None
                    for asset in ("TON", "USDT", "UAH")}
        result.update(state="ok", balances=balances, history=[], history_errors=[])
        for ticker, direction in (("TON", 1), ("UAH", 2)):
            try:
                response = wb_read(client, HISTORY, key, secret, ticker=ticker,
                                   transactionMethod=direction, offset=0, limit=100)
                rows = response["records"]
                if not isinstance(rows, list) or len(rows) > 100:
                    raise ValueError("Invalid history")
                clean = []
                for row in rows:
                    if row["ticker"] != ticker or row["method"] != direction:
                        raise ValueError("Unexpected asset or direction")
                    clean.append({
                        "date": datetime.fromtimestamp(row["createdAt"], UTC),
                        "asset": ticker, "direction": direction,
                        "amount": decimal(row["amount"]), "fee": decimal(row["fee"]),
                        "status": int(row["status"]), "id": str(row["transaction_id"])[:128],
                    })
                result["history"].extend(clean)
                if response.get("total", 101) > len(rows):
                    result["history_errors"].append(f"{ticker}: показаны только первые 100 записей")
            except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError, OSError):
                result["history_errors"].append(f"{ticker}: история недоступна")
        result["history"].sort(key=lambda x: x["date"], reverse=True)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError, OSError):
        pass
    return result


def read(use_whitebit):
    with httpx.Client(timeout=httpx.Timeout(13.0, connect=3), follow_redirects=False, trust_env=False) as client:
        with ThreadPoolExecutor(max_workers=4) as pool:
            bots = list(pool.map(lambda s: read_bot(client, s), source_configuration()))
        exchange = read_whitebit(client) if use_whitebit else {"state": "not_requested"}
    return bots, exchange
