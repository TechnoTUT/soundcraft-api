"""Request bodies shared by the HTTP server and the Python client."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

GEQ_BANDS = 31

ChannelType = Literal["input", "line", "player", "fx", "sub", "aux"]
SendSourceType = Literal["input", "line", "player", "fx"]
EqChannelType = Literal["input", "line", "player", "fx", "sub"]
DynChannelType = Literal["input", "line", "player", "fx", "sub", "aux"]
Side = Literal["both", "left", "right"]
Norm = Annotated[float | None, Field(ge=0, le=1, description="mixer-internal value 0..1")]


class LevelChange(BaseModel):
    """Fader or AUX send level. Give exactly one of ``db`` and ``delta_db``."""

    db: float | None = Field(None, description="target level in dB; -100 or below means -inf")
    delta_db: float | None = Field(None, description="change relative to the current level in dB")
    fade_ms: int | None = Field(None, ge=0, description="fade time; a raise is never faster than the safe rate")
    confirm: bool = Field(False, description="allow a target above the safety limit")

    @model_validator(mode="after")
    def _one_of(self) -> LevelChange:
        if (self.db is None) == (self.delta_db is None):
            raise ValueError("db と delta_db のどちらか一方を指定してください")
        return self

    def target_db(self) -> float | None:
        if self.db is None:
            return None
        return float("-inf") if self.db <= -100 else self.db


class Mute(BaseModel):
    muted: bool


class Solo(BaseModel):
    solo: bool


class Pan(BaseModel):
    pan: float = Field(ge=-100, le=100, description="-100 (left) .. 0 (centre) .. +100 (right)")


class SendTap(BaseModel):
    mode: Literal["pre", "post", "pre_proc", "post_proc"]


class Bypass(BaseModel):
    bypass: bool


class EqBand(BaseModel):
    frequency_hz: float | None = Field(None, description="centre frequency 20..22050 Hz")
    q: float | None = Field(None, description="Q 0.05..15")
    gain_db: float | None = Field(None, description="gain -20..+20 dB")
    confirm: bool = False


class Hpf(BaseModel):
    frequency_hz: float | None = Field(None, description="cutoff 20..1000 Hz; null turns the filter off")


class Compressor(BaseModel):
    threshold: Norm = None
    ratio: Norm = None
    attack: Norm = None
    release: Norm = None
    gain: Norm = None
    outgain: Norm = None
    softknee: bool | None = None

    def params(self) -> dict[str, float]:
        out = {k: v for k, v in self.model_dump(exclude={"softknee"}).items() if v is not None}
        if self.softknee is not None:
            out["softknee"] = 1.0 if self.softknee else 0.0
        return out


class Gate(BaseModel):
    thresh: Norm = None
    depth: Norm = None
    attack: Norm = None
    hold: Norm = None
    release: Norm = None
    enabled: bool | None = None

    def params(self) -> dict[str, float]:
        return {k: v for k, v in self.model_dump(exclude={"enabled"}).items() if v is not None}


class DynamicsBypass(BaseModel):
    section: Literal["compressor", "gate"]
    bypass: bool


class GeqBand(BaseModel):
    gain_db: float = Field(ge=-15, le=15)
    side: Side = "both"
    confirm: bool = False


class GeqCurve(BaseModel):
    gains_db: list[float] = Field(min_length=GEQ_BANDS, max_length=GEQ_BANDS, description="31 gains, 20 Hz .. 20 kHz")
    side: Side = "both"
    confirm: bool = False


class GeqReset(BaseModel):
    side: Side = "both"
    confirm: bool = Field(False, description="required: flattening may wipe the venue's room tuning")
