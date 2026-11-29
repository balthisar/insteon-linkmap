"""Decode Insteon link data bytes into human-readable values.

The three data bytes on a responder record are ``(on_level, ramp_rate,
unused)``; the meaning depends on the device type.  The ramp-rate table comes
from ``insteon_mqtt.device.base.DimmerBase`` and the 0-100 level conversion
matches insteon-mqtt's ``link_data_to_pretty`` so the viewer agrees with what
``print-db`` reports.
"""

from __future__ import annotations

from typing import Any

RAMP_RATE = {
    0x00: 540, 0x01: 480, 0x02: 420, 0x03: 360, 0x04: 300,
    0x05: 270, 0x06: 240, 0x07: 210, 0x08: 180, 0x09: 150,
    0x0a: 120, 0x0b: 90, 0x0c: 60, 0x0d: 47, 0x0e: 43, 0x0f: 39,
    0x10: 34, 0x11: 32, 0x12: 30, 0x13: 28, 0x14: 26,
    0x15: 23.5, 0x16: 21.5, 0x17: 19, 0x18: 8.5, 0x19: 6.5,
    0x1a: 4.5, 0x1b: 2, 0x1c: .5, 0x1d: .3, 0x1e: .2, 0x1f: .1,
}

# Config device types that carry a dimmable load (or light group).
DIMMER_TYPES = {"dimmer", "keypad_linc", "fan_linc"}
# Config device types whose responder record is an on/off switch.
SWITCH_TYPES = {
    "switch", "outlet", "keypad_linc_sw", "io_linc", "ezio4o", "relay",
}
# Fallbacks when a device is not in config.yaml but its model is known.
DIMMER_FAMILIES = {"dimmer", "keypad", "fan"}
SWITCH_FAMILIES = {"switch", "relay"}


def decode(device_type: str | None, family: str, data: Any) -> dict[str, Any]:
    """Return display values for one responder link record."""
    raw = [int(value) for value in data][:3]
    while len(raw) < 3:
        raw.append(0)

    if device_type == "keypad_linc_sw" or device_type in SWITCH_TYPES:
        kind = "switch"
    elif device_type in DIMMER_TYPES:
        kind = "dimmer"
    elif device_type is None and family in SWITCH_FAMILIES:
        kind = "switch"
    elif family in DIMMER_FAMILIES:
        kind = "dimmer"
    else:
        kind = "raw"

    result = {
        "kind": kind,
        "on_level": None,
        "on_off": None,
        "ramp_rate": None,
        "raw": raw,
    }
    if kind == "dimmer":
        # 255 -> 100.0, 166 -> 65.1, 0 -> 0.0 (insteon-mqtt's conversion).
        result["on_level"] = int((raw[0] / .255) + .5) / 10
        result["ramp_rate"] = RAMP_RATE.get(raw[1])
    elif kind == "switch":
        result["on_off"] = 1 if raw[0] else 0
    return result
