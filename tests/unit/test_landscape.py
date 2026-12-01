from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from tests.conftest import MockClientFactory
from tests.unit.test_companies_pipeline import mk_study
from tests.unit.test_resolver import Fake
from trialmap import Landscape, landscape
from trialmap.assets import AssetResolver
from trialmap.landscape import NO_DRUG
from trialmap.rwe import Evidence, RweCollector, RweProfile


def drug(name: str, *others: str) -> dict[str, Any]:
    return {"type": "DRUG", "name": name, "otherNames": list(others)}


STUDIES = [
    mk_study(
        "NCT1",
        ("Acme Pharma", "INDUSTRY"),
        collaborators=[("Example Bio", "INDUSTRY"), ("Some University", "OTHER")],
        interventions=[drug("ABC-123"), drug("Placebo")],
        phases=["PHASE3"],
        conditions=["Atopic Dermatitis"],
    ),
    mk_study(
        "NCT2",
        ("Acme Pharma", "INDUSTRY"),
        # a second code for the same drug, plus a comparator
        interventions=[drug("ABC 123 300 mg"), drug("NSC 740")],
        phases=["PHASE1", "PHASE2"],
        conditions=["Atopic Dermatitis", "Asthma"],
    ),
    mk_study(
        "NCT3",
        ("Example Bio", "INDUSTRY"),
        interventions=[{"type": "BEHAVIORAL", "name": "Education"}],
        phases=[],
        conditions=["Asthma"],
    ),
    # academic only: dropped by the default industry filter
    mk_study("NCT4", ("Some University", "OTHER"), interventions=[drug("ABC-123")]),
]
for i, s in enumerate(STUDIES):
    s["protocolSection"]["designModule"]["enrollmentInfo"] = {"count": 100 * (i + 1)}
    s["protocolSection"]["statusModule"] = {
        "overallStatus": "RECRUITING",
        "startDateStruct": {"date": f"202{i}-03"},
    }


def resolver() -> AssetResolver:
    return AssetResolver(
        [Fake("fake", {"ABC-123": "abcimab", "ABC 123": "abcimab", "NSC 740": "methotrexate"})],
        cache=False,
    )


@pytest.fixture
def ls(mock_client: MockClientFactory) -> Landscape:
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": STUDIES}))
    result = landscape('"atopic dermatitis"', by="disease", client=client, resolver=resolver())
    assert rec.params()["query.cond"] == '"atopic dermatitis"'
    return result


def test_rows_join_trials_companies_and_drugs(ls: Landscape) -> None:
    got = {(r.nct_id, r.company, r.role, r.drug) for r in ls.rows}
    assert got == {
        ("NCT1", "Acme Pharma", "lead", "abcimab"),
        ("NCT1", "Example Bio", "collaborator", "abcimab"),
        ("NCT2", "Acme Pharma", "lead", "abcimab"),
        ("NCT2", "Acme Pharma", "lead", "methotrexate"),
        ("NCT3", "Example Bio", "lead", ""),  # no drug: kept so the trial still counts
    }
    nct2 = next(r for r in ls.rows if r.nct_id == "NCT2")
    assert nct2.phase == "PHASE1/PHASE2"
    assert nct2.start_year == "2021"
    assert nct2.enrollment == 200
    assert next(r for r in ls.rows if r.nct_id == "NCT3").phase == "(not given)"


def test_summary_counts_distinct(ls: Landscape) -> None:
    assert ls.summary() == {
        "trials": 3,
        "companies": 2,
        "drugs": 2,
        "resolved_drugs": 2,
        "conditions": 2,
    }


def test_pivot_company_by_phase(ls: Landscape) -> None:
    table = ls.pivot("company", "phase")
    assert [d["company"] for d in table] == ["Acme Pharma", "Example Bio"]
    # phase columns in phase order, unknown phase last
    assert list(table[0]) == ["company", "PHASE1/PHASE2", "PHASE3", "(not given)", "total"]
    assert table[0] == {
        "company": "Acme Pharma",
        "PHASE1/PHASE2": 1,
        "PHASE3": 1,
        "(not given)": 0,
        "total": 2,
    }
    assert table[1] == {
        "company": "Example Bio",
        "PHASE1/PHASE2": 0,
        "PHASE3": 1,
        "(not given)": 1,
        "total": 2,
    }


def test_pivot_measures_and_condition_split(ls: Landscape) -> None:
    drugs = {d["drug"]: d["total"] for d in ls.pivot("drug")}
    assert drugs == {"abcimab": 2, "methotrexate": 1, NO_DRUG: 1}
    conditions = {d["condition"]: d["total"] for d in ls.pivot("condition")}
    assert conditions == {"Atopic Dermatitis": 2, "Asthma": 2}
    enrolled = {d["company"]: d["total"] for d in ls.pivot("company", measure="enrollment")}
    assert enrolled == {"Acme Pharma": 100 + 200, "Example Bio": 100 + 300}
    n_drugs = {d["company"]: d["total"] for d in ls.pivot("company", measure="drugs")}
    assert n_drugs == {"Acme Pharma": 2, "Example Bio": 1}
    assert len(ls.pivot("company", top=1)) == 1
    with pytest.raises(ValueError, match="unknown dimension"):
        ls.pivot("colour")
    with pytest.raises(ValueError, match="unknown measure"):
        ls.pivot("company", measure="money")


def test_drug_and_trial_rows(ls: Landscape) -> None:
    drugs = ls.drug_rows()
    assert [(d["drug"], d["n_trials"], d["n_companies"], d["highest_phase"]) for d in drugs] == [
        ("abcimab", 2, 2, "PHASE3"),
        ("methotrexate", 1, 1, "PHASE2"),
    ]
    trials = {t["nct_id"]: t for t in ls.trial_rows()}
    assert trials["NCT1"]["lead"] == "Acme Pharma"
    assert trials["NCT1"]["collaborators"] == "Example Bio"
    assert trials["NCT2"]["drugs"] == "abcimab|methotrexate"


def test_without_resolver_keeps_codes(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(lambda r: httpx.Response(200, json={"studies": STUDIES[:2]}))
    ls = landscape("dermatitis", client=client)
    assert {r.drug for r in ls.rows} == {"ABC-123", "NSC 740"}
    assert not any(r.resolved for r in ls.rows)


def test_all_sponsors_and_company_search(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": STUDIES}))
    everyone = landscape("x", client=client, sponsor_classes=None)
    assert "Some University" in {r.company for r in everyone.rows}
    assert rec.params()["query.term"] == "x"

    acme = landscape("Acme | Acme Pharma", by="company", client=client)
    assert rec.params()["query.spons"] == '"Acme" OR "Acme Pharma"'
    assert {r.company for r in acme.rows} == {"Acme"}
    assert {r.nct_id for r in acme.rows} == {"NCT1", "NCT2"}


class FakeCollector:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def collect(self, drug: str) -> RweProfile:
        self.asked.append(drug)
        ev = Evidence("fda_approvals", drug, {"approved_us": drug == "methotrexate"})
        return RweProfile(drug, (ev,))


def test_evidence_for_top_drugs(mock_client: MockClientFactory, tmp_path: Path) -> None:
    client, _ = mock_client(lambda r: httpx.Response(200, json={"studies": STUDIES}))
    collector = FakeCollector()
    ls = landscape(
        "dermatitis",
        client=client,
        resolver=resolver(),
        collector=cast("RweCollector", collector),
        rwe_top=1,
    )
    assert collector.asked == ["abcimab"]  # most trials first, only the top 1
    assert ls.summary()["fda_approved"] == 0

    both = landscape(
        "dermatitis", client=client, resolver=resolver(), collector=cast("RweCollector", collector)
    )
    assert both.summary()["fda_approved"] == 1
    rows = both.to_rows()
    mtx = next(r for r in rows if r["drug"] == "methotrexate")
    assert mtx["fda_approvals_approved_us"] is True
    assert "fda_approvals_approved_us" in both.drug_rows()[0]

    out = both.to_csv(tmp_path / "cube.csv")
    with out.open(encoding="utf-8") as fh:
        read = list(csv.DictReader(fh))
    assert len(read) == len(both.rows)
    assert read[0]["conditions"] == "Atopic Dermatitis"


def test_frame(ls: Landscape) -> None:
    pytest.importorskip("pandas")
    frame = ls.to_frame()
    assert len(frame) == len(ls.rows)
    assert {"nct_id", "company", "drug", "phase"} <= set(frame.columns)


@pytest.mark.parametrize(
    ("query", "by", "message"),
    [("", "keyword", "query is empty"), ("x", "protein", "unknown search type")],
)
def test_bad_input(query: str, by: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        landscape(query, by=by)


def test_cli_landscape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from trialmap import CTGovClient, cli

    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"studies": STUDIES}))
    monkeypatch.setattr(
        cli,
        "CTGovClient",
        lambda **kw: CTGovClient(transport=transport, rate_limit=None, max_retries=0),
    )
    out = tmp_path / "ad"
    code = cli.main(
        [
            "landscape",
            '"atopic dermatitis"',
            "--by",
            "disease",
            "--no-resolve",
            "--pivot",
            "company,phase",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    for part in ("landscape", "drugs", "trials", "pivot"):
        assert (tmp_path / f"ad_{part}.csv").exists()
    captured = capsys.readouterr()
    assert "trials: 3" in captured.err
    lines = captured.out.splitlines()
    assert lines[0].split() == ["company", "PHASE1/PHASE2", "PHASE3", "(not", "given)", "total"]
    assert lines[2].split()[:2] == ["Acme", "Pharma"]

    with pytest.raises(SystemExit, match="--pivot takes"):
        cli.main(["landscape", "x", "--no-resolve", "--pivot", "colour"])
    with pytest.raises(SystemExit, match="--rwe needs drug names"):
        cli.main(["landscape", "x", "--no-resolve", "--rwe"])
