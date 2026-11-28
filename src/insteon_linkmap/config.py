"""Resolve the read-only insteon-mqtt configuration tree.

The container mounts the insteon-mqtt configuration directory at ``/config``.
For local development the same tree usually lives somewhere else, so
``CONFIG_ROOT`` points at it and absolute ``/config/...`` paths inside
``config.yaml`` are remapped under that root.

    CONFIG_ROOT=/config                  # container / production
    CONFIG_ROOT=/path/to/site            # local development

``CONFIG_FILE``, ``DATA_DIR`` and ``SCENES_FILE`` may override the
corresponding config values for tests or unusual layouts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_ROOT = "/config"


class ConfigError(RuntimeError):
    """The configuration tree could not be resolved."""


@dataclass(frozen=True)
class SitePaths:
    """Resolved, read-only paths for one insteon-mqtt site."""

    root: Path
    config_file: Path
    scenes_file: Path
    data_dir: Path
    raw_config: dict[str, Any]


def _map_config_path(value: str | os.PathLike[str], root: Path) -> Path:
    """Resolve a config path, remapping a leading ``/config`` to ``root``."""
    path = Path(str(value)).expanduser()
    if path.is_absolute():
        parts = path.parts
        if len(parts) >= 2 and parts[1] == "config":
            path = root.joinpath(*parts[2:])
    else:
        path = root / path
    return path.resolve()


def _require_within(path: Path, root: Path, label: str) -> Path:
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ConfigError(
            f"{label} resolves outside CONFIG_ROOT: {path} (root {root})"
        ) from exc
    return path


def resolve_site(root: str | os.PathLike[str] | None = None) -> SitePaths:
    """Resolve the config, scenes and data paths for a site."""
    raw_root = root or os.environ.get("CONFIG_ROOT", DEFAULT_ROOT)
    root_path = Path(raw_root).expanduser().resolve()
    if not root_path.is_dir():
        raise ConfigError(f"CONFIG_ROOT is not a directory: {root_path}")

    config_value = os.environ.get("CONFIG_FILE", "config.yaml")
    config_file = _require_within(
        _map_config_path(config_value, root_path), root_path, "config file"
    )
    if not config_file.is_file():
        raise ConfigError(f"configuration file not found: {config_file}")

    try:
        with config_file.open("r", encoding="utf-8") as handle:
            raw_config = yaml.safe_load(handle) or {}
    except OSError as exc:
        raise ConfigError(f"unable to read {config_file}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_file}: {exc}") from exc

    if not isinstance(raw_config, dict):
        raise ConfigError(f"configuration must be a mapping: {config_file}")

    insteon = raw_config.get("insteon") or {}
    if not isinstance(insteon, dict):
        raise ConfigError("insteon section must be a mapping")

    scenes_value = os.environ.get("SCENES_FILE") or insteon.get("scenes") \
        or "scenes.yaml"
    data_value = os.environ.get("DATA_DIR") or insteon.get("storage") \
        or "data"

    scenes_file = _require_within(
        _map_config_path(scenes_value, root_path), root_path, "scenes file"
    )
    data_dir = _require_within(
        _map_config_path(data_value, root_path), root_path, "data directory"
    )

    if not data_dir.is_dir():
        raise ConfigError(f"data directory not found: {data_dir}")

    return SitePaths(
        root=root_path,
        config_file=config_file,
        scenes_file=scenes_file,
        data_dir=data_dir,
        raw_config=raw_config,
    )
