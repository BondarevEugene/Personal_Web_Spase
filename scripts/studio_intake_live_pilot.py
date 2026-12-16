"""Standalone, single-application acceptance harness; never imported by server.py."""
from __future__ import annotations

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Annotated
from urllib.parse import quote

import httpx
from aiogram import Bot, Dispatcher
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from fastapi import Depends, FastAPI, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from portal.models import GrowthLead
from scripts.studio_intake_pilot import SYNTHETIC
from scripts.studio_intake_pipeline import PilotPipeline, queue

EVENT = "constructor-live-pilot-v1"
TAB = "Pilot"
MARKER = "OMNIFACTORY_PILOT_ONLY"
# Accept a dedicated test username, never the studio or menu bot.
TEST_USERNAME = re.compile(r"omni[a-z0-9_]*pilot[a-z0-9_]*bot\Z", re.IGNORECASE)
STATUS = {"pending": "В очереди", "retry": "Нужен повтор", "delivered": "Строка подтверждена"}
CARD_AUTH = HTTPBasic()
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


class PilotSheet:
    """Only a marked, dedicated tab; exact-row RAW write and readback."""

    def __init__(self, spreadsheet_id: str, client: httpx.Client):
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", spreadsheet_id):
            raise ValueError("Set a dedicated pilot spreadsheet ID")
        self.base = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/"
        self.client = client

    def _request(self, method: str, cells: str, **kwargs) -> dict:
        url = self.base + quote(f"{TAB}!{cells}", safe="")
        try:
            response = self.client.request(method, url, **kwargs)
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise TypeError("Invalid response")
            return result
        except (httpx.HTTPError, TypeError, ValueError):
            # Never expose headers, provider bodies, tokens or error URLs.
            raise OSError("Test spreadsheet unavailable") from None

    def preflight(self):
        values = self._request("GET", "A1").get("values")
        if values != [[MARKER]]:
            raise ValueError("Missing pilot marker in Pilot!A1")

    def write(self, row_number: int, lead_id: str, topic: str):
        if row_number != 1:
            raise ValueError("This pilot authorizes one row only")
        self.preflight()
        cells = "A2:B2"
        expected = [[lead_id, topic]]
        existing = self._request("GET", cells).get("values", [])
        if existing != expected:
            if existing not in ([], [[]]):
                raise ValueError("Reserved pilot row already contains different values")
            self._request("PUT", cells, params={"valueInputOption": "RAW"},
                          json={"majorDimension": "ROWS", "values": expected})
        if self._request("GET", cells).get("values") != expected:
            raise OSError("Test row not confirmed")


class LivePilot:
    def __init__(self, flow: PilotPipeline, sheet: PilotSheet):
        self.flow = flow
        self.sheet = sheet

    def lead(self):
        with Session(self.flow.crm) as db:
            key = db.scalar(select(queue.c.lead_id).where(queue.c.event_id == EVENT))
            return db.get(GrowthLead, key) if key else None

    def retry(self):
        lead = self.lead()
        return self.flow.deliver(lead.id, writer=self.sheet.write) if lead else None

    def confirm(self):
        result = self.flow.accept(EVENT, inputs=SYNTHETIC, choices={"welcome": 0, "consent": 0})
        # Repeated Telegram commands never write a second record or auto-retry.
        if result["duplicate"]:
            return self.flow.progress(result["lead_id"])
        return self.retry()


def is_test_chat(message: Message, operator: int) -> bool:
    return (message.chat.type == ChatType.PRIVATE and message.chat.id == operator
            and message.from_user is not None and message.from_user.id == operator)


def build_dispatcher(pilot: LivePilot, operator: int):
    dp = Dispatcher(disable_fsm=True)

    @dp.message(CommandStart())
    async def explain(message: Message):
        if is_test_chat(message, operator):
            await message.answer("Закрытый пилот OmniFactory. /confirm_test сохраняет одну вымышленную заявку.")

    @dp.message(Command("confirm_test"))
    async def confirm(message: Message):
        if not is_test_chat(message, operator):
            return
        result = await asyncio.to_thread(pilot.confirm)
        await message.answer("Тестовая заявка: " + STATUS[result["status"]])

    return dp


def create_app(pilot: LivePilot, password: str, *, lifespan=None):
    if len(password) < 24:
        raise ValueError("Set a private pilot password of at least 24 characters")
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    csrf = token_urlsafe(32)

    def operator(credentials: Annotated[HTTPBasicCredentials, Depends(CARD_AUTH)]):
        valid = compare_digest(credentials.password.encode(), password.encode())
        if not valid or credentials.username != "pilot":
            raise HTTPException(401, "Sign in", headers={"WWW-Authenticate": "Basic", **SECURITY_HEADERS})

    @app.get("/", dependencies=[Depends(operator)])
    def card():
        lead = pilot.lead()
        details = "<p>Ожидает подтверждения из тестового Telegram-бота.</p>"
        if lead:
            job = pilot.flow.progress(lead.id)
            details = (
                f"<p>Заявка <code>{escape(lead.id)}</code></p>"
                f"<h2>{escape(lead.name)} · {escape(lead.topic)}</h2>"
                f"<p>Выгрузка: {STATUS[job['status']]}. Попыток: {job['attempts']}.</p>"
            )
            if job["status"] != "delivered":
                details += (f'<form method="post" action="/retry"><input type="hidden" name="csrf"'
                            f' value="{csrf}"><button>Повторить выгрузку</button></form>')
        return HTMLResponse(
            '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport"'
            ' content="width=device-width,initial-scale=1"><title>Пилот Growth CRM</title>'
            '<style>body{margin:0;background:#0f1117;color:#eef0f7;font:16px system-ui}'
            'main{max-width:580px;margin:36px auto;padding:24px;background:#1b1c27;border-radius:24px}'
            'button{background:#b9a1ff;color:#181123;border:0;border-radius:12px;padding:14px}'
            'code{overflow-wrap:anywhere}</style><main><small>OmniFactory · тестовый контур</small>'
            f"<h1>Заявка Growth CRM</h1>{details}</main></html>", headers=SECURITY_HEADERS,
        )

    @app.post("/retry", dependencies=[Depends(operator)])
    def retry(csrf_value: Annotated[str, Form(alias="csrf")]):
        if not compare_digest(csrf_value.encode(), csrf.encode()):
            raise HTTPException(403, "Invalid form")
        if pilot.retry() is None:
            raise HTTPException(404, "No test application")
        return RedirectResponse("/", status_code=303, headers=SECURITY_HEADERS)

    return app


async def verify_test_bot(bot: Bot, expected: str):
    account = await bot.get_me()
    if account.username is None or not TEST_USERNAME.fullmatch(expected) or (
        account.username.casefold() != expected.casefold()
    ):
        raise RuntimeError("Configured token does not match the dedicated pilot bot")
    if (await bot.get_webhook_info()).url:
        raise RuntimeError("Pilot bot already has a webhook; it was not changed")


def application():
    """Uvicorn factory; defaults to disabled, with no production URL fallback."""
    if os.getenv("OMNI_INTAKE_PILOT_ENABLED") != "1":
        raise RuntimeError("Pilot is disabled")
    if os.getenv("OMNI_PORTAL_DATABASE_URL") or os.getenv("OMNI_PORTAL_MIGRATION_URL"):
        raise RuntimeError("Use a standalone service without portal database variables")
    expected = os.environ["OMNI_PILOT_BOT_USERNAME"].lstrip("@")
    if not TEST_USERNAME.fullmatch(expected):
        raise RuntimeError("A dedicated OmniFactory pilot bot is required")
    operator = int(os.environ["OMNI_PILOT_CHAT_ID"])
    if operator < 1:
        raise RuntimeError("Use a private operator chat")
    directory = Path(os.environ["OMNI_PILOT_DATA_DIR"]).resolve(strict=True)
    if not directory.is_dir() or directory.name != "omni-intake-pilot":
        raise RuntimeError("Use a dedicated omni-intake-pilot data directory")
    if os.getenv("RAILWAY_ENVIRONMENT_ID"):
        mount_raw = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
        if not mount_raw or not directory.is_relative_to(Path(mount_raw).resolve(strict=True)):
            raise RuntimeError("Pilot data directory must be under the dedicated Railway volume")

    flow = PilotPipeline(directory)
    http = httpx.Client(headers={"Authorization": "Bearer " + os.environ["OMNI_PILOT_GOOGLE_TOKEN"]},
                        timeout=7, follow_redirects=False, trust_env=False)
    sheet = PilotSheet(os.environ["OMNI_PILOT_SHEET_ID"], http)
    pilot = LivePilot(flow, sheet)

    @asynccontextmanager
    async def lifespan(_app):
        # Provider transport exceptions can contain the token-bearing Telegram URL.
        # The isolated process exposes only sanitized startup/status messages.
        for name in ("aiogram.dispatcher", "aiogram.event", "httpx", "httpcore"):
            logging.getLogger(name).disabled = True
        async with Bot(os.environ["OMNI_PILOT_BOT_TOKEN"]) as bot:
            try:
                await verify_test_bot(bot, expected)
                await asyncio.to_thread(sheet.preflight)
            except (OSError, ValueError, RuntimeError, TelegramAPIError):
                http.close()
                flow.close()
                raise RuntimeError("Pilot preflight failed; verify dedicated bot, volume and test sheet") from None
            dp = build_dispatcher(pilot, operator)
            task = asyncio.create_task(dp.start_polling(
                bot, handle_signals=False, close_bot_session=False, handle_as_tasks=False,
            ))
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                http.close()
                flow.close()

    return create_app(pilot, os.environ["OMNI_PILOT_CARD_PASSWORD"], lifespan=lifespan)
