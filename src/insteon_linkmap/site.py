"""Read and model an insteon-mqtt site (config, scenes, link databases)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from . import catalog
from .config import SitePaths, resolve_site

# Model -> visual family.  Config device types take priority.
FAMILY = {
    "2477D": "dimmer",
    "2442-222": "dimmer",
    "2477S": "switch",
    "2476S": "switch",
    "2334-232": "keypad",
    "2342-222": "remote",
    "2342-242": "remote",
    "2845-222": "sensor",
    "2475F": "fan",
    "2413U": "modem",
}

COLOR = {
    "dimmer": "#4C78A8",
    "switch": "#59A14F",
    "relay": "#59A14F",
    "keypad": "#B07AA1",
    "remote": "#F28E2B",
    "sensor": "#76B7B2",
    "fan": "#EDC948",
    "thermostat": "#E15759",
    "modem": "#666666",
    "other": "#D3D3D3",
}

TYPE_FAMILY = {
    "switch": "switch",
    "outlet": "switch",
    "dimmer": "dimmer",
    "keypad_linc": "keypad",
    "keypad_linc_sw": "keypad",
    "fan_linc": "fan",
    "mini_remote1": "remote",
    "mini_remote4": "remote",
    "mini_remote6": "remote",
    "mini_remote8": "remote",
    "battery_sensor": "sensor",
    "hidden_door": "sensor",
    "motion": "sensor",
    "leak": "sensor",
    "smoke_bridge": "sensor",
    "thermostat": "thermostat",
    "io_linc": "relay",
    "ezio4o": "relay",
}

# Controller-only devices (battery remotes) have no load: they report to the
# modem and never need the modem -> device command direction.
CONTROLLER_ONLY_TYPES = {
    "mini_remote1",
    "mini_remote4",
    "mini_remote6",
    "mini_remote8",
    "remote",
}


class SiteError(RuntimeError):
    """The site's databases could not be loaded."""


def normalize_addr(value: Any) -> str | None:
    """Return a dotted lower-case Insteon address, or None."""
    text = re.sub(r"[^0-9a-f]", "", str(value).lower())
    if len(text) != 6:
        return None
    return ".".join(text[i:i + 2] for i in range(0, 6, 2))


@dataclass
class Site:
    """A read-only snapshot of config.yaml, scenes.yaml and data/*.json."""

    paths: SitePaths
    names: dict[str, str]
    types: dict[str, str]
    devices: dict[str, dict[str, Any]]
    modem: dict[str, Any]
    modem_addr: str
    raw_scenes: list[dict[str, Any]]
    records: list[dict[str, Any]]
    edges: dict[tuple[str, str, int], dict[str, Any] | None]

    @classmethod
    def load(cls, root: str | Path | None = None) -> "Site":
        paths = resolve_site(root)
        devices, modem, modem_addr = _load_databases(paths.data_dir)
        names, types = _load_names(paths.raw_config)
        raw_scenes = _load_scenes(paths.scenes_file, names, modem_addr)
        records, edges = _build_edges(devices, modem, modem_addr)
        return cls(
            paths=paths,
            names=names,
            types=types,
            devices=devices,
            modem=modem,
            modem_addr=modem_addr,
            raw_scenes=raw_scenes,
            records=records,
            edges=edges,
        )

    def is_controller_only(self, addr: str) -> bool:
        return self.types.get(addr) in CONTROLLER_ONLY_TYPES

    def model_of(self, data: dict[str, Any] | None) -> str:
        return catalog.model_of(data)

    def desc_of(self, data: dict[str, Any] | None) -> str | None:
        return catalog.desc_of(data)

    def family_of(self, addr: str, model: str) -> str:
        dev_type = self.types.get(addr)
        if dev_type in TYPE_FAMILY:
            return TYPE_FAMILY[dev_type]
        return FAMILY.get(model, "other")

    def display_name(self, addr: str) -> str:
        if addr == self.modem_addr:
            return "modem"
        data = self.devices.get(addr)
        if not data:
            return addr
        return (self.names.get(addr) or self.desc_of(data) or
                self.model_of(data) or addr)

    def pairing_state(self, addr: str) -> tuple[bool, bool, bool, bool, bool]:
        """Return (complete, partial, orphan, disconnected, device_side)."""
        data = self.devices[addr]

        def dev(group: int, is_ctrl: bool) -> bool:
            return any(
                entry["addr"] == self.modem_addr
                and entry["group"] == group
                and entry["db_flags"]["is_controller"] == is_ctrl
                for entry in data["used"]
            )

        m_ctrl = any(
            entry["addr"] == addr and entry["group"] == 1
            and entry["is_controller"] for entry in self.modem["entries"]
        )
        m_resp = any(
            entry["addr"] == addr and entry["group"] == 1
            and not entry["is_controller"] for entry in self.modem["entries"]
        )
        m_any = any(entry["addr"] == addr for entry in self.modem["entries"])
        d_ctrl = dev(1, True)
        d_resp = dev(1, False)
        if self.is_controller_only(addr):
            complete = d_ctrl and m_resp
        else:
            complete = m_ctrl and d_resp and d_ctrl and m_resp
        device_side = d_ctrl or d_resp
        partial = m_any and not complete
        orphan = not m_any and device_side
        disconnected = not m_any and not device_side
        return complete, partial, orphan, disconnected, device_side

    def node_info(self, addr: str) -> dict[str, Any]:
        if addr == self.modem_addr:
            data = None
            model = "2413U"
        else:
            data = self.devices.get(addr)
            model = self.model_of(data) if data else "?"
        family = self.family_of(addr, model)
        return {
            "addr": addr,
            "model": model,
            "desc": self.desc_of(data),
            "name": self.names.get(addr),
            "family": family,
            "ghost": data is None and addr != self.modem_addr,
            "engine": data.get("engine") if data else None,
            "out": sum(1 for (c, _r, _g) in self.edges if c == addr),
            "in": sum(1 for (_c, r, _g) in self.edges if r == addr),
        }


# ---------------------------------------------------------------------------
def _load_databases(
    data_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], str]:
    devices: dict[str, dict[str, Any]] = {}
    modem: dict[str, Any] | None = None
    modem_addr: str | None = None
    for path in sorted(data_dir.glob("*.json")):
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise SiteError(f"unable to read database {path}: {exc}") from exc
        if not isinstance(data, dict):
            continue
        if "entries" in data:
            modem = data
            modem_addr = normalize_addr(path.stem) or path.stem
            continue
        addr = normalize_addr(data.get("address") or path.stem)
        if addr and "used" in data:
            devices[addr] = data
    if modem is None or modem_addr is None:
        raise SiteError(f"no modem database (a JSON file with 'entries') in {data_dir}")
    return devices, modem, modem_addr


def _load_names(raw_config: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    names: dict[str, str] = {}
    types: dict[str, str] = {}
    insteon = raw_config.get("insteon") or {}
    devices = insteon.get("devices") or {}
    if not isinstance(devices, dict):
        return names, types
    for dev_type, entries in devices.items():
        for item in entries or []:
            if isinstance(item, str):
                addr = normalize_addr(item)
                if addr:
                    types[addr] = dev_type
                continue
            if not isinstance(item, dict):
                continue
            for key, value in item.items():
                addr = normalize_addr(key)
                if not addr:
                    continue
                types[addr] = dev_type
                if isinstance(value, str):
                    names[addr] = value
    return names, types


def _load_scenes(
    scenes_file: Path, names: dict[str, str], modem_addr: str
) -> list[dict[str, Any]]:
    if not scenes_file.is_file():
        return []
    name_to_addr = {name.lower(): addr for addr, name in names.items()}

    def resolve(ref: Any) -> str | None:
        if isinstance(ref, dict):
            ref = next(iter(ref))
        if str(ref).lower() == "modem":
            return modem_addr
        if isinstance(ref, str) and ref.lower() in name_to_addr:
            return name_to_addr[ref.lower()]
        return normalize_addr(ref)

    try:
        with scenes_file.open("r", encoding="utf-8") as handle:
            raw = yaml.safe_load(handle) or []
    except (OSError, yaml.YAMLError) as exc:
        raise SiteError(f"unable to read scenes {scenes_file}: {exc}") from exc
    if not isinstance(raw, list):
        raise SiteError(f"scenes file must be a list: {scenes_file}")

    scenes: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        unresolved: list[str] = []
        controllers: list[tuple[str, int]] = []
        for ctrl in entry.get("controllers") or []:
            if isinstance(ctrl, dict):
                ref, value = next(iter(ctrl.items()))
                group = value.get("group", 1) if isinstance(value, dict) else value
            else:
                ref, group = ctrl, 1
            addr = resolve(ref)
            if addr:
                controllers.append((addr, int(group)))
            else:
                unresolved.append(str(ref))
        responders: list[str] = []
        responder_options: dict[str, dict[str, Any]] = {}
        for resp in entry.get("responders") or []:
            options: dict[str, Any] = {}
            if isinstance(resp, dict):
                ref, value = next(iter(resp.items()))
                if isinstance(value, dict):
                    options = dict(value)
                elif isinstance(value, int):
                    options = {"group": value}
            else:
                ref = resp
            addr = resolve(ref)
            if addr:
                responders.append(addr)
                if options:
                    responder_options[addr] = options
            else:
                unresolved.append(str(ref))
        scenes.append(
            {
                "name": entry.get("name"),
                "controllers": controllers,
                "responders": responders,
                "responder_options": responder_options,
                "unresolved": unresolved,
            }
        )
    return scenes


def _build_edges(
    devices: dict[str, dict[str, Any]],
    modem: dict[str, Any],
    modem_addr: str,
) -> tuple[list[dict[str, Any]], dict[tuple[str, str, int], dict[str, Any] | None]]:
    records: list[dict[str, Any]] = []
    for addr, data in devices.items():
        for entry in data["used"]:
            records.append(
                {
                    "owner": addr,
                    "remote": entry["addr"],
                    "group": entry["group"],
                    "is_controller": entry["db_flags"]["is_controller"],
                    "data": tuple(entry["data"]),
                    "mem_loc": entry["mem_loc"],
                }
            )
    for entry in modem["entries"]:
        records.append(
            {
                "owner": modem_addr,
                "remote": entry["addr"],
                "group": entry["group"],
                "is_controller": entry["is_controller"],
                "data": tuple(entry["data"]),
                "mem_loc": None,
            }
        )

    edges: dict[tuple[str, str, int], dict[str, Any] | None] = {}
    for rec in records:
        if rec["is_controller"]:
            ctrl, resp = rec["owner"], rec["remote"]
        else:
            ctrl, resp = rec["remote"], rec["owner"]
        edges.setdefault((ctrl, resp, rec["group"]), None)

    for key in list(edges):
        ctrl, resp, group = key
        edges[key] = _find_resp_record(records, ctrl, resp, group)
    return records, edges


def _find_resp_record(
    records: list[dict[str, Any]], ctrl: str, resp: str, group: int
) -> dict[str, Any] | None:
    for rec in records:
        if (
            rec["owner"] == resp
            and rec["remote"] == ctrl
            and rec["group"] == group
            and not rec["is_controller"]
        ):
            return rec
    return None
