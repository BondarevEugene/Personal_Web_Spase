"""Runtime reporting is scoped, revocable, rate-limited and independent of deploy status."""
from datetime import timedelta

from sqlalchemy import select
from test_railway_resource_bindings import (
    ENVIRONMENT,
    PROJECT,
    ROOT,
    SERVICE,
    connect,
    create_plan,
    csrf,
    db_ready,  # noqa: F401
    register,
    sample_provider,
)

from portal.db import session_factory
from portal.models import CloudRuntimeSignal, utcnow
from runtime.telegram.runtime_signal import signal_target


def test_signal_lifecycle(db_ready, monkeypatch):  # noqa: F811
    user, other = register("signal_owner"), register("signal_other")
    connect("signal_owner")
    plan = create_plan(user, "signal-owner-key-001")
    h = csrf(user)
    monkeypatch.setattr("api.railway_resources.inspect_binding", sample_provider)
    binding = user.post(ROOT + "/bindings", headers=h, json={
        "plan_id": plan, "project_id": PROJECT, "service_id": SERVICE, "environment_id": ENVIRONMENT,
    })
    assert binding.status_code == 200
    url = ROOT + "/bindings/" + plan + "/runtime-signal"
    assert user.get(url).json()["state"] == "disabled"
    assert user.post(url).status_code == 403
    assert other.get(url).status_code == 404
    assert other.post(url, headers=csrf(other)).status_code == 404
    issued = user.post(url, headers=h)
    assert issued.status_code == 200
    assert issued.headers["cache-control"] == "no-store"
    path, key = issued.json()["path"], issued.json()["key"]
    assert key not in user.get(url).text
    with session_factory()() as db:
        assert db.scalar(select(CloudRuntimeSignal.token_digest)) != key
    assert user.get(url).json()["state"] == "waiting"
    assert other.post(path, json={"state": "ready"}).status_code == 404
    auth = {"Authorization": "Bearer " + key}
    assert other.post(path, headers=auth, json={"state": "ready"}).status_code == 204
    assert user.get(url).json()["state"] == "ready"
    assert other.post(path, headers=auth, json={"state": "degraded"}).status_code == 429
    now = utcnow()
    monkeypatch.setattr("api.railway_resources.utcnow", lambda: now + timedelta(minutes=6))
    assert user.get(url).json()["state"] == "stale"
    assert other.post(path, headers=auth, json={"state": "degraded"}).status_code == 204
    assert user.get(url).json()["state"] == "degraded"
    rotate = user.post(url, headers=h).json()
    assert rotate["key"] != key
    assert user.get(url).json()["state"] == "waiting"
    assert other.post(path, headers=auth, json={"state": "ready"}).status_code == 404
    assert user.delete(url, headers=h).status_code == 204
    assert other.post(path, headers={"Authorization": "Bearer " + rotate["key"]},
                      json={"state": "ready"}).status_code == 404
    assert user.get(url).json()["state"] == "disabled"
    user.post(url, headers=h)
    assert user.delete(ROOT + "/bindings/" + plan, headers=h).status_code == 204
    with session_factory()() as db:
        assert db.scalar(select(CloudRuntimeSignal)) is None


def test_runtime_requires_explicit_valid_target(monkeypatch):
    key = "a" * 64
    valid = "https://omni.example/api/v1/cloud/resources/runtime-signal/8ffc9ada-0a32-4969-86f0-9c99ed57a101"
    monkeypatch.delenv("OMNI_RUNTIME_SIGNAL_KEY", raising=False)
    assert signal_target() is None
    monkeypatch.setenv("OMNI_RUNTIME_SIGNAL_KEY", key)
    for url in (valid.replace("https:", "http:"), valid + "?a=x", valid.replace("omni.example", "x@y")):
        monkeypatch.setenv("OMNI_RUNTIME_SIGNAL_URL", url)
        assert signal_target() is None
    monkeypatch.setenv("OMNI_RUNTIME_SIGNAL_URL", valid)
    result = signal_target()
    assert result.url == valid
    assert key not in repr(result)


def test_runtime_reporter_posts_local_readiness_and_never_follows_redirects(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    import pytest

    from runtime.telegram import runtime_signal

    out = []

    class Session:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False
            assert kwargs["timeout"].total == 4

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        @asynccontextmanager
        async def post(self, url, **kwargs):
            out.append((url, kwargs))
            yield

    async def stop(seconds):
        assert seconds == 60
        raise asyncio.CancelledError

    monkeypatch.setattr(runtime_signal.aiohttp, "ClientSession", Session)
    monkeypatch.setattr(runtime_signal.asyncio, "sleep", stop)
    target = runtime_signal.SignalTarget(
        "https://omni.example/api/v1/cloud/resources/runtime-signal/8ffc9ada-0a32-4969-86f0-9c99ed57a101",
        "a" * 64,
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(runtime_signal.report_readiness(target, lambda: False))
    assert out == [(target.url, {
        "headers": {"Authorization": "Bearer " + target.key},
        "json": {"state": "degraded"}, "allow_redirects": False,
    })]
