"""Live device state from the insteon-mqtt MQTT broker.

The viewer reads the same broker the insteon-mqtt server talks to.  State
topics are the standard ``insteon/<address>/.../state`` ones; payloads are
either plain strings (``on``, ``off``, ``wet``, ``low``) or JSON objects (a
dimmer's ``{"state": "on", "brightness": 255}``, for example).

``MqttState`` opens the broker connection lazily when the first SSE viewer
subscribes and closes it when the last one leaves.  It never publishes, so the
map stays read-only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from .commands import CommandSpec
from .config import resolve_site
from .site import normalize_addr
from .watch import Event

logger = logging.getLogger(__name__)

TOPIC_ROOT = "insteon"
DEFAULT_PORT = 1883
COMMAND_TIMEOUT = 30.0
ENV_BROKER = "MQTT_BROKER"
ENV_PORT = "MQTT_PORT"

ON_VALUES = {"on", "open", "wet", "true", "1"}
OFF_VALUES = {"off", "closed", "dry", "false", "0"}
ALERT_VALUES = {"wet", "smoke", "co"}
FAN_VALUES = {"low", "medium", "high"}

ClientFactory = Callable[["Broker"], Any]


class CommandBusy(RuntimeError):
    """Another command is already in flight."""


class CommandNotConnected(RuntimeError):
    """The MQTT command channel is not connected."""


class CommandPublishError(RuntimeError):
    """The command could not be sent to the broker."""


@dataclass(frozen=True)
class Broker:
    """Broker connection values read from ``config.yaml``."""

    host: str
    port: int = DEFAULT_PORT
    username: str | None = None
    password: str | None = None
    keepalive: int = 60
    tls: dict[str, Any] | None = None


def broker_from_config(
    raw_config: dict[str, Any],
    env: Mapping[str, str] | None = None,
) -> Broker | None:
    """Return the broker settings, or None when MQTT is not configured.

    ``MQTT_BROKER`` and ``MQTT_PORT`` override the values in ``config.yaml``,
    which is useful when the viewer runs on a different machine from
    insteon-mqtt.  An ``mqtt`` section is still required to enable MQTT.
    """
    env = os.environ if env is None else env
    section = raw_config.get("mqtt")
    if not isinstance(section, dict):
        return None
    value = env.get(ENV_BROKER) or section.get("broker") or section.get("host")
    host = str(value).strip() if value else ""
    if not host:
        return None
    port_value = env.get(ENV_PORT) or section.get("port", DEFAULT_PORT)
    try:
        port = int(port_value)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    try:
        keepalive = int(section.get("keep_alive", section.get("keepalive", 60)))
    except (TypeError, ValueError):
        keepalive = 60

    tls: dict[str, Any] | None = None
    encryption = section.get("encryption")
    if isinstance(encryption, dict) and (
        encryption.get("enable") or encryption.get("ca_cert")
    ):
        tls = {}
        if encryption.get("ca_cert"):
            tls["ca_certs"] = encryption["ca_cert"]
        if encryption.get("certfile"):
            tls["certfile"] = encryption["certfile"]
        if encryption.get("keyfile"):
            tls["keyfile"] = encryption["keyfile"]

    return Broker(
        host=str(host),
        port=port,
        username=section.get("username") or None,
        password=section.get("password") or None,
        keepalive=keepalive,
        tls=tls,
    )


def parse_topic(topic: str) -> tuple[str, str, str | None] | None:
    """Map a topic to ``(address, attribute, button)`` or None.

    ``insteon/aa.bb.cc/state``            -> (addr, "state", None)
    ``insteon/aa.bb.cc/state/2``          -> (addr, "state", "2")
    ``insteon/aa.bb.cc/fan/state``        -> (addr, "fan", None)
    ``insteon/aa.bb.cc/sensor/state``     -> (addr, "sensor", None)
    """
    parts = topic.split("/")
    if len(parts) < 3 or parts[0] != TOPIC_ROOT:
        return None
    addr = normalize_addr(parts[1])
    if addr is None:
        return None
    rest = parts[2:]
    try:
        index = rest.index("state")
    except ValueError:
        return None
    before = rest[:index]
    after = rest[index + 1:]
    if len(before) > 1 or len(after) > 1:
        return None
    return addr, (before[0] if before else "state"), (after[0] if after else None)


def parse_payload(payload: bytes | str) -> Any:
    """Decode a payload as JSON when it is an object, otherwise as text."""
    if isinstance(payload, bytes):
        text = payload.decode("utf-8", errors="replace")
    else:
        text = str(payload)
    text = text.strip()
    if not text:
        return ""
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _level_percent(level: int) -> int:
    return int(round(level / 2.55))


def normalize_value(value: Any) -> dict[str, Any]:
    """Turn one payload into the per-topic value used by the viewer."""
    entry: dict[str, Any] = {
        "on": None,
        "level": None,
        "text": "",
        "alert": False,
        "reason": None,
        "fields": {},
        "raw": value,
        "updated": time.time(),
    }

    if isinstance(value, dict):
        state = value.get("state", value.get("on"))
        if isinstance(state, bool):
            entry["on"] = state
            entry["text"] = "on" if state else "off"
        elif state is not None:
            text = str(state).strip()
            entry["text"] = text
            if text.lower() in ON_VALUES:
                entry["on"] = True
            elif text.lower() in OFF_VALUES:
                entry["on"] = False
            entry["alert"] = text.lower() in ALERT_VALUES

        level = value.get("brightness", value.get("level"))
        if isinstance(level, str) and level.strip().isdigit():
            level = int(level)
        if isinstance(level, (int, float)):
            entry["level"] = int(level)
            if entry["on"] is None:
                entry["on"] = entry["level"] > 0

        reason = value.get("reason")
        if reason is not None:
            entry["reason"] = str(reason)

        fields = {
            key: inner for key, inner in value.items()
            if key not in ("state", "on", "brightness", "level", "reason")
        }
        entry["fields"] = fields
        if not entry["text"] and fields:
            parts = []
            for key, inner in fields.items():
                text = str(inner)
                if text.lower() in ALERT_VALUES:
                    entry["alert"] = True
                parts.append("%s %s" % (key, text))
            entry["text"] = " \u00b7 ".join(parts)
            if entry["on"] is None:
                flags = [
                    str(inner).lower() in ON_VALUES
                    for inner in fields.values()
                    if str(inner).lower() in ON_VALUES | OFF_VALUES
                ]
                if flags:
                    entry["on"] = any(flags)
        return entry

    text = str(value).strip()
    entry["text"] = text
    lower = text.lower()
    entry["on"] = True if lower in ON_VALUES else False if lower in OFF_VALUES else None
    entry["alert"] = lower in ALERT_VALUES
    if lower in FAN_VALUES:
        entry["on"] = True
    return entry


def summarize(entries: dict[tuple[str, str | None], dict[str, Any]]) -> dict[str, Any]:
    """Return the compact badge state for one device."""
    main = entries.get(("state", None))
    if main is None:
        main = entries.get(("state", "1"))
    if main is not None:
        text = main["text"]
        if main["level"] is not None and main["on"] is not None:
            text = ("on " if main["on"] else "off ") + \
                str(_level_percent(main["level"])) + "%"
        return {
            "on": main["on"],
            "text": text or "unknown",
            "alert": main["alert"],
        }

    buttons = {
        button: entry for (attribute, button), entry in entries.items()
        if attribute == "state" and button is not None
    }
    if buttons:
        on = [name for name, entry in buttons.items() if entry["on"]]
        if not on:
            text = "off"
        elif len(buttons) == 1:
            text = "on"
        else:
            text = "%d/%d on" % (len(on), len(buttons))
        return {
            "on": bool(on),
            "text": text,
            "alert": any(entry["alert"] for entry in buttons.values()),
        }

    parts: list[str] = []
    on: bool | None = None
    alert = False
    for (attribute, _button), entry in sorted(entries.items()):
        if not entry["text"]:
            continue
        label = "" if attribute == "state" else attribute + " "
        parts.append((label + entry["text"]).strip())
        if entry["on"] is True:
            on = True
        elif entry["on"] is False and on is None:
            on = False
        alert = alert or entry["alert"]
    return {"on": on, "text": " \u00b7 ".join(parts), "alert": alert}


def device_payload(
    entries: dict[tuple[str, str | None], dict[str, Any]]
) -> dict[str, Any]:
    """Group per-topic entries into the JSON shape the viewer consumes."""
    attrs: dict[str, Any] = {}
    buttons: dict[str, Any] = {}
    for (attribute, button), entry in entries.items():
        if button is None:
            attrs[attribute] = entry
        else:
            buttons.setdefault(button, {})[attribute] = entry
    updated = max((entry["updated"] for entry in entries.values()), default=None)
    return {
        "summary": summarize(entries),
        "attrs": attrs,
        "buttons": buttons,
        "updated": updated,
    }


def _make_client(broker: Broker) -> mqtt.Client:
    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id="linkmap-" + uuid.uuid4().hex[:8],
        clean_session=True,
        protocol=mqtt.MQTTv311,
    )
    if broker.username:
        client.username_pw_set(broker.username, broker.password)
    if broker.tls:
        client.tls_set(**broker.tls)
    client.reconnect_delay_set(1, 30)
    return client


class MqttState:
    """Hold live device state and fan updates out to SSE listeners."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        client_factory: ClientFactory | None = None,
    ) -> None:
        paths = resolve_site(root)
        self._broker = broker_from_config(paths.raw_config)
        self._client_factory = client_factory or _make_client
        self._client: mqtt.Client | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._entries: dict[str, dict[tuple[str, str | None], dict[str, Any]]] = {}
        self._listeners: set[asyncio.Queue[Event]] = set()
        self._status = "off" if self._broker is None else "connecting"
        self._detail = "" if self._broker is not None else "MQTT is not configured"
        mqtt_config = paths.raw_config.get("mqtt")
        self._command_topic = "insteon/command"
        if isinstance(mqtt_config, dict):
            configured = mqtt_config.get("cmd_topic")
            if configured:
                self._command_topic = str(configured).strip("/")
        self._active: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    async def listen(self) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=32)
        self._listeners.add(queue)
        self._ensure_started()
        try:
            yield Event("live", json.dumps(
                {"states": self.states(), "snapshot": True}
            ))
            yield Event("mqtt", json.dumps(
                {"status": self._status, "detail": self._detail}
            ))
            while True:
                yield await queue.get()
        finally:
            self._listeners.discard(queue)
            if not self._listeners:
                self._stop()

    def states(self) -> dict[str, Any]:
        return {
            addr: device_payload(entries)
            for addr, entries in self._entries.items()
        }

    @property
    def status(self) -> str:
        """Current broker status (off/connecting/connected/offline)."""
        return self._status

    @property
    def connected(self) -> bool:
        return (
            self._status == "connected"
            and self._client is not None
            and bool(self._client.is_connected())
        )

    @property
    def busy(self) -> bool:
        return self._active is not None

    async def execute(self, spec: CommandSpec, client_token: str = "") -> str:
        """Publish one allowlisted command and track its session replies."""
        if self._active is not None:
            raise CommandBusy("another command is still running")
        client = self._client
        if client is None or self._status != "connected" or not client.is_connected():
            raise CommandNotConnected("MQTT is not connected")
        command_id = uuid.uuid4().hex
        topic = "%s/%s" % (self._command_topic, spec.target)
        reply_topic = "%s/session/%s" % (topic, command_id)
        needs_subscription = not reply_topic.startswith(TOPIC_ROOT + "/")
        if needs_subscription:
            try:
                result, _mid = client.subscribe(reply_topic, qos=2)
            except Exception as exc:  # noqa: BLE001
                raise CommandPublishError(
                    "unable to subscribe to the command reply") from exc
            if result != mqtt.MQTT_ERR_SUCCESS:
                raise CommandPublishError(
                    "unable to subscribe to the command reply")

        self._active = {
            "id": command_id,
            "client": client_token,
            "reply": reply_topic,
            "subscribed": needs_subscription,
            "timeout": None,
        }
        payload = dict(spec.payload)
        payload["session"] = command_id
        try:
            info = client.publish(topic, json.dumps(payload), qos=2)
        except Exception as exc:  # noqa: BLE001
            self._finish_command()
            raise CommandPublishError("unable to publish the command") from exc
        if getattr(info, "rc", mqtt.MQTT_ERR_SUCCESS) != mqtt.MQTT_ERR_SUCCESS:
            self._finish_command()
            raise CommandPublishError("broker rejected the command")

        loop = asyncio.get_running_loop()
        self._active["timeout"] = loop.call_later(
            COMMAND_TIMEOUT, self._expire, command_id
        )
        self._publish(Event("command", json.dumps({
            "id": command_id,
            "client": client_token,
            "state": "sent",
            "action": spec.action,
            "target": spec.target,
            "label": spec.label,
        })))
        return command_id

    # ------------------------------------------------------------------
    def _ensure_started(self) -> None:
        if self._client is not None or self._broker is None:
            return
        self._loop = asyncio.get_running_loop()
        self._entries.clear()
        self._set_status("connecting", "Connecting to %s:%s" % (
            self._broker.host, self._broker.port))
        try:
            client = self._client_factory(self._broker)
        except Exception as exc:  # noqa: BLE001 - never break the viewer
            logger.exception("unable to create MQTT client")
            self._set_status("offline", "Unable to create MQTT client: %s" % exc)
            return
        client.on_connect = self._on_connect
        client.on_connect_fail = self._on_connect_fail
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        try:
            client.connect_async(
                self._broker.host, self._broker.port, self._broker.keepalive
            )
            client.loop_start()
        except Exception as exc:  # noqa: BLE001
            logger.exception("unable to start MQTT client")
            self._client = None
            self._set_status("offline", "Unable to start MQTT client: %s" % exc)

    def _stop(self) -> None:
        self._finish_command()
        client, self._client = self._client, None
        self._loop = None
        if client is None:
            return
        try:
            client.disconnect()
        except Exception:  # noqa: BLE001
            logger.debug("MQTT disconnect failed", exc_info=True)
        try:
            client.loop_stop()
        except Exception:  # noqa: BLE001
            logger.debug("MQTT loop_stop failed", exc_info=True)

    # ------------------------------------------------------------------
    def _on_connect(self, client, _userdata, _flags, reason_code, _properties):
        value = getattr(reason_code, "value", reason_code)
        try:
            ok = int(value) == 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            self._post(lambda: self._set_status(
                "offline", "Broker rejected connection: %s" % reason_code
            ))
            return
        try:
            client.subscribe(TOPIC_ROOT + "/#", qos=1)
        except Exception:  # noqa: BLE001
            logger.debug("MQTT subscribe failed", exc_info=True)
        self._post(lambda: self._set_status(
            "connected", "%s:%s" % (self._broker.host, self._broker.port)
            if self._broker else "connected"
        ))

    def _on_connect_fail(self, _client, _userdata):
        broker = self._broker
        detail = "offline" if broker is None else "Unable to reach %s:%s" % (
            broker.host, broker.port)
        self._post(lambda: self._set_status("offline", detail))

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties):
        detail = "Disconnected"
        value = getattr(reason_code, "value", reason_code)
        if value:
            detail = "Disconnected (%s)" % reason_code
        self._post(lambda: self._connection_lost(detail))

    def _connection_lost(self, detail: str) -> None:
        self._set_status("offline", detail)
        self._fail_active("MQTT connection lost")

    def _on_message(self, _client, _userdata, message):
        active = self._active
        if active is not None and message.topic == active["reply"]:
            command_id = active["id"]
            payload = message.payload
            self._post(lambda: self._handle_reply(command_id, payload))
            return
        parsed = parse_topic(message.topic)
        if parsed is None:
            return
        addr, attribute, button = parsed
        if not message.payload:
            self._post(lambda: self._clear(addr, attribute, button))
            return
        value = parse_payload(message.payload)
        self._post(lambda: self._apply(addr, attribute, button, value))

    def _post(self, callback: Callable[[], None]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(callback)
        except RuntimeError:
            logger.debug("event loop closed before MQTT update", exc_info=True)

    # ------------------------------------------------------------------
    def _handle_reply(self, command_id: str, payload: bytes) -> None:
        active = self._active
        if active is None or active["id"] != command_id:
            return
        try:
            data = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        reply_type = str(data.get("type", "")).upper()
        value = data.get("data")
        self._publish(Event("command", json.dumps({
            "id": active["id"],
            "client": active.get("client", ""),
            "type": reply_type,
            "data": value,
        })))
        if reply_type == "END":
            self._finish_command()

    def _expire(self, command_id: str) -> None:
        active = self._active
        if active is None or active["id"] != command_id:
            return
        self._publish(Event("command", json.dumps({
            "id": command_id,
            "client": active.get("client", ""),
            "type": "ERROR",
            "data": "Timed out waiting for insteon-mqtt",
        })))
        self._publish(Event("command", json.dumps({
            "id": command_id,
            "client": active.get("client", ""),
            "type": "END",
        })))
        self._finish_command()

    def _fail_active(self, reason: str) -> None:
        active = self._active
        if active is None:
            return
        for reply_type, value in (("ERROR", reason), ("END", None)):
            self._publish(Event("command", json.dumps({
                "id": active["id"],
                "client": active.get("client", ""),
                "type": reply_type,
                "data": value,
            })))
        self._finish_command()

    def _finish_command(self) -> None:
        active, self._active = self._active, None
        if active is None:
            return
        handle = active.get("timeout")
        if handle is not None:
            handle.cancel()
        client = self._client
        if client is not None and active.get("subscribed"):
            try:
                client.unsubscribe(active["reply"])
            except Exception:  # noqa: BLE001
                logger.debug("MQTT unsubscribe failed", exc_info=True)

    def _apply(self, addr: str, attribute: str, button: str | None,
               value: Any) -> None:
        entries = self._entries.setdefault(addr, {})
        entries[(attribute, button)] = normalize_value(value)
        self._publish(Event("live", json.dumps({
            "states": {addr: device_payload(entries)}
        })))

    def _clear(self, addr: str, attribute: str, button: str | None) -> None:
        entries = self._entries.get(addr)
        if entries is None:
            return
        entries.pop((attribute, button), None)
        if entries:
            payload: dict[str, Any] | None = device_payload(entries)
        else:
            self._entries.pop(addr, None)
            payload = None
        self._publish(Event("live", json.dumps({"states": {addr: payload}})))

    def _set_status(self, status: str, detail: str = "") -> None:
        self._status = status
        self._detail = detail
        self._publish(Event("mqtt", json.dumps(
            {"status": status, "detail": detail}
        )))

    def _publish(self, event: Event) -> None:
        for queue in list(self._listeners):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:  # pragma: no cover - raced drain
                pass
