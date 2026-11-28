"""Watch the read-only site files and push rebuilt state to SSE clients.

The viewer reads a small tree: ``config.yaml``, ``scenes.yaml`` and one JSON
file per device under ``data/``.  Polling is used rather than platform
file-system notifications because the tree is tiny, polling behaves the same on
every platform and network filesystem, and updates only need to be prompt, not
instant.

:class:`LiveState` owns the watch loop.  It starts when the first Server-Sent
Event client subscribes and stops when the last one disconnects, so the plain
HTML/JSON endpoints pay nothing for it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

from .config import SitePaths
from .graph import build_data
from .site import Site

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL = 1.0
DEFAULT_DEBOUNCE = 0.25
DEFAULT_HEARTBEAT = 15.0

Stamp = tuple[int, int, int]
Snapshot = dict[str, Stamp | None]


def _stamp(path: Path) -> Stamp | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def snapshot(paths: SitePaths) -> Snapshot:
    """Return a cheap fingerprint of every file the viewer reads."""
    result: Snapshot = {
        str(paths.config_file): _stamp(paths.config_file),
        str(paths.scenes_file): _stamp(paths.scenes_file),
    }
    for path in _data_files(paths):
        result[str(path)] = _stamp(path)
    return result


def _data_files(paths: SitePaths) -> list[Path]:
    try:
        return sorted(paths.data_dir.glob("*.json"))
    except OSError:
        return []


def encode(data: dict[str, Any]) -> str:
    """Encode a payload for a single SSE ``data:`` line."""
    return json.dumps(data, separators=(",", ":"))


@dataclass(frozen=True)
class Event:
    """One Server-Sent Event: a state payload or a read failure."""

    name: str
    data: str


class LiveState:
    """Hold the current payload and publish new ones when files change."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        debounce: float = DEFAULT_DEBOUNCE,
        heartbeat: float = DEFAULT_HEARTBEAT,
    ) -> None:
        site = Site.load(root)
        self._root = site.paths.root
        self._paths = site.paths
        self._poll_interval = poll_interval
        self._debounce = debounce
        self._heartbeat = heartbeat
        self._latest = encode(build_data(site))
        self._error: str | None = None
        self._listeners: set[asyncio.Queue[Event | None]] = set()
        self._task: asyncio.Task[None] | None = None

    async def listen(self) -> AsyncIterator[Event | None]:
        """Yield the current payload, later payloads, and ``None`` heartbeats."""
        queue: asyncio.Queue[Event | None] = asyncio.Queue(maxsize=1)
        self._listeners.add(queue)
        self._ensure_task()
        try:
            yield Event("state", self._latest)
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), self._heartbeat)
                except TimeoutError:
                    yield None
                    continue
                yield event
        finally:
            self._listeners.discard(queue)
            if not self._listeners and self._task is not None:
                self._task.cancel()
                self._task = None

    # ------------------------------------------------------------------
    def _ensure_task(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._watch(), name="insteon-linkmap-watch"
            )

    async def _watch(self) -> None:
        previous: Snapshot | None = None
        first = True
        while True:
            # Check once immediately: a browser may reconnect after the site
            # was idle, and the payload built in __init__ can be old by then.
            if not first:
                await asyncio.sleep(self._poll_interval)
            first = False
            current = snapshot(self._paths)
            if current == previous:
                continue
            # Let a burst of writes (db-import, editor save) settle before
            # reading, so clients see the finished files, not a half-written
            # tree.
            await asyncio.sleep(self._debounce)
            previous = snapshot(self._paths)
            event = await self._refresh()
            if self._error is not None:
                # Keep retrying: a half-written file can become readable
                # without another change notification.
                previous = None
            if event is not None:
                self._publish(event)

    async def _refresh(self) -> Event | None:
        try:
            site = await asyncio.to_thread(Site.load, self._root)
            data = await asyncio.to_thread(build_data, site)
        except Exception as exc:  # noqa: BLE001 - never kill the watch loop
            message = str(exc) or type(exc).__name__
            if message == self._error:
                return None
            self._error = message
            logger.warning("site unreadable: %s", message)
            return Event("stale", encode({"error": message}))

        self._paths = site.paths
        self._error = None
        self._latest = encode(data)
        return Event("state", self._latest)

    def _publish(self, event: Event) -> None:
        for queue in list(self._listeners):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:  # pragma: no cover - raced drain
                pass
