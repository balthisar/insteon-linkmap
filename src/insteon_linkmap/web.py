"""FastAPI application serving the read-only link map."""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)

from .config import ConfigError
from .graph import build_data
from .site import Site, SiteError
from .watch import LiveState

_TEMPLATE = Path(__file__).with_name("templates") / "viewer.html"


def _networks(value: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return networks


def _peer_ip(request: Request) -> str | None:
    if not request.client:
        return None
    peer = request.client.host
    proxies = _networks(os.environ.get("TRUSTED_PROXIES", ""))
    if proxies and peer:
        try:
            peer_addr = ipaddress.ip_address(peer)
        except ValueError:
            return peer
        if any(peer_addr in net for net in proxies):
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                return forwarded.split(",")[0].strip()
    return peer


def _allowed(request: Request) -> bool:
    raw = os.environ.get("TRUSTED_IPS", "127.0.0.1,::1").strip()
    if raw == "*":
        return True
    networks = _networks(raw)
    ip = _peer_ip(request)
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in networks)


def _json_for_page(data: dict[str, Any]) -> str:
    return json.dumps(data, separators=(",", ":")).replace("</", "<\\/")


def create_app(config_root: str | Path | None = None) -> FastAPI:
    """Create the app for a site root (or ``CONFIG_ROOT``)."""
    app = FastAPI(title="Insteon link map", docs_url=None, redoc_url=None)
    template = _TEMPLATE.read_text(encoding="utf-8")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not _allowed(request):
            return PlainTextResponse("Forbidden", status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(ConfigError)
    @app.exception_handler(SiteError)
    async def config_error(_request: Request, exc: Exception):
        return PlainTextResponse(str(exc), status_code=503)

    def current_data() -> dict[str, Any]:
        return build_data(Site.load(config_root))

    def live_state() -> LiveState:
        state = getattr(app.state, "live", None)
        if state is None:
            # Resolve lazily: a missing or invalid tree should produce a 503
            # for the request, not prevent the app from starting.
            state = LiveState(config_root)
            app.state.live = state
        return state

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        data = current_data()
        return HTMLResponse(template.replace("__DATA_JSON__", _json_for_page(data)))

    @app.get("/api/state")
    def api_state() -> JSONResponse:
        return JSONResponse(current_data())

    @app.get("/api/events")
    async def api_events() -> StreamingResponse:
        state = live_state()

        async def events():
            async for event in state.listen():
                if event is None:
                    yield ": ping\n\n"
                else:
                    yield "event: %s\ndata: %s\n\n" % (event.name, event.data)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/healthz")
    def healthz() -> PlainTextResponse:
        return PlainTextResponse("ok")

    return app
