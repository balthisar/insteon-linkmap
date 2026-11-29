import asyncio
import json
import pytest
import shutil
from pathlib import Path
from types import SimpleNamespace

from insteon_linkmap.commands import CommandSpec
from insteon_linkmap.mqtt_state import (
    Broker,
    CommandBusy,
    MqttState,
    broker_from_config,
    device_payload,
    normalize_value,
    parse_payload,
    parse_topic,
    summarize,
)

FIXTURE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture(autouse=True)
def clean_mqtt_environment(monkeypatch):
    monkeypatch.delenv("MQTT_BROKER", raising=False)
    monkeypatch.delenv("MQTT_PORT", raising=False)


def _site_with_mqtt(tmp_path):
    root = tmp_path / "site"
    shutil.copytree(FIXTURE, root)
    config = root / "config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8")
        + "\nmqtt:\n  broker: 127.0.0.1\n  port: 1883\n",
        encoding="utf-8",
    )
    return root


def test_topics_map_to_address_attribute_and_button():
    assert parse_topic("insteon/11.11.11/state") == ("11.11.11", "state", None)
    assert parse_topic("insteon/11.11.11/state/2") == ("11.11.11", "state", "2")
    assert parse_topic("insteon/11.11.11/fan/state") == ("11.11.11", "fan", None)
    assert parse_topic("insteon/11.11.11/sensor/state") == (
        "11.11.11", "sensor", None)
    assert parse_topic("insteon/command/11.11.11") is None
    assert parse_topic("insteon/availability") is None
    assert parse_topic("homeassistant/light/x/state") is None


def test_payloads_parse_json_or_text():
    assert parse_payload(b'{"state": "on", "brightness": 166}') == {
        "state": "on", "brightness": 166}
    assert parse_payload(b"on") == "on"
    assert parse_payload("wet") == "wet"
    assert parse_payload(b"") == ""


def test_broker_config():
    assert broker_from_config({}, env={}) is None
    broker = broker_from_config({
        "mqtt": {
            "broker": "broker.local",
            "port": 1884,
            "username": "user",
            "password": "secret",
            "keep_alive": 15,
        }
    }, env={})
    assert broker == Broker("broker.local", 1884, "user", "secret", 15, None)
    tls = broker_from_config({
        "mqtt": {"broker": "example", "encryption": {
            "enable": True, "ca_cert": "/ca.pem"}}
    }, env={})
    assert tls is not None
    assert tls.tls == {"ca_certs": "/ca.pem"}


def test_broker_env_overrides_and_can_enable():
    config = {
        "mqtt": {
            "broker": "127.0.0.1",
            "port": 1883,
            "username": "user",
            "password": "secret",
        }
    }
    broker = broker_from_config(config, env={
        "MQTT_BROKER": "10.0.0.10", "MQTT_PORT": "1884"})
    assert broker == Broker("10.0.0.10", 1884, "user", "secret", 60, None)

    # Without an mqtt section the feature stays disabled.
    assert broker_from_config({}, env={"MQTT_BROKER": "broker.lan"}) is None

    # An empty variable is not an override.
    assert broker_from_config(config, env={"MQTT_BROKER": ""}).host == \
        "127.0.0.1"

    # MQTT_PORT overrides the port even when the host comes from config.
    broker = broker_from_config(config, env={"MQTT_PORT": "1999"})
    assert (broker.host, broker.port) == ("127.0.0.1", 1999)


def test_dimmer_state_and_level():
    entry = normalize_value({"state": "on", "brightness": 166, "reason": "device"})
    assert entry["on"] is True
    assert entry["level"] == 166
    assert entry["reason"] == "device"
    summary = summarize({("state", None): entry})
    assert summary == {"on": True, "text": "on 65%", "alert": False}


def test_switch_and_alert_states():
    assert summarize({("state", None): normalize_value("on")})["text"] == "on"
    assert summarize({("state", None): normalize_value("off")})["on"] is False
    wet = summarize({("state", None): normalize_value("wet")})
    assert wet["on"] is True
    assert wet["alert"] is True
    fan = summarize({("fan", None): normalize_value("low")})
    assert fan == {"on": True, "text": "fan low", "alert": False}


def test_keypad_buttons_and_multi_field_payload():
    buttons = {
        ("state", "1"): normalize_value("on"),
        ("state", "2"): normalize_value("off"),
        ("state", "3"): normalize_value("on"),
    }
    # Button 1 is the load on a KeypadLinc, so it is the primary state.
    assert summarize(buttons) == {"on": True, "text": "on", "alert": False}
    secondary = {("state", "2"): normalize_value("off"),
                 ("state", "3"): normalize_value("on")}
    assert summarize(secondary) == {"on": True, "text": "1/2 on", "alert": False}

    payload = device_payload({("state", None): normalize_value(
        {"sensor": "on", "relay": "off"})})
    assert payload["summary"]["text"] == "sensor on \u00b7 relay off"
    assert payload["summary"]["on"] is True


class FakeClient:
    def __init__(self):
        self.connected_to = None
        self.subscribed = None
        self.started = False
        self.stopped = False
        self.disconnected = False

    def connect_async(self, host, port, keepalive):
        self.connected_to = (host, port, keepalive)

    def loop_start(self):
        self.started = True

    def loop_stop(self):
        self.stopped = True

    def disconnect(self):
        self.disconnected = True

    def subscribe(self, topic, qos=1):
        self.subscribed = (topic, qos)
        return (0, 1)

    def unsubscribe(self, topic):
        self.unsubscribed = topic
        return (0, 1)

    def publish(self, topic, payload, qos=0):
        self.published = (topic, payload, qos)
        return SimpleNamespace(rc=0)

    def is_connected(self):
        return True


def test_disabled_when_config_has_no_mqtt():
    async def scenario():
        state = MqttState(FIXTURE)
        agen = state.listen()
        try:
            snapshot = await asyncio.wait_for(agen.__anext__(), 2)
            assert json.loads(snapshot.data) == {"states": {}, "snapshot": True}
            status = await asyncio.wait_for(agen.__anext__(), 2)
            assert json.loads(status.data)["status"] == "off"
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_listen_connects_and_publishes_state(tmp_path):
    root = _site_with_mqtt(tmp_path)
    fake = FakeClient()

    async def scenario():
        state = MqttState(root, client_factory=lambda _broker: fake)
        agen = state.listen()
        try:
            assert json.loads((await agen.__anext__()).data)["snapshot"] is True
            await asyncio.wait_for(agen.__anext__(), 2)

            fake.on_connect(fake, None, None, 0, None)
            fake.on_message(fake, None, SimpleNamespace(
                topic="insteon/11.11.11/state",
                payload=b'{"state": "on", "brightness": 166}',
            ))

            statuses = []
            live = None
            for _ in range(6):
                event = await asyncio.wait_for(agen.__anext__(), 2)
                if event.name == "mqtt":
                    statuses.append(json.loads(event.data)["status"])
                elif event.name == "live":
                    data = json.loads(event.data)
                    if "11.11.11" in data["states"]:
                        live = data
                        break
            assert "connected" in statuses
            assert live is not None
            assert live.get("snapshot") is not True
            assert live["states"]["11.11.11"]["summary"]["text"] == "on 65%"
            assert fake.connected_to == ("127.0.0.1", 1883, 60)
        finally:
            await agen.aclose()

    asyncio.run(scenario())
    assert fake.started is True
    assert fake.stopped is True
    assert fake.disconnected is True


def test_empty_payload_clears_state(tmp_path):
    root = _site_with_mqtt(tmp_path)
    fake = FakeClient()

    async def scenario():
        state = MqttState(root, client_factory=lambda _broker: fake)
        agen = state.listen()
        try:
            await agen.__anext__()
            await agen.__anext__()
            fake.on_message(fake, None, SimpleNamespace(
                topic="insteon/11.11.11/state", payload=b"on"))
            while True:
                event = await asyncio.wait_for(agen.__anext__(), 2)
                if event.name == "live" and "11.11.11" in json.loads(event.data)["states"]:
                    break
            fake.on_message(fake, None, SimpleNamespace(
                topic="insteon/11.11.11/state", payload=b""))
            while True:
                event = await asyncio.wait_for(agen.__anext__(), 2)
                if event.name == "live":
                    data = json.loads(event.data)
                    if data["states"].get("11.11.11", "missing") is None:
                        break
            assert state.states() == {}
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_mqtt_state_uses_environment_override(tmp_path, monkeypatch):
    root = _site_with_mqtt(tmp_path)
    monkeypatch.setenv("MQTT_BROKER", "broker.lan")
    fake = FakeClient()

    async def scenario():
        state = MqttState(root, client_factory=lambda _broker: fake)
        agen = state.listen()
        try:
            await agen.__anext__()
            await agen.__anext__()
            assert fake.connected_to == ("broker.lan", 1883, 60)
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_command_publish_and_session_end(tmp_path):
    root = _site_with_mqtt(tmp_path)
    fake = FakeClient()

    async def scenario():
        state = MqttState(root, client_factory=lambda _broker: fake)
        agen = state.listen()
        try:
            await agen.__anext__()
            await agen.__anext__()
            fake.on_connect(fake, None, None, 0, None)
            await asyncio.sleep(0)

            spec = CommandSpec(
                "device.on", "11.11.11",
                {"cmd": "on", "level": 255, "group": 1, "reason": "linkmap"},
                "Turn on Test Dimmer",
            )
            command_id = await state.execute(spec, "client-1")
            assert state.busy
            with pytest.raises(CommandBusy):
                await state.execute(spec, "client-1")

            sent = None
            for _ in range(5):
                event = await asyncio.wait_for(agen.__anext__(), 2)
                if event.name == "command":
                    data = json.loads(event.data)
                    if data.get("state") == "sent":
                        sent = data
                        break
            assert sent is not None
            assert sent["client"] == "client-1"
            assert sent["label"] == "Turn on Test Dimmer"

            topic, payload, qos = fake.published
            assert topic == "insteon/command/11.11.11"
            assert qos == 2
            data = json.loads(payload)
            assert data["session"] == command_id
            assert data["reason"] == "linkmap"
            assert data["cmd"] == "on"

            reply_topic = topic + "/session/" + command_id
            fake.on_message(fake, None, SimpleNamespace(
                topic=reply_topic,
                payload=b'{"type": "MESSAGE", "data": "working"}',
            ))
            fake.on_message(fake, None, SimpleNamespace(
                topic=reply_topic, payload=b'{"type": "END", "data": null}',
            ))
            await asyncio.sleep(0)
            replies = []
            for _ in range(5):
                event = await asyncio.wait_for(agen.__anext__(), 2)
                if event.name == "command":
                    replies.append(json.loads(event.data))
                if any(r.get("type") == "END" for r in replies):
                    break
            assert any(r.get("type") == "MESSAGE" for r in replies)
            assert any(r.get("type") == "END" for r in replies)
            assert not state.busy
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_command_timeout_releases_lock(tmp_path):
    root = _site_with_mqtt(tmp_path)
    fake = FakeClient()

    async def scenario():
        state = MqttState(root, client_factory=lambda _broker: fake)
        agen = state.listen()
        try:
            await agen.__anext__()
            await agen.__anext__()
            fake.on_connect(fake, None, None, 0, None)
            await asyncio.sleep(0)
            spec = CommandSpec(
                "device.off", "11.11.11",
                {"cmd": "off", "group": 1, "reason": "linkmap"},
                "Turn off Test Dimmer",
            )
            command_id = await state.execute(spec, "client-2")
            state._expire(command_id)
            assert not state.busy
            replies = []
            for _ in range(5):
                event = await asyncio.wait_for(agen.__anext__(), 2)
                if event.name == "command":
                    replies.append(json.loads(event.data))
                if any(r.get("type") == "END" for r in replies):
                    break
            assert any(r.get("type") == "ERROR" for r in replies)
        finally:
            await agen.aclose()

    asyncio.run(scenario())
