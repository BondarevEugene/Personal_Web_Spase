"""Verify the unified attention queue using private synthetic lead fixtures."""

from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead
from test_growth_next_step import version

from portal import growth_admin
from portal.db import session_factory
from portal.models import GrowthLead
from server import app

PATH = "/support/growth/attention"
TODAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 21, 0)


def seed(name, *, status="review", age=0, idle=0, end=None, step=None):
    key = add_lead(name, status=status)
    with session_factory()() as db:
        lead = db.get(GrowthLead, key)
        lead.created_at = NOW - timedelta(hours=age)
        lead.updated_at = NOW - timedelta(hours=idle)
        lead.deadline = TODAY + timedelta(days=end) if end is not None else None
        lead.next_step_due = TODAY + timedelta(days=step) if step is not None else None
        lead.next_step = "Отправить смету" if step is not None else None
        db.commit()
    return key


def test_attention_access_rules_and_order(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    monkeypatch.setattr(growth_admin, "utcnow", lambda: NOW)
    overdue = seed("Старый дедлайн", status="new", age=24, end=-2, step=-1)
    step_late = seed("Пропущен шаг", step=-1)
    end_today = seed("Дедлайн на сегодня", end=0)
    step_today = seed("Сегодняшний шаг", step=0)
    waiting = seed("Ровно сутки", status="new", age=24)
    unplanned = seed("Нет плана двое суток", age=72, idle=48)
    not_listed = [
        seed("Ещё свежая", status="new", age=23),
        seed("Есть план на завтра", age=100, idle=72, step=1),
        seed("Обновлялось недавно", age=72, idle=47),
        seed("Выигранный проект", status="won", end=-1, step=-1),
        seed("Закрытый проект", status="lost", end=-1, step=-1),
    ]

    assert TestClient(app).get(PATH).status_code == 401
    assert registered("attentionvisitor").get(PATH).status_code == 403
    client = operator(monkeypatch)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-robots-tag"] == "noindex"
    body = response.text
    ids = [overdue, step_late, end_today, step_today, waiting, unplanned]
    positions = [body.index(f'data-attention-lead="{key}"') for key in ids]
    assert positions == sorted(positions)
    assert body.count("data-attention-lead=") == 6
    assert all(key not in body for key in not_listed)
    assert "board@example.invalid" not in body and "Синтетическая заявка" not in body
    assert "Дедлайн просрочен" in body and "Шаг просрочен" in body
    assert f'href="/support/growth?lead={overdue}&amp;return_kind=all"' in body
    # The admin overview uses the unified queue; Growth CRM keeps its own queue.
    assert 'href="/admin/attention"' in client.get("/admin").text
    assert f'href="{PATH}"' in client.get("/support/growth").text

    for kind, expected in {
        "deadline": [overdue, end_today], "step": [overdue, step_late, step_today],
        "new": [overdue, waiting], "unplanned": [unplanned],
    }.items():
        filtered = client.get(PATH, params={"kind": kind}).text
        assert filtered.count("data-attention-lead=") == len(expected)
        assert all(f'data-attention-lead="{key}"' in filtered for key in expected)
        assert f'kind={kind}" aria-current="page"' in filtered


def test_attention_pages_and_empty_filter(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    monkeypatch.setattr(growth_admin, "utcnow", lambda: NOW)
    for i in range(26):
        seed(f"Очередь {i}", status="new", age=25 + i)
    client = operator(monkeypatch)
    first = client.get(PATH, params={"kind": "new"}).text
    assert first.count("data-attention-lead=") == 25
    assert "kind=new&amp;page=2" in first
    second = client.get(PATH, params={"kind": "new", "page": 2}).text
    assert second.count("data-attention-lead=") == 1 and "Очередь 0" in second
    assert "По этому фильтру заявок нет." in client.get(PATH, params={"kind": "deadline"}).text


def test_quick_actions_return_to_filter_and_preserve_other_reasons(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    monkeypatch.setattr(growth_admin, "utcnow", lambda: NOW)
    key = seed("Срок и задача", age=72, idle=72, end=-1, step=-1)
    client = operator(monkeypatch)
    url = f"/support/growth/{key}/next-step"
    page = PATH + "?kind=step"
    body = client.get(page).text
    assert "Шаг выполнен" in body and 'name="attention_kind" value="step"' in body
    old = version(key)
    form = {
        "csrf_token": csrf(client, page), "attention_kind": "step",
        "page": "1", "expected_update": old, "intent": "done",
    }
    assert client.post(url, data={**form, "csrf_token": "bad"}, follow_redirects=False).status_code == 403
    visitor = registered("quickvisitor")
    assert visitor.post(url, data={**form, "csrf_token": visitor.cookies["omni_portal_csrf"]}).status_code == 403
    done = client.post(url, data=form, follow_redirects=False)
    assert done.status_code == 303
    assert done.headers["location"] == f"{PATH}?kind=step&page=1&result=step_done"
    shown = client.get(done.headers["location"]).text
    assert "Шаг отмечен выполненным" in shown and key not in shown
    assert f'data-attention-lead="{key}"' in client.get(PATH + "?kind=deadline").text
    with session_factory()() as db:
        lead = db.get(GrowthLead, key)
        assert lead.next_step is None and lead.next_step_due is None
        assert lead.status == "review" and lead.deadline == TODAY - timedelta(days=1)
    conflict = client.post(url, data={**form, "csrf_token": csrf(client, page)}, follow_redirects=False)
    assert conflict.headers["location"] == f"{PATH}?kind=step&page=1&result=step_conflict"
    assert "Шаг выполнен" in client.get(f"/support/growth?lead={key}").text


def test_quick_schedule_validation_and_page_context(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    monkeypatch.setattr(growth_admin, "utcnow", lambda: NOW)
    key = seed("Назначение шага", age=72, idle=72)
    client = operator(monkeypatch)
    page = PATH + "?kind=unplanned"
    assert "Назначить шаг" in client.get(page).text
    url = f"/support/growth/{key}/next-step"
    data = {
        "csrf_token": csrf(client, page), "attention_kind": "unplanned", "page": "2",
        "expected_update": version(key), "intent": "save", "next_step": "Написать клиенту",
    }
    invalid = client.post(url, data={**data, "next_step_due": "2026-02-30"}, follow_redirects=False)
    assert invalid.headers["location"] == f"{PATH}?kind=unplanned&page=2&result=step_invalid&edit={key}"
    assert 'class="ga-editor" open' in client.get(invalid.headers["location"]).text
    saved = client.post(url, data={
        **data, "csrf_token": csrf(client, page), "next_step_due": "2026-12-18",
    }, follow_redirects=False)
    assert saved.headers["location"] == f"{PATH}?kind=unplanned&page=2&result=step_saved"
    body = client.get(saved.headers["location"]).text
    assert "Следующий шаг сохранён" in body and key not in body
    with session_factory()() as db:
        lead = db.get(GrowthLead, key)
        assert lead.next_step == "Написать клиенту" and lead.next_step_due == date(2026, 12, 18)


def test_attention_return_survives_card_actions(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    key = seed("Карточка из очереди", end=-1)
    for i in range(25):
        seed(f"Ранее {i}", end=-2)
    client = operator(monkeypatch)
    page = PATH + "?kind=deadline&page=2"
    queue = client.get(page).text
    card_path = f"/support/growth?lead={key}"
    context = "return_kind=deadline&return_page=2"
    card = f"{card_path}&{context}"
    assert card.replace("&", "&amp;") in queue

    actions = (
        ("planning", {"priority": "high", "deadline": "2026-12-14"}, None, "planning_saved"),
        ("next-step", {"focus_lead": key, "next_step": "Подготовить смету", "next_step_due": "2026-12-18"},
         None, "step_saved"),
        ("status", {"focus_lead": key, "status": "qualified", "expected_status": "review"}, None, "saved"),
        ("links", {"url": "https://example.invalid/brief", "label": "Бриф"}, None, "material_saved"),
        ("files", {}, {"attachment": ("brief.pdf", b"%PDF-1.4\n", "application/pdf")}, "material_saved"),
    )
    for action, fields, files, result in actions:
        post_url = f"/support/growth/{key}/{action}?{context}"
        body = client.get(card).text
        assert f'href="{page.replace("&", "&amp;")}"' in body
        assert f'action="{post_url.replace("&", "&amp;")}"' in body
        response = client.post(post_url, data={
            **fields, "csrf_token": csrf(client, card), "expected_update": version(key),
        }, files=files, follow_redirects=False)
        assert response.status_code == 303, response.text
        redirect = urlsplit(response.headers["location"])
        assert redirect.path == "/support/growth"
        params = parse_qs(redirect.query)
        assert params["lead"] == [key] and params["result"] == [result]
        assert params["return_kind"] == ["deadline"] and params["return_page"] == ["2"]
        assert "К очереди внимания" in client.get(response.headers["location"]).text

    assert "К очереди внимания" not in client.get(card_path + "&return_kind=https://invalid.test").text
    assert 'href="/support/growth/attention?kind=deadline"' in client.get(
        card_path + "&return_kind=deadline&return_page=100001",
    ).text
