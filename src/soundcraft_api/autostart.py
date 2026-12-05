"""Start a local soundcraft-api server when a client needs one and none is running.

The server is started as a detached process and keeps running after the client exits. Several clients
(for example soundcraft-ui-mcp and utone-tuner) can then share it, and the fades it holds are not cut off
when one of them exits. If two clients start a server at the same moment, the second cannot bind the port
and exits; both clients then use the first one.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .client._base import resolve_url_and_token

log = logging.getLogger(__name__)

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
DISABLE_ENV = "SOUNDCRAFT_API_AUTOSTART"


class AutostartError(RuntimeError):
    pass


def log_path() -> Path:
    return Path(tempfile.gettempdir()) / "soundcraft-api.log"


def is_running(url: str, timeout: float = 1.0) -> bool:
    try:
        httpx.get(f"{url}/healthz", timeout=timeout)
    except httpx.HTTPError:
        return False
    return True


def ensure_server(
    url: str | None = None, *, timeout: float = 15.0, sync_timeout: float = 5.0
) -> subprocess.Popen | None:
    """Make sure soundcraft-api answers at ``url``. Returns the process if this call started it, else None.

    Does nothing when the server already answers, when ``url`` is not on this computer, or when
    ``SOUNDCRAFT_API_AUTOSTART=0``. The server needs the ``server`` extra (``soundcraft-api[server]``).
    After starting it, waits up to ``sync_timeout`` seconds for it to sync with the mixer (an unreachable mixer
    is not an error here: requests then fail with ``mixer_not_ready``).
    """
    url, _ = resolve_url_and_token(url, None)
    if is_running(url):
        return None
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    if os.environ.get(DISABLE_ENV, "1") == "0" or host not in LOCAL_HOSTS:
        return None
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError as exc:
        raise AutostartError(
            "soundcraft-api を自動で起動できません。server extra が入っていません (soundcraft-api[server])"
        ) from exc

    port = parts.port or (443 if parts.scheme == "https" else 80)
    cmd = [sys.executable, "-m", "soundcraft_api.server", "--host", host, "--port", str(port)]
    path = log_path()
    log.info("soundcraft-api を起動します: %s (ログ: %s)", url, path)
    with open(path, "ab") as out:
        kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT}
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            kwargs["creationflags"] = flags
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)  # noqa: S603 - fixed command

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_running(url, timeout=0.5):
            _wait_synced(url, sync_timeout)
            return proc
        if proc.poll() is not None and not is_running(url, timeout=0.5):
            # exited without anyone answering (a concurrent start that won the port answers instead)
            time.sleep(0.2)
            if not is_running(url, timeout=0.5):
                raise AutostartError(f"soundcraft-api が起動直後に終了しました。ログを確認してください: {path}")
        time.sleep(0.1)
    raise AutostartError(f"soundcraft-api が {timeout:.0f} 秒以内に応答しませんでした。ログ: {path}")


def _wait_synced(url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}/healthz", timeout=0.5).json().get("synced"):
                return
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(0.1)
