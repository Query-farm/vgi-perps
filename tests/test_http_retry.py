"""http.get_json: longer jittered retries for HTTP 429 and the per-venue client-side rate limit (no network)."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from perps_worker import http, replay

Venue = tuple[list[int], list[float]]


@pytest.fixture
def venue(monkeypatch: pytest.MonkeyPatch) -> Venue:
    """Route the shared client through a MockTransport; responses come from the test's `script` list."""
    script: list[int] = []
    calls: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(time.monotonic())
        status = script.pop(0) if script else 200
        return httpx.Response(status, json={"ok": status == 200})

    monkeypatch.setattr(http, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(http, "_retry_delay", lambda response, attempt: 0.0)
    monkeypatch.setattr(http, "_limiters", {})
    monkeypatch.setattr(replay, "lookup", lambda key: None)  # the suite runs in replay mode; these tests go "live"

    def no_record(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(replay, "record", no_record)
    return script, calls


def test_429_retries_past_the_generic_limit(venue: Venue) -> None:
    script, calls = venue
    script.extend([429] * 5)  # more than RETRY_ATTEMPTS (4), fewer than RATE_LIMIT_ATTEMPTS (7)
    assert http.get_json("testvenue", "https://example.test/x") == {"ok": True}
    assert len(calls) == 6


def test_429_gives_up_after_rate_limit_attempts(venue: Venue) -> None:
    script, calls = venue
    script.extend([429] * 10)
    with pytest.raises(http.VenueHTTPError, match="429"):
        http.get_json("testvenue", "https://example.test/x")
    assert len(calls) == http.RATE_LIMIT_ATTEMPTS


def test_5xx_keeps_the_short_retry_budget(venue: Venue) -> None:
    script, calls = venue
    script.extend([503] * 10)
    with pytest.raises(http.VenueHTTPError, match="503"):
        http.get_json("testvenue", "https://example.test/x")
    assert len(calls) == http.RETRY_ATTEMPTS


def test_rate_limiter_spaces_requests(venue: Venue, monkeypatch: pytest.MonkeyPatch) -> None:
    _, calls = venue
    monkeypatch.setitem(http.RATE_LIMITS, "testvenue", 20.0)
    for _ in range(30):  # a burst of 20, then ~20/s
        http.get_json("testvenue", "https://example.test/x")
    assert calls[-1] - calls[0] >= 0.45


def test_backoff_is_jittered_and_capped() -> None:
    delays = {round(http._retry_delay(None, 10), 3) for _ in range(20)}
    assert len(delays) > 1 and max(delays) <= http.MAX_BACKOFF_SECONDS * 1.5
