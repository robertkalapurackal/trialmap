from __future__ import annotations

import pytest

from trialmap.assets.names import (
    candidate_names,
    clean_name,
    is_drug_intervention,
    is_non_asset,
    normalize_key,
    split_combination,
)

# Intervention strings shaped like those in ClinicalTrials.gov records (codes are made up
# unless they are public NIH/NCI ones, e.g. VRC-HIVMAB060-00-AB, NSC 740).
CLEAN_CASES = [
    ("VRC-HIVMAB060-00-AB", "VRC-HIVMAB060-00-AB"),
    ("XYZ-21235,", "XYZ-21235"),
    ("NSC 740", "NSC 740"),
    ("NSC 740 (5 mg)", "NSC 740"),
    ("Open-label ABC-123456 100 mg oral tablet Q4W", "ABC-123456"),
    ("Core Treatment Active Experimental: XYZ0302", "XYZ0302"),
    ("Zinlirvimab 100 mg SC Q8W", "Zinlirvimab"),
    ("Bevacizumab 15 mg/kg s.c. every 2 weeks", "Bevacizumab"),
    ("Amethopterin (methotrexate) 1%", "Amethopterin"),
    ("Tacrolimus 0.1% ointment", "Tacrolimus"),
    ("Fooximab®", "Fooximab"),
    ("ABC-2113 high-dose", "ABC-2113"),
    ("Ruxolitinib cream 1.5% w/w", "Ruxolitinib"),
    ("Adalimumab prefilled syringe", "Adalimumab"),
    ("Drug: Abrocitinib 200 mg once daily", "Abrocitinib"),
    ("Zinlirvimab Dose 1", "Zinlirvimab"),
    ("ABC-64991524 Dose Level 3", "ABC-64991524"),
    ("ABC-64179375 A mg/kg", "ABC-64179375"),
    ("Ad5.XYZ.preF 1*10^11 vp", "Ad5.XYZ.preF"),
    ("Mixture of Ad5.XYZ.preF 5*10^10 vp", "Ad5.XYZ.preF"),
    ("Leuprorelin Acetate 45Mg Powder for Injection Suspension Vial", "Leuprorelin Acetate"),
    ("Goserelin Acetate 10.8 MG Subcutaneous Implant", "Goserelin Acetate"),
    ("Paliperidone ER", "Paliperidone"),
    ("ABC-64140284 (dose to be determined [TBD])", "ABC-64140284"),
    # codes that look like route/formulation words must survive
    ("XYZ-866 IV infusion", "XYZ-866"),
    ("SC-123", "SC-123"),
    # not over-stripping real names
    ("Low molecular weight heparin", "Low molecular weight heparin"),
    ("Interferon beta-1a", "Interferon beta-1a"),
    # noise only
    ("10 mg", ""),
    ("(", ""),
]


@pytest.mark.parametrize(("raw", "expected"), CLEAN_CASES)
def test_clean_name(raw: str, expected: str) -> None:
    assert clean_name(raw) == expected


@pytest.mark.parametrize(
    "name",
    [
        "Placebo",
        "Matching placebo",
        "Vehicle cream",
        "Standard of care",
        "Standard-of-Care",
        "Saline",
        "Sham injection",
        "Best supportive care",
        "Active Drug",
        "Study drug",
    ],
)
def test_non_assets(name: str) -> None:
    assert is_non_asset(name)


@pytest.mark.parametrize("name", ["Zinlirvimab", "ABC-123456", "Vehiclezumab"])
def test_assets_are_not_non_assets(name: str) -> None:
    assert not is_non_asset(name)


@pytest.mark.parametrize(
    ("t", "expected"),
    [
        ("DRUG", True),
        ("BIOLOGICAL", True),
        ("GENETIC", True),
        ("COMBINATION_PRODUCT", True),
        ("DEVICE", False),
        ("BEHAVIORAL", False),
        (None, False),
        ("drug", True),
    ],
)
def test_is_drug_intervention(t: str | None, expected: bool) -> None:
    assert is_drug_intervention(t) is expected


def test_candidate_names_order_and_dedupe() -> None:
    assert candidate_names("ABC-123456", ["XYZ-21235,", "XYZ-235", "xyz-235"]) == [
        "ABC-123456",
        "XYZ-21235",
        "XYZ-235",
    ]


def test_candidate_names_include_parenthesised_names() -> None:
    assert candidate_names("Amethopterin (methotrexate) 1%") == ["Amethopterin", "methotrexate"]


def test_candidate_names_drop_generic_other_names() -> None:
    assert candidate_names("XYZ-235", ["Active Drug"]) == ["XYZ-235"]


@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("VRC01 + 10-1074", ["VRC01", "10-1074"]),
        ("NSC 740; Placebo", ["NSC 740", "Placebo"]),
        ("ABC-1 plus MTX", ["ABC-1", "MTX"]),
        ("ABC-1 or placebo", ["ABC-1", "placebo"]),
        ("lopinavir/ritonavir", ["lopinavir/ritonavir"]),
        ("ABC/3TC/DTG", ["ABC/3TC/DTG"]),
        (
            "ABC-2641585 / Bortezomib / Dexamethasone",
            ["ABC-2641585", "Bortezomib", "Dexamethasone"],
        ),
        ("Darunavir 800 MG, Ritonavir 100 MG", ["Darunavir 800 MG", "Ritonavir 100 MG"]),
        ("XYZ-21235,", ["XYZ-21235"]),
        ("Drug X (10 mg, oral)", ["Drug X (10 mg, oral)"]),
    ],
)
def test_split_combination(name: str, parts: list[str]) -> None:
    assert split_combination(name) == parts


def test_normalize_key_ignores_case_and_punctuation() -> None:
    assert normalize_key("ABC-123456") == normalize_key("abc 123456") == "abc123456"
    assert normalize_key("Interferon β-1a") == "interferonβ1a"
