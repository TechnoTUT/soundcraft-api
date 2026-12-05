# soundcraft-api

An HTTP API and Python client for the Soundcraft Ui12 digital mixer. It is likely to work with the Ui16 and Ui24R as well, but has only been tested on a Ui12.

The server is the only program that connects to the mixer. Other tools, such as [soundcraft-ui-mcp](https://github.com/TechnoTUT/soundcraft-ui-mcp) and [utone-tuner](https://github.com/TechnoTUT/utone-tuner), control the mixer through it.

## Why a server

- **One connection to the mixer.** The server remembers every running fade and notices when a person moves the same control. Two programs connected at once would mistake each other's writes for a person's.
- **The same safety rules for every client.** The server raises levels slowly, refuses levels above a limit unless the caller confirms, and gives way to a person's changes.

## Protocol

The server talks to the mixer over its WebSocket protocol (`SETD^path^value`). This is a Python reimplementation of the protocol as worked out by [fmalcher/soundcraft-ui](https://github.com/fmalcher/soundcraft-ui).

## Setup

```bash
git clone --recurse-submodules https://github.com/TechnoTUT/soundcraft-api.git
cd soundcraft-api
uv sync
uv run scripts/smoke.py            # read-only connection check (default mixer: 192.168.12.22)
```

## Running the server

```bash
uv run soundcraft-api                                          # http://127.0.0.1:8180, no authentication
SOUNDCRAFT_API_TOKEN=xxxx uv run soundcraft-api --host 0.0.0.0
uv run soundcraft-api --host 0.0.0.0 --no-auth
```

- On localhost, no authentication is needed.
- On any other address, either set `SOUNDCRAFT_API_TOKEN` (clients then send `Authorization: Bearer xxxx`) or pass `--no-auth`. With `--no-auth`, anyone on the same network can control the mixer, so the server logs a warning. Setting both is refused.
- `GET /healthz` is always open and reports whether the server is connected to the mixer.
- The API reference is served at `/docs`.

## Starting the server automatically

Clients can start the server themselves when it is not running:

```python
from soundcraft_api.autostart import ensure_server

ensure_server()  # SOUNDCRAFT_API_URL, default http://127.0.0.1:8180
```

- It only starts a server for a URL on this computer (`127.0.0.1`, `localhost` or `::1`), and only when nothing answers there.
- The server runs as a separate process and keeps running after the client exits, so several clients can share it.
- The server reads the usual environment variables (`MIXER_IP` and so on) from the client's environment. Its log goes to `soundcraft-api.log` in the system's temporary directory.
- It needs the `server` extra. Set `SOUNDCRAFT_API_AUTOSTART=0` to turn it off.

soundcraft-ui-mcp and utone-tuner call it at startup.

## Using the client

Add this repository as a git submodule and install it as a path dependency:

```toml
[project]
dependencies = ["soundcraft-api"]

[tool.uv.sources]
soundcraft-api = { path = "soundcraft-api", editable = true }
```

The client needs only httpx, pydantic and websockets. The server's packages come with the `server` extra (`soundcraft-api[server]`).

```python
from soundcraft_api.client import Client, ConfirmRequired

api = Client()  # reads SOUNDCRAFT_API_URL and SOUNDCRAFT_API_TOKEN
api.overview()
api.set_mute(("input", 7), True)
api.set_geq("aux1", [0.0] * 31)  # all 31 graphic EQ bands at once
api.wait_fades(timeout=60)  # wait until slow raises finish

try:
    api.set_fader("master", 3.0)
except ConfirmRequired:
    api.set_fader("master", 3.0, confirm=True)

with api.stream(["meters", "fades"]) as messages:
    for msg in messages:
        print(msg["topic"], msg["data"])
```

`AsyncClient` has the same methods for asyncio code.

A channel is `"master"` or a `(type, number)` pair such as `("input", 7)`. Channel numbers start at 1. A graphic EQ target is `"master"` or `"aux1"` to `"aux4"`.

## Safety

| Operation | Behavior |
|---|---|
| Raising a fader or AUX send, unmuting, boosting an EQ band, raising compressor gain or outgain | **Fades up slowly** (1 dB/s by default). The request returns without waiting for the fade to finish |
| Lowering, muting | Takes effect immediately |
| Target above the limit (0 dB for faders and AUX sends, +6 dB for EQ by default) | Refused with `409 confirm_required` unless the request includes `confirm: true` |

- Unmuting first drops the fader to -inf, then unmutes, then fades back up to the previous level.
- A fade up from -inf starts at `RAMP_FLOOR_DB` (-50 dB). Below -30 dB the level is practically inaudible, so that part of the fade runs 3x faster.
- If someone moves the same control on the web UI or the mixer during a fade, the fade stops and the person's change wins.
- `DELETE /v1/fades` stops every running fade where it is.
- Fades also stop if the connection to the mixer drops. The server reconnects automatically.
- Flattening a graphic EQ (`POST /v1/geq/{target}/reset`) requires `confirm: true`, because it would wipe the venue's room tuning.

## HTTP API

| Method and path | Purpose |
|---|---|
| `GET /healthz` | Whether the server is connected to the mixer |
| `GET /v1/status` | Connection, model, firmware, fades, safety settings |
| `POST /v1/reconnect` | Reconnect to the mixer |
| `GET /v1/overview` | All channels at a glance |
| `GET /v1/channels/{type}/{n}` | One channel in detail (`/v1/channels/master` for the master) |
| `PUT /v1/channels/{type}/{n}/fader` | `{"db": -10}` or `{"delta_db": -3}`, optional `fade_ms`, `confirm` |
| `PUT /v1/channels/{type}/{n}/mute` | `{"muted": true}` |
| `PUT /v1/channels/{type}/{n}/solo` | `{"solo": true}` |
| `PUT /v1/channels/{type}/{n}/pan` | `{"pan": -100..100}` |
| `GET /v1/aux/{bus}` | An AUX mix |
| `PUT /v1/aux/{bus}/sends/{type}/{n}` | AUX send level, same body as a fader |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/mute` | `{"muted": true}` |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/pan` | `{"pan": -100..100}` |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/tap` | `{"mode": "pre" \| "post" \| "pre_proc" \| "post_proc"}` |
| `GET /v1/channels/{type}/{n}/eq` | 4-band EQ and high-pass filter |
| `PUT /v1/channels/{type}/{n}/eq/bands/{band}` | `frequency_hz`, `q`, `gain_db`, `confirm` |
| `PUT /v1/channels/{type}/{n}/eq/bypass` | `{"bypass": true}` |
| `PUT /v1/channels/{type}/{n}/hpf` | `{"frequency_hz": 80}`, `null` turns it off |
| `GET /v1/channels/{type}/{n}/dynamics` | Compressor and gate |
| `PUT /v1/channels/{type}/{n}/dynamics/compressor` | Mixer-internal values 0..1, `softknee` |
| `PUT /v1/channels/{type}/{n}/dynamics/gate` | Mixer-internal values 0..1, `enabled` |
| `PUT /v1/channels/{type}/{n}/dynamics/bypass` | `{"section": "compressor" \| "gate", "bypass": true}` |
| `GET /v1/meters` | Meter levels in dB (-80 = silence) |
| `GET /v1/spectrum` | RTA data condensed to the 31 graphic EQ bands |
| `GET /v1/geq/{target}` | Graphic EQ gains |
| `PUT /v1/geq/{target}` | `{"gains_db": [31 values]}`, optional `side`, `confirm` |
| `PUT /v1/geq/{target}/bands/{band}` | `{"gain_db": -3}`, optional `side`, `confirm` |
| `POST /v1/geq/{target}/reset` | `{"confirm": true}` |
| `PUT /v1/geq/{target}/bypass` | `{"bypass": true}` |
| `GET /v1/fades` | Running and recent fades |
| `DELETE /v1/fades` | Stop all fades |
| `WS /v1/stream?topics=meters,rta,state,fades&interval=0.1` | Pushes `{"topic": ..., "data": ...}` messages |

Errors come back as `{"error": {"code": ..., "message": ...}}`:

| HTTP | code | Meaning |
|---|---|---|
| 400 | `invalid_argument` | A parameter is wrong |
| 400 | `invalid_address` | The channel, bus or band does not exist |
| 401 | `unauthorized` | The token is missing or wrong |
| 409 | `confirm_required` | Above a safety limit; retry with `confirm: true` if intended |
| 503 | `mixer_not_ready` | The server is not connected to the mixer |

WebSocket clients that cannot set headers may pass the token as `?token=`.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `MIXER_IP` | `192.168.12.22` | Mixer address (`host` or `host:port`) |
| `SOUNDCRAFT_API_HOST` / `SOUNDCRAFT_API_PORT` | `127.0.0.1` / `8180` | Listen address and port |
| `SOUNDCRAFT_API_TOKEN` | (none) | Bearer token |
| `SOUNDCRAFT_API_NO_AUTH` | (unset) | `1` serves without authentication on a non-localhost address (same as `--no-auth`) |
| `SOUNDCRAFT_API_AUTOSTART` | (unset) | `0` stops clients from starting a local server automatically |
| `MAX_FADER_DB` | `0` | Fader limit |
| `MAX_AUX_SEND_DB` | `0` | AUX send limit |
| `MAX_EQ_BOOST_DB` | `6` | EQ boost limit |
| `RAISE_RATE_DB_PER_SEC` | `1` | Fade-up speed (dB/s) |
| `RAMP_FLOOR_DB` | `-50` | Level a fade up from -inf starts at |
| `QUIET_ZONE_DB` / `QUIET_ZONE_MULTIPLIER` | `-30` / `3` | Below this level, fade up faster by this factor |
| `DYN_RAISE_RATE_PER_SEC` | `0.01` | Fade-up speed for compressor gain and outgain (internal units per second) |

Clients read `SOUNDCRAFT_API_URL` (default `http://127.0.0.1:8180`) and `SOUNDCRAFT_API_TOKEN`.

## Mock mixer

For development without hardware, use [soundcraft-ui-mock](https://github.com/TechnoTUT/soundcraft-ui-mock) (private). It is included as a git submodule at `mock/`:

```bash
uv run soundcraft-ui-mock                                # ws://127.0.0.1:8080
MIXER_IP=127.0.0.1:8080 uv run soundcraft-api            # point the server at the mock
```

## Development

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
