"""HTTP API: every route is a thin call into ``MixerController``."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Path, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .. import __version__
from ..core.config import Settings
from ..core.controller import MixerController
from ..core.mixer import MixerClient, MixerNotReady
from ..core.paths import AddressError, Channel
from ..core.safety import SafetyError
from ..models import (
    Bypass,
    ChannelType,
    Compressor,
    DynamicsBypass,
    DynChannelType,
    EqBand,
    EqChannelType,
    Gate,
    GeqBand,
    GeqCurve,
    GeqReset,
    Hpf,
    LevelChange,
    Mute,
    Pan,
    SendSourceType,
    SendTap,
    Solo,
)
from .auth import BearerAuth
from .stream import serve_stream

log = logging.getLogger(__name__)

Number = Annotated[int, Path(ge=1, description="channel number, starting at 1")]
Bus = Annotated[int, Path(ge=1, description="AUX bus number, starting at 1")]
GeqTarget = Annotated[str, Path(pattern=r"^(master|aux[1-9][0-9]*)$", description="master, aux1, aux2, ...")]
GeqBandNumber = Annotated[int, Path(ge=1, le=31, description="band 1 (20 Hz) .. 31 (20 kHz)")]


def json_safe(value: Any) -> Any:
    """Make controller results JSON-encodable: non-finite floats become "-inf" / "inf" / null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None if math.isnan(value) else ("-inf" if value < 0 else "inf")
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def build_app(settings: Settings, mixer: MixerClient | None = None) -> FastAPI:
    """Create the ASGI app. Pass ``mixer`` to use an existing client (tests)."""
    mixer = mixer or MixerClient(settings.mixer_ip, tick_sec=settings.ramp_tick_sec)
    ctl = MixerController(mixer, settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await mixer.start()
        try:
            yield
        finally:
            # on SIGTERM: stop fades where they are and close the mixer connection
            await mixer.stop()

    app = FastAPI(title="soundcraft-api", version=__version__, lifespan=lifespan)
    app.state.mixer = mixer
    app.state.controller = ctl

    # --- errors ------------------------------------------------------------------

    @app.exception_handler(SafetyError)
    async def _safety(_req: Request, exc: SafetyError) -> JSONResponse:
        return _error(409, "confirm_required", str(exc))

    @app.exception_handler(AddressError)
    async def _address(_req: Request, exc: AddressError) -> JSONResponse:
        return _error(400, "invalid_address", str(exc))

    @app.exception_handler(ValueError)
    async def _value(_req: Request, exc: ValueError) -> JSONResponse:
        return _error(400, "invalid_argument", str(exc))

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError) -> JSONResponse:
        details = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        return _error(400, "invalid_argument", details)

    @app.exception_handler(MixerNotReady)
    async def _not_ready(_req: Request, exc: MixerNotReady) -> JSONResponse:
        return _error(503, "mixer_not_ready", str(exc))

    # --- helpers -----------------------------------------------------------------

    async def ready() -> None:
        await mixer.require_ready()

    def ok(result: Any) -> JSONResponse:
        return JSONResponse(json_safe(result))

    def ch(type_: str, number: int | None = None) -> Channel:
        return ctl.channel(type_, number)

    def geq(target: str) -> Channel:
        if target == "master":
            return ch("master")
        m = re.fullmatch(r"aux(\d+)", target)
        if not m:
            raise AddressError("GEQ の対象は master か aux1, aux2, ... です")
        return ch("aux", int(m.group(1)))

    # --- always available ----------------------------------------------------------

    @app.get("/healthz", tags=["status"])
    async def healthz() -> JSONResponse:
        return ok({"ok": True, "mixer": mixer.status, "synced": mixer.synced.is_set()})

    base = APIRouter(prefix="/v1")

    @base.get("/status", tags=["status"])
    async def status() -> JSONResponse:
        await mixer.start()
        await mixer.wait_ready(3)
        return ok(ctl.status())

    @base.post("/reconnect", tags=["status"])
    async def reconnect() -> JSONResponse:
        await mixer.reconnect()
        await mixer.wait_ready(5)
        return ok(ctl.status())

    @base.get("/fades", tags=["fades"])
    async def fades() -> JSONResponse:
        return ok(ctl.fades())

    @base.delete("/fades", tags=["fades"])
    async def stop_fades() -> JSONResponse:
        return ok(ctl.stop_fades())

    app.include_router(base)

    # --- needs a synced mixer --------------------------------------------------------

    v1 = APIRouter(prefix="/v1", dependencies=[Depends(ready)])

    @v1.get("/overview", tags=["mixing"])
    async def overview() -> JSONResponse:
        return ok(ctl.overview())

    # master and numbered channels share the same operations
    def channel_routes(prefix: str, resolve: Callable[..., Channel], with_number: bool) -> None:
        if with_number:

            @v1.get(prefix, tags=["mixing"], name="get_channel")
            async def get_channel(type: ChannelType, n: Number) -> JSONResponse:
                return ok(ctl.channel_detail(resolve(type, n)))

            @v1.put(f"{prefix}/fader", tags=["mixing"], name="set_fader")
            async def set_fader(type: ChannelType, n: Number, body: LevelChange) -> JSONResponse:
                c = resolve(type, n)
                return ok(ctl.set_fader(c, body.target_db(), body.delta_db, body.fade_ms, body.confirm))

            @v1.put(f"{prefix}/pan", tags=["mixing"], name="set_pan")
            async def set_pan(type: ChannelType, n: Number, body: Pan) -> JSONResponse:
                return ok(ctl.set_pan(resolve(type, n), body.pan))

        else:

            @v1.get(prefix, tags=["mixing"], name="get_master")
            async def get_master() -> JSONResponse:
                return ok(ctl.channel_detail(resolve()))

            @v1.put(f"{prefix}/fader", tags=["mixing"], name="set_master_fader")
            async def set_master_fader(body: LevelChange) -> JSONResponse:
                return ok(ctl.set_fader(resolve(), body.target_db(), body.delta_db, body.fade_ms, body.confirm))

            @v1.put(f"{prefix}/pan", tags=["mixing"], name="set_master_pan")
            async def set_master_pan(body: Pan) -> JSONResponse:
                return ok(ctl.set_pan(resolve(), body.pan))

    channel_routes("/channels/master", lambda: ch("master"), with_number=False)
    channel_routes("/channels/{type}/{n}", ch, with_number=True)

    @v1.put("/channels/{type}/{n}/mute", tags=["mixing"])
    async def set_mute(type: ChannelType, n: Number, body: Mute) -> JSONResponse:
        return ok(ctl.set_mute(ch(type, n), body.muted))

    @v1.put("/channels/{type}/{n}/solo", tags=["mixing"])
    async def set_solo(type: ChannelType, n: Number, body: Solo) -> JSONResponse:
        return ok(ctl.set_solo(ch(type, n), body.solo))

    # --- AUX ---------------------------------------------------------------------

    @v1.get("/aux/{bus}", tags=["aux"])
    async def get_aux_mix(bus: Bus) -> JSONResponse:
        return ok(ctl.aux_mix(bus))

    @v1.put("/aux/{bus}/sends/{type}/{n}", tags=["aux"])
    async def set_aux_send(bus: Bus, type: SendSourceType, n: Number, body: LevelChange) -> JSONResponse:
        return ok(ctl.set_aux_send(bus, ch(type, n), body.target_db(), body.delta_db, body.fade_ms, body.confirm))

    @v1.put("/aux/{bus}/sends/{type}/{n}/mute", tags=["aux"])
    async def set_aux_send_mute(bus: Bus, type: SendSourceType, n: Number, body: Mute) -> JSONResponse:
        return ok(ctl.set_aux_send_mute(bus, ch(type, n), body.muted))

    @v1.put("/aux/{bus}/sends/{type}/{n}/pan", tags=["aux"])
    async def set_aux_send_pan(bus: Bus, type: SendSourceType, n: Number, body: Pan) -> JSONResponse:
        return ok(ctl.set_aux_send_pan(bus, ch(type, n), body.pan))

    @v1.put("/aux/{bus}/sends/{type}/{n}/tap", tags=["aux"])
    async def set_aux_send_tap(bus: Bus, type: SendSourceType, n: Number, body: SendTap) -> JSONResponse:
        return ok(ctl.set_aux_send_tap(bus, ch(type, n), body.mode))

    # --- channel EQ ----------------------------------------------------------------

    @v1.get("/channels/{type}/{n}/eq", tags=["eq"])
    async def get_eq(type: EqChannelType, n: Number) -> JSONResponse:
        return ok(ctl.get_eq(ch(type, n)))

    @v1.put("/channels/{type}/{n}/eq/bands/{band}", tags=["eq"])
    async def set_eq_band(
        type: EqChannelType, n: Number, band: Annotated[int, Path(ge=1, le=4)], body: EqBand
    ) -> JSONResponse:
        return ok(ctl.set_eq_band(ch(type, n), band, body.frequency_hz, body.q, body.gain_db, body.confirm))

    @v1.put("/channels/{type}/{n}/eq/bypass", tags=["eq"])
    async def set_eq_bypass(type: EqChannelType, n: Number, body: Bypass) -> JSONResponse:
        return ok(ctl.set_eq_bypass(ch(type, n), body.bypass))

    @v1.put("/channels/{type}/{n}/hpf", tags=["eq"])
    async def set_hpf(type: EqChannelType, n: Number, body: Hpf) -> JSONResponse:
        return ok(ctl.set_hpf(ch(type, n), body.frequency_hz))

    # --- dynamics ----------------------------------------------------------------

    @v1.get("/channels/{type}/{n}/dynamics", tags=["dynamics"])
    async def get_dynamics(type: DynChannelType, n: Number) -> JSONResponse:
        return ok(ctl.get_dynamics(ch(type, n)))

    @v1.put("/channels/{type}/{n}/dynamics/compressor", tags=["dynamics"])
    async def set_compressor(type: DynChannelType, n: Number, body: Compressor) -> JSONResponse:
        return ok(ctl.set_compressor(ch(type, n), body.params()))

    @v1.put("/channels/{type}/{n}/dynamics/gate", tags=["dynamics"])
    async def set_gate(type: DynChannelType, n: Number, body: Gate) -> JSONResponse:
        return ok(ctl.set_gate(ch(type, n), body.params(), body.enabled))

    @v1.put("/channels/{type}/{n}/dynamics/bypass", tags=["dynamics"])
    async def set_dynamics_bypass(type: DynChannelType, n: Number, body: DynamicsBypass) -> JSONResponse:
        return ok(ctl.set_dynamics_bypass(ch(type, n), body.section, body.bypass))

    # --- meters ------------------------------------------------------------------

    @v1.get("/meters", tags=["meters"])
    async def get_meters() -> JSONResponse:
        return ok(ctl.get_meters())

    @v1.get("/spectrum", tags=["meters"])
    async def get_spectrum() -> JSONResponse:
        return ok(ctl.get_spectrum())

    # --- graphic EQ --------------------------------------------------------------

    @v1.get("/geq/{target}", tags=["geq"])
    async def get_geq(target: GeqTarget) -> JSONResponse:
        return ok(ctl.get_graphic_eq(geq(target)))

    @v1.put("/geq/{target}", tags=["geq"])
    async def set_geq(target: GeqTarget, body: GeqCurve) -> JSONResponse:
        return ok(ctl.set_graphic_eq(geq(target), body.gains_db, body.side, body.confirm))

    @v1.put("/geq/{target}/bands/{band}", tags=["geq"])
    async def set_geq_band(target: GeqTarget, band: GeqBandNumber, body: GeqBand) -> JSONResponse:
        return ok(ctl.set_graphic_eq_band(geq(target), body.gain_db, band, None, body.side, body.confirm))

    @v1.post("/geq/{target}/reset", tags=["geq"])
    async def reset_geq(target: GeqTarget, body: GeqReset) -> JSONResponse:
        return ok(ctl.reset_graphic_eq(geq(target), body.side, body.confirm))

    @v1.put("/geq/{target}/bypass", tags=["geq"])
    async def set_geq_bypass(target: GeqTarget, body: Bypass) -> JSONResponse:
        return ok(ctl.set_graphic_eq_bypass(geq(target), body.bypass))

    app.include_router(v1)

    # --- push stream ---------------------------------------------------------------

    @app.websocket("/v1/stream")
    async def stream(websocket: WebSocket, topics: str = "meters,fades", interval: float = 0.1) -> None:
        await serve_stream(websocket, ctl, topics, interval)

    app.add_middleware(BearerAuth, token=settings.auth_token)
    return app
