"""Arms, masking, eligibility, primary outcomes and sites: read from the record and exported."""

from __future__ import annotations

from typing import Any

import httpx

from tests.conftest import MockClientFactory
from tests.unit.test_companies_pipeline import mk_study
from tests.unit.test_resolver import Fake
from trialmap import Study, TrialSponsor, landscape, study_rows
from trialmap.assets import AssetResolver
from trialmap.companies import PIPELINE_FIELDS


def placebo_study() -> dict[str, Any]:
    """A randomised, blinded trial: drug vs placebo, plus a drug given in both arms."""
    s = mk_study(
        "NCT00000002",
        ("Acme Pharma", "INDUSTRY"),
        interventions=[
            {"type": "DRUG", "name": "ACM-101", "armGroupLabels": ["ACM-101 + MTX"]},
            {"type": "DRUG", "name": "Placebo", "armGroupLabels": ["Placebo + MTX"]},
            {"type": "DRUG", "name": "Methotrexate",
             "armGroupLabels": ["ACM-101 + MTX", "Placebo + MTX"]},
        ],
        phases=["PHASE3"],
        conditions=["Rheumatoid Arthritis"],
    )  # fmt: skip
    p = s["protocolSection"]
    p["armsInterventionsModule"]["armGroups"] = [
        {"label": "ACM-101 + MTX", "type": "EXPERIMENTAL",
         "interventionNames": ["Drug: ACM-101", "Drug: Methotrexate"]},
        {"label": "Placebo + MTX", "type": "PLACEBO_COMPARATOR",
         "interventionNames": ["Drug: Placebo", "Drug: Methotrexate"]},
    ]  # fmt: skip
    p["designModule"]["designInfo"] = {
        "allocation": "RANDOMIZED",
        "interventionModel": "PARALLEL",
        "maskingInfo": {"masking": "QUADRUPLE"},
    }
    p["eligibilityModule"] = {
        "healthyVolunteers": False,
        "sex": "ALL",
        "minimumAge": "18 Years",
        "maximumAge": "75 Years",
        "stdAges": ["ADULT", "OLDER_ADULT"],
    }
    # shaped like NCT07989449's primary outcomes
    p["outcomesModule"] = {
        "primaryOutcomes": [
            {"measure": "Percentage of participants achieving ACR50 | at week 24",
             "timeFrame": "Week 24"},
            {"measure": "Change in DAS28-CRP"},
        ]
    }  # fmt: skip
    p["contactsLocationsModule"] = {
        "locations": [{"country": "United States"}, {"country": "Canada"},
                      {"country": "United States"}, {}]
    }  # fmt: skip
    return s


def test_study_reads_design_eligibility_outcomes_and_sites() -> None:
    s = Study.from_raw(placebo_study())
    assert [(a.label, a.type) for a in s.arm_groups] == [
        ("ACM-101 + MTX", "EXPERIMENTAL"),
        ("Placebo + MTX", "PLACEBO_COMPARATOR"),
    ]
    assert (s.intervention_model, s.masking) == ("PARALLEL", "QUADRUPLE")
    assert s.healthy_volunteers is False
    assert (s.sex, s.minimum_age, s.maximum_age) == ("ALL", "18 Years", "75 Years")
    assert s.std_ages == ("ADULT", "OLDER_ADULT")
    assert s.primary_outcomes[1] == "Change in DAS28-CRP"
    assert s.countries == ("United States", "Canada")
    assert s.site_count == 4


def test_arm_roles() -> None:
    s = Study.from_raw(placebo_study())
    drug, placebo, mtx = s.interventions
    assert s.arm_role(drug) == "experimental"
    assert s.arm_role(placebo) == "comparator"
    # given in both arms: it is part of what the experimental arm tests
    assert s.arm_types(mtx) == ("EXPERIMENTAL", "PLACEBO_COMPARATOR")
    assert s.arm_role(mtx) == "experimental"


def test_arm_role_by_intervention_name_and_unknown() -> None:
    """Some records link arms to interventions only through the arms' names."""
    raw = mk_study(
        "NCT00000003",
        ("Acme Pharma", "INDUSTRY"),
        interventions=[{"type": "DRUG", "name": "Best Available Treatment"},
                       {"type": "DRUG", "name": "Unlinked"}],
    )  # fmt: skip
    raw["protocolSection"]["armsInterventionsModule"]["armGroups"] = [
        {"label": "BAT", "type": "ACTIVE_COMPARATOR",
         "interventionNames": ["Drug: Best Available Treatment"]},
        {"label": "Observation", "type": "NO_INTERVENTION"},
    ]  # fmt: skip
    s = Study.from_raw(raw)
    bat, unlinked = s.interventions
    assert s.arm_role(bat) == "comparator"
    assert s.arm_role(unlinked) is None


def test_missing_modules_stay_empty() -> None:
    s = Study.from_raw(mk_study("NCT00000004", ("Acme", "INDUSTRY")))
    assert s.healthy_volunteers is None
    assert (s.countries, s.site_count, s.primary_outcomes, s.arm_groups) == ((), None, (), ())
    [row] = study_rows([mk_study("NCT00000004", ("Acme", "INDUSTRY"))])
    assert (row["countries"], row["site_count"], row["healthy_volunteers"]) == ("", None, None)


def test_pipeline_fields_ask_only_for_short_fields() -> None:
    assert "protocolSection.contactsLocationsModule.locations.country" in PIPELINE_FIELDS
    assert not any(f.endswith(("eligibilityModule", "contactsLocationsModule",
                               "outcomesModule")) for f in PIPELINE_FIELDS)  # fmt: skip


def test_trials_and_study_rows_export_the_new_columns() -> None:
    s = Study.from_raw(placebo_study())
    row = TrialSponsor("Acme", "Acme Pharma", "lead", "INDUSTRY", s).to_row()
    assert row["intervention_arm_roles"] == "experimental|comparator|experimental"
    assert (row["masking"], row["intervention_model"]) == ("QUADRUPLE", "PARALLEL")
    assert (row["healthy_volunteers"], row["age_groups"]) == (False, "ADULT|OLDER_ADULT")
    assert row["countries"] == "United States|Canada"
    assert row["site_count"] == 4
    # the separator inside an outcome is removed, so the column splits back into two
    assert row["primary_outcomes"].split("|") == [
        "Percentage of participants achieving ACR50 at week 24",
        "Change in DAS28-CRP",
    ]
    [base] = study_rows([placebo_study()])
    assert base["arm_types"] == "EXPERIMENTAL|PLACEBO_COMPARATOR"
    rows = study_rows([placebo_study()], explode="interventions")
    assert [r["intervention_arm_role"] for r in rows] == [
        "experimental",
        "comparator",
        "experimental",
    ]


def test_landscape_rows_and_pivots(mock_client: MockClientFactory) -> None:
    other = mk_study(
        "NCT00000005",
        ("Acme Pharma", "INDUSTRY"),
        interventions=[{"type": "DRUG", "name": "ACM-101"}],
        phases=["PHASE1"],
    )
    other["protocolSection"]["eligibilityModule"] = {"healthyVolunteers": True}
    other["protocolSection"]["contactsLocationsModule"] = {"locations": [{"country": "Japan"}]}
    client, _ = mock_client(
        lambda r: httpx.Response(200, json={"studies": [placebo_study(), other]})
    )
    resolver = AssetResolver(
        [Fake("fake", {"METHOTREXATE": "methotrexate", "ACM-101": "ACM-101"})], cache=False
    )
    ls = landscape("arthritis", client=client, resolver=resolver)
    by_key = {(r.nct_id, r.drug): r for r in ls.rows}
    assert by_key["NCT00000002", "ACM-101"].arm_role == "experimental"
    assert by_key["NCT00000005", "ACM-101"].arm_role is None
    row = by_key["NCT00000002", "ACM-101"].to_row()
    assert (row["masking"], row["countries"], row["site_count"]) == (
        "QUADRUPLE",
        "United States|Canada",
        4,
    )

    countries = {d["country"]: d["total"] for d in ls.pivot("country")}
    assert countries == {"United States": 1, "Canada": 1, "Japan": 1}
    healthy = {d["healthy_volunteers"]: d["total"] for d in ls.pivot("healthy_volunteers")}
    assert healthy == {"no": 1, "yes": 1}
    # placebo is not a drug, so it has no row; ACM-101 is in both trials
    roles = ls.pivot("arm_role", measure="drugs")
    assert {d["arm_role"]: d["total"] for d in roles} == {"experimental": 2, "(not given)": 1}
