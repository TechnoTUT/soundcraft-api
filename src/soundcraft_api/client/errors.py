"""Exceptions raised by the client for API errors."""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """An error response from soundcraft-api."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class InvalidArgument(ApiError):
    """400 invalid_argument: a parameter is out of range or malformed."""


class InvalidAddress(ApiError):
    """400 invalid_address: the channel, bus or band does not exist."""


class Unauthorized(ApiError):
    """401 unauthorized: the token is missing or wrong."""


class ConfirmRequired(ApiError):
    """409 confirm_required: above a safety limit; retry with ``confirm=True`` if intended."""


class MixerNotReady(ApiError):
    """503 mixer_not_ready: the server is not connected to the mixer."""


_BY_CODE: dict[str, type[ApiError]] = {
    "invalid_argument": InvalidArgument,
    "invalid_address": InvalidAddress,
    "unauthorized": Unauthorized,
    "confirm_required": ConfirmRequired,
    "mixer_not_ready": MixerNotReady,
}


def error_from_response(status: int, body: Any) -> ApiError:
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        code = str(err.get("code", "error"))
        message = str(err.get("message", ""))
    else:
        code, message = "error", str(body)
    return _BY_CODE.get(code, ApiError)(status, code, message)
