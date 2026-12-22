"""Opt-in checks against the real APIs: ``pytest -m live --live``.

These catch upstream changes the recorded cassettes cannot: a new API version, a resolver
returning something different, a renamed field.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from trialmap import CTGovClient, trials_for_companies
from trialmap.assets import AssetResolver
from trialmap.regulatory import CompleteResponseLetters, OrangeBook, PurpleBook
from trialmap.rwe import RweCollector
from trialmap.targets import OpenTargetsClient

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


def test_rwe_sources_answer() -> None:
    with RweCollector(cache=False) as rwe:
        profile = rwe.collect("methotrexate")
    assert profile.errors == ()
    approvals = profile.get("fda_approvals")
    assert approvals is not None
    assert approvals.metrics["approved_us"] is True


def test_fda_books_download_and_parse(tmp_path: Path) -> None:
    """FDA has changed the Purple Book's columns and date format before; this catches the
    next change, and a block of automated downloads."""
    ob = OrangeBook.load(tmp_path / "orangebook.zip")
    assert len(ob.products("upadacitinib")) > 0
    assert ob.protection("upadacitinib").substance_patent_expiry is not None
    pb = PurpleBook.load(tmp_path / "purplebook.csv")
    humira = pb.protection("adalimumab")
    assert humira.applications == ("BLA125057",)
    assert humira.n_biosimilars >= 5
    assert pb.protection("dupilumab").first_licensure == "2017-03-28"


def test_open_targets_schema() -> None:
    """Open Targets renamed fields in 2026 (knownDrugs, maximumClinicalTrialPhase); this
    catches the next rename."""
    with OpenTargetsClient() as ot:
        dupilumab = ot.drug("dupilumab")
        assert dupilumab is not None
        assert "IL4R" in dupilumab.target_symbols
        il13 = ot.find_target("IL-13")
        assert il13 is not None
        assert il13.symbol == "IL13"
        assert "LEBRIKIZUMAB" in [d.name for d in ot.target_drugs(il13)]


def test_repurposing_cml() -> None:
    """The December 2026 acceptance case: the targets and drug groups for CML, against the real
    Open Targets, plus the counts the trial and literature lanes rest on. Counts drift, so the
    checks compare drugs with each other instead of pinning numbers."""
    from trialmap.repurposing import repurpose
    from trialmap.rwe import CtgovInterventionalSource, PubMedSource

    cml = "chronic myeloid leukemia"
    with OpenTargetsClient() as ot:
        report = repurpose(cml, client=ot, targets=10, evidence=())
    assert report.disease.id == "MONDO_0011996"
    top5 = [a.target.symbol for a in report.targets[:5]]
    assert "ABL1" in top5
    assert "BCR" in top5
    approved = " ".join(d.drug for d in report.approved)
    for drug in ("IMATINIB", "DASATINIB", "NILOTINIB", "BOSUTINIB", "PONATINIB", "ASCIMINIB"):
        assert drug in approved
    assert sum(d.drug.startswith("IMATINIB") for d in report.approved) == 1  # salts merged
    candidates = [c.drug for c in report.candidates]
    assert "AVAPRITINIB" in candidates  # acts on KIT, no CML indication
    assert "BECAPLERMIN" not in candidates  # a PDGF agonist
    assert report.data_dates["open_targets"]

    with CtgovInterventionalSource(condition=cml) as trials, PubMedSource(condition=cml) as papers:
        imatinib = (trials.fetch("imatinib").metrics["n_studies"],
                    papers.fetch("imatinib").metrics["n_articles"])  # fmt: skip
        avapritinib = (trials.fetch("avapritinib").metrics["n_studies"],
                       papers.fetch("avapritinib").metrics["n_articles"])  # fmt: skip
    assert isinstance(imatinib[0], int)
    assert isinstance(imatinib[1], int)
    assert isinstance(avapritinib[0], int)
    assert isinstance(avapritinib[1], int)
    assert imatinib[0] > 100
    assert imatinib[1] > 1000
    assert avapritinib[0] <= 2
    assert avapritinib[1] < 50


def test_company_legal_form_is_ignored() -> None:
    # registered as "Merus B.V."; the public company is "Merus N.V."
    rows = trials_for_companies(["Merus N.V."], max_studies=50)
    assert rows
    assert all("Merus" in r.sponsor_name for r in rows)


def test_crl_file_downloads_and_parses(tmp_path: Path) -> None:
    crl = CompleteResponseLetters.load(tmp_path / "crl.json.zip")
    assert len(crl) > 400
    leb = crl.for_drug("lebrikizumab")
    assert [x.applications for x in leb] == [("BLA761306",)]
    assert leb[0].letter_date == "2023-09-28"
