"""HTTP client with bounded retries, exponential backoff and clear errors."""

from __future__ import annotations

import time
from typing import Any

import requests

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


class ProviderError(RuntimeError):
    """Raised when a weather data provider request cannot be completed."""


class HttpClient:
    def __init__(self, *, timeout: float = 60.0, max_retries: int = 3, backoff_seconds: float = 2.0):
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.backoff_seconds = backoff_seconds
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "NWI/0.1 (Nigeria Weather Intelligence; open-data client)"})

    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        allow_404: bool = False,
        timeout: float | None = None,
    ) -> requests.Response | None:
        last_error: str = "unknown error"
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.get(
                    url, params=params, headers=headers, timeout=timeout or self.timeout
                )
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    time.sleep(self.backoff_seconds * (2 ** (attempt - 1)))
                    continue
                raise ProviderError(f"GET {url} failed after {attempt} attempts: {last_error}") from exc

            # Some providers (NOMADS) return 403 for directories of cycles that
            # have not been created yet; treat both 403 and 404 as "absent"
            # only when the caller explicitly opts in via allow_404.
            if allow_404 and response.status_code in (403, 404):
                return None
            if response.status_code in RETRYABLE_STATUS:
                last_error = f"HTTP {response.status_code}"
                if attempt < self.max_retries:
                    time.sleep(self.backoff_seconds * (2 ** (attempt - 1)))
                    continue
                raise ProviderError(f"GET {url} failed after {attempt} attempts: {last_error}")
            if response.status_code >= 400:
                raise ProviderError(f"GET {url} returned HTTP {response.status_code}")
            return response
        raise ProviderError(f"GET {url} failed: {last_error}")  # pragma: no cover

    def close(self) -> None:
        self.session.close()
