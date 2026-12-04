"""HTTP server (FastAPI). Install with the ``server`` extra."""

from .app import build_app

__all__ = ["build_app"]
