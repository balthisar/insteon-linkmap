import os
from pathlib import Path

import pytest

from insteon_linkmap.config import ConfigError, resolve_site

FIXTURE = Path(__file__).parent / "fixtures" / "site"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ("CONFIG_ROOT", "CONFIG_FILE", "DATA_DIR", "SCENES_FILE"):
        monkeypatch.delenv(key, raising=False)


def test_resolves_config_prefix_under_root(monkeypatch):
    monkeypatch.setenv("CONFIG_ROOT", str(FIXTURE))
    paths = resolve_site()
    root = FIXTURE.resolve()
    assert paths.root == root
    assert paths.config_file == root / "config.yaml"
    assert paths.scenes_file == root / "scenes.yaml"
    assert paths.data_dir == root / "data"


def test_env_overrides_are_relative_to_root(monkeypatch):
    monkeypatch.setenv("CONFIG_ROOT", str(FIXTURE))
    monkeypatch.setenv("DATA_DIR", "data")
    monkeypatch.setenv("SCENES_FILE", "scenes.yaml")
    paths = resolve_site()
    root = FIXTURE.resolve()
    assert paths.data_dir == root / "data"
    assert paths.scenes_file == root / "scenes.yaml"


def test_explicit_root_argument(tmp_path, monkeypatch):
    monkeypatch.setenv("CONFIG_ROOT", "/does/not/exist")
    (tmp_path / "config.yaml").write_text(
        "insteon:\n  storage: data\n", encoding="utf-8"
    )
    (tmp_path / "data").mkdir()
    paths = resolve_site(tmp_path)
    assert paths.root == tmp_path.resolve()
    assert paths.data_dir == tmp_path.resolve() / "data"


def test_missing_config_raises(tmp_path):
    (tmp_path / "data").mkdir()
    with pytest.raises(ConfigError, match="configuration file not found"):
        resolve_site(tmp_path)


def test_outside_root_is_rejected(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "config.yaml").write_text(
        "insteon:\n  storage: /etc\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="outside CONFIG_ROOT"):
        resolve_site(tmp_path)


def test_missing_data_dir_raises(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "insteon:\n  storage: data\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="data directory not found"):
        resolve_site(tmp_path)
