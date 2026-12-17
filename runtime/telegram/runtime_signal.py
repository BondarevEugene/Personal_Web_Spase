"""Opt-in report of this application's own readiness; never sends Telegram messages."""
import asyncio
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import aiohttp

ENV_URL = "OMNI_RUNTIME_SIGNAL_URL"
ENV_KEY = "OMNI_RUNTIME_SIGNAL_KEY"
PATH = re.compile(r"/api/v1/cloud/resources/runtime-signal/[0-9a-f-]{36}", re.ASCII)
KEY = re.compile(r"[0-9a-f]{64}", re.ASCII)


@dataclass(frozen=True)
class SignalTarget:
    url: str
    key: str = field(repr=False)


def signal_target() -> SignalTarget | None:
    url, key = os.getenv(ENV_URL, ""), os.getenv(ENV_KEY, "")
    if not url or not KEY.fullmatch(key):
        return None
    try:
        target = urlsplit(url)
        if (
            target.scheme != "https" or not target.hostname or target.port not in (None, 443)
            or target.username or target.password or target.query or target.fragment
            or not PATH.fullmatch(target.path)
        ):
            return None
    except ValueError:
        return None
    return SignalTarget(url, key)


async def report_readiness(target: SignalTarget, ready) -> None:
    """Isolate connectivity problems from the runtime and do not log token-bearing errors."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4), trust_env=False) as session:
        while True:
            try:
                async with session.post(
                    target.url, headers={"Authorization": "Bearer " + target.key},
                    json={"state": "ready" if ready() else "degraded"}, allow_redirects=False,
                ):
                    pass
            except (aiohttp.ClientError, TimeoutError):
                pass
            await asyncio.sleep(60)
