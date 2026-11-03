"""Tests replaying real API responses recorded in tests/cassettes/test_recorded/.

Re-record: ``pytest tests/unit/test_recorded.py --record-mode=rewrite``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from trialmap import CTGovClient, NotFoundError, Status, StudyQuery, cli
from trialmap.assets import AssetResolver, ChemblResolver, NciEvsResolver, PubChemResolver
from trialmap.assets.sources import preferred_synonym

pytestmark = pytest.mark.vcr


@pytest.fixture
def chembl() -> Iterator[ChemblResolver]:
    r = ChemblResolver(rate_limit=1000)
    yield r
    r.close()


@pytest.fixture
def pubchem() -> Iterator[PubChemResolver]:
    r = PubChemResolver(rate_limit=1000)
    yield r
    r.close()


@pytest.fixture
def nci() -> Iterator[NciEvsResolver]:
    r = NciEvsResolver(rate_limit=1000)
    yield r
    r.close()


# ---------------------------------------------------------------- resolvers


def test_chembl_resolves_antibody_code(chembl: ChemblResolver) -> None:
    hit = chembl.lookup("10-1074")
    assert hit is not None
    assert (hit.asset_name, hit.source_id, hit.molecule_type) == (
        "zinlirvimab",
        "CHEMBL4297679",
        "Antibody",
    )
    assert hit.max_phase == 2.0
    assert "10-1074" in hit.synonyms


def test_chembl_miss(chembl: ChemblResolver) -> None:
    assert chembl.lookup("ZZZ-NOTADRUG-99") is None


def test_pubchem_resolves_nsc_code(pubchem: PubChemResolver) -> None:
    hit = pubchem.lookup("NSC 740")
    assert hit is not None
    assert (hit.asset_name, hit.source_id) == ("methotrexate", "CID126941")
    assert "Amethopterin" in hit.synonyms


def test_pubchem_404_is_a_miss(pubchem: PubChemResolver) -> None:
    assert pubchem.lookup("zinlirvimab") is None  # antibodies are not in PubChem


def test_nci_exact_match(nci: NciEvsResolver) -> None:
    hit = nci.lookup("Triapine")
    assert hit is not None
    assert (hit.asset_name, hit.source_id) == ("triapine", "C2242")
    assert nci.lookup("NSC 740") is None


def test_default_chain_resolves_other_names() -> None:
    with AssetResolver(
        [ChemblResolver(rate_limit=1000), PubChemResolver(rate_limit=1000)], cache=False
    ) as r:
        # the NIH product code is unknown to both sources; its otherName is not
        match = r.resolve("VRC-HIVMAB060-00-AB", ["VRC01"])
    assert match.asset_name == "vrc-01"
    assert match.resolution is not None
    assert (match.resolution.source, match.resolution.matched_on) == ("chembl", "VRC01")


@pytest.mark.vcr(record_mode="none")
def test_preferred_synonym_prefers_inn() -> None:
    assert preferred_synonym(["ABC-1", "Fooximab [INN]", "Fooximab [USAN]"]) == "Fooximab"
    assert preferred_synonym(["Barinib [USAN]", "BAR-1"]) == "Barinib"
    assert preferred_synonym(["Zinlirvimab", "10-1074"]) == "Zinlirvimab"


# ---------------------------------------------------------------- ClinicalTrials.gov


def test_version(ct: CTGovClient) -> None:
    v = ct.version()
    assert v["apiVersion"].startswith("2.")


def test_get_study(ct: CTGovClient) -> None:
    s = ct.get_study("NCT02256631")
    assert s.lead_sponsor is not None
    assert s.lead_sponsor.name == "National Institute of Allergy and Infectious Diseases (NIAID)"
    assert s.interventions[0].other_names == ("VRC-HIVMAB-060-00-AB", "VRC01 mAb")


def test_get_study_not_found(ct: CTGovClient) -> None:
    with pytest.raises(NotFoundError):
        ct.get_study("NCT99999999")


def test_search_with_ampersand_and_filters(ct: CTGovClient) -> None:
    page = ct.search_studies(
        StudyQuery(query_spons='"Texas A&M University"', fields=["NCTId", "LeadSponsorName"]),
        filter_overall_status=[Status.COMPLETED],
        page_size=3,
        count_total=True,
    )
    assert len(page.studies) == 3
    assert page.total_count is not None
    assert page.total_count > 100
    assert page.next_page_token


def test_iter_studies_paginates(ct: CTGovClient) -> None:
    ids = [
        s.nct_id
        for s in ct.iter_studies(
            query_intr="triapine", fields=["NCTId"], page_size=2, max_studies=5
        )
    ]
    assert len(ids) == 5
    assert len(set(ids)) == 5


def test_iter_studies_ends_on_trailing_empty_page(ct: CTGovClient) -> None:
    # Recorded: "VRC01" matched 22 studies; with pageSize=11 the API returned a token after
    # page 2 and then an empty page without one. All 22 come back and iteration stops cleanly.
    ids = [s.nct_id for s in ct.iter_studies(query_intr="VRC01", fields=["NCTId"], page_size=11)]
    assert len(ids) == len(set(ids)) == 22


def test_stats_endpoints(ct: CTGovClient) -> None:
    (phase,) = ct.field_values("Phase")
    assert phase["type"] == "ENUM"
    assert ct.field_sizes("Condition")[0]["field"].endswith("conditions")
    assert ct.size_stats()["totalStudies"] > 400_000


def test_cli_trials_for_company(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "nci"
    code = cli.main(
        [
            "trials",
            "--companies",
            "National Cancer Institute (NCI)",
            "--max-studies",
            "5",
            "--no-resolve",
            "--format",
            "json",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert (tmp_path / "nci_trials.json").exists()
    assert (tmp_path / "nci_assets.json").exists()
    assert "companies" in capsys.readouterr().err
