from insteon_linkmap.linkdata import decode


def test_dimmer_level_and_ramp():
    units = decode("dimmer", "dimmer", [166, 31, 1])
    assert units["kind"] == "dimmer"
    assert units["on_level"] == 65.1
    assert units["ramp_rate"] == 0.1
    assert units["raw"] == [166, 31, 1]


def test_dimmer_full_on_and_off():
    assert decode("dimmer", "dimmer", [255, 0x1f, 1])["on_level"] == 100.0
    assert decode("dimmer", "dimmer", [0, 0x1c, 1])["on_level"] == 0.0


def test_switch_is_on_off_not_percent():
    units = decode("switch", "switch", [255, 28, 1])
    assert units["kind"] == "switch"
    assert units["on_off"] == 1
    assert units["on_level"] is None
    assert decode("switch", "switch", [0, 28, 1])["on_off"] == 0


def test_keypad_switch_and_family_fallbacks():
    assert decode("keypad_linc_sw", "keypad", [0, 0, 2])["on_off"] == 0
    assert decode(None, "dimmer", [255, 0x1f, 1])["on_level"] == 100.0
    assert decode(None, "switch", [255, 0, 1])["on_off"] == 1


def test_uninterpreted_devices_keep_raw_data():
    units = decode("mini_remote8", "remote", [3, 0, 1])
    assert units["kind"] == "raw"
    assert units["on_level"] is None
    assert units["on_off"] is None
    assert units["raw"] == [3, 0, 1]
