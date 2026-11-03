from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
import pytest

from tests.conftest import MockClientFactory, load_json
from tests.unit.test_resolver import Fake
from trialmap import Company, Study, build_pipeline, companies_for_keywords, trials_for_companies
from trialmap.assets import AssetResolver
from trialmap.companies import PIPELINE_FIELDS, TrialSponsor


def mk_study(
    nct: str,
    lead: tuple[str, str],
    *,
    collaborators: Sequence[tuple[str, str]] = (),
    interventions: Sequence[dict[str, Any]] = (),
    phases: Sequence[str] = ("PHASE2",),
    conditions: Sequence[str] = ("Psoriasis",),
) -> dict[str, Any]:
    return {
        "protocolSection": {
            "identificationModule": {"nctId": nct},
            "sponsorCollaboratorsModule": {
                "leadSponsor": {"name": lead[0], "class": lead[1]},
                "collaborators": [{"name": n, "class": c} for n, c in collaborators],
            },
            "designModule": {"phases": list(phases)},
            "conditionsModule": {"conditions": list(conditions)},
            "armsInterventionsModule": {"interventions": list(interventions)},
        }
    }


@pytest.mark.parametrize(
    ("sponsor", "expected"),
    [
        ("Acme Research & Development, LLC", True),
        ("Acme-Bio Ltd.", True),
        ("ACME PHARMA K.K.", True),
        ("Acmes Clinic", False),
        ("Smith & Jones Biotech", False),
        ("", False),
    ],
)
def test_company_matching(sponsor: str, expected: bool) -> None:
    assert Company("Acme").matches(sponsor) is expected


def test_company_aliases_and_exact() -> None:
    sj = Company("Smith & Jones Biotech", aliases=("Example Labs, Inc.",))
    assert sj.matches("Example Labs, Inc.")
    assert sj.spons_query() == '"Smith & Jones Biotech" OR "Example Labs, Inc."'
    exact = Company("Acme Inc.", exact=True)
    assert exact.matches("acme inc")
    assert not exact.matches("Acme Inc. Canada")


def test_company_parse() -> None:
    c = Company.parse("Acme | Acme-Bio |  Acme Pharma K.K. ")
    assert c == Company("Acme", ("Acme-Bio", "Acme Pharma K.K."))
    with pytest.raises(ValueError, match="empty"):
        Company.parse(" | ")


def test_trials_for_companies_filters_sponsors_and_records_roles(
    mock_client: MockClientFactory,
) -> None:
    studies = [
        mk_study("NCT1", ("Acme Research & Development, LLC", "INDUSTRY")),
        mk_study(
            "NCT2",
            ("Example Therapeutics, Inc.", "INDUSTRY"),
            collaborators=[("Acme-Bio", "INDUSTRY")],
        ),
        # token match only: no sponsor is actually Acme
        mk_study("NCT3", ("Acmes Hospital", "OTHER")),
        # both roles for the same company → two rows; duplicate collaborator collapses
        mk_study(
            "NCT4",
            ("Acme Inc.", "INDUSTRY"),
            collaborators=[("Acme-Bio", "INDUSTRY"), ("Acme Pharma", "INDUSTRY")],
        ),
    ]
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": studies}))
    rows = trials_for_companies([Company("Acme", ("Acme-Bio",))], client=client, max_studies=10)
    assert [(r.nct_id, r.role, r.sponsor_name) for r in rows] == [
        ("NCT1", "lead", "Acme Research & Development, LLC"),
        ("NCT2", "collaborator", "Acme-Bio"),
        ("NCT4", "lead", "Acme Inc."),
        ("NCT4", "collaborator", "Acme-Bio"),
    ]
    assert {r.company for r in rows} == {"Acme"}
    params = rec.params()
    assert params["query.spons"] == '"Acme" OR "Acme-Bio"'
    assert params["fields"] == "|".join(PIPELINE_FIELDS)


def test_companies_for_keywords_keeps_industry(mock_client: MockClientFactory) -> None:
    studies = [
        mk_study(
            "NCT1",
            ("Example Pharma", "INDUSTRY"),
            collaborators=[("NIH", "NIH"), ("Acme", "INDUSTRY")],
        ),
        mk_study("NCT2", ("Some University", "OTHER")),
    ]
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": studies}))
    rows = companies_for_keywords('"atopic dermatitis"', field="cond", client=client)
    assert [(r.nct_id, r.company, r.role) for r in rows] == [
        ("NCT1", "Example Pharma", "lead"),
        ("NCT1", "Acme", "collaborator"),
    ]
    assert rec.params()["query.cond"] == '"atopic dermatitis"'
    all_rows = companies_for_keywords("x", client=client, sponsor_classes=None)
    assert len(all_rows) == 4


def _rows(company: str, studies: list[dict[str, Any]]) -> list[TrialSponsor]:
    out = []
    for raw in studies:
        s = Study.from_raw(raw)
        assert s.lead_sponsor is not None
        out.append(TrialSponsor(company, s.lead_sponsor.name, "lead", "INDUSTRY", s))
    return out


def test_build_pipeline_merges_codes_into_assets() -> None:
    rows = _rows("NIAID", load_json("studies_sample.json")[:4])
    resolver = AssetResolver(
        [Fake("fake", {"VRC01": "vrc01", "10-1074": "zinlirvimab", "VRC01LS": "vrc01ls"})],
        cache=False,
    )
    pipeline = build_pipeline(rows, resolver)
    by_asset = {a.asset: a for a in pipeline.for_company("niaid")}
    assert set(by_asset) == {"vrc01", "vrc01ls", "zinlirvimab", "VRC07-523LS"}
    vrc01 = by_asset["vrc01"]
    # "VRC-HIVMAB060-00-AB (VRC01)" resolves through its parenthesised name;
    # "Placebo for VRC01" is not an asset
    assert vrc01.codes == ("VRC01", "VRC-HIVMAB060-00-AB")
    assert vrc01.nct_ids == ("NCT02256631", "NCT02411539", "NCT02664415", "NCT03831945")
    assert vrc01.phases == ("PHASE1", "PHASE2")
    assert vrc01.highest_phase == "PHASE2"
    assert not vrc01.needs_review
    assert (by_asset["zinlirvimab"].n_trials, by_asset["zinlirvimab"].source) == (1, "fake")
    assert by_asset["VRC07-523LS"].needs_review  # unresolved: kept under its cleaned code
    assert pipeline.assets[0].n_trials >= pipeline.assets[-1].n_trials
    row = vrc01.to_row()
    assert row["nct_ids"] == "NCT02256631|NCT02411539|NCT02664415|NCT03831945"


def test_build_pipeline_without_resolver_groups_codes() -> None:
    studies = [
        mk_study(
            "NCT1",
            ("X", "INDUSTRY"),
            interventions=[{"type": "DRUG", "name": "ABC-123 10 mg"}],
            phases=["PHASE1"],
        ),
        mk_study(
            "NCT2",
            ("X", "INDUSTRY"),
            interventions=[{"type": "DRUG", "name": "abc 123"}, {"type": "DEVICE", "name": "Pump"}],
            phases=["PHASE3", "NA"],
        ),
    ]
    pipeline = build_pipeline(_rows("X", studies))
    (asset,) = pipeline.assets
    assert asset.needs_review
    assert asset.codes == ("ABC-123", "abc 123")
    assert asset.nct_ids == ("NCT1", "NCT2")
    assert asset.phases == ("NA", "PHASE1", "PHASE3")
    assert asset.highest_phase == "PHASE3"
    assert [d.code for d in pipeline.drugs] == ["ABC-123", "abc 123"]


def test_pipeline_frame() -> None:
    pytest.importorskip("pandas")
    rows = _rows("NIAID", load_json("studies_sample.json")[:2])
    frame = build_pipeline(rows).to_frame()
    assert list(frame["asset"]) == ["VRC01"]
    assert frame.loc[0, "n_trials"] == 2
