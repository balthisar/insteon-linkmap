# Insteon Link Map

![Link map](docs/viewer.png)

A web companion for [insteon-mqtt](https://github.com/TD22057/insteon-mqtt).
It goes hand in hand with insteon-mqtt: it reads the same `config.yaml`,
`scenes.yaml` and `data/*.json` tree, and subscribes to the same MQTT broker.
It does not replace insteon-mqtt or change its files. Use it to inspect device
databases, controller/responder links and scenes, see detected link issues,
watch live device state, and — when explicitly enabled — send a small set of
device and scene commands.

**v0.4.0** adds live MQTT state and opt-in device/scene controls. A
multi-architecture container image is built automatically from this repository.

## Run with Docker

The beta image is published to GitHub Container Registry and built for both
`linux/amd64` and `linux/arm64`:

```text
ghcr.io/balthisar/insteon-linkmap:beta
```

You need:

- Docker Engine or Docker Desktop with Compose v2
- a running insteon-mqtt server and MQTT broker
- the insteon-mqtt configuration tree (the directory containing `config.yaml`)

### Quick start

1. Put the configuration tree in `./sample-config/` (or change the volume in
   the compose file). The directory is gitignored, so real installation data
   is not committed:

   ```text
   sample-config/
   ├── config.yaml
   ├── scenes.yaml
   └── data/
       ├── <modem address>.json
       └── <device address>.json
   ```

2. Create the environment file and edit it:

   ```bash
   cp .env.example .env
   $EDITOR .env
   ```

   Set `TRUSTED_IPS` to the LAN/VPN network that should be allowed to use the
   viewer, and `MQTT_BROKER` to the broker address as seen *from inside the
   container* (`host.docker.internal` means the Docker host). Without a `.env`,
   the container trusts loopback only, which is enough for the healthcheck but
   not for a browser on another machine.

3. Start it:

   ```bash
   docker compose up -d
   ```

4. Open `http://<docker-host>:8080/`.

The viewer is read-only by default. The command controls are hidden unless
`ENABLE_COMMANDS=1` is set in `.env`.

### Sample compose file

The repository's [`compose.yaml`](compose.yaml) is the same file shown here:

```yaml
services:
  linkmap:
    image: ghcr.io/balthisar/insteon-linkmap:beta
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      TRUSTED_IPS: ${TRUSTED_IPS:-127.0.0.1,::1}
      MQTT_BROKER: ${MQTT_BROKER:-host.docker.internal}
      MQTT_PORT: ${MQTT_PORT:-}
      ENABLE_COMMANDS: ${ENABLE_COMMANDS:-}
    extra_hosts:
      - "host.docker.internal:host-gateway"
    volumes:
      - ./sample-config:/config:ro
    user: "${PUID:-1000}:${PGID:-1000}"
```

Compose loads `.env` automatically. `TRUSTED_IPS` defaults to loopback; set it
in `.env` to the LAN/VPN network for browser access. The image runs as UID/GID
`1000` by default (the compose file exposes `PUID`/`PGID` if your config files
belong to another user; set them to `id -u` and `id -g`). The volume is mounted
read-only; the app never writes to it.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `CONFIG_ROOT` | `/config` | Directory containing `config.yaml` inside the container. |
| `TRUSTED_IPS` | `127.0.0.1,::1` | Comma-separated client IPs/CIDRs allowed to use the viewer. Keep `127.0.0.1,::1` for the healthcheck. |
| `TRUSTED_PROXIES` | empty | Proxy IPs/CIDRs allowed to supply `X-Forwarded-For`. |
| `MQTT_BROKER` | `mqtt.broker` | Broker host; overrides `config.yaml`. Compose defaults it to `host.docker.internal`. |
| `MQTT_PORT` | `mqtt.port` | Broker port override. |
| `ENABLE_COMMANDS` | unset | Set to `1` to enable the curated device/scene commands. |
| `HOST` | `0.0.0.0` in the image | Bind address. |
| `PORT` | `8080` | Bind and published port. |
| `LOG_LEVEL` | `info` | Uvicorn log level. |
| `CONFIG_FILE` | `config.yaml` | Config filename, relative to `CONFIG_ROOT`. |
| `DATA_DIR` | `insteon.storage` | Data directory override, relative to `CONFIG_ROOT`. |
| `SCENES_FILE` | `insteon.scenes` | Scenes file override, relative to `CONFIG_ROOT`. |

The sample compose file only passes the settings you usually need. Add others
(such as `TRUSTED_PROXIES`, `HOST`, `PORT`, `LOG_LEVEL`) under `environment:`
if required; the image already supplies sensible defaults.

`MQTT_BROKER` and `MQTT_PORT` are useful when the viewer runs on a different
machine from insteon-mqtt. The broker must be reachable from the container;
`host.docker.internal` is mapped to the Docker host by `extra_hosts`. If the
broker is another container, use its service name and the same Docker network.
A broker that listens only on the host's `127.0.0.1` is not reachable from the
container; bind it to a host/LAN address or use host networking.

If requests return 403, the browser's address does not match `TRUSTED_IPS`.
Docker Desktop and reverse proxies can present a different source address than
the browser's LAN address; add that network to `TRUSTED_IPS`, or set
`TRUSTED_PROXIES` when running behind a proxy. Common Docker gateways are
`192.168.65.0/24` on Docker Desktop and `172.17.0.0/16` on Linux.

### Enabling commands

Uncomment `ENABLE_COMMANDS=1` in `.env` and restart:

```bash
docker compose up -d
```

Read [Commands](#commands) and [Security](#security) first. Commands operate
real devices; enable them only on a trusted network or VPN, and use broker ACLs
that limit what the viewer's MQTT credentials may publish.

### Updating

```bash
docker compose pull
docker compose up -d
```

The GitHub Actions workflow runs the test suite on every push and pull
request. It publishes `beta`, `master`, `sha-…`, and full beta version tags
such as `0.4.0-beta.1`. There is no stable `latest` tag while the project is
in beta; use `beta` or pin a version tag. The GHCR package is public, so
anonymous pulls work; log in with `docker login ghcr.io` if that changes.

### Homepage labels

There is no official Homepage widget for Insteon. Homepage can discover the
container through Docker labels and display the compact status from
`/api/homepage` with its Custom API widget. Add this to the `linkmap` service
in `compose.yaml`:

```yaml
    labels:
      - homepage.group=Insteon
      - homepage.name=Insteon Link Map
      - homepage.href=http://192.168.1.11:8080/
      - homepage.description=Device links, scenes and link health
      - homepage.widget.type=customapi
      - homepage.widget.url=http://linkmap:8080/api/homepage
      - homepage.widget.display=list
      - homepage.widget.refreshInterval=30000
      - homepage.widget.mappings[0].field=status
      - homepage.widget.mappings[0].label=Status
      - homepage.widget.mappings[1].field=devices
      - homepage.widget.mappings[1].label=Devices
      - homepage.widget.mappings[1].format=number
      - homepage.widget.mappings[2].field=links
      - homepage.widget.mappings[2].label=Links
      - homepage.widget.mappings[2].format=number
      - homepage.widget.mappings[3].field=scenes
      - homepage.widget.mappings[3].label=Scenes
      - homepage.widget.mappings[3].format=number
      - homepage.widget.mappings[4].field=issues
      - homepage.widget.mappings[4].label=Issues
      - homepage.widget.mappings[4].format=number
      - homepage.widget.mappings[5].field=updated
      - homepage.widget.mappings[5].label=Updated
      - homepage.widget.mappings[5].format=relativeDate
```

Replace the `href` with the address you use in a browser. The widget URL is
called by the Homepage container, so it usually needs the Docker service name
(`http://linkmap:8080`) or the host's LAN address; use a hostname/port that is
reachable from Homepage. Homepage's Docker integration must be configured for
label discovery.

The request must pass the viewer's `TRUSTED_IPS` check. When Homepage runs in
Docker, the source address is often a Docker bridge/gateway address rather
than your LAN address, so add that network to `TRUSTED_IPS` if the widget gets
403 responses. `display=list` is deliberate: Homepage's default block view
only shows the first four mappings.

The endpoint returns `status` (`ok` or `issues`), device/link/scene counts,
issue counts, MQTT status, command state and the snapshot time. MQTT is `idle`
until a browser viewer holds the live SSE connection open; it does not make
Homepage open its own broker connection.

## Local development

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/) (or a plain
venv with pip).

```bash
uv sync --frozen --python 3.12 --extra dev

CONFIG_ROOT=./sample-config \
  .venv/bin/insteon-linkmap --host 127.0.0.1 --port 8080
```

`uv.lock` pins the dependency graph used by both local development and the
image build.

`CONFIG_ROOT` is the directory containing `config.yaml`. The app never writes
to it. Without MQTT configuration the map still works; live state and commands
simply stay unavailable.

Run the tests:

```bash
.venv/bin/python -m pytest
```

Build a local image:

```bash
docker build --build-arg VERSION=dev -t insteon-linkmap:dev .
```

Run it:

```bash
docker run --rm -p 8080:8080 \
  -v "$PWD/sample-config:/config:ro" \
  --add-host=host.docker.internal:host-gateway \
  -e TRUSTED_IPS=127.0.0.1,::1 \
  -e MQTT_BROKER=host.docker.internal \
  insteon-linkmap:dev
```

Add `-e ENABLE_COMMANDS=1` to try the command controls. The compose file has
the same setup, plus the `PUID`/`PGID` override and `host.docker.internal`.

## Reference

### Configuration tree and paths

`CONFIG_ROOT` is the directory containing `config.yaml`; it is also the base
for the paths inside that file.

```text
sample-config/
├── config.yaml
├── scenes.yaml
└── data/
    ├── <modem address>.json    # the file with an "entries" list
    └── <device address>.json
```

`data/` must contain the modem database; `scenes.yaml` is optional. The app
reads this tree and never writes to it.

The app reads `insteon.storage` and `insteon.scenes` from `config.yaml`.
Absolute paths beginning with `/config` are remapped under `CONFIG_ROOT`:

| Config value | `CONFIG_ROOT` | Resolved |
|---|---|---|
| `/config/data` | `/config` | `/config/data` |
| `/config/data` | `./sample-config` | `./sample-config/data` |
| `data` | `./sample-config` | `./sample-config/data` |

`CONFIG_FILE`, `DATA_DIR` and `SCENES_FILE` override the config filename,
data directory and scenes file. All resolved paths must stay under
`CONFIG_ROOT`.

### Live updates

The page keeps itself current. The server polls `config.yaml`, `scenes.yaml`
and `data/*.json` about once a second, debounces bursts, and pushes each new
snapshot over Server-Sent Events. The map re-renders in place, keeping the
viewport, hash-selected scene or device, and panel scroll positions.

- A broken or half-written file shows `stale` in the header; the last good map
  stays visible until the files parse again.
- Polling is used instead of platform notifications, so bind mounts and
  network filesystems work.
- A disconnected browser reconnects and resyncs automatically.
- The left and right panels are drag-resizable (arrow keys and double-click
  reset), and their widths persist in localStorage.

### Scene and link data

Selecting a scene shows each responder's on-level and ramp rate from its
device database. Hover a value for the `scenes.yaml` value, the raw data bytes
and a mismatch note; a declared value that disagrees with the database is
shown in amber. Device details show the same for incoming links and for each
scene the device responds to.

When scenes declare the same responder set, their details include a **Same
responders** table with one column per scene. Rows whose levels or ramp rates
differ are highlighted, and clicking a column heading switches to that scene.

### Live device state (MQTT)

If `config.yaml` has an `mqtt` section, the viewer subscribes read-only to the
insteon-mqtt broker and overlays live state on the map:

- a green dot means on, gray means off, red means an alert (wet/smoke), and no
  dot means the device has not reported state;
- the header `mqtt` badge shows broker status;
- device details show the current state, level, buttons and update time;
- standard `insteon/<address>/state` and `insteon/<address>/.../state` topics
  are followed; custom per-device state topics are not.

Connection settings come from `mqtt.broker`, `mqtt.port`, `mqtt.username`,
`mqtt.password`, `mqtt.keep_alive` and the optional `mqtt.encryption` TLS
block. Credentials are never sent to the browser. The broker connection opens
when the first viewer connects and closes when the last one leaves. Use
`MQTT_BROKER` / `MQTT_PORT` to override the address for a remote broker.

### Commands

Commands are opt-in (`ENABLE_COMMANDS=1`). The allowlist is deliberately
small:

- device load on/off and dimmer level (dimmers, switches, KeypadLinc loads,
  FanLinc light, outlets and relays);
- scene activate/deactivate through the scene's first controller;
- scene level test for device-controlled scenes (modem scenes are on/off
  only).

Commands are published to insteon-mqtt's command topic (`mqtt.cmd_topic`,
default `insteon/command`) with the fixed reason `linkmap`. The viewer relays
insteon-mqtt's `MESSAGE` / `ERROR` / `END` session replies and allows only one
command at a time. It does not expose refresh, sync, database edits, scene-file
edits, raw commands or firmware operations.

Controls are hidden when commands are disabled, and `POST /api/commands`
returns 403. The MQTT connection must be up. Commands use the same client-IP
allowlist as reads.

### Security

The viewer is read-only by default. Access to both reads and writes is limited
by client IP:

- `TRUSTED_IPS` — comma-separated IPs or CIDRs (default `127.0.0.1,::1`).
  Use a private/VPN address or a reverse proxy; never expose it publicly
  without an additional access layer. Keep `127.0.0.1,::1` in the Docker setup
  so the container healthcheck passes.
- `TRUSTED_PROXIES` — optional proxy IPs/CIDRs. Only when the immediate peer is
  trusted is the first `X-Forwarded-For` address considered.

Examples:

```bash
TRUSTED_IPS=192.168.1.0/24
TRUSTED_IPS=127.0.0.1,::1
TRUSTED_IPS=*                       # explicit, development only
```

With commands enabled, the app can switch loads and trigger scenes. Use a
dedicated MQTT user/ACL for the viewer, keep `ENABLE_COMMANDS` off unless you
need it, and enable it only on a trusted network or VPN.

### API

- `GET /` — the map.
- `GET /api/state` — the JSON the map is built from.
- `GET /api/homepage` — compact device/link/scene/issue/status JSON for
  Homepage's Custom API widget (same `TRUSTED_IPS` check as every route).
- `GET /api/events` — Server-Sent Events. Sends the current snapshot as a
  `state` event on connect, then a new `state` event after each structural
  change. `live` events carry MQTT device state, `mqtt` events carry broker
  status, and `command` events carry command progress. A `stale` event carries
  a read error while the last good snapshot stays in place. Heartbeat comments
  keep the connection alive.
- `POST /api/commands` — allowlisted commands when `ENABLE_COMMANDS=1`; JSON
  body such as `{"action":"device.set","addr":"11.11.11","level":128}` or
  `{"action":"scene.on","scene":"test-all"}`. Returns 202 with a command id;
  progress arrives as `command` SSE events.
- `GET /healthz` — `ok` for health checks.

Every request is subject to the IP check.

## Roadmap

- v0.1–v0.4 (shipped): link map, live structural updates, live MQTT state,
  opt-in device/scene commands, container image and compose example.
- Later: maintenance tooling (link-database dry runs) and further packaging.

## License

This project is dedicated to the public domain under
[CC0 1.0 Universal](LICENSE). You may copy, modify, and distribute it for any
purpose, commercial or not, without asking permission. It comes with no
warranty.
