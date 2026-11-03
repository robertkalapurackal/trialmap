"""Opt-in checks against the real APIs: ``pytest -m live --live``.

These catch upstream changes the recorded cassettes cannot: a new API version, a resolver
returning something different, a renamed field.
"""

from __future__ import annotations

import pytest

from trialmap import CTGovClient
from trialmap.assets import AssetResolver

pytestmark = [pytest.mark.live, pytest.mark.block_network(allowed_hosts=[".*"])]


def test_api_version_is_v2() -> None:
    with CTGovClient() as ct:
        assert ct.version()["apiVersion"].startswith("2.")


def test_known_codes_resolve() -> None:
    with AssetResolver(cache=False) as r:
        assert r.resolve("NSC-740").asset_name == "methotrexate"
        assert r.resolve("10-1074").asset_name == "zinlirvimab"


def test_spons_query_with_ampersand() -> None:
    with CTGovClient() as ct:
        assert ct.count_studies(query_spons='"Texas A&M University"') > 100
