"""Build the JSON payload consumed by the viewer."""

from __future__ import annotations

import datetime
import math
import re
from typing import Any

from .commands import device_control, scene_control
from .linkdata import decode
from .site import COLOR, Site

VIEW = (0, 0, 940, 900)
VIEW_W, VIEW_H = 940, 900
CX, CY, RING_R = 470, 395, 290
TRAY_Y = 805

CLI = "insteon-mqtt config.yaml"
SEVERITY = {"error": 0, "warn": 1, "info": 2}

CONFIG_TYPE = {
    "dimmer": "dimmer",
    "switch": "switch",
    "relay": "switch",
    "keypad": "keypad_linc",
    "remote": "mini_remote8",
    "fan": "fan_linc",
    "sensor": "battery_sensor",
    "thermostat": "thermostat",
}


def slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return value or "scene"


def display_name(site: Site, addr: str) -> str:
    return site.display_name(addr)


def issue_label(site: Site, addr: str) -> str:
    """Name plus address for issues, because names can be reused."""
    if addr == site.modem_addr:
        return "modem [%s]" % addr
    name = site.names.get(addr)
    if name:
        return "%s [%s]" % (name, addr)
    data = site.devices.get(addr)
    desc = site.desc_of(data) if data else None
    return "%s [%s]" % (desc, addr) if desc else addr


def edge_kind(ctrl: str, resp: str, group: int, modem_addr: str) -> str:
    if ctrl == modem_addr:
        return "pair" if group == 1 else "scene"
    if resp == modem_addr:
        return "report" if group == 1 else "button"
    return "device"


def layout(
    site: Site, states: dict[str, tuple], phantoms: list[str]
) -> tuple[dict[str, tuple[float, float]], list[str], list[str]]:
    ring = [a for a in site.devices if not (states[a][2] or states[a][3])]
    ring.sort(key=lambda a: (site.names.get(a) or a).lower())
    pos = {site.modem_addr: (CX, CY)}
    for i, addr in enumerate(ring):
        angle = -math.pi / 2 + 2 * math.pi * i / max(1, len(ring))
        pos[addr] = (
            CX + RING_R * math.cos(angle),
            CY + RING_R * math.sin(angle),
        )
    tray = [a for a in site.devices if states[a][2] or states[a][3]] + phantoms
    tray.sort(key=lambda a: (site.names.get(a) or a).lower())
    for i, addr in enumerate(tray):
        step = (VIEW_W - 200) / max(1, len(tray) - 1)
        pos[addr] = (100 + i * step, TRAY_Y)
    return pos, ring, tray


def scene_label(site: Site, entry: dict[str, Any]) -> str:
    if entry["name"]:
        return entry["name"]
    ctrls = entry["controllers"]
    if len(ctrls) == 1:
        addr, group = ctrls[0]
        if addr == site.modem_addr:
            return "M%d" % group
        return "%s button %d" % (display_name(site, addr), group)
    for addr, group in ctrls:
        if site.types.get(addr) in ("keypad_linc", "keypad_linc_sw") and group > 1:
            return "%s button %d" % (display_name(site, addr), group)
    bases = {display_name(site, addr) for addr, _ in ctrls}
    if len(bases) == 1:
        return bases.pop() + " 3-way"
    return "Multi-controller scene"


def cmd(label: str, command: str, risk: str = "read") -> dict[str, str]:
    return {"label": label, "command": command, "risk": risk}


def issue(
    kind: str,
    severity: str,
    message: str,
    why: str,
    checks: list[dict[str, str]] | None = None,
    fixes: list[dict[str, str]] | None = None,
    guard: str | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "severity": severity,
        "message": message,
        "why": why,
        "checks": checks or [],
        "fixes": fixes or [],
        "guard": guard,
    }


def is_configured(site: Site, addr: str) -> bool:
    return addr == site.modem_addr or addr in site.types


def config_snippet(site: Site, addr: str) -> str:
    data = site.devices.get(addr)
    model = site.model_of(data) if data else "?"
    dev_type = CONFIG_TYPE.get(site.family_of(addr, model), "switch")
    name = (site.names.get(addr) or site.desc_of(data) or addr).replace("'", "")
    return "%s:\n  - %s: '%s'" % (dev_type, addr, name)


def has_ctrl(site: Site, ctrl: str, resp: str, group: int) -> bool:
    if ctrl == site.modem_addr:
        return any(
            e["addr"] == resp and e["group"] == group and e["is_controller"]
            for e in site.modem["entries"]
        )
    data = site.devices.get(ctrl)
    if not data:
        return False
    return any(
        e["addr"] == resp and e["group"] == group
        and e["db_flags"]["is_controller"]
        for e in data["used"]
    )


def inspect_cmd(site: Site, addr: str) -> dict[str, str]:
    if is_configured(site, addr):
        return cmd("Inspect %s" % issue_label(site, addr),
                   "%s print-db %s" % (CLI, addr))
    return cmd("Inspect the raw DB", "cat data/%s.json" % addr)


def not_configured_issue(site: Site, addr: str) -> dict[str, Any]:
    return issue(
        "not_configured",
        "warn",
        "%s is not in config.yaml" % issue_label(site, addr),
        "The server resolves devices from config.yaml. This address has a "
        "database but no config entry, so CLI and MQTT commands cannot "
        "target it.",
        fixes=[cmd("Add it to config.yaml", config_snippet(site, addr),
                   "write")],
        guard="Use the right device type, restart the server after editing, "
              "then refresh and re-check.",
    )


def unexpected_responder_issue(
    site: Site, ctrl: str, resp: str, group: int
) -> dict[str, Any]:
    checks = [inspect_cmd(site, resp)]
    if ctrl != site.modem_addr:
        checks.append(inspect_cmd(site, ctrl))
    fixes = [
        cmd("Remove the responder record",
            "%s db-delete -o %s resp %s %d" % (CLI, resp, ctrl, group),
            "destructive")
    ]
    if ctrl != site.modem_addr:
        fixes.append(
            cmd("Or remove both sides",
                "%s db-delete %s resp %s %d" % (CLI, resp, ctrl, group),
                "destructive")
        )
    return issue(
        "unexpected_responder",
        "warn",
        "%s is a responder to %s group %d"
        % (issue_label(site, resp), issue_label(site, ctrl), group),
        "This is a mini-remote: it has no load to switch, so a responder "
        "record is illogical. It is usually created by linking two remotes "
        "directly, and it does not make one remote replay the other's "
        "scenes.",
        checks=checks,
        fixes=fixes,
        guard="Wake battery devices before writing. If the controller is "
              "the modem, the responder link may be an I2CS requirement; "
              "verify before deleting.",
    )


def validate(site: Site, entry: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        if item["message"] not in seen:
            seen.add(item["message"])
            issues.append(item)

    controllers = entry["controllers"]
    responders = set(entry["responders"])
    extras: set[str] = set()
    edges = site.edges

    for addr, group in controllers:
        db = {
            r
            for (c, r, g) in edges
            if c == addr and g == group and r not in (site.modem_addr, addr)
        }
        expected = responders - {addr}
        extras |= db - expected

        for missing in sorted(expected - db):
            add(
                issue(
                    "missing_link",
                    "error",
                    "%s has no link from %s"
                    % (issue_label(site, missing), issue_label(site, addr)),
                    "scenes.yaml declares %s as a responder for %s group %d, "
                    "but the controller's database has no entry for it."
                    % (issue_label(site, missing), issue_label(site, addr),
                       group),
                    checks=[inspect_cmd(site, addr)],
                    fixes=[
                        cmd("Dry-run the controller sync",
                            "%s sync %s" % (CLI, addr)),
                        cmd("Apply the sync",
                            "%s sync %s --run" % (CLI, addr), "destructive"),
                    ],
                    guard="Read the dry run first: sync removes links that "
                          "scenes.yaml doesn't declare.",
                )
            )

        for extra in sorted(db - expected):
            ctrl_ok = has_ctrl(site, addr, extra, group)
            if ctrl_ok:
                message = "%s is linked from %s but not declared" % (
                    issue_label(site, extra), issue_label(site, addr))
                why = ("The link exists on both sides, but scenes.yaml "
                       "doesn't include it.")
            else:
                message = ("%s has a device-side link for %s but is not "
                           "declared" % (issue_label(site, extra),
                                         issue_label(site, addr)))
                why = ("The device has a responder record for this group, "
                       "but the controller has no controller record and "
                       "scenes.yaml doesn't declare it.")
            fixes: list[dict[str, str]] = []
            if is_configured(site, extra):
                fixes += [
                    cmd("Inspect the device",
                        "%s print-db %s" % (CLI, extra)),
                    cmd("Remove the device-side link",
                        "%s db-delete -o %s resp %s %d"
                        % (CLI, extra, addr, group), "destructive"),
                    cmd("Or import the controller's links",
                        "%s import-scenes %s" % (CLI, addr), "write"),
                ]
                if ctrl_ok:
                    fixes.insert(
                        2,
                        cmd("Or remove both sides",
                            "%s db-delete %s resp %s %d"
                            % (CLI, extra, addr, group), "destructive"),
                    )
            else:
                fixes += [
                    cmd("Add it to config.yaml first",
                        config_snippet(site, extra), "write"),
                    cmd("Inspect the raw DB", "cat data/%s.json" % extra),
                ]
            add(
                issue(
                    "extra_link",
                    "warn",
                    message,
                    why,
                    checks=[inspect_cmd(site, addr)],
                    fixes=fixes,
                    guard="If the device is gone, remove its side; if it is "
                          "real, declare it and add the missing controller "
                          "half. Dry-run any sync first.",
                )
            )

        for resp in sorted(expected):
            key = (addr, resp, group)
            if key in edges and edges[key] is None:
                fixes = []
                if is_configured(site, resp):
                    fixes += [
                        cmd("Add the responder link",
                            "%s db-add -o %s 1 resp %s %d"
                            % (CLI, resp, addr, group), "write"),
                        cmd("Or dry-run a device sync",
                            "%s sync %s" % (CLI, resp)),
                    ]
                else:
                    fixes.append(cmd("Add it to config.yaml first",
                                     config_snippet(site, resp), "write"))
                add(
                    issue(
                        "no_responder_record",
                        "error",
                        "%s has no responder record for %s"
                        % (issue_label(site, resp), issue_label(site, addr)),
                        "The controller has a link for this group, but the "
                        "responder's database has no matching record, so it "
                        "will not act on the scene.",
                        checks=[inspect_cmd(site, resp)],
                        fixes=fixes,
                        guard="Targeted db-add avoids deleting this device's "
                              "other links; sync --run may remove undeclared "
                              "ones. db-add uses the device default level; add "
                              "--level/--ramp to match a scene-specific level.",
                    )
                )

        for resp in sorted(expected & db):
            if not has_ctrl(site, addr, resp, group):
                add(
                    issue(
                        "missing_link",
                        "error",
                        "%s has no controller record for %s"
                        % (issue_label(site, addr), issue_label(site, resp)),
                        "The device has a responder record, but the "
                        "controller has no controller record; the link is "
                        "one-sided.",
                        checks=[inspect_cmd(site, addr)],
                        fixes=[
                            cmd("Add the controller record",
                                "%s db-add -o %s %d ctrl %s 1"
                                % (CLI, addr, group, resp), "write")
                        ],
                        guard="Add only the missing side; the responder "
                              "already has its record.",
                    )
                )

    for addr in sorted({a for a, _ in controllers} | responders | extras):
        if addr in site.devices and not is_configured(site, addr):
            add(not_configured_issue(site, addr))

    for resp in sorted(responders):
        if resp not in site.devices and resp != site.modem_addr:
            for addr, group in controllers:
                if (addr, resp, group) in edges:
                    add(
                        issue(
                            "no_database",
                            "warn",
                            "%s has no database file (referenced by %s)"
                            % (resp, issue_label(site, addr)),
                            "This link points at an address with no database "
                            "file. It may be a removed device or an old PLM.",
                            checks=[inspect_cmd(site, addr)],
                            fixes=[
                                cmd("Remove the stale link",
                                    "%s db-delete -o %s ctrl %s %d"
                                    % (CLI, addr, resp, group),
                                    "destructive")
                            ],
                            guard="The missing address isn't commandable; fix "
                                  "the device that points at it.",
                        )
                    )
                    break
    return issues


def link_units(
    site: Site, addr: str, record: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Decode one database record for the device at ``addr``."""
    if record is None:
        return None
    data = site.devices.get(addr)
    model = site.model_of(data) if data else "?"
    return decode(site.types.get(addr), site.family_of(addr, model),
                  record["data"])


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mismatches(
    declared: dict[str, Any], actual: dict[str, Any] | None
) -> list[str]:
    if actual is None:
        return []
    fields: list[str] = []
    level = _number(declared.get("on_level"))
    if level is not None and actual.get("on_level") is not None:
        if abs(level - actual["on_level"]) > 0.05:
            fields.append("on level")
    if declared.get("on_off") is not None and actual.get("on_off") is not None:
        try:
            if int(declared["on_off"]) != actual["on_off"]:
                fields.append("on/off")
        except (TypeError, ValueError):
            pass
    ramp = _number(declared.get("ramp_rate"))
    if ramp is not None and actual.get("ramp_rate") is not None:
        if abs(ramp - actual["ramp_rate"]) > 0.05:
            fields.append("ramp rate")
    return fields


def scene_links(site: Site, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Resolve each declared responder to its link record and level."""
    links: list[dict[str, Any]] = []
    controllers = entry["controllers"]
    options_by_addr = entry.get("responder_options") or {}
    for addr in entry["responders"]:
        options = options_by_addr.get(addr, {})
        record = None
        group = None
        for ctrl, ctrl_group in controllers:
            record = site.edges.get((ctrl, addr, ctrl_group))
            if record is not None:
                group = ctrl_group
                break
        if group is None and controllers:
            group = controllers[0][1]
        actual = link_units(site, addr, record)
        declared = {
            key: options[key]
            for key in ("on_level", "on_off", "ramp_rate", "group",
                        "data_1", "data_2", "data_3")
            if key in options
        }
        mismatches = _mismatches(declared, actual)
        links.append(
            {
                "addr": addr,
                "group": group,
                "declared": declared,
                "actual": actual,
                "mismatch": bool(mismatches),
                "mismatch_fields": mismatches,
            }
        )
    return links


def build_data(site: Site) -> dict[str, Any]:
    devices = site.devices
    modem = site.modem
    modem_addr = site.modem_addr
    edges = site.edges
    states = {addr: site.pairing_state(addr) for addr in devices}

    controller_only = {
        addr for addr in devices if site.is_controller_only(addr)
    }
    device_issues: dict[str, list[dict[str, Any]]] = {}
    for (ctrl, resp, group), rec in edges.items():
        if rec is not None and resp in controller_only:
            device_issues.setdefault(resp, []).append(
                unexpected_responder_issue(site, ctrl, resp, group)
            )

    seen = {modem_addr} | set(devices)
    phantoms: set[str] = set()
    for (ctrl, resp, _group) in edges:
        for addr in (ctrl, resp):
            if addr not in seen:
                phantoms.add(addr)

    pos, _ring, tray = layout(site, states, sorted(phantoms))

    scenes: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for entry in site.raw_scenes:
        label = scene_label(site, entry)
        sid = slug(label)
        while sid in used_ids:
            sid += "-2"
        used_ids.add(sid)
        kind = "modem" if any(a == modem_addr for a, _ in entry["controllers"]) \
            else "device"
        warnings = validate(site, entry)
        for ref in entry.get("unresolved", []):
            warnings.append(
                issue(
                    "unknown_ref",
                    "error",
                    "unknown device '%s' in scenes.yaml" % ref,
                    "scenes.yaml references a name or address that isn't in "
                    "config.yaml; the member was skipped.",
                    guard="Fix the typo or add the device to config.yaml.",
                )
            )
        scenes.append(
            {
                "id": sid,
                "label": label,
                "name": entry["name"],
                "kind": kind,
                "declared": True,
                "controllers": [list(c) for c in entry["controllers"]],
                "responders": entry["responders"],
                "control": scene_control(site, entry["controllers"]),
                "links": scene_links(site, entry),
                "warnings": sorted(
                    warnings, key=lambda w: SEVERITY.get(w["severity"], 3)
                ),
            }
        )

    declared = {(a, g) for s in scenes for a, g in s["controllers"]}
    unmanaged: dict[tuple[str, int], set[str]] = {}
    for (ctrl, resp, group) in edges:
        if ctrl == modem_addr and group == 1:
            continue
        if ctrl != modem_addr and group == 1 and resp == modem_addr:
            continue
        if (ctrl, group) in declared:
            continue
        if resp != modem_addr:
            unmanaged.setdefault((ctrl, group), set()).add(resp)
    for (ctrl, group), responders in sorted(unmanaged.items()):
        if ctrl == modem_addr:
            label = "M%d [modem %s]" % (group, ctrl)
        else:
            label = "%s [%s] button %d" % (display_name(site, ctrl), ctrl, group)
        label += " (unmanaged)"
        sid = slug(label)
        warnings = [
            issue(
                "unmanaged",
                "warn",
                "controller %s not in scenes.yaml" % issue_label(site, ctrl),
                "The database has links for this controller/group, but "
                "scenes.yaml doesn't declare them. A sync would delete them.",
                checks=[inspect_cmd(site, ctrl)],
                fixes=(
                    [
                        cmd("Import into scenes.yaml",
                            "%s import-scenes %s" % (CLI, ctrl), "write"),
                        cmd("Or remove them (dry run first)",
                            "%s sync %s" % (CLI, ctrl), "destructive"),
                    ]
                    if is_configured(site, ctrl)
                    else [cmd("Add it to config.yaml first",
                              config_snippet(site, ctrl), "write")]
                ),
                guard="Import first if these are real buttons; sync --run "
                      "erases undeclared links.",
            )
        ]
        if not is_configured(site, ctrl):
            warnings.append(not_configured_issue(site, ctrl))
        scenes.append(
            {
                "id": sid,
                "label": label,
                "name": None,
                "kind": "modem" if ctrl == modem_addr else "device",
                "declared": False,
                "controllers": [[ctrl, group]],
                "responders": sorted(responders),
                "control": scene_control(site, [(ctrl, group)]),
                "links": scene_links(
                    site,
                    {
                        "controllers": [(ctrl, group)],
                        "responders": sorted(responders),
                        "responder_options": {},
                    },
                ),
                "warnings": sorted(
                    warnings, key=lambda w: SEVERITY.get(w["severity"], 3)
                ),
            }
        )

    responder_sets: dict[tuple[str, ...], list[str]] = {}
    for scene in scenes:
        if scene["declared"] and scene["responders"]:
            key = tuple(sorted(scene["responders"]))
            responder_sets.setdefault(key, []).append(scene["id"])
    for scene in scenes:
        key = tuple(sorted(scene["responders"]))
        scene["peers"] = [
            sid for sid in responder_sets.get(key, []) if sid != scene["id"]
        ]

    nodes: list[dict[str, Any]] = []
    for addr in sorted(set(devices) | set(phantoms) | {modem_addr}):
        info = site.node_info(addr)
        if addr == modem_addr:
            pairing = "modem"
        elif addr in phantoms:
            pairing = "phantom"
        else:
            state = states[addr]
            pairing = (
                "complete"
                if state[0]
                else "partial"
                if state[1]
                else "orphan"
                if state[2]
                else "disconnected"
            )
        scene_count = sum(
            1
            for s in scenes
            if addr in [a for a, _ in s["controllers"]]
            or addr in s["responders"]
        )
        buttons = sum(
            1 for (c, r, g) in edges if c == addr and r == modem_addr and g > 1
        )
        x, y = pos.get(addr, (CX, CY))
        nodes.append(
            {
                "id": addr,
                "name": (
                    display_name(site, addr)
                    if addr != modem_addr
                    else "modem %s" % addr
                ),
                "model": info["model"],
                "family": info["family"],
                "engine": info.get("engine"),
                "phantom": addr in phantoms,
                "configured": addr == modem_addr or is_configured(site, addr),
                "one_way": site.is_controller_only(addr),
                "pairing": pairing,
                "scenes": scene_count,
                "buttons": buttons,
                "control": device_control(site, addr),
                "x": round(x, 1),
                "y": round(y, 1),
            }
        )

    edge_list: list[dict[str, Any]] = []
    for (ctrl, resp, group), rec in edges.items():
        edge_list.append(
            {
                "c": ctrl,
                "r": resp,
                "g": group,
                "kind": edge_kind(ctrl, resp, group, modem_addr),
                "complete": rec is not None,
                "data": list(rec["data"]) if rec else None,
                "units": link_units(site, resp, rec),
            }
        )

    pair_edges = []
    for addr in devices:
        state = states[addr]
        if state[2] or state[3]:
            continue
        pair_edges.append(
            {
                "c": modem_addr,
                "r": addr,
                "g": 1,
                "kind": "pair",
                "complete": state[0],
                "units": None,
            }
        )
    edge_list = [
        e for e in edge_list if e["kind"] not in ("pair", "report")
    ]
    edge_list.extend(pair_edges)

    for scene in scenes:
        ctrls = {(a, g) for a, g in scene["controllers"]}
        known = {w["message"] for w in scene["warnings"]}
        for (ctrl, resp, group), rec in edges.items():
            if rec is None or resp not in controller_only:
                continue
            if (ctrl, group) not in ctrls:
                continue
            item = unexpected_responder_issue(site, ctrl, resp, group)
            if item["message"] not in known:
                scene["warnings"].append(item)
                known.add(item["message"])
        scene["warnings"].sort(
            key=lambda w: SEVERITY.get(w["severity"], 3)
        )

    return {
        "meta": {
            "modem": modem_addr,
            "generated": datetime.datetime.now().isoformat(timespec="seconds"),
            "devices": len(devices),
            "links": len(edges),
            "scenes": len(scenes),
            "colors": COLOR,
        },
        "layout": {
            "view": list(VIEW),
            "modem": [CX, CY],
            "tray": tray,
            "trayY": TRAY_Y,
        },
        "nodes": nodes,
        "edges": edge_list,
        "scenes": scenes,
        "device_issues": device_issues,
    }
