"""Release/security middleware tests: headers, CORS and rate limiting."""

from __future__ import annotations

from fastapi.testclient import TestClient

from nwi_api.main import create_app
from nwi_api.rate_limit import FixedWindowRateLimiter
from tests.synthetic import SyntheticEnv


def _client_with(env: SyntheticEnv, **updates) -> TestClient:  # noqa: ANN001
    settings = env.settings.model_copy(update=updates)
    app = create_app(settings, db=env.db, storage=env.storage)
    return TestClient(app)


def _assert_security_headers(response) -> None:  # noqa: ANN001
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["x-frame-options"] == "DENY"
    assert "geolocation=()" in response.headers["permissions-policy"]
    assert response.headers["strict-transport-security"] == "max-age=31536000"


def test_security_headers_and_restricted_cors(env: SyntheticEnv) -> None:
    client = _client_with(env, api_cors_origins="https://web.example")
    try:
        allowed = client.get("/api/v1/models", headers={"Origin": "https://web.example"})
        assert allowed.status_code == 200
        _assert_security_headers(allowed)
        assert allowed.headers["access-control-allow-origin"] == "https://web.example"

        denied = client.get("/api/v1/models", headers={"Origin": "https://evil.example"})
        assert denied.status_code == 200
        _assert_security_headers(denied)
        assert "access-control-allow-origin" not in denied.headers

        preflight = client.options(
            "/api/v1/models",
            headers={
                "Origin": "https://web.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "https://web.example"
        assert "GET" in preflight.headers["access-control-allow-methods"]
        assert "POST" not in preflight.headers["access-control-allow-methods"]
    finally:
        client.close()


def test_fixed_window_rate_limiter_resets_with_clock() -> None:
    clock = [0.0]
    limiter = FixedWindowRateLimiter(2, 60, clock=lambda: clock[0])
    first = limiter.check("203.0.113.5")
    assert first.allowed and first.remaining == 1 and first.reset_seconds == 60
    second = limiter.check("203.0.113.5")
    assert second.allowed and second.remaining == 0
    denied = limiter.check("203.0.113.5")
    assert not denied.allowed and denied.remaining == 0
    assert denied.retry_after_seconds == 60
    # A different client is unaffected.
    other = limiter.check("203.0.113.6")
    assert other.allowed and other.remaining == 1
    clock[0] = 60.0
    reset = limiter.check("203.0.113.5")
    assert reset.allowed and reset.remaining == 1


def test_rate_limit_envelope_headers_health_exemption_and_cors(env: SyntheticEnv) -> None:
    client = _client_with(
        env,
        rate_limit_enabled=True,
        rate_limit_requests=2,
        rate_limit_window_seconds=60,
        api_cors_origins="https://web.example",
        rate_limit_trust_forwarded_for=False,
    )
    try:
        headers = {"Origin": "https://web.example", "X-Request-ID": "rl-test-1"}
        first = client.get("/api/v1/models", headers=headers)
        second = client.get("/api/v1/models", headers=headers)
        third = client.get("/api/v1/models", headers=headers)
        assert first.status_code == 200 and second.status_code == 200
        assert first.headers["x-ratelimit-limit"] == "2"
        assert first.headers["x-ratelimit-remaining"] == "1"
        assert second.headers["x-ratelimit-remaining"] == "0"
        _assert_security_headers(first)

        assert third.status_code == 429
        body = third.json()
        assert set(body) == {"error", "meta"}
        assert body["error"]["code"] == "rate_limited"
        assert body["error"]["details"]["limit"] == 2
        assert body["error"]["details"]["window_seconds"] == 60
        assert int(third.headers["retry-after"]) >= 1
        assert third.headers["x-ratelimit-remaining"] == "0"
        # Outer request logging + CORS apply to rate-limited responses too.
        assert third.headers["x-request-id"] == "rl-test-1"
        assert third.headers["access-control-allow-origin"] == "https://web.example"
        _assert_security_headers(third)

        # Health, docs and service discovery remain available for monitors.
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/openapi.json").status_code == 200
        assert client.get("/").status_code == 200
        # The limiter key is shared by all paths for the client; health did not consume a slot.
        assert client.get("/api/v1/models").status_code == 429
    finally:
        client.close()


def test_rate_limit_trust_forwarded_for_uses_rightmost_edge_value(env: SyntheticEnv) -> None:
    trusted = _client_with(
        env,
        rate_limit_enabled=True,
        rate_limit_requests=1,
        rate_limit_window_seconds=60,
        rate_limit_trust_forwarded_for=True,
    )
    untrusted = _client_with(
        env,
        rate_limit_enabled=True,
        rate_limit_requests=1,
        rate_limit_window_seconds=60,
        rate_limit_trust_forwarded_for=False,
    )
    try:
        assert (
            trusted.get(
                "/api/v1/models",
                headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.5"},
            ).status_code
            == 200
        )
        # Spoofing a different left-hand entry does not evade the limit for the
        # same trusted rightmost client address.
        assert (
            trusted.get(
                "/api/v1/models",
                headers={"X-Forwarded-For": "198.51.100.2, 203.0.113.5"},
            ).status_code
            == 429
        )
        assert (
            trusted.get(
                "/api/v1/models",
                headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.6"},
            ).status_code
            == 200
        )
        # With trust disabled, forwarded headers are ignored.
        assert (
            untrusted.get(
                "/api/v1/models",
                headers={"X-Forwarded-For": "198.51.100.7"},
            ).status_code
            == 200
        )
        assert (
            untrusted.get(
                "/api/v1/models",
                headers={"X-Forwarded-For": "198.51.100.8"},
            ).status_code
            == 429
        )
    finally:
        trusted.close()
        untrusted.close()


def test_rate_limit_disabled_by_default(env: SyntheticEnv) -> None:
    assert env.settings.rate_limit_enabled is False
    client = _client_with(env)
    try:
        for _ in range(5):
            assert client.get("/api/v1/models").status_code == 200
        assert client.app.state.rate_limiter is None
    finally:
        client.close()
