"""Command-line entry point."""

from __future__ import annotations

import argparse
import os
from typing import Sequence

import uvicorn

from .web import create_app


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="insteon-linkmap",
        description="Read-only web map of an insteon-mqtt configuration tree.",
    )
    parser.add_argument(
        "--config-root",
        default=None,
        help="directory containing config.yaml (default: $CONFIG_ROOT or /config)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("HOST", "127.0.0.1"),
        help="bind address (default: $HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8080")),
        help="bind port (default: $PORT or 8080)",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("LOG_LEVEL", "info"),
        choices=["critical", "error", "warning", "info", "debug", "trace"],
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    app = create_app(args.config_root)
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
