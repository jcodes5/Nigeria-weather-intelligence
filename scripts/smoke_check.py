#!/usr/bin/env python3
"""Dependency-free smoke checks for a deployed or local NWI web origin.

The checks exercise the same-origin Next.js proxy and verify the public API
contract after deployment:

* web pages return HTTP 200 and contain the application title;
* ``/api/v1/health`` reports healthy database/storage and fresh published runs;
* models, location search, a point forecast, map frames and (when two models
  are expected) a compatible model comparison respond with the expected data.

This script is also run against the deterministic local fixture in CI, so it
never assumes a specific run id or current date. It does not download data or
trigger processing.

Examples:
    python scripts/smoke_check.py --base-url http://127.0.0.1:3000 \\
        --expect-models gfs,ecmwf --wait-seconds 60
    python scripts/smoke_check.py --base-url https://<web-fqdn> --wait-seconds 300
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable


class SmokeFailure(RuntimeError):
    """Raised when one smoke check does not meet its expectation."""


class SmokeClient:
    def __init__(self, base_url: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get(self, path: str, *, expect_json: bool = True) -> tuple[int, dict[str, str], Any]:
        url = f"{self.base_url}{path}"
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json, text/html;q=0.9",
                "User-Agent": "nwi-smoke-check/1.0",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.status
                headers = {k.lower(): v for k, v in response.headers.items()}
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:500].decode("utf-8", errors="replace")
            raise SmokeFailure(f"GET {path} returned HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise SmokeFailure(f"GET {path} failed: {exc.reason}") from exc
        if expect_json:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise SmokeFailure(f"GET {path} returned invalid JSON") from exc
            return status, headers, payload
        return status, headers, raw

    def get_data(self, path: str) -> dict[str, Any]:
        status, _, payload = self.get(path)
        if status != 200:
            raise SmokeFailure(f"GET {path} returned HTTP {status}")
        if not isinstance(payload, dict) or "data" not in payload:
            raise SmokeFailure(f"GET {path} did not return the {{data, meta}} envelope")
        return payload["data"]


def _wait_for_health(client: SmokeClient, wait_seconds: int, allow_stale: bool) -> dict[str, Any]:
    deadline = time.monotonic() + max(0, wait_seconds)
    last_error = "no attempt made"
    while True:
        try:
            data = client.get_data("/api/v1/health")
            status = data.get("status")
            checks = data.get("checks", {})
            if status == "ok" and checks.get("database", {}).get("ok") and checks.get("storage", {}).get("ok"):
                return data
            last_error = f"health not ready: status={status!r}, checks={checks!r}"
        except SmokeFailure as exc:
            last_error = str(exc)
        if time.monotonic() >= deadline:
            raise SmokeFailure(f"health did not become healthy within {wait_seconds}s ({last_error})")
        time.sleep(5)


def run_checks(
    base_url: str,
    *,
    timeout: float,
    wait_seconds: int,
    expect_models: list[str],
    allow_stale: bool,
) -> list[str]:
    client = SmokeClient(base_url, timeout)
    failures: list[str] = []
    passed: list[str] = []

    def check(name: str, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - report each failed check and continue
            failures.append(f"{name}: {exc}")
            print(f"FAIL {name}: {exc}")
        else:
            passed.append(name)
            print(f"PASS {name}")

    def page_check(label: str, path: str) -> None:
        status, _, body = client.get(path, expect_json=False)
        if status != 200:
            raise SmokeFailure(f"expected HTTP 200, got {status}")
        if b"Nigeria Weather Intelligence" not in body:
            raise SmokeFailure("response body does not contain the NWI application title")

    for label, path in (
        ("home", "/"),
        ("forecast", "/forecast"),
        ("maps", "/maps"),
        ("models", "/models"),
        ("data", "/data"),
    ):
        check(f"page:{label}", lambda label=label, path=path: page_check(label, path))

    health: dict[str, Any] = {}

    def health_check() -> None:
        nonlocal health
        health = _wait_for_health(client, wait_seconds, allow_stale)
        if health.get("status") != "ok":
            raise SmokeFailure(f"status is {health.get('status')!r}")
        if not health.get("checks", {}).get("database", {}).get("ok"):
            raise SmokeFailure("database check failed")
        if not health.get("checks", {}).get("storage", {}).get("ok"):
            raise SmokeFailure("storage check failed")
        published = health.get("published_runs") or {}
        missing = [m for m in expect_models if m not in published]
        if missing:
            raise SmokeFailure(f"no published run for model(s): {', '.join(missing)}")
        if health.get("stale") and not allow_stale:
            raise SmokeFailure(f"stale models: {health.get('stale_models')}")

    check("api:health", health_check)

    def models_check() -> None:
        data = client.get_data("/api/v1/models")
        found = {m.get("id") for m in data.get("models", []) if isinstance(m, dict)}
        missing = [m for m in expect_models if m not in found]
        if missing:
            raise SmokeFailure(f"models endpoint missing: {', '.join(missing)}")
        if not data.get("map_layers"):
            raise SmokeFailure("models endpoint returned no map layers")

    check("api:models", models_check)

    def search_check() -> None:
        query = urllib.parse.urlencode({"q": "lagos", "limit": 3})
        data = client.get_data(f"/api/v1/locations/search?{query}")
        if not data.get("results"):
            raise SmokeFailure("location search returned no results for 'lagos'")

    check("api:location_search", search_check)

    primary_model = expect_models[0] if expect_models else "gfs"

    def point_check() -> None:
        query = urllib.parse.urlencode({"model": primary_model, "location_id": "lagos-ng-la"})
        data = client.get_data(f"/api/v1/weather/point?{query}")
        if data.get("is_observation") is not False:
            raise SmokeFailure("point response is not explicitly labelled as model output")
        current = data.get("current") or {}
        if "temperature_2m" not in current:
            raise SmokeFailure("point response has no temperature_2m value")
        if not data.get("provenance", {}).get("run_id"):
            raise SmokeFailure("point response has no provenance run_id")

    check("api:point_forecast", point_check)

    def frames_check() -> None:
        query = urllib.parse.urlencode({"model": primary_model})
        data = client.get_data(f"/api/v1/maps/frames?{query}")
        if int(data.get("frame_count") or 0) < 1:
            raise SmokeFailure("map frames response is empty")

    check("api:map_frames", frames_check)

    if len(expect_models) == 2:
        def compare_check() -> None:
            query = urllib.parse.urlencode({"models": ",".join(expect_models)})
            data = client.get_data(f"/api/v1/models/compare?{query}")
            if data.get("compatible") is not True:
                raise SmokeFailure("model comparison is not compatible")
            if int(data.get("common_frame_valid_time_count") or 0) < 1:
                raise SmokeFailure("model comparison has no common map frames")

        check("api:compare", compare_check)

    print(f"RESULT {len(passed)} passed, {len(failures)} failed")
    return failures


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True, help="Web origin or API origin to check.")
    parser.add_argument("--timeout", type=float, default=30.0, help="Per-request timeout in seconds.")
    parser.add_argument(
        "--wait-seconds",
        type=int,
        default=0,
        help="Seconds to retry the health endpoint while a cold Container App/migration starts.",
    )
    parser.add_argument(
        "--expect-models",
        default="gfs,ecmwf",
        help="Comma-separated model ids expected to be published (default: gfs,ecmwf).",
    )
    parser.add_argument(
        "--allow-stale",
        action="store_true",
        help="Do not fail the health check when published runs are stale.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    models = [m.strip() for m in args.expect_models.split(",") if m.strip()]
    if not models:
        print("--expect-models must contain at least one model id", file=sys.stderr)
        return 2
    failures = run_checks(
        args.base_url,
        timeout=args.timeout,
        wait_seconds=args.wait_seconds,
        expect_models=models,
        allow_stale=args.allow_stale,
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
