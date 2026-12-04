"""Bearer token authentication for HTTP and WebSocket requests."""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import parse_qs

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..core.config import Settings

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
OPEN_PATHS = {"/healthz"}


class AuthConfigError(ValueError):
    pass


def check_auth_config(settings: Settings) -> str | None:
    """Validate the authentication setup. Returns a warning to log, or raises AuthConfigError."""
    local = settings.http_host in LOCAL_HOSTS
    if settings.http_no_auth and settings.auth_token:
        raise AuthConfigError(
            "SOUNDCRAFT_API_TOKEN と --no-auth (SOUNDCRAFT_API_NO_AUTH) が両方指定されています。"
            "どちらか一方にしてください"
        )
    if settings.auth_token or local:
        return None
    if settings.http_no_auth:
        return (
            f"認証なしで {settings.http_host}:{settings.http_port} を公開しています。"
            "同じネットワークの誰でもミキサーを操作できます"
        )
    raise AuthConfigError(
        "localhost 以外で待ち受ける場合は SOUNDCRAFT_API_TOKEN を設定するか、"
        "認証なしで公開することを --no-auth (SOUNDCRAFT_API_NO_AUTH=1) で明示してください"
    )


class BearerAuth:
    """ASGI middleware. ``/healthz`` is always open; with a token, everything else needs it.

    WebSocket clients may send the token as ``?token=`` because browsers cannot set headers.
    """

    def __init__(self, app: ASGIApp, token: str | None) -> None:
        self.app = app
        self.token = token

    def _authorized(self, scope: Scope) -> bool:
        headers: dict[bytes, bytes] = dict(scope.get("headers") or [])
        auth = headers.get(b"authorization", b"").decode()
        if secrets.compare_digest(auth, f"Bearer {self.token}"):
            return True
        if scope["type"] == "websocket":
            query = parse_qs((scope.get("query_string") or b"").decode())
            given = (query.get("token") or [""])[0]
            return secrets.compare_digest(given, self.token or "")
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.token or scope["type"] not in ("http", "websocket") or scope.get("path") in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        if self._authorized(scope):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body: dict[str, Any] = {"error": {"code": "unauthorized", "message": "Bearer トークンが必要です"}}
        await JSONResponse(body, status_code=401)(scope, receive, send)
