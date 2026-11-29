# Insteon Link Map

A read-only web view of an [insteon-mqtt](https://github.com/TD22057/insteon-mqtt)
configuration tree: device databases, controller/responder links, scenes, and
the issues the link map can detect. It reads any directory that follows that
layout — point it at one with `CONFIG_ROOT`; no insteon-mqtt installation is
required.

![Link map](docs/viewer.png)

**v0.2.0** watches `config.yaml`, `scenes.yaml` and `data/*.json`, and pushes
structural changes to the map over Server-Sent Events. Live MQTT state and
curated commands are planned for later versions.

## Quick start (local development)

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

CONFIG_ROOT=./sample-config \
  .venv/bin/insteon-linkmap --host 127.0.0.1 --port 8080
```

Open <http://127.0.0.1:8080/>.

`CONFIG_ROOT` is the directory containing `config.yaml`, and is also the base
for the paths inside that file. `./sample-config/` is the local development
location and is gitignored. Any directory works; `--config-root DIR` is the
flag equivalent of the environment variable. The app never writes to the tree.

### The configuration directory

```text
sample-config/
├── config.yaml
├── scenes.yaml
└── data/
    ├── <modem address>.json    # the file with an "entries" list
    └── <device address>.json
```

`data/` must contain the modem database. `scenes.yaml` is optional. The JSON
files are the device link databases; nothing else is read.

### Container-style layout

In production, mount the configuration directory at `/config`:

```bash
CONFIG_ROOT=/config .venv/bin/insteon-linkmap --host 0.0.0.0 --port 8080
```

## Path resolution

The app reads `insteon.storage` and `insteon.scenes` from `config.yaml`.
Absolute paths beginning with `/config` are remapped under `CONFIG_ROOT`:

| Config value | `CONFIG_ROOT` | Resolved |
|---|---|---|
| `/config/data` | `/config` | `/config/data` |
| `/config/data` | `./sample-config` | `./sample-config/data` |
| `data` | `./sample-config` | `./sample-config/data` |

Overrides for tests or unusual layouts:

- `CONFIG_FILE` (default `config.yaml`)
- `DATA_DIR` (overrides `insteon.storage`)
- `SCENES_FILE` (overrides `insteon.scenes`)

All resolved paths must stay under `CONFIG_ROOT`.

## Live updates

The page keeps itself current: the server watches `config.yaml`, `scenes.yaml`
and `data/*.json`, and pushes each new snapshot to connected browsers over
Server-Sent Events. The map is re-rendered in place, keeping the viewport,
selected scene or device, and panel scroll positions.

- Changes are picked up within about a second; a burst of writes is debounced
  so clients see finished files.
- If a file is unreadable (mid-write, bad YAML), the header shows `stale` and
  the last good map stays on screen until the files parse again.
- Polling is used instead of platform notifications, so it also works on bind
  mounts and network filesystems. The app still never writes to the tree.
- A disconnected browser reconnects and resyncs automatically.

## Scene and link data

Selecting a scene shows each responder's on-level and ramp rate from its device
database. Hover a value for the `scenes.yaml` value, the raw data bytes and a
mismatch note; a declared value that disagrees with the database is shown in
amber. Device details show the same for its incoming links and for each scene
it responds to.

When two or more scenes declare the same responder set, their details include
a **Same responders** table with one column per scene. Rows whose levels or
ramp rates differ are highlighted, and clicking a column heading switches to
that scene.

## Security

The server is read-only, but it exposes the device map. Access is limited by
client IP:

- `TRUSTED_IPS` — comma-separated IPs or CIDRs (default `127.0.0.1,::1`).
  Use a private/VPN address or a reverse proxy; never expose it publicly
  without an additional access layer.
- `TRUSTED_PROXIES` — optional proxy IPs/CIDRs. Only when the immediate peer
  is trusted is the first `X-Forwarded-For` address considered.

Examples:

```bash
TRUSTED_IPS=192.168.1.0/24
TRUSTED_IPS=127.0.0.1,::1
TRUSTED_IPS=*                       # explicit, development only
```

## API

- `GET /` — the map.
- `GET /api/state` — the same JSON the map is built from.
- `GET /api/events` — Server-Sent Events. Sends the current snapshot as a
  `state` event on connect, then a new `state` event after each change. A
  `stale` event carries the read error while the last good snapshot stays in
  place. Heartbeat comments keep the connection alive.
- `GET /healthz` — `ok` for health checks.

Every request is subject to the IP check.

## Tests

```bash
.venv/bin/python -m pytest
```

The suite is hermetic: it reads `tests/fixtures/site` and never touches
`./sample-config/`. The fixtures are synthetic and contain no real installation
data.

## Roadmap

- v0.2 (shipped): watch `config.yaml`, `scenes.yaml` and `data/`; push
  structural changes over SSE.
- v0.3: subscribe to MQTT state and update node badges live.
- v0.4: curated command API (allowlisted device commands only; no raw
  publish, no file editing).
- later: container image and compose example.

## License

This project is dedicated to the public domain under
[CC0 1.0 Universal](LICENSE). You may copy, modify, and distribute it for any
purpose, commercial or not, without asking permission. It comes with no
warranty.
