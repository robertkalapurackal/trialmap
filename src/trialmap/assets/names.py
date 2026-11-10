# SPDX-License-Identifier: Apache-2.0
"""Cleaning intervention names into lookup candidates.

Registry intervention names mix the drug with dose, route, formulation and arm labels:
``"Open-label ABC-123456 100 mg oral tablet Q4W"``. :func:`clean_name` strips those parts so
the code can be looked up; :func:`candidate_names` produces every name worth trying for one
intervention (its name, its ``otherNames``, and anything in parentheses).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

__all__ = [
    "DRUG_INTERVENTION_TYPES",
    "candidate_names",
    "clean_name",
    "is_drug_intervention",
    "is_non_asset",
    "lookup_key",
    "normalize_key",
    "split_combination",
]

DRUG_INTERVENTION_TYPES = frozenset({"DRUG", "BIOLOGICAL", "GENETIC", "COMBINATION_PRODUCT"})
"""Intervention types that can be a pipeline asset."""

_NON_ASSET = re.compile(
    r"\b(placebos?|vehicle|standard[- ]of[- ]care|usual care|saline|sham|best supportive|"
    r"no (treatment|intervention)|active (drug|comparator)|study (drug|medication)|"
    r"investigational (product|drug|medicinal product)|comparator)\b",
    re.IGNORECASE,
)

_UNIT = (
    r"(?:mg/kg|mg/m2|mg/m²|mg/ml|mcg/kg|µg/kg|μg/kg|ug/kg|mg|mcg|µg|μg|ug|ng|kg|g|ml|l|iu|"
    r"units?|mmol|vp|viral particles|cfu|pfu|gc|vg|copies|cells|%)"
)
# "100 mg", "0.5%", "1*10^11 vp", "5x10e10 vp", and placeholder doses such as "A mg/kg".
_DOSE = re.compile(
    rf"(?<![\w-])(?:\d+(?:[.,]\d+)?(?:\s*[x×*]\s*10\s*(?:\^|e)\s*\d+)?|[a-z])\s*{_UNIT}(?!\w)"
    r"(?:\s*w/[wv])?|#\d+",
    re.IGNORECASE,
)
# "Dose Level 3", "Dose 1", "Cohort 2", "Part A", "Arm B"
_ARM_LABEL = re.compile(
    r"(?<![\w-])(?:dose(?:\s+level)?|level|cohort|part|arm|group|regimen)\s+(?:\d+|[a-z])(?![\w-])",
    re.IGNORECASE,
)
_EDGE_WORDS = re.compile(
    r"^(?:(?:mixture|combination) of|of|for|with|and|in|to|the|a)\s+|"
    r"\s+(?:of|for|with|and|in|to|the|a)$",
    re.IGNORECASE,
)
# (?<![\w-]) / (?![\w-]) instead of \b, so codes such as "PEN-866" or "SC-123" stay intact.
_REGIMEN = re.compile(
    r"(?<![\w-])(q\d+(w|wk|wks|d|h|m)|qd|bid|tid|qid|qw|qod|qam|qpm|"
    r"(once|twice|three times) (a )?(daily|weekly|day|week)|"
    r"every \d+ (days?|weeks?|months?)|daily|weekly|monthly)(?![\w-])",
    re.IGNORECASE,
)
_FORMULATION = re.compile(
    r"(?<![\w-])(open[- ]label|treatment with|(low|medium|mid|high)[- ]doses?|doses?|"
    r"oral(ly)?|i\.?v\.?|s\.?c\.?|subcutaneous(ly)?|intravenous(ly)?|intramuscular(ly)?|"
    r"topical|inhaled|intranasal|"
    r"tablets?|capsules?|solution|suspension|injections?|infusions?|cream|ointment|gel|"
    r"spray|foam|lotion|patch|film[- ]coated|extended[- ]release|"
    r"pre-?filled syringes?|auto-?injectors?|pens?|vials?|powder|formulation|implants?|"
    r"immediate[- ]release|long[- ]acting|ER|XR|SR|"
    r"study drug|investigational product)(?![\w-])",
    re.IGNORECASE,
)
_PAREN = re.compile(r"[(\[]([^)\]]*)[)\]]?")
_TRADEMARK = re.compile(r"[®™©]")
_COMBINATION = re.compile(r"\s+(?:\+|plus|or|/)\s+|\s*[;,]\s*", re.IGNORECASE)
_STRIP = " ,;.:-/()+&"


def is_drug_intervention(intervention_type: str | None) -> bool:
    return (intervention_type or "").upper() in DRUG_INTERVENTION_TYPES


def is_non_asset(name: str) -> bool:
    """Placebo, vehicle, standard of care, sham, saline... — never an asset."""
    return bool(_NON_ASSET.search(name))


def clean_name(name: str) -> str:
    """Strip arm labels, parentheses, dose, regimen and formulation words.

    >>> clean_name("Open-label ABC-123456 100 mg oral tablet Q4W")
    'ABC-123456'
    >>> clean_name("XYZ-21235,")
    'XYZ-21235'
    >>> clean_name("Core Treatment Active Experimental: XYZ0302")
    'XYZ0302'
    """
    name = _TRADEMARK.sub("", name)
    name = name.rsplit(":", 1)[-1]  # arm labels: "Core Treatment Active Experimental: XYZ0302"
    name = _PAREN.sub(" ", name)
    name = _DOSE.sub(" ", name)
    name = _ARM_LABEL.sub(" ", name)
    name = _REGIMEN.sub(" ", name)
    name = _FORMULATION.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(_STRIP)
    while (trimmed := _EDGE_WORDS.sub("", name).strip(_STRIP)) != name:
        name = trimmed
    # A leftover lone number or single character is noise, not a name.
    if len(name) < 2 or name.replace(".", "").isdigit():
        return ""
    return name


def split_combination(name: str) -> list[str]:
    """Split an intervention name that lists several products.

    ``"VRC01 + 10-1074"`` → ``["VRC01", "10-1074"]``;
    ``"NSC 740; Placebo"`` → ``["NSC 740", "Placebo"]``. Splits on ``+``, ``plus``, ``or``,
    ``;``, ``,`` and a *spaced* `` / ``. A bare ``/`` (``ABC/3TC/DTG``) and ``and`` are kept:
    they are too often part of one product's name.
    """
    parts, start = [], 0
    for m in _COMBINATION.finditer(name):
        before = name[: m.start()]
        depth = before.count("(") + before.count("[") - before.count(")") - before.count("]")
        if depth > 0:  # separator inside brackets: "Drug X (10 mg, oral)"
            continue
        parts.append(name[start : m.start()])
        start = m.end()
    parts.append(name[start:])
    return [part.strip() for part in parts if part.strip()]


def candidate_names(name: str, other_names: Sequence[str] = ()) -> list[str]:
    """Cleaned, de-duplicated names to look up, best first.

    Order: the intervention name, then each of ``other_names``, then text found in
    parentheses (``"Amethopterin (methotrexate) 1%"`` also tries ``methotrexate``).
    """
    raw = [name, *other_names]
    raw += [inner for n in raw for inner in _PAREN.findall(n)]
    return _dedupe(c for c in map(clean_name, raw) if c and not is_non_asset(c))


def _dedupe(names: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        key = lookup_key(n)
        if key not in seen:
            seen.add(key)
            out.append(n)
    return out


def lookup_key(name: str) -> str:
    """Case- and whitespace-insensitive key used for caching lookups."""
    return " ".join(name.casefold().split())


def normalize_key(name: str) -> str:
    """Punctuation-insensitive key used to merge assets and match codes:
    ``"ABC-123456"``, ``"ABC 123456"`` and ``"abc123456"`` are the same."""
    return re.sub(r"[\W_]+", "", name.casefold())
