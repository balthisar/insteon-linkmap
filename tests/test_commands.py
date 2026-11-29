from pathlib import Path

import pytest

from insteon_linkmap.commands import (
    CommandError,
    build_device_command,
    build_scene_command,
    device_control,
    scene_control,
)
from insteon_linkmap.graph import build_data
from insteon_linkmap.site import Site

FIXTURE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture
def site():
    return Site.load(FIXTURE)


def test_device_capabilities(site):
    assert device_control(site, "11.11.11") == {"on_off": True, "level": True}
    assert device_control(site, "22.22.22") == {"on_off": True, "level": False}
    assert device_control(site, "33.33.33") == {"on_off": False, "level": False}
    assert device_control(site, site.modem_addr) == {
        "on_off": False, "level": False}


def test_device_commands(site):
    on = build_device_command(site, "11.11.11", "on")
    assert on.target == "11.11.11"
    assert on.payload == {
        "cmd": "on", "level": 255, "group": 1, "reason": "linkmap"}

    dim = build_device_command(site, "11.11.11", "set", 128)
    assert dim.payload["level"] == 128
    assert dim.payload["reason"] == "linkmap"

    off = build_device_command(site, "22.22.22", "off")
    assert off.payload == {"cmd": "off", "group": 1, "reason": "linkmap"}

    with pytest.raises(CommandError):
        build_device_command(site, "22.22.22", "set", 100)
    with pytest.raises(CommandError):
        build_device_command(site, "33.33.33", "on")
    with pytest.raises(CommandError):
        build_device_command(site, "11.11.11", "set", 256)


def test_scene_capabilities_and_commands(site):
    data = build_data(site)
    declared = next(s for s in data["scenes"] if s["label"] == "Test All")
    assert declared["control"]["activate"] is True
    assert declared["control"]["level"] is False  # modem-controlled
    with pytest.raises(CommandError):
        build_scene_command(site, declared, "set", 100)

    activate = build_scene_command(site, declared, "on")
    assert activate.target == site.modem_addr
    assert activate.payload == {
        "cmd": "scene", "is_on": True, "group": 10, "reason": "linkmap"}

    unmanaged = next(
        s for s in data["scenes"] if s["declared"] is False
        and "22.22.22" in s["controllers"][0][0]
    )
    assert unmanaged["control"]["level"] is True
    level = build_scene_command(site, unmanaged, "set", 50)
    assert level.payload == {
        "cmd": "scene_set", "level": 50, "group": 1, "reason": "linkmap"}


def test_scene_control_hides_level_for_modem_controllers(site):
    assert scene_control(site, [[site.modem_addr, 10]])["level"] is False
    assert scene_control(site, [])["activate"] is False
