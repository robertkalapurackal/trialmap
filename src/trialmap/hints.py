# SPDX-License-Identifier: Apache-2.0
"""Route and modality hints read from a trial record's free text.

ClinicalTrials.gov has no structured field for how a drug is given (intravenous, oral...) or
what kind of drug it is (antibody, T-cell engager, ADC...). Registrants often say so in the
official title or the intervention description, e.g. "A First-in-Human Study of ..., a T-cell
Redirecting Bispecific Antibody" or "Administered intravenous (IV) in accordance with the
protocol". These functions look for those phrases with the visible keyword maps
:data:`ROUTE_PATTERNS` and :data:`MODALITY_PATTERNS`.

They are hints, not facts: a phrase can be missing, and a title can describe a combination.
For drugs that resolve, prefer ``molecule_type`` (ChEMBL) and Open Targets mechanisms; the hints
are most useful for research codes that no database knows yet. An empty result means no phrase
matched, not that the trial has no route or modality.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .models import Intervention, Study

__all__ = [
    "MODALITY_PATTERNS",
    "ROUTE_PATTERNS",
    "intervention_text",
    "modality_hints",
    "route_hints",
    "study_text",
]

_I = re.IGNORECASE

ROUTE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "intravenous": (
        re.compile(r"\bintra-?venous(ly)?\b|\binfus(ion|ed)\b|\bi\.v\.", _I),
        # "IV" in capitals, but not "stage IV", "grade IV", "phase IV", "type IV", "class IV"
        re.compile(r"(?<![Ss]tage )(?<![Gg]rade )(?<![Pp]hase )(?<![Tt]ype )(?<![Cc]lass )\bIV\b"),
    ),
    "subcutaneous": (
        re.compile(r"\bsub-?cutaneous(ly)?\b|\bs\.c\.|\bsubcut\b", _I),
        re.compile(r"\bSC\b|\bSQ\b"),
    ),
    "oral": (
        re.compile(
            r"\borally\b|\bby mouth\b|\boral(?! (mucositis|cavity|hygiene|care|health|lesion)"
            r"\b)\b|\btablets?\b|\bcapsules?\b",
            _I,
        ),
        re.compile(r"\bPO\b"),
    ),
    "intramuscular": (re.compile(r"\bintra-?muscular(ly)?\b|\bi\.m\.", _I), re.compile(r"\bIM\b")),
    "inhaled": (re.compile(r"\binhal(ed|ation|er)\b|\bnebuli[sz]", _I),),
    "intratumoral": (re.compile(r"\bintra-?tumou?ral(ly)?\b", _I),),
    "intrathecal": (re.compile(r"\bintra-?thecal(ly)?\b", _I),),
    "topical": (re.compile(r"\btopical(ly)?\b|\bcream\b|\bointment\b", _I),),
}
"""Route label → patterns. A route is reported when any of its patterns matches."""

MODALITY_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "T-cell engager": (
        re.compile(
            r"\bT[- ]?cell[- ](engag\w*|redirect\w*|bispecific)|\bTCE\b|\bBiTE\b"
            r"|[x×]\s?CD3\b|\bCD3\s?[x×]|\bCD3[- ]bispecific",
            _I,
        ),
    ),
    "antibody-drug conjugate": (
        re.compile(r"\bantibody[- ]drug conjugate|\bADCs?\b|\bdrug[- ]conjugate", _I),
        re.compile(r"(deruxtecan|vedotin|govitecan|tirumotecan|emtansine|ozogamicin)\b", _I),
    ),
    "CAR-T": (re.compile(r"\bCAR[- ]?T\b|\bchimeric antigen receptor", _I),),
    "cell therapy": (
        re.compile(r"\bTCR[- ]?T\b|\btumou?r[- ]infiltrating lymphocytes?\b|\bTILs?\b", _I),
        re.compile(r"\bCAR[- ]?p?NK\b|\bNK[- ]cells?\b|\bcell therapy\b", _I),
    ),
    "radioligand": (
        re.compile(
            r"\bradio(ligand|pharmaceutical|conjugate)|\b(177)?Lu[- ]?177\b|\blutetium"
            r"|\b(225)?Ac[- ]?225\b|\bactinium",
            _I,
        ),
    ),
    "bispecific": (re.compile(r"\bbi-?specific\b|\btri-?specific\b|\bmulti-?specific\b", _I),),
    "antibody": (
        re.compile(r"\bantibod(y|ies)\b|\bmonoclonal\b|\bmAbs?\b", _I),
        re.compile(r"\b[a-z]{3,}mab\b", _I),
    ),
    "vaccine": (re.compile(r"\bvaccin(e|es|ation)\b", _I),),
    "oligonucleotide": (re.compile(r"\bantisense\b|\bsiRNA\b|\boligonucleotide", _I),),
    "gene therapy": (re.compile(r"\bgene therapy\b|\bAAV\d*\b|\blentivir", _I),),
    "degrader": (re.compile(r"\bdegrader\b|\bPROTAC\b", _I),),
}
"""Modality label → patterns, most specific first: a T-cell engager is also a bispecific and an
antibody, and is reported as all three, in this order."""


def _hints(
    patterns: dict[str, tuple[re.Pattern[str], ...]], texts: Iterable[str | None]
) -> tuple[str, ...]:
    text = "\n".join(t for t in texts if t)
    if not text:
        return ()
    return tuple(label for label, pats in patterns.items() if any(p.search(text) for p in pats))


def route_hints(*texts: str | None) -> tuple[str, ...]:
    """Routes named in ``texts``, in :data:`ROUTE_PATTERNS` order. Empty: none named."""
    return _hints(ROUTE_PATTERNS, texts)


def modality_hints(*texts: str | None) -> tuple[str, ...]:
    """Modalities named in ``texts``, most specific first (see :data:`MODALITY_PATTERNS`)."""
    return _hints(MODALITY_PATTERNS, texts)


def intervention_text(iv: Intervention) -> tuple[str | None, ...]:
    """The free text of one intervention: its name, other names and description."""
    return (iv.name, *iv.other_names, iv.description)


def study_text(study: Study) -> tuple[str | None, ...]:
    """The free text of a study that can name a route or modality: titles, then interventions.

    Only drug and biological interventions are read, so a radiotherapy or device arm does not
    add its route to the drugs'.
    """
    out: list[str | None] = [study.brief_title, study.official_title]
    for iv in study.interventions:
        if iv.type in (None, "DRUG", "BIOLOGICAL", "GENETIC", "COMBINATION_PRODUCT"):
            out.extend(intervention_text(iv))
    return tuple(out)
