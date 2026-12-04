"""Asynchronous client."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from ._base import Endpoints, resolve_url_and_token, stream_url
from .errors import error_from_response


class AsyncClient(Endpoints):
    """asyncio client for soundcraft-api. Every endpoint method returns an awaitable.

    ``url`` and ``token`` default to ``SOUNDCRAFT_API_URL`` and ``SOUNDCRAFT_API_TOKEN``.
    """

    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        *,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url, self.token = resolve_url_and_token(url, token)
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        self._http = httpx.AsyncClient(base_url=self.url, headers=headers, timeout=timeout, transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> AsyncClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:  # type: ignore[override]
        r = await self._http.request(method, path, json=body)
        data = r.json() if r.content else None
        if r.is_error:
            raise error_from_response(r.status_code, data)
        return data

    async def wait_fades(self, timeout: float = 60.0, poll_sec: float = 0.2) -> dict[str, Any]:
        """Wait until no fade is running. Raises ``TimeoutError`` after ``timeout`` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            fades = await self.fades()
            if not fades["active"]:
                return fades
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{len(fades['active'])} 個のフェードが {timeout} 秒以内に終わりませんでした")
            await asyncio.sleep(poll_sec)

    @asynccontextmanager
    async def stream(
        self, topics: list[str], interval: float = 0.1, recv_timeout: float | None = None
    ) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        """Open ``WS /v1/stream`` and yield an async iterator of ``{"topic": ..., "data": ...}`` messages.

        With ``recv_timeout``, the iterator raises ``TimeoutError`` when no message arrives in time.
        """
        from websockets.asyncio.client import connect

        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        async with connect(stream_url(self.url, topics, interval), additional_headers=headers) as ws:

            async def messages() -> AsyncIterator[dict[str, Any]]:
                while True:
                    raw = await asyncio.wait_for(ws.recv(), recv_timeout)
                    yield json.loads(raw)

            yield messages()
