"""FastAPI application serving the link map and opt-in commands."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)

from pydantic import BaseModel, Field

from .commands import CommandError, build_device_command, build_scene_command
from .config import ConfigError
from .graph import build_data
from .mqtt_state import (
    CommandBusy,
    CommandNotConnected,
    CommandPublishError,
    MqttState,
)
from .site import Site, SiteError
from .watch import LiveState

logger = logging.getLogger(__name__)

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


def commands_enabled() -> bool:
    """Whether the write API is enabled for this process."""
    value = os.environ.get("ENABLE_COMMANDS", "").strip().lower()
    return value in ("1", "true", "yes", "on")


def _same_origin(request: Request) -> bool:
    """Reject cross-site browser requests to the write endpoint."""
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site:
        return fetch_site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("host")
    if not host:
        return False
    return urlsplit(origin).netloc == host


class CommandRequest(BaseModel):
    """Allowlisted command request from the viewer."""

    action: str
    addr: str | None = None
    scene: str | None = None
    level: int | None = None
    client: str | None = Field(
        default=None, max_length=80, pattern=r"^[A-Za-z0-9_-]*$")

    model_config = {"extra": "forbid"}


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
        page = template.replace("__DATA_JSON__", _json_for_page(data))
        page = page.replace(
            "__COMMANDS_ENABLED__", "true" if commands_enabled() else "false"
        )
        return HTMLResponse(page)

    @app.get("/api/state")
    def api_state() -> JSONResponse:
        return JSONResponse(current_data())

    @app.get("/api/homepage")
    def api_homepage() -> JSONResponse:
        """Compact status for Homepage's Custom API widget."""
        data = current_data()
        meta = data["meta"]
        link_issues = sum(
            len(issues) for issues in data.get("device_issues", {}).values()
        )
        scene_issues = sum(
            1 for scene in data.get("scenes", []) if scene.get("warnings")
        )
        issues = link_issues + scene_issues
        mqtt = getattr(app.state, "mqtt", None)
        return JSONResponse(
            {
                "status": "issues" if issues else "ok",
                "devices": meta["devices"],
                "links": meta["links"],
                "scenes": meta["scenes"],
                "issues": issues,
                "link_issues": link_issues,
                "scene_issues": scene_issues,
                "mqtt": mqtt.status if mqtt is not None else "idle",
                "commands": "on" if commands_enabled() else "off",
                "updated": meta["generated"],
            }
        )

    def mqtt_state() -> MqttState:
        state = getattr(app.state, "mqtt", None)
        if state is None:
            state = MqttState(config_root)
            app.state.mqtt = state
        return state

    @app.get("/api/events")
    async def api_events() -> StreamingResponse:
        live = live_state()
        mqtt = mqtt_state()

        async def events() -> AsyncIterator[str]:
            queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=64)

            async def pump(source) -> None:
                try:
                    async for event in source:
                        await queue.put(event)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - keep the other source alive
                    logger.exception("SSE source failed")

            tasks = [
                asyncio.create_task(pump(live.listen())),
                asyncio.create_task(pump(mqtt.listen())),
            ]
            try:
                while True:
                    event = await queue.get()
                    if event is None:
                        yield ": ping\n\n"
                    else:
                        yield "event: %s\ndata: %s\n\n" % (
                            event.name, event.data
                        )
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/commands", status_code=202)
    async def api_command(body: CommandRequest, request: Request) -> JSONResponse:
        if not commands_enabled():
            raise HTTPException(
                403, "Commands are disabled (set ENABLE_COMMANDS=1)"
            )
        if not _same_origin(request):
            raise HTTPException(403, "Cross-origin commands are not allowed")
        content_type = request.headers.get("content-type", "")
        if not content_type.startswith("application/json"):
            raise HTTPException(415, "Commands require application/json")

        site = Site.load(config_root)
        action = body.action
        try:
            if action.startswith("device."):
                if not body.addr:
                    raise CommandError("addr is required")
                spec = build_device_command(
                    site, body.addr, action.split(".", 1)[1], body.level
                )
            elif action.startswith("scene."):
                if not body.scene:
                    raise CommandError("scene is required")
                scenes = build_data(site)["scenes"]
                scene = next(
                    (item for item in scenes if item["id"] == body.scene), None
                )
                if scene is None:
                    raise CommandError("unknown scene")
                spec = build_scene_command(
                    site, scene, action.split(".", 1)[1], body.level
                )
            else:
                raise CommandError("unknown action")
        except CommandError as exc:
            logger.warning(
                "command rejected action=%s ip=%s: %s",
                action, _peer_ip(request) or "?", exc,
            )
            raise HTTPException(400, str(exc)) from exc

        client_token = body.client or ""
        try:
            command_id = await mqtt_state().execute(spec, client_token)
        except CommandBusy as exc:
            logger.info("command busy ip=%s", _peer_ip(request) or "?")
            raise HTTPException(409, "another command is still running") from exc
        except CommandNotConnected as exc:
            logger.warning("command offline ip=%s", _peer_ip(request) or "?")
            raise HTTPException(503, "MQTT is not connected") from exc
        except CommandPublishError as exc:
            logger.warning(
                "command publish failed ip=%s: %s",
                _peer_ip(request) or "?", exc,
            )
            raise HTTPException(502, "the command could not be sent") from exc

        logger.info(
            "command %s id=%s client=%s target=%s ip=%s",
            spec.action, command_id, client_token or "-", spec.target,
            _peer_ip(request) or "?",
        )
        return JSONResponse(
            {
                "id": command_id,
                "client": client_token,
                "action": spec.action,
                "target": spec.target,
                "label": spec.label,
                "status": "sent",
            },
            status_code=202,
        )

    @app.get("/healthz")
    def healthz() -> PlainTextResponse:
        return PlainTextResponse("ok")

    return app
