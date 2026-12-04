"""The one outbound-HTTP chokepoint for the US venues (Kalshi, Coinbase, Bitnomial, OG.com).

Every US-venue request in this package goes through :func:`get_json`, which
issues ``GET`` and nothing else. ``tests/test_readonly_guard.py`` asserts that
this is the only module importing ``httpx`` and that no write verb appears
anywhere in the package. The offshore benchmark goes through the separate
:mod:`perps_worker.offshore_client` chokepoint (``ccxt``).

Values that come from SQL and land in a URL path go through :func:`segment`,
which percent-encodes ``/``, ``?`` and ``#`` so a symbol cannot escape its path
segment into an account or order endpoint.
"""

from __future__ import annotations

import atexit
import random
import threading
import time
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from . import replay

#: Connect and read timeouts for every request.
TIMEOUT = httpx.Timeout(20.0, connect=10.0)

#: Retry policy: the rate limiter (429) and transient 5xx, plus transport errors.
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRY_ATTEMPTS = 4
RETRY_BASE_SECONDS = 0.5
MAX_RETRY_AFTER_SECONDS = 20.0
#: A 429 means "slow down", not "broken": wait longer for it (jittered 0.5, 1, 2, 4, 8, 8 s ~ 24 s in all) so threads
#: that hit the limit together don't retry in lockstep. Kalshi sends no Retry-After.
RATE_LIMIT_ATTEMPTS = 7
MAX_BACKOFF_SECONDS = 8.0

#: Client-side request rate per venue (requests/second, shared by every thread in the process). Kalshi's basic tier
#: allows ~20 reads/s per key/IP; 12 leaves room for other processes (several dashboards can run at once).
RATE_LIMITS: dict[str, float] = {"kalshi": 12.0}

USER_AGENT = "vgi-perps-worker/0.1 (+https://query.farm)"


class VenueHTTPError(RuntimeError):
    """A venue answered with a non-2xx status (after retries) or a non-JSON body."""

    def __init__(self, venue: str, status: int, url: str, body: str) -> None:
        """Build the error; the message carries the status code and a body excerpt."""
        super().__init__(f"{venue} API returned HTTP {status} for {url}: {body[:300]}")
        self.venue = venue
        self.status = status
        self.url = url


def segment(value: str) -> str:
    """Percent-encode one URL path segment so a SQL value cannot leave it.

    ``../../portfolio`` becomes ``..%2F..%2Fportfolio`` and ``X?limit=1``
    becomes ``X%3Flimit%3D1``: the request still names what was asked for, but
    it can no longer resolve to a different endpoint.
    """
    return quote(value, safe="")


def request_key(url: str, params: dict[str, Any] | None) -> str:
    """Build the canonical replay key: method, URL and sorted, non-null query parameters."""
    clean = sorted((k, str(v)) for k, v in (params or {}).items() if v is not None)
    return f"GET {url}?{urlencode(clean)}" if clean else f"GET {url}"


_client: httpx.Client | None = None
_client_lock = threading.Lock()


def _shared_client() -> httpx.Client:
    """Return a process-wide connection pool (one TLS handshake per host, not per page)."""
    global _client
    with _client_lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        return _client


def _close_client() -> None:
    """Close the pool at interpreter exit."""
    global _client
    with _client_lock:
        if _client is not None and not _client.is_closed:
            _client.close()
        _client = None


atexit.register(_close_client)


class _RateLimiter:
    """Token bucket: at most ``rate`` requests/s, bursts of ``rate``; thread-safe, blocks until a slot is free."""

    def __init__(self, rate: float) -> None:
        self.rate = rate
        self.tokens = rate
        self.stamp = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.rate, self.tokens + (now - self.stamp) * self.rate)
                self.stamp = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            time.sleep(wait)


_limiters: dict[str, _RateLimiter] = {}
_limiters_lock = threading.Lock()


def _throttle(venue: str) -> None:
    """Block until ``venue``'s client-side rate limit allows another request (no-op for venues without one)."""
    rate = RATE_LIMITS.get(venue)
    if rate is None:
        return
    with _limiters_lock:
        limiter = _limiters.setdefault(venue, _RateLimiter(rate))
    limiter.acquire()


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    """Seconds to wait before the next attempt, honouring ``Retry-After``; otherwise jittered exponential backoff."""
    if response is not None:
        retry_after = response.headers.get("retry-after", "")
        if retry_after.strip().isdigit():
            return min(float(retry_after), MAX_RETRY_AFTER_SECONDS)
    return float(min(RETRY_BASE_SECONDS * (2**attempt), MAX_BACKOFF_SECONDS) * random.uniform(0.5, 1.5))


def get_json(venue: str, url: str, params: dict[str, Any] | None = None) -> Any:
    """GET ``url`` and return the decoded JSON body.

    Replays a recording when ``PERPS_FIXTURES_DIR`` is set (see
    :mod:`perps_worker.replay`). Live requests retry 429/5xx and transport
    errors with jittered exponential backoff (longer for 429), honouring
    ``Retry-After``, behind a per-venue client-side rate limit (:data:`RATE_LIMITS`).

    Args:
        venue: Venue name, used in error messages.
        url: Absolute URL. Any SQL-derived path part must already be encoded
            with :func:`segment`.
        params: Query parameters; ``None`` values are dropped.

    Returns:
        The decoded JSON body.

    Raises:
        VenueHTTPError: Non-2xx after retries, or a 2xx body that is not JSON.
        httpx.TransportError: Every attempt failed to connect.

    """
    key = request_key(url, params)
    recorded = replay.lookup(key)
    if recorded is not None:
        if recorded.status >= 400:
            raise VenueHTTPError(venue, recorded.status, url, str(recorded.body))
        return recorded.body
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    client = _shared_client()
    response: httpx.Response | None = None
    attempt = 0
    while True:
        _throttle(venue)
        try:
            response = client.get(url, params=clean)
        except httpx.TransportError:
            if attempt >= RETRY_ATTEMPTS - 1:
                raise
            response = None
        else:
            limit = RATE_LIMIT_ATTEMPTS if response.status_code == 429 else RETRY_ATTEMPTS
            if response.status_code not in RETRYABLE_STATUSES or attempt >= limit - 1:
                break
        time.sleep(_retry_delay(response, attempt))
        attempt += 1
    assert response is not None
    if response.status_code >= 400:
        replay.record(key, response.status_code, response.text[:2000])
        raise VenueHTTPError(venue, response.status_code, url, response.text)
    try:
        body = response.json()
    except ValueError as exc:
        raise VenueHTTPError(venue, response.status_code, url, f"non-JSON body: {response.text}") from exc
    replay.record(key, response.status_code, body)
    return body
