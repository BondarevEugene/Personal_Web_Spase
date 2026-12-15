"""Growth Telegram diagnostics do not send messages or expose provider payloads."""

from fastapi.testclient import TestClient
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal import telegram_diagnostics as diagnostics
from server import app

PATH = "/support/growth/telegram-check"
TOKEN = "123456789:abcdefghijk123456789ABCDEFG"


def test_check_requires_operator_and_csrf(db_ready, monkeypatch):  # noqa: F811
    def outbound_not_allowed(*_args):
        raise AssertionError("Unauthorized requests may not contact Telegram")

    monkeypatch.setattr(diagnostics, "_telegram_read", outbound_not_allowed)
    assert TestClient(app).post(PATH).status_code == 403
    visitor = registered("telegramvisitor")
    assert visitor.post(PATH, data={"csrf_token": visitor.cookies.get("omni_portal_csrf")}).status_code == 403
    assert operator(monkeypatch).post(PATH).status_code == 403


def test_owner_check_fetches_bot_and_chat_and_does_not_echo_secrets(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_STUDIO_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("OMNI_STUDIO_CHAT_ID", "987654321")
    calls = []

    def read(token, method, fields):
        assert token == TOKEN
        calls.append((method, fields))
        if method == "getMe":
            return 200, {"ok": True, "result": {"username": "Test_StudioBot"}}
        return 200, {"ok": True, "result": {"type": "private", "id": 987654321, "first_name": "PRIVATE"}}

    monkeypatch.setattr(diagnostics, "_telegram_read", read)
    client = operator(monkeypatch)
    result = client.post(PATH, data={"csrf_token": csrf(client, "/support/growth")})
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "no-store"
    assert "@Test_StudioBot" in result.text
    assert "Сообщение не отправлялось" in result.text
    assert all(secret not in result.text for secret in (TOKEN, "987654321", "PRIVATE"))
    assert calls == [("getMe", {}), ("getChat", {"chat_id": "987654321"})]


def test_failed_chat_is_distinct_from_invalid_token(monkeypatch):
    monkeypatch.setenv("OMNI_STUDIO_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("OMNI_STUDIO_CHAT_ID", "987654321")
    monkeypatch.setattr(diagnostics, "_telegram_read", lambda *_: (401, {"description": TOKEN}))
    assert "не принял токен" in diagnostics.check_studio_telegram()
    monkeypatch.setattr(diagnostics, "_telegram_read", lambda _, method, __: (
        (200, {"ok": True, "result": {"username": "Test_StudioBot"}})
        if method == "getMe" else (400, {"description": TOKEN})
    ))
    result = diagnostics.check_studio_telegram()
    assert "@Test_StudioBot" in result and "не подтвердил личный чат" in result and TOKEN not in result
