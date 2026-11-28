# Insteon Link Map

A read-only web view of an [insteon-mqtt](https://github.com/TD22057/insteon-mqtt)
configuration tree: device databases, controller/responder links, scenes, and
the issues the link map can detect.

![Link map](docs/viewer.png)

**v0.1.0** serves a snapshot of the files on disk. Live MQTT state, file
watching, and curated commands are planned for later versions.

## Quick start (local development)

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

CONFIG_ROOT=/Users/me/Development/insteon-mqtt \
  .venv/bin/insteon-linkmap --host 127.0.0.1 --port 8080
```

Open <http://127.0.0.1:8080/>.

`CONFIG_ROOT` is the directory containing `config.yaml`. The app never writes
to it.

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
| `/config/data` | `/Users/me/insteon-mqtt` | `/Users/me/insteon-mqtt/data` |
| `data` | `/config` | `/config/data` |

Overrides for tests or unusual layouts:

- `CONFIG_FILE` (default `config.yaml`)
- `DATA_DIR` (overrides `insteon.storage`)
- `SCENES_FILE` (overrides `insteon.scenes`)

All resolved paths must stay under `CONFIG_ROOT`.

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
- `GET /healthz` — `ok` for health checks.

Every request is subject to the IP check.

## Tests

```bash
.venv/bin/python -m pytest
```

The fixtures under `tests/fixtures/site` are synthetic and contain no real
installation data.

## Roadmap

- v0.2: watch `data/` and `scenes.yaml`; push structural changes over SSE.
- v0.3: subscribe to MQTT state and update node badges live.
- v0.4: curated command API (allowlisted device commands only; no raw
  publish, no file editing).
- later: container image and compose example.
