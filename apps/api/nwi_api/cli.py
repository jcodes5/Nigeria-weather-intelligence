"""Command line entry point for the API service."""

from __future__ import annotations

import argparse

import uvicorn

from nwi_core.config import get_settings
from nwi_core.logging import configure_logging


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nwi-api", description="Run the NWI API server")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, json_format=settings.log_json)
    uvicorn.run(
        "nwi_api.main:app",
        host=args.host or settings.api_host,
        port=args.port or settings.api_port,
        reload=args.reload,
        factory=False,
        log_config=None,
        access_log=False,
        # Keep upstream connections open longer than the Next.js proxy's reuse
        # window so idle keep-alive sockets are not reset between API calls.
        timeout_keep_alive=65,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
