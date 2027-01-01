"""Deterministic synthetic fixture API for browser E2E and accessibility tests.

This is **test tooling only**. It serves a 7-day (168 h) synthetic fixture
built by ``tests/synthetic.py`` (GFS hourly then 3-hourly, ECMWF 3-hourly then
6-hourly, one superseded run and one failed run) from a throwaway data
directory. It never reads the live ``data/`` directory, never contacts
providers, and must never be deployed as a service.

Usage::

    python scripts/e2e_fixture_api.py --port 8001 [--data-dir PATH]
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Synthetic NWI fixture API for E2E tests")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Optional persistent temp directory (default: fresh temp directory per run)",
    )
    args = parser.parse_args(argv)

    import uvicorn

    from tests.synthetic import build_env

    cleanup = args.data_dir is None
    data_dir = (
        Path(args.data_dir)
        if args.data_dir
        else Path(tempfile.mkdtemp(prefix="nwi-e2e-fixture-"))
    )
    env = build_env(data_dir, horizon_hours=168)
    print(
        f"[e2e-fixture] synthetic 7-day fixture API (NOT production data) on "
        f"http://{args.host}:{args.port} using {data_dir}",
        flush=True,
    )
    try:
        uvicorn.run(
            env.app,
            host=args.host,
            port=args.port,
            log_level="warning",
            access_log=False,
            timeout_keep_alive=65,
        )
    finally:
        env.client.close()
        env.db.dispose()
        if cleanup:
            shutil.rmtree(data_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
