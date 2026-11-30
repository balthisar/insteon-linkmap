import asyncio
import contextlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from insteon_linkmap.mqtt_state import CommandBusy, CommandNotConnected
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


def test_homepage_api(client):
    state = client.get("/api/state").json()
    response = client.get("/api/homepage")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    link_issues = sum(len(items) for items in state["device_issues"].values())
    scene_issues = sum(1 for scene in state["scenes"] if scene["warnings"])
    assert body["devices"] == state["meta"]["devices"]
    assert body["links"] == state["meta"]["links"]
    assert body["scenes"] == state["meta"]["scenes"]
    assert body["link_issues"] == link_issues
    assert body["scene_issues"] == scene_issues
    assert body["issues"] == link_issues + scene_issues
    assert body["status"] == ("issues" if body["issues"] else "ok")
    assert body["mqtt"] == "idle"
    assert body["commands"] == "off"
    assert body["updated"] == state["meta"]["generated"]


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


class _FakeCommandMqtt:
    def __init__(self):
        self.calls = []
        self.error = None

    async def execute(self, spec, client=""):
        if self.error is not None:
            raise self.error
        self.calls.append((spec, client))
        return "command-1"


def _command_app(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    monkeypatch.setenv("ENABLE_COMMANDS", "1")
    app = create_app(FIXTURE)
    fake = _FakeCommandMqtt()
    app.state.mqtt = fake
    return TestClient(app), fake


def test_commands_disabled_by_default(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    monkeypatch.delenv("ENABLE_COMMANDS", raising=False)
    client = TestClient(create_app(FIXTURE))
    response = client.post("/api/commands", json={
        "action": "device.on", "addr": "11.11.11"})
    assert response.status_code == 403


def test_command_device_on(monkeypatch):
    client, fake = _command_app(monkeypatch)
    response = client.post("/api/commands", json={
        "action": "device.on", "addr": "11.11.11", "client": "c1"})
    assert response.status_code == 202
    payload = response.json()
    assert payload["id"] == "command-1"
    assert payload["client"] == "c1"
    spec, token = fake.calls[0]
    assert token == "c1"
    assert spec.action == "device.on"
    assert spec.target == "11.11.11"
    assert spec.payload["reason"] == "linkmap"


def test_command_scene_on(monkeypatch):
    client, fake = _command_app(monkeypatch)
    response = client.post("/api/commands", json={
        "action": "scene.on", "scene": "test-all"})
    assert response.status_code == 202
    spec = fake.calls[0][0]
    assert spec.target == "10.00.01"
    assert spec.payload == {
        "cmd": "scene", "is_on": True, "group": 10, "reason": "linkmap"}


def test_command_rejects_non_load_and_modem_scene_level(monkeypatch):
    client, _fake = _command_app(monkeypatch)
    remote = client.post("/api/commands", json={
        "action": "device.on", "addr": "33.33.33"})
    assert remote.status_code == 400
    scene_level = client.post("/api/commands", json={
        "action": "scene.set", "scene": "test-all", "level": 100})
    assert scene_level.status_code == 400
    bad_level = client.post("/api/commands", json={
        "action": "device.set", "addr": "11.11.11", "level": 300})
    assert bad_level.status_code == 400


def test_command_busy_and_offline(monkeypatch):
    client, fake = _command_app(monkeypatch)
    fake.error = CommandBusy("busy")
    assert client.post("/api/commands", json={
        "action": "device.on", "addr": "11.11.11"}).status_code == 409
    fake.error = CommandNotConnected("offline")
    assert client.post("/api/commands", json={
        "action": "device.on", "addr": "11.11.11"}).status_code == 503


def test_command_rejects_cross_origin(monkeypatch):
    client, _fake = _command_app(monkeypatch)
    response = client.post(
        "/api/commands",
        json={"action": "device.on", "addr": "11.11.11"},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    same = client.post(
        "/api/commands",
        json={"action": "device.on", "addr": "11.11.11"},
        headers={"Origin": "http://testserver"},
    )
    assert same.status_code == 202


def test_index_embeds_command_flag(monkeypatch):
    monkeypatch.setenv("TRUSTED_IPS", "*")
    monkeypatch.delenv("ENABLE_COMMANDS", raising=False)
    text = TestClient(create_app(FIXTURE)).get("/").text
    assert "__COMMANDS_ENABLED__" not in text
    assert "let COMMANDS_ENABLED = false;" in text
    monkeypatch.setenv("ENABLE_COMMANDS", "1")
    text = TestClient(create_app(FIXTURE)).get("/").text
    assert "let COMMANDS_ENABLED = true;" in text
