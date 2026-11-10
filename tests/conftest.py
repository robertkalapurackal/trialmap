"""Shared fixtures.

* Network is blocked for every test (``--block-network`` in pyproject addopts).
* ``@pytest.mark.vcr`` tests replay recorded cassettes from ``tests/cassettes/``. Re-record with
  ``pytest --record-mode=rewrite tests/unit/test_xxx.py`` (see CONTRIBUTING.md).
* ``@pytest.mark.live`` tests hit the real APIs and only run with ``--live``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from trialmap import CTGovClient
from trialmap._http import RateLimiter

DATA = Path(__file__).parent / "data"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--live", action="store_true", help="run tests that call the real APIs")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--live"):
        return
    skip = pytest.mark.skip(reason="live API test: pass --live to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="module")
def vcr_config() -> dict[str, Any]:
    return {
        "filter_headers": ["user-agent", "cookie", "set-cookie"],
        "filter_query_parameters": ["api_key", "email"],
        "match_on": ["method", "scheme", "host", "path", "query", "body"],
        "decode_compressed_response": True,
    }


@pytest.fixture(autouse=True)
def _no_rate_limit_on_replay(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replayed cassettes need no politeness delay; clients the CLI builds still have one.
    (Recording keeps the limits, so re-recording stays polite to the APIs.)"""
    mode = request.config.getoption("--record-mode", default=None) or "none"
    if request.node.get_closest_marker("vcr") and mode == "none":
        monkeypatch.setattr(RateLimiter, "acquire", lambda self: None)


@pytest.fixture
def ct() -> Iterator[CTGovClient]:
    """Real client (for cassette replay): no rate limit, no retries."""
    with CTGovClient(rate_limit=None, max_retries=0, user_agent="trialmap-tests") as client:
        yield client


def load_json(name: str) -> Any:
    return json.loads((DATA / name).read_text())


Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """An httpx MockTransport that records requests and answers via a handler."""

    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)

    def params(self, i: int = -1) -> dict[str, str]:
        return dict(self.requests[i].url.params)


MockClientFactory = Callable[[Handler], tuple[CTGovClient, Recorder]]


@pytest.fixture
def mock_client() -> Iterator[MockClientFactory]:
    """Factory: ``client, recorder = mock_client(handler)``."""
    clients: list[CTGovClient] = []

    def make(handler: Handler) -> tuple[CTGovClient, Recorder]:
        rec = Recorder(handler)
        client = CTGovClient(transport=rec.transport, rate_limit=None, max_retries=0)
        clients.append(client)
        return client, rec

    yield make
    for c in clients:
        c.close()
