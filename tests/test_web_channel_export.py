"""Exercise the actual files shipped in the web chat ZIP."""

import io
import json
import queue
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from test_builder_projects import BASE, csrf, db_ready, register  # noqa: F401
from test_graph_web import GRAPH

from api.simple_builder import Scenario, SimulationRequest, simulate_scenario


@contextmanager
def running(folder, port=0):
    command = [sys.executable, str(folder / "app.py"), "--port", str(port)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
        output = queue.Queue()
        threading.Thread(target=lambda: output.put(child.stdout.readline()), daemon=True).start()
        try:
            url = output.get(timeout=10).strip()
            assert re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", url)
            yield url
        finally:
            if child.poll() is None:
                child.terminate()
            child.communicate(timeout=10)


def form(response, **fields):
    html = response.text
    return {
        **{key: re.search(f'name="{key}" value="([^"]+)"', html)[1] for key in ("csrf", "version")},
        **fields,
    }


def test_portal_download_and_server_restart(db_ready, tmp_path):  # noqa: F811
    owner = register("webzip_owner", "webzip-owner@builder.test")
    other = register("webzip_other", "webzip-other@builder.test")
    saved = owner.post(BASE, headers=csrf(owner), json={"scenario": GRAPH}).json()
    root = f'/account/graph-project/{saved["id"]}'
    rev = saved["revision"]
    route = root + "/checks/web-server"
    assert "Скачать ZIP веб-чата" in owner.get(root + "/checks").text
    assert other.get(route, params={"revision": rev}).status_code == 404
    assert owner.get(route, params={"revision": "1" * 64}).status_code == 409
    response = owner.get(route, params={"revision": rev})
    assert response.status_code == 200
    assert response.headers["x-omni-project-revision"] == rev
    assert "attachment" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as artifact:
        assert set(artifact.namelist()) == {"app.py", "scenario.json", "README.md"}
        contract = json.loads(artifact.read("scenario.json"))
        assert contract["revision"] == rev
        assert contract["schema"] == "omnifactory.web-chat.v1"
        assert all("media" not in node for node in contract["scenario"]["nodes"])
        artifact.extractall(tmp_path)

    owner.get(root + "/versions")
    assert owner.post(root + "/versions", follow_redirects=False, data={
        "csrf_token": owner.cookies["omni_portal_csrf"], "expected": rev, "label": "Версия веб-чата",
    }).status_code == 303
    changed = owner.put(f'{BASE}/{saved["id"]}', headers={**csrf(owner), "If-Match": rev},
                        json={"scenario": {**GRAPH, "name": "Новый сценарий"}})
    assert changed.status_code == 200
    assert owner.get(route, params={"revision": rev}).status_code == 409
    from_version = owner.get(route, params={"revision": rev, "version": 1})
    assert from_version.status_code == 200
    with zipfile.ZipFile(io.BytesIO(from_version.content)) as fixed:
        assert json.loads(fixed.read("scenario.json")) == contract

    broken = {"name": "Незаконченный", "start": "hello",
              "nodes": [{"id": "hello", "kind": "message", "text": "Привет"}]}
    unsound = owner.post(BASE, headers=csrf(owner), json={"scenario": broken}).json()
    denied = owner.get(f'/account/graph-project/{unsound["id"]}/checks/web-server',
                       params={"revision": unsound["revision"]})
    assert denied.status_code == 422 and "исправьте ошибки" in denied.text

    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 0))
        except PermissionError:
            pytest.skip("Локальные сокеты недоступны в этой среде.")
    with httpx.Client(follow_redirects=False, trust_env=False) as alice:
        with running(tmp_path) as url:
            initial = alice.get(url)
            assert initial.status_code == 200
            assert "SameSite=Strict" in initial.headers["set-cookie"]
            assert "Показать форму?" in initial.text
            record = form(initial, action="0")
            assert alice.post(url, data={**record, "csrf": "wrong"}).status_code == 403
            assert alice.post(url, data=record).status_code == 303
            assert alice.post(url, data=record).status_code == 409
            current = alice.get(url)
            assert "Как к вам обращаться?" in current.text
            assert alice.post(url, data=form(current, action="answer", answer="  ")).status_code == 422
            assert alice.get(url, headers={"Host": "other.example"}).status_code == 403
            port = int(url.rsplit(":", 1)[1])
        with running(tmp_path, port) as url:
            current = alice.get(url)
            assert "Как к вам обращаться?" in current.text
            assert alice.post(url, data=form(current, action="answer", answer="Демо")).status_code == 303
            result = alice.get(url)
            expected = simulate_scenario(SimulationRequest(
                scenario=Scenario.model_validate(GRAPH), choices={"choice": 0}, inputs={"ask": "Демо"},
            ))
            assert expected["trace"][-1]["text"] in result.text
            assert "Медиа не подключено" in result.text
            with httpx.Client(trust_env=False) as bob:
                new = bob.get(url)
                assert expected["trace"][-1]["text"] not in new.text
                assert bob.post(url, data=form(result, action="reset")).status_code == 403
            assert alice.post(url, data=form(result, action="reset")).status_code == 303
            restarted = alice.get(url)
            assert "Показать форму?" in restarted.text and expected["trace"][-1]["text"] not in restarted.text
            database = tmp_path / "chat.sqlite3"
            assert Path(database).exists()
            expired_form = form(restarted, action="0")
            with sqlite3.connect(database) as connection:
                connection.execute("UPDATE sessions SET expires=0")
            assert alice.post(url, data=expired_form).status_code == 403
            assert alice.get(url).status_code == 200
