"""RWE sources replaying real API responses recorded in tests/unit/cassettes/test_rwe_recorded/.

Re-record: ``pytest tests/unit/test_rwe_recorded.py --record-mode=rewrite``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trialmap import CTGovClient, cli
from trialmap.rwe import (
    CtgovObservationalSource,
    FdaAdverseEventsSource,
    FdaApprovalsSource,
    PubMedSource,
)

pytestmark = pytest.mark.vcr


def test_fda_approvals_for_an_approved_antibody() -> None:
    with FdaApprovalsSource(rate_limit=1000) as src:
        e = src.fetch("bevacizumab")
    m = e.metrics
    assert m["approved_us"] is True
    assert m["n_bla"] == m["n_applications"] == 7  # originator + biosimilars
    assert m["first_approval"] == "2004-02-26"
    assert m["marketed"] is True
    assert e.items[0]["application"] == "BLA125085"  # the original approval comes first


def test_fda_approvals_for_an_unapproved_antibody() -> None:
    with FdaApprovalsSource(rate_limit=1000) as src:
        m = src.fetch("zinlirvimab").metrics
    assert (m["approved_us"], m["n_applications"], m["n_labels"]) == (False, 0, 0)


def test_fda_adverse_events() -> None:
    with FdaAdverseEventsSource(rate_limit=1000, top=5) as src:
        e = src.fetch("methotrexate")
    m = e.metrics
    assert isinstance(m["n_reports"], int)
    assert isinstance(m["n_serious"], int)
    assert isinstance(m["n_deaths"], int)
    assert m["n_reports"] > m["n_serious"] > m["n_deaths"] > 0
    assert len(e.items) == 5
    assert e.data_updated


def test_pubmed_counts() -> None:
    with PubMedSource(rate_limit=1000) as src:
        e = src.fetch("methotrexate")
    n_articles, n_rwe = e.metrics["n_articles"], e.metrics["n_rwe"]
    assert isinstance(n_articles, int)
    assert isinstance(n_rwe, int)
    assert n_articles > n_rwe > 0
    assert all(str(i["pmid"]).isdigit() for i in e.items)


def test_ctgov_observational(ct: CTGovClient) -> None:
    e = CtgovObservationalSource(client=ct).fetch("methotrexate")
    n_studies, n_registries = e.metrics["n_studies"], e.metrics["n_registries"]
    assert isinstance(n_studies, int)
    assert isinstance(n_registries, int)
    assert n_studies > n_registries > 0
    assert e.items
    assert str(e.items[0]["nct_id"]).startswith("NCT")


def test_cli_rwe_json(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["rwe", "triapine", "--rwe-sources", "fda,pubmed", "--no-cache", "--json"])
    assert code == 0
    (profile,) = json.loads(capsys.readouterr().out)
    assert profile["drug"] == "triapine"
    assert [e["source"] for e in profile["evidence"]] == ["fda_approvals", "pubmed"]
    assert profile["evidence"][0]["metrics"]["approved_us"] is False


def test_cli_trials_with_rwe(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "nci"
    code = cli.main(
        [
            "trials",
            "--companies",
            "National Cancer Institute (NCI)",
            "--max-studies",
            "3",
            "--rwe",
            "--rwe-sources",
            "fda",
            "--no-cache",
            "--format",
            "json",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    rows = json.loads((tmp_path / "nci_rwe.json").read_text())
    assert rows
    assert all(r["resolved"] for r in rows)
    assert {"company", "asset", "highest_phase", "fda_approvals_approved_us"} <= set(rows[0])
    assert "assets with RWE" in capsys.readouterr().err


@pytest.mark.vcr(record_mode="none")
def test_cli_rwe_refuses_no_resolve() -> None:
    with pytest.raises(SystemExit, match="--no-resolve"):
        cli.main(["trials", "--companies", "X", "--rwe", "--no-resolve"])
