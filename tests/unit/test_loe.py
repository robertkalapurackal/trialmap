"""Loss-of-exclusivity report and Landscape.add_evidence, on a hand-built landscape whose
drugs are looked up in the cut-down FDA books from test_regulatory."""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_regulatory import EXCLUSIVITY, PATENTS, PB_NEW, PB_OLD, PRODUCTS
from trialmap import cli
from trialmap.landscape import Landscape, LandscapeRow
from trialmap.loe import loe_report
from trialmap.regulatory import OrangeBook, PurpleBook
from trialmap.rwe import Evidence, FdaExclusivitySource, RweCollector

TODAY = dt.date(2026, 12, 4)  # window of 3 years ends 2029-12-04


def row(
    nct: str,
    drug: str,
    *,
    company: str = "Acme",
    role: str = "lead",
    phase: str = "PHASE3",
    status: str = "RECRUITING",
    resolved: bool = True,
    start: str = "2025",
) -> LandscapeRow:
    return LandscapeRow(
        nct_id=nct,
        company=company,
        sponsor_name=company,
        role=role,
        sponsor_class="INDUSTRY",
        drug=drug,
        drug_key=drug.casefold(),
        resolved=resolved,
        source="chembl" if resolved else "unresolved",
        molecule_type=None,
        phase=phase,
        status=status,
        study_type="INTERVENTIONAL",
        start_year=start,
        enrollment=100,
        conditions=("Atopic Dermatitis",),
        title=f"Trial of {drug}",
        url=f"https://clinicaltrials.gov/study/{nct}",
    )


ROWS = (
    row("NCT1", "upadacitinib", company="AbbVie"),
    row("NCT2", "dupilumab", company="Regeneron"),
    row("NCT2", "dupilumab", company="Sanofi", role="collaborator"),
    row("NCT3", "dupilumab", company="Sanofi", phase="PHASE4", status="COMPLETED"),
    row("NCT4", "crisaborole", company="Pfizer", phase="PHASE2"),
    row("NCT5", "adalimumab", company="AbbVie"),
    row("NCT6", "rocatinlimab", company="Amgen"),
    row("NCT7", "rocatinlimab", company="Amgen", status="ACTIVE_NOT_RECRUITING", start="2024"),
    row(
        "NCT8",
        "rocatinlimab",
        company="Kyowa Kirin",
        phase="PHASE2/PHASE3",
        status="COMPLETED",
        start="2023",
    ),
    row("NCT9", "ABC-123", company="Smallco", resolved=False),
    row("NCT10", "earlydrug", company="Smallco", phase="PHASE2"),
    row("NCT11", "stopdrug", company="Smallco", status="TERMINATED"),
    row("NCT12", "", company="Acme", phase="NA", status="COMPLETED"),
)


@pytest.fixture
def source() -> FdaExclusivitySource:
    ob = OrangeBook.from_texts(PRODUCTS, PATENTS, EXCLUSIVITY, data_date="2026-11-13")
    pb = PurpleBook.from_text(PB_OLD + PB_NEW.split("\n", 1)[1])  # both layouts, one file
    return FdaExclusivitySource(orange_book=ob, purple_book=pb, today=TODAY)


@pytest.fixture
def ls(source: FdaExclusivitySource) -> Landscape:
    base = Landscape(query='"atopic dermatitis"', by="disease", rows=ROWS)
    with RweCollector([source], cache=False) as collector:
        return base.add_evidence(collector)


class Counting:
    """An evidence source that records what it was asked for."""

    def __init__(self, name: str = "fake", fail: bool = False) -> None:
        self.name = name
        self.fail = fail
        self.asked: list[str] = []

    def fetch(self, drug: str) -> Evidence:
        from trialmap.exceptions import EvidenceError

        self.asked.append(drug)
        if self.fail:
            raise EvidenceError("down")
        return Evidence(self.name, drug, {"n": len(self.asked)})


# ---------------------------------------------------------------- add_evidence


def test_add_evidence_all_resolved_drugs_by_trials(ls: Landscape) -> None:
    assert set(ls.evidence) == {
        "upadacitinib",
        "dupilumab",
        "crisaborole",
        "adalimumab",
        "rocatinlimab",
        "earlydrug",
        "stopdrug",
    }  # no unresolved code, no empty drug
    profile = ls.evidence["dupilumab"]
    fda = profile.get("fda_exclusivity")
    assert fda is not None
    assert fda.metrics["core_expiry"] == "2029-03-28"


def test_add_evidence_top_merges_and_keeps_earlier_sources() -> None:
    base = Landscape(query="q", by="disease", rows=ROWS)
    first = Counting("a")
    with RweCollector([first], cache=False) as c:
        ls = base.add_evidence(c, top=2)
    assert first.asked == ["rocatinlimab", "dupilumab"]  # most trials first
    second = Counting("b")
    with RweCollector([second], cache=False) as c:
        ls = ls.add_evidence(c, top=1)
    sources = [e.source for e in ls.evidence["rocatinlimab"].evidence]
    assert sources == ["a", "b"]
    assert [e.source for e in ls.evidence["dupilumab"].evidence] == ["a"]
    assert base.evidence == {}  # the original is unchanged


def test_add_evidence_errors_are_replaced_by_later_success() -> None:
    base = Landscape(query="q", by="disease", rows=ROWS)
    with RweCollector([Counting("a", fail=True)], cache=False) as c:
        ls = base.add_evidence(c, top=1)
    assert ls.evidence["rocatinlimab"].errors == ("a",)
    with RweCollector([Counting("a")], cache=False) as c:
        ls = ls.add_evidence(c, top=1)
    assert ls.evidence["rocatinlimab"].errors == ()
    with RweCollector([Counting("z")], cache=False) as c:
        ls = ls.add_evidence(c, include_unresolved=True)
    assert "abc-123" in ls.evidence


# ---------------------------------------------------------------- report


def test_loe_groups_approved_drugs(ls: Landscape) -> None:
    report = loe_report(ls, 3, today=TODAY)
    assert report.cutoff == "2029-12-04"
    groups = {d.drug: d.group for d in report.drugs}
    assert groups == {
        "dupilumab": "expiring",  # 12-year exclusivity 2029-03-28
        "crisaborole": "already_open",  # generics marketed
        "adalimumab": "already_open",  # biosimilars licensed
        "upadacitinib": "protected",  # substance patent 2036
    }
    assert [d.drug for d in report.drugs][:1] == ["dupilumab"]
    dupi = report.expiring[0]
    assert dupi.date == "2029-03-28"
    assert dupi.years_left == 2.3
    assert dupi.protected_until == "2031-01-25"
    assert dupi.companies == "Regeneron|Sanofi"  # leads first
    assert dupi.n_trials == 2
    assert dupi.highest_phase == "PHASE4"
    assert report.summary() == {
        "expiring": 1, "already_open": 2, "protected": 1, "no_date": 0,
        "challengers": 2, "not_checked": 0,
    }  # fmt: skip


def test_loe_basis_protected_until(ls: Landscape) -> None:
    report = ls.loe_report(3, basis="protected_until", today=TODAY)
    assert report.expiring == ()  # dupilumab's orphan exclusivity runs to 2031
    assert {d.drug: d.date for d in report.drugs}["dupilumab"] == "2031-01-25"
    wider = ls.loe_report(5, basis="protected_until", today=TODAY)
    assert [d.drug for d in wider.expiring] == ["dupilumab"]
    with pytest.raises(ValueError, match="basis"):
        loe_report(ls, basis="soon")  # type: ignore[arg-type]


def test_loe_challengers(ls: Landscape) -> None:
    report = loe_report(ls, today=TODAY)
    assert [c.drug for c in report.challengers] == ["rocatinlimab", "ABC-123"]
    roca = report.challengers[0]
    assert roca.n_phase3_trials == 3  # a PHASE2/PHASE3 trial counts
    assert roca.statuses == "RECRUITING 1; ACTIVE_NOT_RECRUITING 1; COMPLETED 1"
    assert roca.latest_start_year == "2025"
    assert roca.companies == "Amgen|Kyowa Kirin"
    assert roca.checked
    code = report.challengers[1]
    assert not code.resolved
    assert not code.checked  # research codes are never looked up
    # earlydrug: phase 2 only; stopdrug: terminated; approved drugs are not challengers.
    only_recruiting = loe_report(ls, statuses=["RECRUITING"], today=TODAY)
    assert [c.n_phase3_trials for c in only_recruiting.challengers] == [1, 1]
    any_status = loe_report(ls, statuses=None, today=TODAY)
    assert "stopdrug" in [c.drug for c in any_status.challengers]


def test_loe_needs_patent_evidence(source: FdaExclusivitySource) -> None:
    bare = Landscape(query="q", by="disease", rows=ROWS)
    with pytest.raises(ValueError, match="add_evidence"):
        loe_report(bare)
    with RweCollector([source], cache=False) as c:
        partial = bare.add_evidence(c, top=1)
    report = loe_report(partial, today=TODAY)
    assert "dupilumab" in report.not_checked
    assert "dupilumab" not in [c.drug for c in report.challengers]  # unknown, not a challenger


def test_loe_outputs(ls: Landscape, tmp_path: Path) -> None:
    report = loe_report(ls, today=TODAY)
    drugs_path, challengers_path = report.to_csv(tmp_path / "ad")
    with drugs_path.open(encoding="utf-8") as fh:
        drugs = list(csv.DictReader(fh))
    assert drugs[0]["drug"] == "dupilumab"
    assert drugs[0]["group"] == "expiring"
    with challengers_path.open(encoding="utf-8") as fh:
        assert next(csv.DictReader(fh))["drug"] == "rocatinlimab"
    pytest.importorskip("pandas")
    frame_drugs, frame_challengers = report.to_frames()
    assert list(frame_drugs["drug"]) == [d.drug for d in report.drugs]
    assert len(frame_challengers) == 2


# ---------------------------------------------------------------- CLI


def test_cli_landscape_loe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    source: FdaExclusivitySource,
) -> None:
    class NoResolver:
        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "make_resolver", lambda args: NoResolver())
    monkeypatch.setattr(
        cli, "landscape", lambda *a, **kw: Landscape(query="ad", by="disease", rows=ROWS)
    )
    monkeypatch.setattr(OrangeBook, "load", classmethod(lambda cls, **kw: source.orange_book))
    monkeypatch.setattr(PurpleBook, "load", classmethod(lambda cls, **kw: source.purple_book))
    out = tmp_path / "ad"
    code = cli.main(["landscape", '"atopic dermatitis"', "--by", "disease",
                     "--loe-within", "3", "--out", str(out)])  # fmt: skip
    assert code == 0
    for part in ("landscape", "drugs", "trials", "loe_drugs", "loe_challengers"):
        assert (tmp_path / f"ad_{part}.csv").exists()
    printed = capsys.readouterr().out
    assert "Losing protection by" in printed  # the CLI uses the real date: no fixed drugs
    assert "Phase 3 challengers, not approved in the US (2)" in printed
    assert "rocatinlimab" in printed
    with (tmp_path / "ad_landscape.csv").open(encoding="utf-8") as fh:
        first: dict[str, Any] = next(csv.DictReader(fh))
    assert "fda_exclusivity_protected_until" in first  # --loe-within implies --patents


def test_cli_landscape_patents_need_resolution() -> None:
    with pytest.raises(SystemExit, match="need drug names"):
        cli.main(["landscape", "x", "--no-resolve", "--loe-within", "3"])


def test_summary_counts_approvals_from_patent_evidence(ls: Landscape) -> None:
    assert ls.summary()["fda_approved"] == 4  # in the Orange or Purple Book
    bare = Landscape(query="q", by="disease", rows=ROWS)
    assert "fda_approved" not in bare.summary()
    with RweCollector([Counting("other")], cache=False) as c:
        assert "fda_approved" not in bare.add_evidence(c).summary()


def test_unresolved_brand_of_approved_drug_is_not_a_challenger(
    source: FdaExclusivitySource,
) -> None:
    rows = (*ROWS, row("NCT13", "RINVOQ", company="AbbVie", resolved=False))
    base = Landscape(query="q", by="disease", rows=rows)
    with RweCollector([source], cache=False) as c:
        resolved_only = base.add_evidence(c)
        everything = base.add_evidence(c, include_unresolved=True)
    assert "RINVOQ" in [ch.drug for ch in loe_report(resolved_only, today=TODAY).challengers]
    report = loe_report(everything, today=TODAY)
    assert "RINVOQ" not in [ch.drug for ch in report.challengers]
    assert "RINVOQ" in [d.drug for d in report.drugs]
    code = next(ch for ch in report.challengers if ch.drug == "ABC-123")
    assert code.checked  # looked up, and not in either book
