"""Synchronous client."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from ._base import Endpoints, resolve_url_and_token, stream_url
from .errors import error_from_response


class Client(Endpoints):
    """Blocking client for soundcraft-api.

    ``url`` and ``token`` default to ``SOUNDCRAFT_API_URL`` and ``SOUNDCRAFT_API_TOKEN``.
    """

    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        *,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url, self.token = resolve_url_and_token(url, token)
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        self._http = httpx.Client(base_url=self.url, headers=headers, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        r = self._http.request(method, path, json=body)
        data = r.json() if r.content else None
        if r.is_error:
            raise error_from_response(r.status_code, data)
        return data

    def wait_fades(self, timeout: float = 60.0, poll_sec: float = 0.2) -> dict[str, Any]:
        """Block until no fade is running. Raises ``TimeoutError`` after ``timeout`` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            fades = self.fades()
            if not fades["active"]:
                return fades
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{len(fades['active'])} 個のフェードが {timeout} 秒以内に終わりませんでした")
            time.sleep(poll_sec)

    @contextmanager
    def stream(
        self, topics: list[str], interval: float = 0.1, recv_timeout: float | None = None
    ) -> Iterator[Iterator[dict[str, Any]]]:
        """Open ``WS /v1/stream`` and yield an iterator of ``{"topic": ..., "data": ...}`` messages.

        With ``recv_timeout``, the iterator raises ``TimeoutError`` when no message arrives in time.
        """
        from websockets.sync.client import connect

        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        with connect(stream_url(self.url, topics, interval), additional_headers=headers) as ws:

            def messages() -> Iterator[dict[str, Any]]:
                while True:
                    yield json.loads(ws.recv(timeout=recv_timeout))

            yield messages()
