"""Actual role-scoped report routes, exported content and mobile workbench."""
import csv
import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from test_accounting_admin import book, finance, post
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal import reporting_routes as reports
from portal.accounting_register import local_today
from portal.db import session_factory
from portal.models import Customer, GrowthLead, uuid
from portal.reporting_exports import csv_bytes, pdf_bytes, xlsx_bytes
from portal.reporting_schema import Period, Table
from portal.reporting_sources import source_period
from server import app

PATH = "/admin/reports"


def disable_external(monkeypatch):
    monkeypatch.setattr(reports, "source_tables", lambda _: [])
    monkeypatch.setattr(reports, "product_receipt_tables", lambda _: [])


def test_report_access_and_private_downloads(db_ready, monkeypatch):  # noqa: F811
    disable_external(monkeypatch)
    guest = TestClient(app)
    assert guest.get(PATH, follow_redirects=False).status_code == 303
    assert guest.get(PATH, follow_redirects=False).headers["location"] == "/account/login?next=" + PATH
    assert guest.get(PATH + "/export/xlsx").status_code == 401
    ordinary = registered("reportreader")
    assert ordinary.get(PATH).status_code == 403
    assert ordinary.get(PATH + "/export/pdf").status_code == 403
    client = operator(monkeypatch)
    page = client.get(PATH)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "private, no-store"
    assert "Центр отчётности" in page.text
    assert "Ключевые показатели руководителя" in page.text and "Новые заявки CRM" in page.text
    assert "Финансовые суммы и бухгалтерские данные доступны только" in page.text
    assert "Результат по книгам и валютам" not in page.text
    assert "Ограничение клиентского облака" in page.text
    for kind in ("finance", "accounting"):
        assert client.get(PATH, params={"kind":kind}).status_code == 403
        assert client.get(PATH + "/export/csv", params={"kind":kind}).status_code == 403
    assert client.get(PATH, params={"book":uuid()}).status_code == 403
    assert client.get(PATH, params={"first":"2000-01-01", "last":"2026-01-01"}).status_code == 422
    tomorrow = (local_today() + timedelta(days=1)).isoformat()
    assert client.get(PATH, params={"first":tomorrow, "last":tomorrow}).status_code == 422
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user_id)
    assert "Результат по книгам и валютам" in client.get(PATH).text
    assert "Налоговые отметки реестра" in client.get(PATH).text
    assert "Ограничение клиентского облака" in client.get(PATH).text
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", user_id)
    assert "Привязки и проверки релизов облака" in client.get(PATH).text


def test_real_finance_book_filter_and_export_agreement(db_ready, monkeypatch):  # noqa: F811
    disable_external(monkeypatch)
    client = finance(monkeypatch)
    bid = book(client, "=Synthetic book")
    other = book(client, "Other taxpayer")
    def op(bid, kind, amount):
        return post(client, f"/admin/analytics/{bid}/entries", {
            "request_id":uuid(), "occurred":local_today().isoformat(), "kind":kind, "currency":"UAH",
            "amount":amount, "direction":"Synthetic", "document":"private_document_" + uuid(),
        })
    assert op(bid,"sale","1000").status_code == 303
    assert op(bid,"expense","200").status_code == 303
    assert op(other,"sale","9999").status_code == 303
    params = {"kind":"finance","book":bid}
    page = client.get(PATH,params=params)
    assert page.status_code == 200 and "800,00" in page.text and "9999" not in page.text
    assert "private_document_" not in page.text
    csv_result = client.get(PATH+"/export/csv",params=params)
    assert csv_result.status_code == 200 and csv_result.headers["cache-control"] == "private, no-store"
    text = csv_result.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text),delimiter=";"))
    assert any(row[-2:] == ["Результат до налогов","800.00"] for row in rows)
    assert "'=Synthetic book" in text and "private_document_" not in text and "9999" not in text
    xlsx_result = client.get(PATH+"/export/xlsx",params=params)
    assert xlsx_result.status_code == 200
    workbook = load_workbook(io.BytesIO(xlsx_result.content), data_only=False)
    assert workbook.sheetnames[0] == "Оглавление"
    all_cells = [cell for sheet in workbook for row in sheet.iter_rows() for cell in row]
    assert any(cell.value == 800 for cell in all_cells)
    assert any(cell.value=="=Synthetic book" and cell.data_type=="s" for cell in all_cells)
    assert not any(cell.data_type=="f" for cell in all_cells)
    assert not any("private_document_" in str(cell.value) or str(cell.value)=="9999" for cell in all_cells)
    pdf_result = client.get(PATH+"/export/pdf",params=params)
    assert pdf_result.status_code == 200 and pdf_result.content.startswith(b"%PDF")
    pdf = pytest.importorskip("pypdf").PdfReader(io.BytesIO(pdf_result.content))
    extracted = " ".join(page.extract_text() for page in pdf.pages)
    assert "Финансовая отчётность" in extracted and "800,00" in extracted
    assert "private_document_" not in extracted and "Other taxpayer" not in extracted


def test_summary_exports_do_not_leak_contacts_or_finance(db_ready, monkeypatch):  # noqa: F811
    disable_external(monkeypatch)
    client = operator(monkeypatch)
    with session_factory()() as db:
        db.add(GrowthLead(name="Secret customer",contact="private@example.invalid",
                          topic="Secret topic",message="Secret text"))
        db.commit()
    for format in ("csv","xlsx","pdf"):
        response = client.get(PATH + "/export/" + format)
        assert response.status_code == 200
        if format=="xlsx":
            contents = str([cell.value for sheet in load_workbook(io.BytesIO(response.content))
                            for row in sheet.iter_rows() for cell in row])
        elif format=="pdf":
            contents = " ".join(page.extract_text() for page in pytest.importorskip("pypdf").PdfReader(io.BytesIO(response.content)).pages)
        else:
            contents = response.content.decode("utf-8-sig")
        assert "private@example.invalid" not in contents and "Secret customer" not in contents
        assert "Результат по книгам и валютам" not in contents
        assert "Управленческая отчётность" in contents


def test_unsafe_strings_and_large_exact_amount():
    day=local_today()
    period=Period(day,day,datetime.now(UTC))
    table=Table("finance","Synthetic","Synthetic","Method",("Name","Amount"),
                (("=1+1",Decimal("1234567890123456.78")),("ordinary",Decimal("-20.10"))))
    xlsx=load_workbook(io.BytesIO(xlsx_bytes(period,[table])))
    sheet=xlsx.worksheets[1]
    assert sheet["A6"].value=="=1+1" and sheet["A6"].data_type=="s"
    assert sheet["B6"].value=="1234567890123456.78"
    assert sheet["B7"].value==-20.1
    assert "'=1+1" in csv_bytes(period,[table]).decode("utf-8-sig")
    assert pdf_bytes(period,[table],"Отчёт").startswith(b"%PDF")
    past=day.replace(day=1)-timedelta(days=1)
    assert source_period(Period(past.replace(day=1),past,datetime.now(UTC))).kind=="month"


def test_center_browser_mobile_desktop(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import time
    from threading import Thread

    import uvicorn

    chromium=os.getenv("OMNI_TEST_CHROMIUM")
    if not chromium and os.getenv("OMNI_REQUIRE_WEB_BROWSER")!="1":
        pytest.skip("Browser not requested")
    browser_api=pytest.importorskip("playwright.sync_api")
    disable_external(monkeypatch)
    client=finance(monkeypatch)
    bid = book(client, "Mobile test book")
    assert post(client, f"/admin/analytics/{bid}/entries", {
        "request_id":uuid(), "occurred":local_today().isoformat(), "kind":"sale", "currency":"UAH",
        "amount":"100", "direction":"Demo", "document":"Synthetic sale",
    }).status_code == 303
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        listener.bind(("127.0.0.1",0))
        origin=f"http://127.0.0.1:{listener.getsockname()[1]}"
        server=uvicorn.Server(uvicorn.Config(app,lifespan="off",log_level="warning"))
        thread=Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
        thread.start()
        try:
            until=time.monotonic()+5
            while not server.started and time.monotonic()<until:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium or playwright.chromium.executable_path) as browser:
                page=browser.new_page(viewport={"width":360,"height":780})
                page.context.add_cookies([{"name":k,"value":v,"url":origin} for k,v in client.cookies.items()])
                page.goto(origin+"/admin")
                page.locator(".ops-nav-toggle").click()
                page.get_by_role("link",name="Отчёты",exact=True).click()
                page.wait_for_url("**/admin/reports")
                assert page.get_by_role("heading",name="Центр отчётности").is_visible()
                assert page.get_by_role("heading",name="Что требует решения сегодня").is_visible()
                assert page.get_by_role("heading",name="Экономика записанных операций").is_visible()
                assert page.get_by_role("link",name="К источнику →").first.is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("link",name="Финансовая отчётность").click()
                page.wait_for_url("**kind=finance**")
                assert page.get_by_role("heading",name="Финансовая отчётность").is_visible()
                page.get_by_role("link",name="Прошлый месяц").click()
                assert page.locator('input[name="last"]').input_value()==(local_today().replace(day=1)-timedelta(days=1)).isoformat()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("link", name="Сверка выписки ↗").click()
                page.wait_for_url("**/admin/reports/bank-reconciliation")
                assert page.get_by_role("heading",name="Сверка банковских выписок").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                day = local_today().isoformat()
                page.locator('input[name="first"]').fill(day)
                page.locator('input[name="last"]').fill(day)
                page.locator('input[name="opening"]').fill("1000")
                page.locator('input[name="closing"]').fill("1100")
                page.locator('input[type="file"]').set_input_files({
                    "name": "demo.csv", "mimeType": "text/csv",
                    "buffer": f"date;reference;amount;currency\n{day};DEMO-1;100;UAH\n".encode(),
                })
                page.get_by_role("button", name="Сопоставить операции").click()
                assert page.get_by_role("heading", name="Арифметика выписки сходится").is_visible()
                assert page.get_by_role("heading", name="Расчётный остаток по дням").is_visible()
                assert page.get_by_role("heading", name="Возможное совпадение", exact=True).is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                from portal import reporting_railway as rail
                from portal import reporting_railway_routes as rail_routes

                with session_factory()() as db:
                    owner_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
                monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", owner_id)
                monkeypatch.setattr(rail_routes, "authorized_connection", lambda *_: "test-token")
                def observations(*_):
                    metrics = {name: rail.Metric() for name in rail.specs(rail.TARGETS["omni"][-1])}
                    metrics["requests"] = rail.Metric((Decimal(100),), (1767225600,), False, "Измерено")
                    metrics["errors"] = rail.Metric((Decimal(5),), (1767225600,), False, "Измерено")
                    return metrics, [], "История недоступна"
                monkeypatch.setattr(rail_routes, "fetch", observations)
                page.goto(origin + "/admin/reports?kind=technical")
                page.get_by_role("link",name="Эксплуатация и затраты Railway ↗").click()
                page.get_by_role("button",name="Получить показатели").click()
                assert page.get_by_role("heading",name="Высокая доля ошибок 5xx").is_visible()
                assert page.get_by_role("heading",name="Ориентир затрат на CPU, RAM и трафик").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width":1440,"height":900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            server.should_exit=True
            thread.join(5)


def test_product_report_interoperability_when_marketing_is_installed(monkeypatch):
    pm = pytest.importorskip("portal.product_marketing")
    from portal.reporting_sources import product_receipt_tables

    day=local_today()
    period=Period(day,day,datetime.now(UTC))
    campaign={"code":"AD_0123456789xyz","channel":"instagram","offering":"menu","archived":False,
              "starts":12,"actions":6,"orders":4,"paid_orders":2,
              "gross":[{"currency":"UAH","minor":35000},{"currency":"XTR","minor":50}]}
    report=pm.Report.model_validate({"version":1,"product":"food_porn","from_day":day.isoformat(),
        "through_day":day.isoformat(),"generated_at":datetime.now(UTC).isoformat(),
        "coverage":"existing_attribution","campaigns":[campaign],"note_codes":[]})
    monkeypatch.setattr(pm,"read_reports",lambda *_:[pm.SourceResult("food_porn","ok",report),
                                                   pm.SourceResult("numerology","unavailable")])
    table, campaigns, receipts = product_receipt_tables(period)
    assert ("food_porn", campaign["code"], "UAH", 35000) in receipts.rows
    assert campaigns.rows[0][4:8] == (12, 6, 4, 2)
    assert any(row[:5]==("Food_Porn","С меткой кампании",2,"UAH",Decimal(350)) for row in table.rows)
    assert any(row[:5]==("Food_Porn","С меткой кампании",2,"XTR",50) for row in table.rows)
    assert any(row[0]=="Numerology" and row[4] is None for row in table.rows)
