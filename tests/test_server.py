"""HTTP API through the async client (in-process ASGI transport, fake mixer)."""

from __future__ import annotations

import httpx
import pytest

from soundcraft_api.client import AsyncClient, ConfirmRequired, InvalidAddress, InvalidArgument, MixerNotReady
from soundcraft_api.core import converters as cv
from soundcraft_api.core.mixer import MixerNotReady as CoreNotReady
from soundcraft_api.server import build_app

from .conftest import FakeMixer


def make_client(app) -> AsyncClient:
    return AsyncClient("http://testserver", transport=httpx.ASGITransport(app=app))


@pytest.fixture
def app(settings, mixer):
    return build_app(settings, mixer)


@pytest.fixture
async def api(app):
    async with make_client(app) as c:
        yield c


async def test_status_and_health(api):
    assert (await api.healthz())["ok"] is True
    status = await api.status()
    assert status["model"] == "ui12" and status["synced"] is True


async def test_set_geq_curve_cuts_now_and_boosts_slowly(api, mixer):
    gains = [0.0] * 31
    gains[4] = 3.0  # 50 Hz boost
    gains[21] = -6.0  # 2.5 kHz cut
    res = await api.set_geq("aux1", gains)
    assert res["cut_immediately_hz"] == [2500] and res["raising_slowly_hz"] == [50]
    assert mixer.get("a.0.eq.peak.21") == cv.geq_db_to_value(-6)
    assert (await api.fades())["active"]
    await api.wait_fades(timeout=3, poll_sec=0.01)
    geq = await api.get_geq("aux1")
    assert {b["hz"]: b["gain_db"] for b in geq["non_flat"]} == {50: 3, 2500: -6}


async def test_set_geq_curve_above_limit_needs_confirm_and_writes_nothing(api, mixer):
    gains = [-3.0] * 31
    gains[10] = 9.0
    with pytest.raises(ConfirmRequired) as err:
        await api.set_geq("master", gains)
    assert err.value.status == 409
    assert mixer.sent == []
    await api.set_geq("master", gains, confirm=True)
    assert mixer.get("m.eq.peak.l.0") == mixer.get("m.eq.peak.r.0") == cv.geq_db_to_value(-3)


async def test_geq_band_reset_and_bypass(api, mixer):
    await api.set_geq_band("aux2", 22, -4)
    assert mixer.get("a.1.eq.peak.21") == cv.geq_db_to_value(-4)
    with pytest.raises(ConfirmRequired):
        await api.reset_geq("aux2")
    await api.reset_geq("aux2", confirm=True)
    await api.wait_fades(timeout=3, poll_sec=0.01)
    assert (await api.get_geq("aux2"))["non_flat"] == []
    await api.set_geq_bypass("master", True)
    assert mixer.get("m.eq.bypass") == 1


async def test_bad_requests(api):
    with pytest.raises(InvalidArgument):
        await api.set_geq("aux1", [0.0] * 30)
    with pytest.raises(InvalidAddress):
        await api.get_geq("aux9")
    with pytest.raises(InvalidArgument):
        await api.set_fader(("input", 1))  # neither db nor delta_db
    with pytest.raises(InvalidArgument):
        await api.set_pan(("input", 1), 500)


async def test_fader_mute_and_minus_inf_in_json(api, mixer):
    res = await api.set_fader(("input", 2), -100)
    assert res["target_db"] == "-inf" and res["after_db"] == "-inf"
    await api.set_mute(("input", 7), True)
    assert mixer.get("i.6.mute") == 1
    detail = await api.get_channel("master")
    assert "master" in detail


async def test_channel_eq_and_dynamics(api, mixer):
    await api.set_eq_bypass(("input", 7), True)
    assert mixer.get("i.6.eq.bypass") == 1
    await api.set_dynamics_bypass(("aux", 1), "compressor", True)
    dyn = await api.get_dynamics(("aux", 1))
    assert dyn
    await api.set_hpf(("input", 1), None)
    assert await api.get_eq(("input", 1))


async def test_stop_fades(api):
    await api.set_geq_band("aux1", 5, 3)
    stopped = await api.stop_fades()
    assert stopped["stopped"]
    assert (await api.fades())["active"] == []


async def test_mixer_not_ready_is_503(settings):
    class OfflineMixer(FakeMixer):
        async def require_ready(self, timeout: float = 5.0) -> None:
            raise CoreNotReady("offline")

    async with make_client(build_app(settings, OfflineMixer())) as api:
        with pytest.raises(MixerNotReady) as err:
            await api.overview()
        assert err.value.status == 503
        assert (await api.fades())["active"] == []  # fades work without the mixer


async def test_token_required(settings, mixer):
    app = build_app(settings.model_copy(update={"auth_token": "s3cret"}), mixer)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as raw:
        assert (await raw.get("/healthz")).status_code == 200
        r = await raw.get("/v1/overview")
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    async with AsyncClient("http://testserver", token="s3cret", transport=transport) as api:
        assert (await api.overview())["master"]
