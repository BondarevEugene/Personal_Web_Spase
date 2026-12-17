"""Synthetic full request/response, with no Telegram or production database calls."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from portal import support_admin
from portal import telegram_service as service
from portal.db import Base
from portal.models import (
    Customer,
    GrowthLead,
    Organization,
    SupportMessage,
    SupportTicket,
)
from portal.telegram_service_models import TelegramCase, TelegramCaseMessage


@pytest.fixture
def desk(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(service, "session_factory", lambda: sessions)
    monkeypatch.setenv("OMNI_STUDIO_SUPPORT_WEBHOOK_SECRET", "x" * 32)
    monkeypatch.setenv("OMNI_STUDIO_BOT_TOKEN", "1:" + "a" * 35)
    monkeypatch.setenv("OMNI_STUDIO_SUPPORT_HOUR_PROMISE", "1")
    app = FastAPI()
    app.include_router(service.router)
    with sessions() as db:
        org = Organization(name="Тестовая студия")
        other = Organization(name="Чужая студия")
        db.add_all([org, other])
        db.flush()
        user = Customer(org_id=org.id, email="client@example.org", display_name="Клиент",
                        username="client", password_hash="unused", telegram_id="76543210")
        operator = Customer(org_id=other.id, email="operator@example.org", display_name="Оператор",
                            username="operator", password_hash="unused")
        db.add_all([user, operator])
        db.commit()
    monkeypatch.setenv("OMNI_SUPPORT_OPERATOR_IDS", operator.id)
    monkeypatch.setattr(support_admin, "current_customer", lambda request, db: db.get(
        Customer, operator.id if request.headers.get("test-staff") == "yes" else user.id,
    ))
    with TestClient(app, base_url="https://portal.example.org") as client:
        yield client, sessions, user.id
    engine.dispose()


def post(client, text, mid, cid=76543210, chat_type="private", reply_to=None, headers=None):
    msg = {"chat": {"type": chat_type, "id": cid}, "from": {"id": cid}, "text": text, "message_id": mid}
    if reply_to:
        msg["reply_to_message"] = {"message_id": reply_to}
    if headers is None:
        headers = {"X-Telegram-Bot-Api-Secret-Token": "x" * 32}
    return client.post("/hooks/studio-support", json={"message": msg}, headers=headers)


def test_ticket_round_trip(desk, monkeypatch):
    client, sessions, user_id = desk
    assert "911" in post(client, "/start", 1).text
    for mid, value in enumerate(("911", "+380501111111", "client@example.org", "Нужна помощь с порталом"), 2):
        result = post(client, value, mid)
        assert result.status_code == 200
    assert "в течение часа" in result.json()["text"]
    assert post(client, "Нужна помощь с порталом", 5).json() == {}
    with sessions() as db:
        created = db.scalars(select(SupportTicket)).one()
        case = db.scalars(select(TelegramCase)).one()
        assert created.org_id == db.get(Customer, user_id).org_id
        assert case.kind == "urgent"
        assert case.ticket_id == created.id
    uri = f"/ops/telegram-support/{case.id}"
    assert client.get(uri).status_code == 403
    headers = {"test-staff": "yes"}
    assert "911" in client.get("/ops/telegram-support", headers=headers).text
    page = client.get(uri, headers=headers)
    assert "Тестовая студия" in page.text and "Следующие ветки" in page.text
    data = {key: re.search(f'name="{key}" value="([^"]+)"', page.text)[1] for key in ("csrf_token", "nonce")}
    data["body"] = "Приняли, проверяем."
    calls = []

    def fake_send(token, recipient, text):
        calls.append((recipient, text))
        return "sent", 190

    monkeypatch.setattr(service, "send_reply", fake_send)
    assert client.post(uri + "/reply", headers=headers, data={**data, "csrf_token": ""}).status_code == 403
    for _ in range(2):
        assert client.post(uri + "/reply", headers=headers, data=data, follow_redirects=False).status_code == 303
    assert len(calls) == 1 and calls[0][0] == "76543210"
    assert "Дополнение" in post(client, "Есть ещё скриншот", 6, reply_to=190).json()["text"]
    with sessions() as db:
        assert db.get(TelegramCase, case.id).first_reply_at is not None
        assert [m.status for m in db.scalars(select(TelegramCaseMessage)
                                             .order_by(TelegramCaseMessage.created_at))] == ["sent", "received"]
        assert len(db.scalars(select(SupportMessage)).all()) == 2


def test_guest_cannot_open_urgent_or_reach_org(desk):
    client, sessions, _ = desk
    cid = 77667766
    assert "911" not in post(client, "/start", 1, cid=cid).text
    assert "подключённым клиентам" in post(client, "911", 2, cid=cid).text
    for mid, value in enumerate((service.TITLES["idea"], "+380501111112", "client@example.org", "Есть идея"), 3):
        assert post(client, value, mid, cid=cid).status_code == 200
    with sessions() as db:
        case = db.scalars(select(TelegramCase)).one()
        assert case.ticket_id is None and db.get(GrowthLead, case.lead_id) is not None
        assert db.scalars(select(SupportTicket)).first() is None


def test_rejects_untrusted_and_group_updates(desk):
    client, sessions, _ = desk
    assert post(client, "/start", 1, headers={}).status_code == 404
    assert post(client, "911", 1, chat_type="group").json() == {}
    with sessions() as db:
        assert db.scalars(select(TelegramCase)).first() is None


def test_admin_binding_requires_exact_operator_and_csrf(desk):
    client, _, user_id = desk
    uri = "/ops/telegram-support/clients"
    headers = {"test-staff": "yes"}
    assert client.get(uri).status_code == 403
    page = client.get(uri + "?username=client", headers=headers)
    token = re.search('name="csrf_token" value="([^"]+)"', page.text)[1]
    assert "Тестовая студия" in page.text
    result = client.post(uri, headers=headers, follow_redirects=False, data={
        "csrf_token": token, "customer_id": user_id, "telegram_id": "",
    })
    assert result.status_code == 303
    assert "911" not in post(client, "/start", 1).text
