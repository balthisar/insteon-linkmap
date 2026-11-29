import asyncio
import contextlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from insteon_linkmap.watch import Event
from insteon_linkmap.web import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    return TestClient(create_app(FIXTURE))


def test_healthz(client):
    assert client.get("/healthz").text == "ok"


def test_state_api(client):
    response = client.get("/api/state")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["meta"]["devices"] == 3
    assert data["meta"]["modem"] == "10.00.01"


def test_index_embeds_data(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Insteon link map" in response.text
    assert "__DATA_JSON__" not in response.text
    assert "Test Dimmer" in response.text


def test_untrusted_ip_is_forbidden(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "127.0.0.1,::1")
    client = TestClient(create_app(FIXTURE))
    assert client.get("/").status_code == 403


def test_config_error_is_503(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/state").status_code == 503


# --------------------------------------------------------------------- SSE
def _scope(path):
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"test")],
        "client": ("127.0.0.1", 5000),
        "server": ("test", 80),
    }


def _stream(app, path, predicate, timeout=8.0):
    async def scenario():
        headers = {}
        body = bytearray()
        done = asyncio.Event()

        async def receive():
            await asyncio.Event().wait()  # the client never disconnects

        async def send(message):
            if message["type"] == "http.response.start":
                headers.update(
                    {key.decode(): value.decode() for key, value in message["headers"]}
                )
                if message["status"] != 200:
                    done.set()
            elif message["type"] == "http.response.body":
                body.extend(message.get("body", b""))
                if predicate(bytes(body)):
                    done.set()

        task = asyncio.create_task(app(_scope(path), receive, send))
        try:
            await asyncio.wait_for(done.wait(), timeout)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        return headers, bytes(body)

    return asyncio.run(scenario())


def test_events_streams_initial_state(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    headers, body = _stream(create_app(FIXTURE), "/api/events",
                            lambda b: b"\n\n" in b)
    assert headers["content-type"].startswith("text/event-stream")
    text = body.decode()
    prefix = "event: state\ndata: "
    assert text.startswith(prefix)
    payload = json.loads(text[len(prefix):].split("\n\n", 1)[0])
    assert payload["meta"]["devices"] == 3
    assert payload["meta"]["modem"] == "10.00.01"


def test_events_pushes_changes(tmp_path, monkeypatch):
    root = tmp_path / "site"
    shutil.copytree(FIXTURE, root)
    monkeypatch.setenv("TRUSTED_IPS", "*")
    app = create_app(root)

    async def scenario():
        body = bytearray()
        first = asyncio.Event()
        updated = asyncio.Event()

        async def receive():
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.body":
                body.extend(message.get("body", b""))
                if b"event: state" in body:
                    first.set()
                if b'"Added Live"' in body:
                    updated.set()

        task = asyncio.create_task(app(_scope("/api/events"), receive, send))
        try:
            await asyncio.wait_for(first.wait(), 5)
            scenes = root / "scenes.yaml"
            scenes.write_text(
                scenes.read_text(encoding="utf-8")
                + "\n- name: Added Live\n  controllers:\n    - modem: 20\n"
                "  responders:\n    - Test Switch\n",
                encoding="utf-8",
            )
            await asyncio.wait_for(updated.wait(), 8)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(scenario())


def test_events_requires_trusted_ip(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "10.10.10.10")
    client = TestClient(create_app(FIXTURE))
    assert client.get("/api/events").status_code == 403


def test_events_config_error_is_503(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/events").status_code == 503


def test_events_reports_mqtt_disabled(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    headers, body = _stream(create_app(FIXTURE), "/api/events",
                            lambda b: b"event: mqtt" in b)
    assert headers["content-type"].startswith("text/event-stream")
    block = body.decode().split("event: mqtt", 1)[1]
    payload = json.loads(block.split("data: ", 1)[1].split("\n\n", 1)[0])
    assert payload["status"] == "off"


class _MqttSource:
    async def listen(self):
        yield Event("live", json.dumps({
            "states": {"11.11.11": {
                "summary": {"on": True, "text": "on 65%", "alert": False},
                "attrs": {}, "buttons": {}, "updated": 1.0,
            }},
            "snapshot": True,
        }))
        await asyncio.Event().wait()


def test_events_merges_mqtt_live_states(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    app = create_app(FIXTURE)
    app.state.mqtt = _MqttSource()
    headers, body = _stream(app, "/api/events", lambda b: b"event: live" in b)
    assert headers["content-type"].startswith("text/event-stream")
    block = body.decode().split("event: live", 1)[1]
    payload = json.loads(block.split("data: ", 1)[1].split("\n\n", 1)[0])
    assert payload["snapshot"] is True
    assert payload["states"]["11.11.11"]["summary"]["text"] == "on 65%"
