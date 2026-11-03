from __future__ import annotations

import pytest

from tests.conftest import load_json
from trialmap import Study, study_rows, to_frame


def _studies() -> list[Study]:
    return [Study.from_raw(s) for s in load_json("studies_sample.json")]


def test_one_row_per_study_with_joined_lists() -> None:
    rows = study_rows(_studies())
    assert len(rows) == len(_studies())
    row = next(r for r in rows if r["nct_id"] == "NCT00081276")
    assert row["interventions"] == "triapine|cisplatin|laboratory biomarker analysis"
    assert row["lead_sponsor"] == "National Cancer Institute (NCI)"
    assert row["phases"] == "PHASE2"


def test_explode_interventions_keeps_other_names_with_their_intervention() -> None:
    rows = [
        r for r in study_rows(_studies(), explode="interventions") if r["nct_id"] == "NCT00081276"
    ]
    assert [(r["intervention_name"], r["intervention_other_names"]) for r in rows] == [
        ("triapine", "3-AP|OCX-191"),
        ("cisplatin", "CACP|CDDP|CPDD|DDP"),
        ("laboratory biomarker analysis", ""),
    ]


def test_explode_sponsors_and_conditions_accept_raw_dicts() -> None:
    raw = {
        "protocolSection": {
            "identificationModule": {"nctId": "NCT1"},
            "sponsorCollaboratorsModule": {
                "leadSponsor": {"name": "A", "class": "INDUSTRY"},
                "collaborators": [{"name": "B", "class": "NIH"}],
            },
            "conditionsModule": {"conditions": ["X", "Y"]},
        }
    }
    sponsors = study_rows([raw], explode="sponsors")
    assert [(r["sponsor_name"], r["sponsor_class"], r["sponsor_role"]) for r in sponsors] == [
        ("A", "INDUSTRY", "lead"),
        ("B", "NIH", "collaborator"),
    ]
    assert [r["condition"] for r in study_rows([raw], explode="conditions")] == ["X", "Y"]
    # a study with nothing to explode still yields one row
    assert len(study_rows([{}], explode="interventions")) == 1


def test_bad_explode() -> None:
    with pytest.raises(ValueError, match="explode"):
        study_rows(_studies(), explode="arms")  # type: ignore[arg-type]


def test_to_frame() -> None:
    pytest.importorskip("pandas")
    frame = to_frame(_studies(), sep="; ")
    assert frame.shape[0] == len(_studies())
    assert "nct_id" in frame.columns
