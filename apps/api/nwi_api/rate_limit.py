"""In-process fixed-window rate limiting for the public API.

The limiter is intentionally small and dependency-free for a single API
replica (the current integration deployment topology). A multi-replica
deployment should replace the store with a shared backend such as Redis; the
middleware interface and 429 envelope remain the same.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from nwi_core.config import Settings

from .errors import error_body

API_PREFIX = "/api/v1"


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    retry_after_seconds: int


class FixedWindowRateLimiter:
    """Thread-safe fixed-window counter keyed by client identifier."""

    def __init__(
        self,
        requests: int,
        window_seconds: int,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if requests < 1:
            raise ValueError("rate_limit_requests must be at least 1")
        if window_seconds < 1:
            raise ValueError("rate_limit_window_seconds must be at least 1")
        self._requests = int(requests)
        self._window_seconds = int(window_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, int]] = {}
        self._checks = 0

    def check(self, key: str) -> RateLimitDecision:
        now = self._clock()
        with self._lock:
            self._checks += 1
            if self._checks % 256 == 0 or len(self._entries) > 4096:
                cutoff = now - self._window_seconds
                self._entries = {
                    entry_key: entry
                    for entry_key, entry in self._entries.items()
                    if entry[0] > cutoff
                }
            start, count = self._entries.get(key, (now, 0))
            elapsed = now - start
            if elapsed >= self._window_seconds:
                start = now
                count = 0
                elapsed = 0.0
            reset_seconds = max(1, math.ceil(self._window_seconds - elapsed))
            if count >= self._requests:
                return RateLimitDecision(
                    allowed=False,
                    limit=self._requests,
                    remaining=0,
                    reset_seconds=reset_seconds,
                    retry_after_seconds=reset_seconds,
                )
            count += 1
            self._entries[key] = (start, count)
            return RateLimitDecision(
                allowed=True,
                limit=self._requests,
                remaining=self._requests - count,
                reset_seconds=reset_seconds,
                retry_after_seconds=reset_seconds,
            )

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
            self._checks = 0


def client_identifier(request: Request, *, trust_forwarded_for: bool) -> str:
    """Return the rate-limit key for a request.

    When explicitly enabled behind a trusted edge/proxy, use the rightmost
    X-Forwarded-For entry (the value appended by the trusted proxy) so clients
    cannot rotate spoofed left-hand entries to evade limits. Otherwise use the
    socket peer address.
    """
    if trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return parts[-1][:64]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: Any,
        *,
        limiter: FixedWindowRateLimiter,
        settings: Settings,
        api_prefix: str = API_PREFIX,
    ) -> None:
        super().__init__(app)
        self.limiter = limiter
        self.settings = settings
        self.api_prefix = api_prefix.rstrip("/")
        self.health_path = f"{self.api_prefix}/health"

    def _applies(self, request: Request) -> bool:
        if request.method == "OPTIONS":
            return False
        path = request.url.path.rstrip("/") or "/"
        if path == self.health_path:
            return False
        return path == self.api_prefix or path.startswith(f"{self.api_prefix}/")

    async def dispatch(self, request: Request, call_next):  # noqa: ANN001
        if not self._applies(request):
            return await call_next(request)
        key = client_identifier(
            request,
            trust_forwarded_for=self.settings.rate_limit_trust_forwarded_for,
        )
        decision = self.limiter.check(key)
        headers = {
            "X-RateLimit-Limit": str(decision.limit),
            "X-RateLimit-Remaining": str(decision.remaining),
            "X-RateLimit-Reset": str(decision.reset_seconds),
        }
        if not decision.allowed:
            response = JSONResponse(
                status_code=429,
                content=error_body(
                    "rate_limited",
                    "Too many requests. Retry after the indicated interval.",
                    {
                        "limit": decision.limit,
                        "window_seconds": self.settings.rate_limit_window_seconds,
                        "retry_after_seconds": decision.retry_after_seconds,
                    },
                ),
            )
            for name, value in headers.items():
                response.headers[name] = value
            response.headers["Retry-After"] = str(decision.retry_after_seconds)
            return response
        response = await call_next(request)
        for name, value in headers.items():
            response.headers.setdefault(name, value)
        return response


def install_rate_limit(
    app: FastAPI,
    settings: Settings,
    *,
    limiter: FixedWindowRateLimiter | None = None,
    api_prefix: str = API_PREFIX,
) -> FixedWindowRateLimiter | None:
    if not settings.rate_limit_enabled:
        app.state.rate_limiter = None
        return None
    active = limiter or FixedWindowRateLimiter(
        settings.rate_limit_requests,
        settings.rate_limit_window_seconds,
    )
    app.add_middleware(
        RateLimitMiddleware,
        limiter=active,
        settings=settings,
        api_prefix=api_prefix,
    )
    app.state.rate_limiter = active
    return active


__all__ = [
    "API_PREFIX",
    "FixedWindowRateLimiter",
    "RateLimitDecision",
    "RateLimitMiddleware",
    "client_identifier",
    "install_rate_limit",
]
