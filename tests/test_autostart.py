"""Starting a local server on demand."""

import socket

import httpx
import pytest

from soundcraft_api import autostart


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def no_mixer(monkeypatch):
    monkeypatch.setenv("MIXER_IP", "127.0.0.1:1")  # nothing listens there; the server still answers
    monkeypatch.delenv(autostart.DISABLE_ENV, raising=False)


def test_starts_once_and_reuses(no_mixer):
    url = f"http://127.0.0.1:{free_port()}"
    proc = autostart.ensure_server(url, timeout=30, sync_timeout=0)
    try:
        assert proc is not None
        assert httpx.get(f"{url}/healthz").status_code == 200
        assert autostart.ensure_server(url) is None  # already running
    finally:
        proc.terminate()
        proc.wait(10)


def test_remote_or_disabled_is_left_alone(no_mixer, monkeypatch):
    assert autostart.ensure_server("http://192.0.2.1:8180") is None
    monkeypatch.setenv(autostart.DISABLE_ENV, "0")
    assert autostart.ensure_server(f"http://127.0.0.1:{free_port()}") is None
