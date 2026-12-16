import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from aiogram import Bot
from aiogram.enums import ChatType
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update, User
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from scripts.studio_intake_live_pilot import (
    MARKER,
    LivePilot,
    PilotSheet,
    application,
    build_dispatcher,
    create_app,
    verify_test_bot,
)
from scripts.studio_intake_pipeline import PilotPipeline, queue

PASSWORD = "unique-test-card-password-123"
CHAT = 4242
FIXTURE_ID = "TEST_FIXTURE_SPREADSHEET_123"


class GoogleFixture:
    def __init__(self):
        self.row = []
        self.puts = 0
        self.marker = MARKER
        self.lose_first_ack = False

    def handle(self, request):
        assert request.url.host == "sheets.googleapis.com"
        if request.url.path.endswith("Pilot!A1"):
            return httpx.Response(200, json={"values": [[self.marker]]})
        assert request.url.path.endswith("Pilot!A2:B2")
        if request.method == "GET":
            return httpx.Response(200, json={"values": self.row})
        assert request.method == "PUT" and request.url.params["valueInputOption"] == "RAW"
        self.puts += 1
        self.row = request.read()
        import json

        self.row = json.loads(self.row)["values"]
        assert len(self.row) == 1 and len(self.row[0]) == 2
        if self.lose_first_ack:
            self.lose_first_ack = False
            raise httpx.ReadTimeout("test lost acknowledgement")
        return httpx.Response(200, json={"updatedRows": 1})


@pytest.fixture
def setup(tmp_path):
    flow = PilotPipeline(tmp_path)
    google = GoogleFixture()
    with httpx.Client(transport=httpx.MockTransport(google.handle)) as client:
        yield LivePilot(flow, PilotSheet(FIXTURE_ID, client)), google
    flow.close()


def test_sheet_wrong_marker_or_nonempty_row_never_overwrites(setup):
    pilot, google = setup
    google.marker = "Unrelated"
    with pytest.raises(ValueError, match="marker"):
        pilot.sheet.write(1, "id", "topic")
    google.marker = MARKER
    google.row = [["someone else's record"]]
    with pytest.raises(ValueError, match="different values"):
        pilot.sheet.write(1, "id", "topic")
    assert google.puts == 0


async def _exercise_telegram_dispatcher(pilot):
    dp = build_dispatcher(pilot, CHAT)
    async with Bot("123456:synthetic") as bot:
        sender = AsyncMock(return_value=True)
        bot.session.make_request = sender

        async def send(update_id, *, chat_id=CHAT, user_id=CHAT, kind=ChatType.PRIVATE):
            await dp.feed_update(bot, Update(
                update_id=update_id,
                message=Message(
                    message_id=update_id, date=datetime.now(UTC),
                    chat=Chat(id=chat_id, type=kind),
                    from_user=User(id=user_id, is_bot=False, first_name="Demo"),
                    text="/confirm_test",
                ),
            ))

        await send(1, chat_id=100, user_id=100)
        await send(2, kind=ChatType.GROUP)
        assert pilot.lead() is None and sender.await_count == 0
        await send(3)
        await send(4)
        assert all(isinstance(c.args[1], SendMessage) for c in sender.await_args_list)
        assert sender.await_count == 2


def test_one_telegram_event_then_crm_retry_after_lost_sheet_ack(setup):
    pilot, google = setup
    google.lose_first_ack = True
    asyncio.run(_exercise_telegram_dispatcher(pilot))

    lead = pilot.lead()
    assert lead is not None and google.puts == 1
    assert pilot.flow.progress(lead.id)["status"] == "retry"
    with pilot.flow.crm.connect() as db:
        assert db.scalar(select(func.count()).select_from(queue)) == 1

    with TestClient(create_app(pilot, PASSWORD)) as client:
        assert client.get("/").status_code == 401
        client.auth = ("pilot", PASSWORD)
        page = client.get("/")
        assert page.status_code == 200 and "Повторить выгрузку" in page.text
        assert page.headers["cache-control"] == "no-store"
        assert client.post("/retry", data={"csrf":"incorrect"}).status_code == 403
        token = page.text.split('name="csrf" value="')[1].split('"')[0]
        result = client.post("/retry", data={"csrf":token}, follow_redirects=False)
        assert result.status_code == 303
        assert "Строка подтверждена" in client.get("/").text
    assert google.puts == 1
    assert google.row == [[lead.id, lead.topic]]
    assert pilot.flow.progress(lead.id)["attempts"] == 2


def test_existing_bot_or_webhook_is_not_claimed():
    bot = Mock()
    bot.get_me = AsyncMock(return_value=Mock(username="Web_FactoryBot"))
    bot.get_webhook_info = AsyncMock(return_value=Mock(url="https://example.invalid/current"))
    with pytest.raises(RuntimeError, match="dedicated"):
        asyncio.run(verify_test_bot(bot, "OmniIntakePilotBot"))
    bot.get_webhook_info.assert_not_awaited()
    bot.get_me.return_value.username = "OmniIntakePilotBot"
    with pytest.raises(RuntimeError, match="webhook"):
        asyncio.run(verify_test_bot(bot, "OmniIntakePilotBot"))


def test_factory_defaults_to_off_and_rejects_production_db(monkeypatch):
    monkeypatch.delenv("OMNI_INTAKE_PILOT_ENABLED", raising=False)
    with pytest.raises(RuntimeError, match="disabled"):
        application()
    monkeypatch.setenv("OMNI_INTAKE_PILOT_ENABLED", "1")
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", "postgresql://test.invalid")
    with pytest.raises(RuntimeError, match="standalone"):
        application()
