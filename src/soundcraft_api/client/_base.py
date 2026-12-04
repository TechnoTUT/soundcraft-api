"""Endpoint definitions shared by ``Client`` and ``AsyncClient``.

Every method returns ``self._call(...)``: a dict for ``Client``, an awaitable for ``AsyncClient``.
"""

from __future__ import annotations

import os
from typing import Any, Literal

DEFAULT_URL = "http://127.0.0.1:8180"

# "master" or (type, number), e.g. ("input", 7)
ChannelRef = str | tuple[str, int]
Side = Literal["both", "left", "right"]


def resolve_url_and_token(url: str | None, token: str | None) -> tuple[str, str | None]:
    url = (url or os.environ.get("SOUNDCRAFT_API_URL") or DEFAULT_URL).rstrip("/")
    token = token if token is not None else os.environ.get("SOUNDCRAFT_API_TOKEN") or None
    return url, token


def channel_path(ch: ChannelRef) -> str:
    if ch == "master":
        return "master"
    if isinstance(ch, tuple) and len(ch) == 2:
        return f"{ch[0]}/{int(ch[1])}"
    raise ValueError(f"channel は 'master' か (type, number) で指定してください: {ch!r}")


def send_path(bus: int, source: tuple[str, int]) -> str:
    return f"/v1/aux/{int(bus)}/sends/{channel_path(source)}"


def stream_url(base_url: str, topics: list[str], interval: float) -> str:
    scheme, _, rest = base_url.partition("://")
    ws = ("wss://" if scheme == "https" else "ws://") + rest
    return f"{ws}/v1/stream?topics={','.join(topics)}&interval={interval}"


class Endpoints:
    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        raise NotImplementedError

    # --- status ------------------------------------------------------------------

    def healthz(self) -> Any:
        return self._call("GET", "/healthz")

    def status(self) -> Any:
        return self._call("GET", "/v1/status")

    def reconnect(self) -> Any:
        return self._call("POST", "/v1/reconnect")

    def overview(self) -> Any:
        return self._call("GET", "/v1/overview")

    def fades(self) -> Any:
        return self._call("GET", "/v1/fades")

    def stop_fades(self) -> Any:
        return self._call("DELETE", "/v1/fades")

    # --- mixing ------------------------------------------------------------------

    def get_channel(self, ch: ChannelRef) -> Any:
        return self._call("GET", f"/v1/channels/{channel_path(ch)}")

    def set_fader(
        self,
        ch: ChannelRef,
        db: float | None = None,
        *,
        delta_db: float | None = None,
        fade_ms: int | None = None,
        confirm: bool = False,
    ) -> Any:
        body = {"db": db, "delta_db": delta_db, "fade_ms": fade_ms, "confirm": confirm}
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/fader", body)

    def set_mute(self, ch: tuple[str, int], muted: bool) -> Any:
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/mute", {"muted": muted})

    def set_solo(self, ch: tuple[str, int], solo: bool) -> Any:
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/solo", {"solo": solo})

    def set_pan(self, ch: ChannelRef, pan: float) -> Any:
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/pan", {"pan": pan})

    # --- AUX ---------------------------------------------------------------------

    def get_aux_mix(self, bus: int) -> Any:
        return self._call("GET", f"/v1/aux/{int(bus)}")

    def set_aux_send(
        self,
        bus: int,
        source: tuple[str, int],
        db: float | None = None,
        *,
        delta_db: float | None = None,
        fade_ms: int | None = None,
        confirm: bool = False,
    ) -> Any:
        body = {"db": db, "delta_db": delta_db, "fade_ms": fade_ms, "confirm": confirm}
        return self._call("PUT", send_path(bus, source), body)

    def set_aux_send_mute(self, bus: int, source: tuple[str, int], muted: bool) -> Any:
        return self._call("PUT", f"{send_path(bus, source)}/mute", {"muted": muted})

    def set_aux_send_pan(self, bus: int, source: tuple[str, int], pan: float) -> Any:
        return self._call("PUT", f"{send_path(bus, source)}/pan", {"pan": pan})

    def set_aux_send_tap(self, bus: int, source: tuple[str, int], mode: str) -> Any:
        return self._call("PUT", f"{send_path(bus, source)}/tap", {"mode": mode})

    # --- channel EQ ----------------------------------------------------------------

    def get_eq(self, ch: tuple[str, int]) -> Any:
        return self._call("GET", f"/v1/channels/{channel_path(ch)}/eq")

    def set_eq_band(
        self,
        ch: tuple[str, int],
        band: int,
        *,
        frequency_hz: float | None = None,
        q: float | None = None,
        gain_db: float | None = None,
        confirm: bool = False,
    ) -> Any:
        body = {"frequency_hz": frequency_hz, "q": q, "gain_db": gain_db, "confirm": confirm}
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/eq/bands/{int(band)}", body)

    def set_eq_bypass(self, ch: tuple[str, int], bypass: bool) -> Any:
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/eq/bypass", {"bypass": bypass})

    def set_hpf(self, ch: tuple[str, int], frequency_hz: float | None) -> Any:
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/hpf", {"frequency_hz": frequency_hz})

    # --- dynamics ----------------------------------------------------------------

    def get_dynamics(self, ch: tuple[str, int]) -> Any:
        return self._call("GET", f"/v1/channels/{channel_path(ch)}/dynamics")

    def set_compressor(self, ch: tuple[str, int], **params: float | bool) -> Any:
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/dynamics/compressor", params)

    def set_gate(self, ch: tuple[str, int], *, enabled: bool | None = None, **params: float) -> Any:
        body: dict[str, Any] = dict(params)
        if enabled is not None:
            body["enabled"] = enabled
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/dynamics/gate", body)

    def set_dynamics_bypass(self, ch: tuple[str, int], section: str, bypass: bool) -> Any:
        body = {"section": section, "bypass": bypass}
        return self._call("PUT", f"/v1/channels/{channel_path(ch)}/dynamics/bypass", body)

    # --- meters ------------------------------------------------------------------

    def get_meters(self) -> Any:
        return self._call("GET", "/v1/meters")

    def get_spectrum(self) -> Any:
        return self._call("GET", "/v1/spectrum")

    # --- graphic EQ --------------------------------------------------------------

    def get_geq(self, target: str) -> Any:
        return self._call("GET", f"/v1/geq/{target}")

    def set_geq(self, target: str, gains_db: list[float], *, side: Side = "both", confirm: bool = False) -> Any:
        body = {"gains_db": [float(g) for g in gains_db], "side": side, "confirm": confirm}
        return self._call("PUT", f"/v1/geq/{target}", body)

    def set_geq_band(
        self, target: str, band: int, gain_db: float, *, side: Side = "both", confirm: bool = False
    ) -> Any:
        body = {"gain_db": gain_db, "side": side, "confirm": confirm}
        return self._call("PUT", f"/v1/geq/{target}/bands/{int(band)}", body)

    def reset_geq(self, target: str, *, side: Side = "both", confirm: bool = False) -> Any:
        return self._call("POST", f"/v1/geq/{target}/reset", {"side": side, "confirm": confirm})

    def set_geq_bypass(self, target: str, bypass: bool) -> Any:
        return self._call("PUT", f"/v1/geq/{target}/bypass", {"bypass": bypass})
