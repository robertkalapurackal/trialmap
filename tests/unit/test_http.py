from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime

import httpx
import pytest

from trialmap._http import HttpClient, RateLimiter, parse_retry_after
from trialmap.exceptions import APIError, NotFoundError, RateLimitedError


def make(handler: httpx.MockTransport, **kw: object) -> tuple[HttpClient, list[float]]:
    sleeps: list[float] = []
    client = HttpClient(
        base_url="https://example.test/",
        transport=handler,
        sleep=sleeps.append,
        **kw,  # type: ignore[arg-type]
    )
    return client, sleeps


def sequence(*responses: httpx.Response | Exception) -> httpx.MockTransport:
    it = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        item = next(it)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx.MockTransport(handler)


def test_retries_429_honouring_retry_after() -> None:
    client, sleeps = make(
        sequence(httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={})),
        max_retries=2,
    )
    assert client.get("x").status_code == 200
    assert sleeps == [7.0]


def test_retry_after_capped_by_max_backoff() -> None:
    client, sleeps = make(
        sequence(httpx.Response(503, headers={"Retry-After": "3600"}), httpx.Response(200)),
        max_backoff=5,
    )
    client.get("x")
    assert sleeps == [5.0]


def test_exponential_backoff_on_5xx_then_error() -> None:
    client, sleeps = make(
        sequence(*(httpx.Response(502, text="bad gateway") for _ in range(3))),
        max_retries=2,
        backoff_factor=1.0,
    )
    with pytest.raises(APIError) as info:
        client.get("x")
    assert info.value.status_code == 502
    assert len(sleeps) == 2
    assert 1.0 <= sleeps[0] <= 1.5
    assert 2.0 <= sleeps[1] <= 3.0


def test_persistent_429_raises_rate_limited() -> None:
    client, _ = make(sequence(httpx.Response(429), httpx.Response(429)), max_retries=1)
    with pytest.raises(RateLimitedError):
        client.get("x")


def test_transport_errors_are_retried() -> None:
    client, sleeps = make(
        sequence(httpx.ConnectError("boom"), httpx.Response(200, text="ok")), max_retries=1
    )
    assert client.get("x").text == "ok"
    assert len(sleeps) == 1


def test_transport_error_reraised_after_retries() -> None:
    client, _ = make(sequence(httpx.ReadTimeout("slow")), max_retries=0)
    with pytest.raises(httpx.ReadTimeout):
        client.get("x")


def test_404_raises_not_found_with_server_message() -> None:
    client, sleeps = make(sequence(httpx.Response(404, text="NCT99999999 not found")))
    with pytest.raises(NotFoundError, match="NCT99999999 not found"):
        client.get("x")
    assert sleeps == []  # 4xx is never retried


def test_ok_statuses_return_response() -> None:
    client, _ = make(sequence(httpx.Response(404)))
    assert client.request("GET", "x", ok_statuses=frozenset({404})).status_code == 404


def test_user_agent_header() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["user-agent"])
        return httpx.Response(200)

    client, _ = make(httpx.MockTransport(handler), user_agent="me/1.0 (me@example.org)")
    client.get("x")
    default, _ = make(httpx.MockTransport(handler))
    default.get("x")
    assert seen[0] == "me/1.0 (me@example.org)"
    assert seen[1].startswith("trialmap/")


def test_rate_limiter_spaces_calls() -> None:
    now = [100.0]
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        now[0] += s

    limiter = RateLimiter(5, clock=lambda: now[0], sleep=sleep)
    for _ in range(4):
        limiter.acquire()
    assert sleeps == pytest.approx([0.2, 0.2, 0.2])


def test_rate_limiter_rejects_nonpositive() -> None:
    with pytest.raises(ValueError, match="rate"):
        RateLimiter(0)


def test_parse_retry_after_forms() -> None:
    assert parse_retry_after("12") == 12.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("garbage") is None
    when = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert parse_retry_after(format_datetime(when, usegmt=True), now=when.timestamp() - 30) == 30
