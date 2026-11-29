"""Allowlisted v0.4 commands.

The viewer only exposes a small, typed set of MQTT management commands.  It
never accepts a topic, payload, reason or command name from the browser.  The
same capability rules are used to build the UI metadata and to validate the
incoming request server-side.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .site import Site, normalize_addr

REASON = "linkmap"

# Device types whose load can be switched.  Thermostats, sensors and remotes
# are deliberately excluded.
CONTROLLABLE_TYPES = {
    "dimmer", "switch", "outlet", "keypad_linc", "keypad_linc_sw",
    "fan_linc", "io_linc", "ezio4o",
}
DIMMABLE_TYPES = {"dimmer", "keypad_linc", "fan_linc"}
CONTROLLABLE_FAMILIES = {"dimmer", "switch", "keypad", "fan", "relay"}


class CommandError(ValueError):
    """The requested command is not allowlisted or is malformed."""


@dataclass(frozen=True)
class CommandSpec:
    """A validated command ready to publish."""

    action: str
    target: str
    payload: dict[str, Any]
    label: str


def device_control(site: Site, addr: str) -> dict[str, bool]:
    """Return whether a device's load can be controlled."""
    empty = {"on_off": False, "level": False}
    if addr == site.modem_addr or addr not in site.types:
        return empty
    if site.is_controller_only(addr):
        return empty
    device = site.devices.get(addr)
    model = site.model_of(device) if device else "?"
    family = site.family_of(addr, model)
    device_type = site.types.get(addr)
    if (device_type not in CONTROLLABLE_TYPES
            and family not in CONTROLLABLE_FAMILIES):
        return empty
    if device_type in DIMMABLE_TYPES:
        level = True
    elif device_type in CONTROLLABLE_TYPES:
        level = False
    else:
        level = family in ("dimmer", "fan")
    return {"on_off": True, "level": level}


def scene_control(
    site: Site, controllers: Sequence[Sequence[Any]]
) -> dict[str, Any]:
    """Return whether a scene can be activated and level-tested."""
    result: dict[str, Any] = {"activate": False, "level": False, "via": None}
    if not controllers:
        return result
    first_addr, _first_group = controllers[0][0], controllers[0][1]
    if first_addr == site.modem_addr or first_addr in site.types:
        result["activate"] = True
        result["via"] = first_addr
    has_modem = any(addr == site.modem_addr for addr, _group in controllers)
    if not has_modem and device_control(site, first_addr)["on_off"]:
        result["level"] = True
    return result


def _level(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        raise CommandError("level is required (0-255)")
    try:
        level = int(value)
    except (TypeError, ValueError) as exc:
        raise CommandError("level must be an integer (0-255)") from exc
    if not 0 <= level <= 255:
        raise CommandError("level must be between 0 and 255")
    return level


def _level_label(level: int) -> str:
    return str(int(round(level / 2.55))) + "%"


def build_device_command(
    site: Site, addr: str, action: str, level: Any = None
) -> CommandSpec:
    """Validate and build a load command for one device."""
    addr = normalize_addr(addr) or ""
    control = device_control(site, addr)
    if not control["on_off"]:
        raise CommandError("device is not an allowlisted load")
    name = site.display_name(addr)
    if action == "on":
        payload = {"cmd": "on", "level": 255, "group": 1, "reason": REASON}
        label = "Turn on " + name
    elif action == "off":
        payload = {"cmd": "off", "group": 1, "reason": REASON}
        label = "Turn off " + name
    elif action == "set":
        if not control["level"]:
            raise CommandError("device does not support a level")
        level = _level(level)
        payload = {
            "cmd": "set", "level": level, "group": 1, "reason": REASON,
        }
        label = "Set %s to %s" % (name, _level_label(level))
    else:
        raise CommandError("unknown device action")
    return CommandSpec("device." + action, addr, payload, label)


def build_scene_command(
    site: Site, scene: dict[str, Any], action: str, level: Any = None
) -> CommandSpec:
    """Validate and build a scene command for its first controller."""
    controllers = scene.get("controllers") or []
    if not controllers:
        raise CommandError("scene has no controller")
    control = scene_control(site, controllers)
    addr, group = controllers[0][0], controllers[0][1]
    label = scene.get("label") or scene.get("name") or "scene"
    if action == "on":
        if not control["activate"]:
            raise CommandError("scene cannot be activated")
        payload = {
            "cmd": "scene", "is_on": True, "group": group,
            "reason": REASON,
        }
        title = "Activate " + label
    elif action == "off":
        if not control["activate"]:
            raise CommandError("scene cannot be activated")
        payload = {
            "cmd": "scene", "is_on": False, "group": group,
            "reason": REASON,
        }
        title = "Deactivate " + label
    elif action == "set":
        if not control["level"]:
            raise CommandError("scene does not support a level")
        level = _level(level)
        payload = {
            "cmd": "scene_set", "level": level, "group": group,
            "reason": REASON,
        }
        title = "Set %s to %s" % (label, _level_label(level))
    else:
        raise CommandError("unknown scene action")
    return CommandSpec("scene." + action, addr, payload, title)
