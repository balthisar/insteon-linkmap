# Insteon Link Map

A web view of an [insteon-mqtt](https://github.com/TD22057/insteon-mqtt)
configuration tree: device databases, controller/responder links, scenes, the
issues the link map can detect, and live device state. It reads any directory
that follows that layout — point it at one with `CONFIG_ROOT`; no insteon-mqtt
installation is required. A small set of curated commands is available when
explicitly enabled.

![Link map](docs/viewer.png)

**v0.4.0** watches `config.yaml`, `scenes.yaml` and `data/*.json`, pushes
structural changes to the map over Server-Sent Events, overlays live device
state from the insteon-mqtt MQTT broker, and can send an allowlisted set of
device/scene commands when `ENABLE_COMMANDS=1` is set.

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

## Live device state (MQTT)

If `config.yaml` has an `mqtt` section, the viewer subscribes read-only to the
insteon-mqtt broker and overlays live state on the map:

- A green dot means on, gray means off, red means an alert (wet/smoke), and no
  dot means the device has not reported state.
- The header `mqtt` badge shows the broker connection; hover it for the reason.
- Device details show the current state, level, buttons and update time.
- Standard `insteon/<address>/state` and `insteon/<address>/.../state` topics
  are followed; custom per-device state topics are not.

Connection settings come from `mqtt.broker`, `mqtt.port`, `mqtt.username`,
`mqtt.password`, `mqtt.keep_alive` and the optional `mqtt.encryption` TLS
block. Credentials are never sent to the browser. The broker connection opens
when the first viewer connects and closes when the last one leaves; without an
`mqtt` section the map works exactly as before.

When the viewer runs on a different machine from insteon-mqtt, override the
address at startup:

```bash
CONFIG_ROOT=./sample-config MQTT_BROKER=192.168.1.10 \
  .venv/bin/insteon-linkmap --host 127.0.0.1 --port 8080
```

`MQTT_BROKER` overrides `mqtt.broker`; `MQTT_PORT` optionally overrides
`mqtt.port`. The other connection settings still come from `config.yaml`, and
the variables are read at startup (restart after changing them).

## Commands (opt-in)

Start with `ENABLE_COMMANDS=1` to add controls to the viewer:

```bash
ENABLE_COMMANDS=1 CONFIG_ROOT=./sample-config \
  .venv/bin/insteon-linkmap --host 127.0.0.1 --port 8080
```

The insteon-mqtt server and its MQTT broker must be running.

- device load on/off and dimmer level (dimmers, switches, KeypadLinc loads,
  FanLinc light, outlets and relays)
- scene activate/deactivate through the scene's first controller
- scene level test for device-controlled scenes (modem scenes are on/off only)

Commands are published to insteon-mqtt's command topic (`mqtt.cmd_topic`,
default `insteon/command`) with the fixed reason `linkmap`. Progress and errors
come back through the command session; only one command runs at a time. The
viewer does not expose refresh, sync, database edits, scene-file edits, raw
commands or firmware operations.

Controls are hidden when `ENABLE_COMMANDS` is not set, and `POST /api/commands`
returns 403. Commands require the MQTT connection to be up. Writes use the same
client-IP allowlist as reads — enable them only on a trusted network/VPN, and
use broker ACLs that limit what the viewer's MQTT credentials may publish.

## Security

The server is read-only unless `ENABLE_COMMANDS=1`; commands can switch
devices and trigger scenes. Access to both reads and writes is limited by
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
  `state` event on connect, then a new `state` event after each structural
  change. `live` events carry MQTT device state and `mqtt` events carry broker
  status. `command` events carry allowlisted command progress when enabled. A
  `stale` event carries a read error while the last good snapshot stays in
  place. Heartbeat comments keep the connection alive.
- `POST /api/commands` — allowlisted commands when `ENABLE_COMMANDS=1`; JSON
  body such as `{"action":"device.set","addr":"11.11.11","level":128}` or
  `{"action":"scene.on","scene":"test-all"}`. Returns 202 with a command id;
  progress arrives as `command` SSE events.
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
- v0.3 (shipped): subscribe to MQTT state and update node badges live.
- v0.4 (shipped): allowlisted device/scene commands, disabled by default.
- later: maintenance tooling (link-database dry runs), container image and
  compose example.

## License

This project is dedicated to the public domain under
[CC0 1.0 Universal](LICENSE). You may copy, modify, and distribute it for any
purpose, commercial or not, without asking permission. It comes with no
warranty.
