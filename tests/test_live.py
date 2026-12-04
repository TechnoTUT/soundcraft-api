"""A real HTTP server on a socket: the sync client, the WebSocket stream, and the mock mixer end to end."""

from __future__ import annotations

import asyncio
import socket
import threading
import time

import pytest
import uvicorn
import websockets
from soundcraft_ui_mock import MockMixer

from soundcraft_api.client import AsyncClient, Client, Unauthorized
from soundcraft_api.core import converters as cv
from soundcraft_api.core.config import Settings
from soundcraft_api.server import build_app

from .conftest import FakeMixer


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    """Run the app with uvicorn in a background thread."""

    def __init__(self, app) -> None:
        self.port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> LiveServer:
        self.thread.start()
        deadline = time.monotonic() + 5
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("uvicorn did not start")
            time.sleep(0.01)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(5)


class StartedFakeMixer(FakeMixer):
    """The app's lifespan calls start()/stop(); a fake mixer has no socket to open or close."""

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        self.cancel_all_ramps("server stop")


@pytest.fixture
def live(settings):
    with LiveServer(build_app(settings.model_copy(update={"auth_token": "tok"}), StartedFakeMixer())) as srv:
        yield srv


def test_sync_client_and_wait_fades(live):
    with Client(live.url, token="tok") as api:
        gains = [0.0] * 31
        gains[0] = 2.0
        api.set_geq("aux1", gains)
        assert api.wait_fades(timeout=3, poll_sec=0.01)["active"] == []
        assert api.get_geq("aux1")["non_flat"] == [{"band": 1, "hz": 20, "gain_db": 2.0}]
    with Client(live.url, token="wrong") as bad, pytest.raises(Unauthorized):
        bad.overview()


def test_stream_pushes_state_and_fades(settings):
    # production fade speed, so the boost is still running when the stream ticks
    slow = settings.model_copy(update={"raise_rate_db_per_sec": 1.0})
    with LiveServer(build_app(slow, StartedFakeMixer())) as srv, Client(srv.url) as api:
        with api.stream(["state", "fades"], interval=0.05, recv_timeout=3) as messages:
            api.set_mute(("input", 7), True)
            api.set_geq_band("aux1", 3, 2.0)
            seen_state = seen_fade = False
            for msg in messages:
                if msg["topic"] == "state" and msg["data"].get("i.6.mute") == 1:
                    seen_state = True
                if msg["topic"] == "fades" and msg["data"]["active"]:
                    seen_fade = True
                if seen_state and seen_fade:
                    break
        assert seen_state and seen_fade
        api.stop_fades()


def test_stream_rejects_unknown_topic(live):
    with Client(live.url, token="tok") as api, pytest.raises(Exception):  # noqa: B017 - closed by the server
        with api.stream(["nope"]) as messages:
            next(messages)


async def test_end_to_end_with_mock_mixer():
    mock = MockMixer()
    async with websockets.serve(mock.handler, "127.0.0.1", 0) as ws_server:
        mixer_addr = f"127.0.0.1:{ws_server.sockets[0].getsockname()[1]}"
        settings = Settings(mixer_ip=mixer_addr, raise_rate_db_per_sec=100.0, ramp_tick_sec=0.01)
        server = LiveServer(build_app(settings))
        await asyncio.to_thread(server.__enter__)
        try:
            async with AsyncClient(server.url) as api:
                status = await api.status()
                assert status["synced"] is True and status["model"] == "ui12"
                gains = [0.0] * 31
                gains[21], gains[4] = -6.0, 3.0
                await api.set_geq("aux1", gains)
                await api.wait_fades(timeout=5, poll_sec=0.02)
                await asyncio.sleep(0.1)
                assert mock.state["a.0.eq.peak.21"] == pytest.approx(cv.geq_db_to_value(-6))
                assert mock.state["a.0.eq.peak.4"] == pytest.approx(cv.geq_db_to_value(3))
        finally:
            await asyncio.to_thread(server.__exit__)
