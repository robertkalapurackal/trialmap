from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.conftest import MockClientFactory
from tests.unit.test_companies_pipeline import mk_study
from tests.unit.test_resolver import Fake
from trialmap import Study, TrialSponsor, landscape, study_rows
from trialmap.assets import AssetResolver
from trialmap.hints import drug_intervention_text, modality_hints, route_hints, study_text

# Real strings from ClinicalTrials.gov records (Dec 2026), with the NCT ID they came from.


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # NCT07623200, INCA033989 intervention description
        ("Administered intravenous (IV) in accordance with the protocol-defined requirements.",
         ("intravenous",)),
        # NCT07529951, ZE74-0282 arm description
        ("Participants receive ZE74-0282 150 mg once daily. Dosing is oral in continuous "
         "28-day cycles.", ("oral",)),
        ("given subcutaneously (SC) every 2 weeks", ("subcutaneous",)),
        ("infused over 30 minutes", ("intravenous",)),
        ("tablets taken by mouth", ("oral",)),
        ("PO BID", ("oral",)),
        ("intratumoral injection", ("intratumoral",)),
        ("given IV over 30 minutes", ("intravenous",)),
        ("administered SC/IV", ("intravenous", "subcutaneous")),
        # not routes
        ("Patients with stage IV non-small cell lung cancer", ()),
        ("Grade IV neutropenia; phase IV study", ()),
        ("Prevention of oral mucositis", ()),
        # roman numerals in stage and grade ranges, in any case
        ("Pembrolizumab in Stage IIIB/IV Non-Small Cell Lung Cancer", ()),
        ("Stage III-IV melanoma", ()),
        ("STAGE IV PANCREATIC CANCER", ()),
        ("stage-IV disease", ()),
        ("Grade III/IV neutropenia", ()),
        ("Phase I/IV study", ()),
        # "oral" as a body site
        ("Nivolumab in Oral Squamous Cell Carcinoma", ()),
        ("Oral Cancer Screening", ()),
        ("oral leukoplakia", ()),
        ("Science of the IVF clinic", ()),
        ("", ()),
    ],
)  # fmt: skip
def test_route_hints(text: str, expected: tuple[str, ...]) -> None:
    assert route_hints(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # NCT06150157, JNJ-88549968 official title
        ("A First-in-Human Study of the Safety, Pharmacokinetics, and Pharmacodynamics of JNJ "
         "88549968, a T-cell Redirecting Bispecific Antibody for CALR-mutated Myeloproliferative "
         "Neoplasms", ("T-cell engager", "bispecific", "antibody")),
        # NCT07849231, DMR-001 official title
        ("A Phase 1/1b Study Evaluating the Safety, Pharmacokinetics, and Preliminary Efficacy of "
         "Mutant Calreticulin Targeted Antibodies, Administered Alone or in Combination With "
         "Ruxolitinib", ("antibody",)),
        ("CALRmut×CD3 T-cell-engaging antibody", ("T-cell engager", "antibody")),
        ("a PSMAxCD3 bispecific antibody", ("T-cell engager", "bispecific", "antibody")),
        ("datopotamab deruxtecan", ("antibody-drug conjugate", "antibody")),
        ("CEA-targeted CAR-T", ("CAR-T",)),
        ("anti-MUC1 CAR-pNK cells", ("cell therapy",)),
        ("Mutant CALR-peptide Based Vaccine", ("vaccine",)),
        ("STAT-3 mRNA 3'UTR antisense inhibitor", ("oligonucleotide",)),
        ("177Lu-DOTATATE", ("radioligand",)),
        ("[177Lu]Lu-PSMA-617", ("radioligand",)),
        ("225Ac-PSMA-617", ("radioligand",)),
        ("Lu-177 PSMA", ("radioligand",)),
        ("pembrolizumab", ("antibody",)),
        # not modalities
        ("ruxolitinib", ()),
        ("Docetaxel and cisplatin followed by radiotherapy", ()),
        # an anti-CD3 antibody is not a T-cell engager
        ("Teplizumab, anti-CD3", ("antibody",)),
    ],
)  # fmt: skip
def test_modality_hints(text: str, expected: tuple[str, ...]) -> None:
    assert modality_hints(text) == expected


def calr_study() -> dict[str, Any]:
    """Shaped like NCT06150157: a T-cell engager code given with ruxolitinib."""
    s = mk_study(
        "NCT06150157",
        ("Janssen Research & Development, LLC", "INDUSTRY"),
        interventions=[
            {"type": "DRUG", "name": "JNJ-88549968",
             "description": "JNJ-88549968 will be administered subcutaneously."},
            {"type": "DRUG", "name": "Ruxolitinib",
             "description": "Ruxolitinib tablets, given orally.\nAs per label | SmPC."},
            {"type": "RADIATION", "name": "Radiotherapy", "description": "Given intravenously"},
        ],
        phases=["PHASE1"],
    )  # fmt: skip
    s["protocolSection"]["identificationModule"].update(
        {
            "briefTitle": "A Study of JNJ-88549968 for CALR-Mutated Myeloproliferative Neoplasms",
            "officialTitle": "A First-in-Human Study of JNJ 88549968, a T-cell Redirecting "
            "Bispecific Antibody for CALR-mutated Myeloproliferative Neoplasms",
            "acronym": "MPN1001",
        }
    )
    return s


def test_study_text_skips_non_drug_interventions() -> None:
    text = study_text(Study.from_raw(calr_study()))
    assert "Radiotherapy" not in text
    assert route_hints(*text) == ("subcutaneous", "oral")


def test_routes_ignore_titles() -> None:
    """A title describes the disease: "Stage IIIB/IV" or "Oral Cancer" is not a route."""
    raw = mk_study(
        "NCT00000001",
        ("Sponsor", "INDUSTRY"),
        interventions=[{"type": "DRUG", "name": "XYZ-123", "description": "Given once daily."}],
    )
    raw["protocolSection"]["identificationModule"].update(
        {"briefTitle": "XYZ-123 in Stage IIIB/IV Oral Cancer", "officialTitle": "Given IV"}
    )
    s = Study.from_raw(raw)
    assert drug_intervention_text(s) == ("XYZ-123", "Given once daily.")
    assert TrialSponsor("S", "S", "lead", "INDUSTRY", s).to_row()["routes"] == ""
    [row] = study_rows([raw])
    assert row["routes"] == ""


def test_trials_row_has_titles_descriptions_and_hints() -> None:
    s = Study.from_raw(calr_study())
    row = TrialSponsor("Janssen", "Janssen", "lead", "INDUSTRY", s).to_row()
    assert row["official_title"].startswith("A First-in-Human Study of JNJ 88549968")
    assert row["acronym"] == "MPN1001"
    # one entry per intervention, on one line, with the separator taken out of the text
    assert row["intervention_descriptions"].split("|") == [
        "JNJ-88549968 will be administered subcutaneously.",
        "Ruxolitinib tablets, given orally. As per label SmPC.",
        "Given intravenously",
    ]
    assert row["routes"] == "subcutaneous|oral"
    assert row["modality_hints"] == "T-cell engager|bispecific|antibody"


def test_study_rows_have_hints() -> None:
    [row] = study_rows([calr_study()])
    assert row["routes"] == "subcutaneous|oral"
    exploded = study_rows([calr_study()], explode="interventions")
    assert [r["intervention_routes"] for r in exploded] == ["subcutaneous", "oral", "intravenous"]


def test_landscape_hints_are_per_drug(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(lambda r: httpx.Response(200, json={"studies": [calr_study()]}))
    resolver = AssetResolver([Fake("fake", {"RUXOLITINIB": "ruxolitinib"})], cache=False)
    ls = landscape("CALR", client=client, resolver=resolver)
    by_drug = {r.drug: r for r in ls.rows}
    jnj = next(r for d, r in by_drug.items() if "88549968" in d)
    # the unresolved code takes its modality from the title; the resolved JAK inhibitor does not
    assert (jnj.route, jnj.modality_hint) == ("subcutaneous", "T-cell engager")
    assert (by_drug["ruxolitinib"].route, by_drug["ruxolitinib"].modality_hint) == ("oral", None)
    assert jnj.acronym == "MPN1001"
    assert jnj.to_row()["official_title"].startswith("A First-in-Human Study")
    table = ls.pivot("modality_hint")
    assert {d["modality_hint"]: d["total"] for d in table} == {
        "T-cell engager": 1,
        "(not given)": 1,
    }
