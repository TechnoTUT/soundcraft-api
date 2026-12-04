"""Command line entry point: ``soundcraft-api [--host H] [--port P] [--mixer-ip IP] [--no-auth]``."""

from __future__ import annotations

import argparse
import logging
import sys

from ..core.config import Settings
from .auth import AuthConfigError, check_auth_config


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="soundcraft-api", description="HTTP API for Soundcraft Ui mixers")
    p.add_argument("--mixer-ip", help="mixer address, host or host:port (env MIXER_IP)")
    p.add_argument("--host", help="bind address (env SOUNDCRAFT_API_HOST)")
    p.add_argument("--port", type=int, help="port (env SOUNDCRAFT_API_PORT)")
    p.add_argument(
        "--no-auth",
        action="store_true",
        help="serve without authentication on a non-localhost address (env SOUNDCRAFT_API_NO_AUTH=1)",
    )
    p.add_argument("--log-level", default="INFO")
    return p.parse_args(argv)


def resolve_settings(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    overrides = {
        k: v
        for k, v in {
            "mixer_ip": args.mixer_ip,
            "http_host": args.host,
            "http_port": args.port,
            "http_no_auth": True if args.no_auth else None,
        }.items()
        if v is not None
    }
    return settings.model_copy(update=overrides) if overrides else settings


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = resolve_settings(args)
    try:
        warning = check_auth_config(settings)
    except AuthConfigError as exc:
        sys.exit(str(exc))
    if warning:
        logging.getLogger("soundcraft_api").warning(warning)

    import uvicorn

    from .app import build_app

    uvicorn.run(build_app(settings), host=settings.http_host, port=settings.http_port, log_level="info")


if __name__ == "__main__":
    main()
