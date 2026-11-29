import shutil
from pathlib import Path

from insteon_linkmap.graph import build_data
from insteon_linkmap.site import Site

FIXTURE = Path(__file__).parent / "fixtures" / "site"


def test_names_types_and_edges():
    site = Site.load(FIXTURE)
    assert site.modem_addr == "10.00.01"
    assert site.names["11.11.11"] == "Test Dimmer"
    assert site.types["33.33.33"] == "mini_remote8"
    assert ("11.11.11", "10.00.01", 1) in site.edges
    assert site.is_controller_only("33.33.33")
    assert not site.is_controller_only("11.11.11")


def test_pairing_one_way_for_remote():
    site = Site.load(FIXTURE)
    assert site.pairing_state("11.11.11")[0] is True
    complete, partial, orphan, disconnected, _ = site.pairing_state("33.33.33")
    assert complete is True
    assert partial is False
    assert orphan is False
    assert disconnected is False


def test_build_data_has_scenes_and_remote_issue():
    site = Site.load(FIXTURE)
    data = build_data(site)
    assert data["meta"]["devices"] == 3
    assert data["meta"]["scenes"] == 2
    remote = next(n for n in data["nodes"] if n["id"] == "33.33.33")
    assert remote["pairing"] == "complete"
    assert remote["one_way"] is True
    assert "33.33.33" in data["device_issues"]
    messages = [i["message"] for i in data["device_issues"]["33.33.33"]]
    assert any("is a responder to Test Switch [" in m for m in messages)
    declared = next(s for s in data["scenes"] if s["label"] == "Test All")
    assert declared["warnings"] == []
    unmanaged = next(
        s for s in data["scenes"] if "22.22.22" in s["label"] and s["declared"] is False
    )
    assert "Test Switch" in unmanaged["label"]
    kinds = {w["kind"] for w in unmanaged["warnings"]}
    assert "unexpected_responder" in kinds



def test_scene_links_and_same_responder_peers(tmp_path):
    root = tmp_path / "site"
    shutil.copytree(FIXTURE, root)
    scenes = root / "scenes.yaml"
    scenes.write_text(
        scenes.read_text(encoding="utf-8")
        + "\n- name: Test Alternate\n  controllers:\n    - modem: 10\n"
        "  responders:\n    - Test Dimmer:\n        on_level: 65.1\n"
        "    - Test Switch\n",
        encoding="utf-8",
    )

    site = Site.load(root)
    alt = next(e for e in site.raw_scenes if e["name"] == "Test Alternate")
    assert alt["responder_options"]["11.11.11"] == {"on_level": 65.1}

    data = build_data(site)
    scene = next(s for s in data["scenes"] if s["label"] == "Test Alternate")
    link = next(l for l in scene["links"] if l["addr"] == "11.11.11")
    assert link["declared"]["on_level"] == 65.1
    assert link["actual"]["on_level"] == 100.0
    assert link["actual"]["ramp_rate"] == 0.5
    assert link["mismatch"] is True
    assert "on level" in link["mismatch_fields"]

    # Both scenes declare the same responders, so each lists the other.
    base = next(s for s in data["scenes"] if s["label"] == "Test All")
    assert "test-alternate" in base["peers"]
    assert "test-all" in scene["peers"]
    for entry in data["scenes"]:
        assert "links" in entry and "peers" in entry
