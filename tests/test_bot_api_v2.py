"""Consumer scenarios: machine identity, scoped reads, source truth and safe graph preview."""
import re
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_bot_passport import setup_food
from test_creative_content_studio import csrf, db_ready, registered  # noqa: F401
from test_management_report import fixture_data
from test_numerologics_monitor import configured, signal

from portal import management_report
from portal.db import session_factory
from portal.models import Customer, PortalTechnicalAccount
from routers import bot_api_v2
from server import app

BASE = bot_api_v2.BASE
DOCS = bot_api_v2.DOCS
FOOD = BASE + "/food_porn"
NUM = BASE + "/numerologicsbot"
WEB = BASE + "/web_factory"


def test_real_operator_resources_and_unknowns(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    guest = TestClient(app)
    other = registered("apioutsider")
    assert guest.get(BASE).status_code == 401
    assert other.get(BASE).status_code == 403
    assert guest.get(DOCS).status_code == 401
    assert other.get(DOCS).status_code == 403
    assert owner.get(BASE + "/unknown").status_code == 404
    catalog = owner.get(BASE).json()
    assert catalog["total"] == 3
    for bot in catalog["bots"]:
        assert owner.get(BASE + "/" + bot["id"]).json() == bot
        for resource in bot["resources"]:
            response = owner.get(resource["href"])
            assert response.status_code == 200, (resource, response.text)
            assert response.headers["cache-control"] == "private, no-store"
            assert "Authorization" in response.headers["vary"]
    assert owner.get(WEB + "/health").json()["state"] == "not_instrumented"
    assert owner.get(NUM + "/channels").status_code == 404
    assert owner.get(WEB + "/order-metrics").status_code == 404
    assert owner.get(FOOD + "/health").json()["state"] == "fresh"
    assert owner.get(FOOD + "/build").json()["git_sha"] == "a"*40
    assert "unexpected-secret" not in owner.get(FOOD + "/build").text
    assert owner.get(FOOD + "/order-metrics?days=8").status_code == 422
    now = datetime.now(UTC)
    data = fixture_data(now)
    monkeypatch.setattr(management_report, "fetch_operations", lambda *_: data)
    stats = owner.get(FOOD + "/order-metrics?days=7").json()
    assert stats["state"] == "fresh" and stats["days"] == 7
    assert stats["current_window"]["end"] == stats["generated_at"]
    assert datetime.fromisoformat(stats["current_window"]["start"]) == now - timedelta(days=7)
    assert stats["previous_window"]["end"] == stats["current_window"]["start"]
    configured(monkeypatch)
    assert signal(guest).status_code == 204
    pdf = owner.get(NUM + "/pdf-metrics").json()
    assert pdf["delivered"] == 3 and pdf["failed"] == 1 and pdf["counter_scope"] == "current_process"
    assert owner.get(NUM + "/pdf-pricing").json()["currency"] == "XTR"
    assert owner.get(FOOD + "/commerce").json()["menu_wayforpay"]["currency"] == "UAH"


def test_key_lifecycle_and_explicit_permission(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    with session_factory()() as db:
        uid = db.scalar(select(Customer).where(Customer.username == "creativeowner")).id
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", uid)
    center = "/admin/roles/technical"
    now = datetime.now(UTC).replace(tzinfo=None)
    monkeypatch.setattr("portal.technical_api.utcnow", lambda: now)

    def mint(scopes):
        result = owner.post(center, data={"csrf_token": csrf(owner, center), "action": "create",
                                        "name": "Bot integrator", "scopes": scopes, "days": 2, "confirm": "1"})
        assert result.status_code == 200, result.text
        return re.search(r"omnitech_[a-f0-9]{16}\.[A-Za-z0-9_-]{43}", result.text).group()

    machine = TestClient(app)
    key = mint(["bots:registry", "bots:configuration"])
    auth = {"Authorization": "Bearer " + key}
    assert machine.get(BASE, headers=auth).status_code == 200
    assert machine.get(DOCS, headers=auth).json()["info"]["version"] == "2.0.0"
    assert machine.get(FOOD + "/presentation", headers=auth).status_code == 200
    assert machine.get(FOOD + "/order-metrics", headers=auth).status_code == 403
    assert machine.get(NUM + "/pdf-pricing", headers=auth).status_code == 403
    assert machine.get("/api/tech/v1/status", headers=auth).status_code == 403
    assert owner.get(BASE, headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert machine.get(BASE, headers=[("Authorization", auth["Authorization"]), ("Authorization", auth["Authorization"])]).status_code == 401
    assert machine.get(BASE + "?token=" + key).status_code == 401
    route = WEB + "/scenarios/web-factory-confirmation"
    graph = machine.get(route, headers=auth).json()["graph"]
    before = owner.get(route).json()
    response = machine.post(route + "/preview", headers=auth, json={"graph": graph})
    assert response.status_code == 200, response.text
    assert response.json()["external_calls"] is False
    assert owner.get(route).json() == before
    graph["blocks"][1]["value"] = "no placeholders allowed"
    assert machine.post(route + "/preview", headers=auth, json={"graph": graph}).status_code == 422
    assert machine.put(route, headers=auth, json={"graph": graph}).status_code == 405
    assert machine.post(FOOD + "/commerce", headers=auth, json={}).status_code == 405
    with session_factory()() as db:
        row = db.get(PortalTechnicalAccount, key[9:].split(".")[0])
        row.rate_hits = 120
        db.commit()
    assert machine.get(BASE, headers=auth).status_code == 429
    with session_factory()() as db:
        row = db.get(PortalTechnicalAccount, key[9:].split(".")[0])
        row.revoked = True
        db.commit()
    assert machine.get(BASE, headers=auth).status_code == 401


def test_contract_examples_and_versions():
    document = bot_api_v2.schema()
    assert document["info"]["version"] == "2.0.0"
    assert len(document["paths"]) == 14
    ids = []
    for path, entry in document["paths"].items():
        for method, op in entry.items():
            ids.append(op["operationId"])
            assert "curl" in op["description"] and "bots:" in op["description"]
            assert {"OmniTechnicalBearer": []} in op["security"]
            assert {"OperatorSession": []} in op["security"]
            assert op["responses"]["200"]["content"]["application/json"]["examples"]["sample"]["value"]
            assert {"401", "403", "429"} <= set(op["responses"])
            if method == "post":
                assert path.endswith("/preview") and op["requestBody"]["content"]["application/json"]["examples"]
    assert len(set(ids)) == len(ids)
    assert document["components"]["schemas"]["DayWindow"]["enum"] == [7, 30, 90]
    public = TestClient(app).get("/openapi.json").json()["paths"]
    assert not any(path.startswith(BASE) for path in public)


def test_support_aggregation_is_bound_to_current_bot(db_ready, monkeypatch):  # noqa: F811
    from portal.telegram_service_models import TelegramCase

    owner, _ = setup_food(monkeypatch)
    monkeypatch.setenv("OMNI_STUDIO_BOT_TOKEN", "1:" + "a"*35)
    now = datetime.now(UTC).replace(tzinfo=None)
    with session_factory()() as db:
        for bot_id, age, answered in (("1", 1, True), ("1", 8, False), ("2", 1, True)):
            db.add(TelegramCase(chat_id="111", bot_id=bot_id, kind="support", phone="private-phone",
                                email="private@example.test", created_at=now-timedelta(days=age),
                                first_reply_at=now if answered else None))
        db.commit()
    response = owner.get(WEB + "/support-metrics?days=7")
    value = response.json()
    assert value["state"] == "known"
    assert value["current"]["cases"] == 1 and value["current"]["answered"] == 1
    assert value["previous"]["cases"] == 1 and value["previous"]["answered"] == 0
    assert "private" not in response.text
    monkeypatch.delenv("OMNI_STUDIO_BOT_TOKEN")
    assert owner.get(WEB + "/support-metrics").json()["current"] is None
