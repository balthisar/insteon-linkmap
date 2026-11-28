import asyncio
import json
import shutil
from pathlib import Path

import pytest

from insteon_linkmap.watch import LiveState

FIXTURE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    shutil.copytree(FIXTURE, root)
    return root


def _live(root, **kwargs):
    options = {"poll_interval": 0.02, "debounce": 0.01, "heartbeat": 5.0}
    options.update(kwargs)
    return LiveState(root, **options)


async def _next_event(agen, timeout=5.0):
    event = await asyncio.wait_for(agen.__anext__(), timeout)
    if event is None:
        return None
    return event


async def _wait_state(agen, predicate, timeout=6.0):
    async def inner():
        while True:
            event = await _next_event(agen)
            if event is None or event.name != "state":
                continue
            data = json.loads(event.data)
            if predicate(data):
                return data

    return await asyncio.wait_for(inner(), timeout)


async def _wait_event(agen, name, timeout=6.0):
    async def inner():
        while True:
            event = await _next_event(agen)
            if event is not None and event.name == name:
                return event

    return await asyncio.wait_for(inner(), timeout)


def test_listen_serves_initial_state(site):
    async def scenario():
        live = _live(site)
        agen = live.listen()
        try:
            data = await _wait_state(agen, lambda d: True)
            assert data["meta"]["devices"] == 3
            assert data["meta"]["modem"] == "10.00.01"
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_publishes_when_scenes_change(site):
    async def scenario():
        live = _live(site)
        agen = live.listen()
        try:
            await _wait_state(agen, lambda d: True)
            scenes = site / "scenes.yaml"
            scenes.write_text(
                scenes.read_text(encoding="utf-8")
                + "\n- name: Added\n  controllers:\n    - modem: 20\n"
                "  responders:\n    - Test Switch\n",
                encoding="utf-8",
            )
            data = await _wait_state(
                agen, lambda d: any(s["label"] == "Added" for s in d["scenes"])
            )
            added = next(s for s in data["scenes"] if s["label"] == "Added")
            assert added["responders"] == ["22.22.22"]
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_publishes_when_database_is_removed(site):
    async def scenario():
        live = _live(site)
        agen = live.listen()
        try:
            await _wait_state(agen, lambda d: True)
            (site / "data" / "33.33.33.json").unlink()
            data = await _wait_state(agen, lambda d: d["meta"]["devices"] == 2)
            # The address is still referenced by existing links, so it stays
            # on the map as a phantom until those links are cleaned up.
            removed = next(n for n in data["nodes"] if n["id"] == "33.33.33")
            assert removed["phantom"] is True
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_broken_database_reports_stale_and_recovers(site):
    async def scenario():
        live = _live(site)
        agen = live.listen()
        db = site / "data" / "11.11.11.json"
        original = db.read_text(encoding="utf-8")
        try:
            await _wait_state(agen, lambda d: True)
            db.write_text("{", encoding="utf-8")
            event = await _wait_event(agen, "stale")
            assert "unable to read database" in json.loads(event.data)["error"]

            db.write_text(original, encoding="utf-8")
            data = await _wait_state(agen, lambda d: d["meta"]["devices"] == 3)
            assert data["meta"]["links"] == 8
        finally:
            await agen.aclose()

    asyncio.run(scenario())


def test_heartbeat_is_emitted_when_idle(site):
    async def scenario():
        live = _live(site, heartbeat=0.05, poll_interval=10.0)
        agen = live.listen()
        try:
            await _wait_state(agen, lambda d: True)
            event = await _next_event(agen)
            while event is not None:  # ignore the first re-read after connect
                event = await _next_event(agen)
            assert event is None
        finally:
            await agen.aclose()

    asyncio.run(scenario())
