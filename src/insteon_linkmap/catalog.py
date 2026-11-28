"""Small read-only catalogue of Insteon model descriptions.

The JSON file is generated from ``insteon_mqtt.catalog`` so the viewer does
not need to import (or depend on) the insteon-mqtt package at runtime.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_CATALOG_PATH = Path(__file__).with_name("catalog.json")
with _CATALOG_PATH.open("r", encoding="utf-8") as _handle:
    _CATALOG: dict[str, dict[str, str]] = json.load(_handle)


def find(dev_cat: Any, sub_cat: Any) -> dict[str, str] | None:
    """Return ``{"model": ..., "description": ...}`` or None."""
    try:
        key = f"{int(dev_cat)},{int(sub_cat)}"
    except (TypeError, ValueError):
        return None
    return _CATALOG.get(key)


def model_of(data: dict[str, Any] | None) -> str:
    if not data:
        return "?"
    entry = find(data.get("dev_cat"), data.get("sub_cat"))
    return entry["model"] if entry else "?"


def desc_of(data: dict[str, Any] | None) -> str | None:
    if not data:
        return None
    entry = find(data.get("dev_cat"), data.get("sub_cat"))
    return entry["description"] if entry else None
