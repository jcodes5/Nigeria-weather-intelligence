"""Small, dependency-free HTTP load probe for the NWI API.

By default this starts the deterministic synthetic fixture API (the same
test-only fixture used by the pytest suite and browser E2E tests) in-process on
a loopback port, warms every endpoint, then issues a fixed number of concurrent
requests and reports latency percentiles and error rates.

It is a QA tool for regression comparison on one machine, not a capacity or
production performance claim. Never point it at production without agreement.

Usage::

    python scripts/load_test.py --requests 400 --concurrency 8
    python scripts/load_test.py --base-url http://127.0.0.1:8000 --requests 200

The optional ``--json-out PATH`` writes machine-readable results.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import socket
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Fixture runs: GFS init 2026-12-27T12:00Z, ECMWF init 2026-12-27T06:00Z.
# 2026-12-27T12:00Z is a common 3-hourly frame (GFS lead 0 / ECMWF lead 6).
COMMON_VALID_TIME = "2026-12-27T12:00:00Z"

ENDPOINTS: list[tuple[str, str]] = [
    ("health", "/api/v1/health"),
    ("models", "/api/v1/models"),
    ("locations.search", "/api/v1/locations/search?q=kano&limit=10"),
    ("weather.point", "/api/v1/weather/point?model=gfs&location_id=lagos-ng-la"),
    ("weather.hourly", "/api/v1/weather/hourly?model=gfs&location_id=lagos-ng-la"),
    ("weather.daily", "/api/v1/weather/daily?model=gfs&location_id=lagos-ng-la"),
    ("weather.overview", "/api/v1/weather/overview?model=gfs"),
    ("maps.frames", "/api/v1/maps/frames?model=gfs"),
    ("maps.field", "/api/v1/maps/field?layer=temperature_2m&model=gfs&lead_hours=3"),
    ("models.compare", "/api/v1/models/compare"),
    (
        "models.compare.field",
        "/api/v1/models/compare/field?parameter=temperature_2m&valid_time="
        + urllib.parse.quote(COMMON_VALID_TIME, safe=""),
    ),
    ("geo.states", "/api/v1/geo/states"),
]


@dataclass
class Sample:
    name: str
    latency_ms: float
    status: int | None
    error: str | None = None


@dataclass
class Stats:
    count: int = 0
    errors: int = 0
    latencies: list[float] = field(default_factory=list)

    def add(self, sample: Sample) -> None:
        self.count += 1
        if sample.error or sample.status != 200:
            self.errors += 1
        else:
            self.latencies.append(sample.latency_ms)

    def percentile(self, p: float) -> float | None:
        if not self.latencies:
            return None
        ordered = sorted(self.latencies)
        rank = max(1, math.ceil(p * len(ordered)))
        return ordered[min(rank - 1, len(ordered) - 1)]

    def summary(self) -> dict[str, float | int | None]:
        lat = self.latencies
        return {
            "count": self.count,
            "ok": len(lat),
            "errors": self.errors,
            "mean_ms": round(statistics.fmean(lat), 2) if lat else None,
            "p50_ms": round(self.percentile(0.50), 2) if lat else None,
            "p90_ms": round(self.percentile(0.90), 2) if lat else None,
            "p95_ms": round(self.percentile(0.95), 2) if lat else None,
            "p99_ms": round(self.percentile(0.99), 2) if lat else None,
            "max_ms": round(max(lat), 2) if lat else None,
        }


def fetch(url: str, timeout: float = 20.0) -> tuple[float, int | None, str | None]:
    started = time.perf_counter()
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "User-Agent": "nwi-load-probe/1.0 (local QA)",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            status = response.status
        latency_ms = (time.perf_counter() - started) * 1000.0
        if status != 200:
            return latency_ms, status, f"HTTP {status}"
        return latency_ms, status, None
    except urllib.error.HTTPError as exc:
        latency_ms = (time.perf_counter() - started) * 1000.0
        detail = ""
        try:
            detail = exc.read(300).decode("utf-8", "replace")
        except Exception:
            pass
        return latency_ms, exc.code, f"HTTP {exc.code} {detail}".strip()
    except Exception as exc:  # noqa: BLE001 - report any transport failure
        latency_ms = (time.perf_counter() - started) * 1000.0
        return latency_ms, None, f"{type(exc).__name__}: {exc}"


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class FixtureServer:
    """Runs the synthetic fixture FastAPI app with uvicorn on a daemon thread."""

    def __init__(self) -> None:
        self.port = find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._server = None
        self._thread: threading.Thread | None = None
        self._env = None

    def __enter__(self) -> "FixtureServer":
        import tempfile

        import uvicorn

        from tests.synthetic import build_env

        data_dir = Path(tempfile.mkdtemp(prefix="nwi-load-fixture-"))
        self._env = build_env(data_dir)
        config = uvicorn.Config(
            self._env.app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.time() + 30
        while time.time() < deadline:
            if self._server.started:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("fixture API failed to start within 30 s")
        status, _, err = self._wait_ready()
        if err:
            raise RuntimeError(f"fixture API health check failed: {err}")
        return self

    def _wait_ready(self) -> tuple[float, int | None, str | None]:
        last = (0.0, None, "not attempted")
        for _ in range(50):
            last = fetch(f"{self.base_url}/api/v1/health")
            if last[2] is None:
                return last
            time.sleep(0.1)
        return last

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)
        if self._env is not None:
            try:
                self._env.client.close()
            except Exception:
                pass
            try:
                self._env.db.dispose()
            except Exception:
                pass


def run_probe(
    base_url: str,
    *,
    requests: int,
    concurrency: int,
    warmup: int,
    timeout: float,
) -> dict:
    base = base_url.rstrip("/")
    # Warm-up requests so process caches (parameter config, latest-run lookup)
    # are exercised; this is reported separately and excluded from timings.
    for _ in range(warmup):
        for _, path in ENDPOINTS:
            fetch(base + path, timeout=timeout)

    # Verify every endpoint once before the timed run; fail fast on bad setup.
    preflight_errors = []
    for name, path in ENDPOINTS:
        latency, status, err = fetch(base + path, timeout=timeout)
        if err:
            preflight_errors.append(f"{name} ({path}): {err}")
    if preflight_errors:
        raise RuntimeError("preflight failed:\n  " + "\n  ".join(preflight_errors))

    # Round-robin endpoint selection keeps the payload mix deterministic.
    jobs = [ENDPOINTS[i % len(ENDPOINTS)] for i in range(requests)]
    per_endpoint: dict[str, Stats] = {name: Stats() for name, _ in ENDPOINTS}
    overall = Stats()
    error_samples: list[str] = []
    lock = threading.Lock()

    def one(job: tuple[str, str]) -> None:
        name, path = job
        latency, status, err = fetch(base + path, timeout=timeout)
        sample = Sample(name=name, latency_ms=latency, status=status, error=err)
        with lock:
            per_endpoint[name].add(sample)
            overall.add(sample)
            if err and len(error_samples) < 10:
                error_samples.append(f"{name}: {err}")

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
        list(executor.map(one, jobs))
    wall_seconds = time.perf_counter() - started

    return {
        "base_url": base,
        "requests": requests,
        "concurrency": concurrency,
        "wall_seconds": round(wall_seconds, 3),
        "throughput_rps": round(requests / wall_seconds, 2) if wall_seconds > 0 else None,
        "overall": overall.summary(),
        "per_endpoint": {name: per_endpoint[name].summary() for name, _ in ENDPOINTS},
        "error_samples": error_samples,
    }


def print_report(result: dict) -> None:
    overall = result["overall"]
    print(
        f"NWI API load probe -> {result['base_url']} | requests={result['requests']} "
        f"concurrency={result['concurrency']} wall={result['wall_seconds']}s "
        f"throughput={result['throughput_rps']} req/s"
    )
    print(
        "OVERALL "
        f"ok={overall['ok']} errors={overall['errors']} "
        f"p50={overall['p50_ms']} ms p95={overall['p95_ms']} ms p99={overall['p99_ms']} ms "
        f"max={overall['max_ms']} ms"
    )
    print(f"{'endpoint':<22} {'n':>4} {'err':>4} {'p50 ms':>9} {'p95 ms':>9} {'p99 ms':>9} {'max ms':>9}")
    for name, stats in result["per_endpoint"].items():
        print(
            f"{name:<22} {stats['count']:>4} {stats['errors']:>4} "
            f"{str(stats['p50_ms']):>9} {str(stats['p95_ms']):>9} "
            f"{str(stats['p99_ms']):>9} {str(stats['max_ms']):>9}"
        )
    if result["error_samples"]:
        print("Error samples:")
        for sample in result["error_samples"]:
            print("  -", sample)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NWI API load probe (local QA)")
    parser.add_argument("--base-url", default=None, help="Existing API base URL; omit to use fixture API")
    parser.add_argument("--requests", type=int, default=300)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--warmup", type=int, default=1, help="Warm-up passes over all endpoints")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    if args.requests <= 0 or args.concurrency <= 0:
        parser.error("--requests and --concurrency must be positive")

    if args.base_url:
        result = run_probe(
            args.base_url,
            requests=args.requests,
            concurrency=args.concurrency,
            warmup=args.warmup,
            timeout=args.timeout,
        )
    else:
        with FixtureServer() as server:
            result = run_probe(
                server.base_url,
                requests=args.requests,
                concurrency=args.concurrency,
                warmup=args.warmup,
                timeout=args.timeout,
            )
            result["base_url"] = "synthetic-fixture (in-process uvicorn)"
            print(f"(fixture API ran on {server.base_url})")

    print_report(result)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"JSON written to {args.json_out}")
    return 0 if result["overall"]["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
