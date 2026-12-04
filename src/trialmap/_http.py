# SPDX-License-Identifier: Apache-2.0
"""Shared HTTP plumbing: an httpx client with timeouts, retries, backoff and rate limiting."""

from __future__ import annotations

import email.utils
import logging
import random
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import httpx

from .exceptions import APIError, NotFoundError, RateLimitedError

if TYPE_CHECKING:
    from types import TracebackType

    from typing_extensions import Self

log = logging.getLogger("trialmap.http")

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRY_EXCEPTIONS = (httpx.TransportError,)  # connect/read/write timeouts, connection resets...


def default_user_agent() -> str:
    from . import __version__

    return f"trialmap/{__version__} (+https://pypi.org/project/trialmap/) httpx/{httpx.__version__}"


class RateLimiter:
    """Minimum-interval limiter: at most ``rate`` acquisitions per second. Thread-safe."""

    def __init__(
        self,
        rate: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.interval = 1.0 / rate
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            wait = self._next - now
            self._next = max(now, self._next) + self.interval
        if wait > 0:
            self._sleep(wait)


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    """Seconds to wait from a ``Retry-After`` header (delta-seconds or HTTP-date)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    current = now if now is not None else datetime.now(timezone.utc).timestamp()
    return max(0.0, when.timestamp() - current)


class HttpClient:
    """Thin wrapper around :class:`httpx.Client` used by the API client and every resolver.

    Only idempotent requests are retried (GET, plus read-only POST lookups: PubChem, and
    GraphQL queries to Open Targets).

    Args:
        base_url: prefix for relative paths.
        timeout: seconds, applied to connect/read/write/pool.
        max_retries: retries after the first attempt, on 429/5xx and transport errors.
        backoff_factor: delay = backoff_factor * 2**attempt (+ jitter), capped at ``max_backoff``.
            A server ``Retry-After`` header takes precedence.
        max_backoff: cap for a single wait, in seconds.
        rate_limit: max requests per second for this client, or ``None`` for no limit.
        user_agent: ``User-Agent`` header (optional; a trialmap default is sent otherwise).
        transport: custom httpx transport (tests use :class:`httpx.MockTransport`).
        sleep: injectable sleep, for tests.
    """

    def __init__(
        self,
        *,
        base_url: str = "",
        timeout: float = 30.0,
        max_retries: int = 4,
        backoff_factor: float = 1.0,
        max_backoff: float = 60.0,
        rate_limit: float | None = None,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.max_backoff = max_backoff
        self._sleep = sleep
        self.limiter = RateLimiter(rate_limit, sleep=sleep) if rate_limit else None
        self._client = httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(timeout),
            headers={"User-Agent": user_agent or default_user_agent()},
            follow_redirects=True,  # /studies/{nctId} answers 301 for alias NCT IDs
            transport=transport,
        )

    # ------------------------------------------------------------------ lifecycle

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ requests

    def _delay(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            retry_after = parse_retry_after(response.headers.get("Retry-After"))
            if retry_after is not None:
                return min(retry_after, self.max_backoff)
        base = self.backoff_factor * (2**attempt)
        return float(min(self.max_backoff, base + random.uniform(0, base / 2)))

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        data: Mapping[str, str] | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
        ok_statuses: frozenset[int] = frozenset(),
    ) -> httpx.Response:
        """Send a request, retrying transient failures.

        Returns the response for 2xx and for any status in ``ok_statuses`` (e.g. a resolver
        treating 404 as "not found"); raises :class:`APIError` otherwise.
        """
        attempt = 0
        while True:
            if self.limiter:
                self.limiter.acquire()
            response: httpx.Response | None = None
            try:
                response = self._client.request(
                    method, url, params=params, data=data, json=json, headers=headers
                )
            except RETRY_EXCEPTIONS as exc:
                if attempt >= self.max_retries:
                    raise
                log.warning("%s %s failed (%s); retrying", method, url, exc)
            else:
                if response.status_code not in RETRY_STATUSES or attempt >= self.max_retries:
                    break
                log.warning(
                    "%s %s -> HTTP %s; retrying", method, response.url, response.status_code
                )
            self._sleep(self._delay(attempt, response))
            attempt += 1

        if response.is_success or response.status_code in ok_statuses:
            return response
        raise _error_for(response)

    def get(
        self, url: str, *, params: Mapping[str, str] | None = None, **kw: Any
    ) -> httpx.Response:
        return self.request("GET", url, params=params, **kw)


def _error_for(response: httpx.Response) -> APIError:
    try:
        message = response.text.strip()
    except (httpx.ResponseNotRead, UnicodeDecodeError):  # pragma: no cover - defensive
        message = ""
    url = str(response.request.url)
    code = response.status_code
    if code == 404:
        return NotFoundError(code, message, url)
    if code == 429:
        return RateLimitedError(code, message, url)
    return APIError(code, message, url)
