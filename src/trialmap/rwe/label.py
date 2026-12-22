# SPDX-License-Identifier: Apache-2.0
"""FDA label boxed warnings as an evidence source: which body systems does the strongest
warning on a US label name?

A boxed warning is the most serious warning an FDA label can carry. This source reads the
boxed-warning text of a drug's US labels (openFDA ``drug/label``, CC0) and looks for the
phrases in :data:`BOXED_WARNING_ORGANS`. It is a keyword match, nothing more: each flag shows
the phrase that matched, its sentence, and the label it came from, so a person can read the
source text.

**No flag is not a safety claim.** A drug with no boxed warning can still be unsafe for a
patient, and a boxed warning phrased in words that are not on the list is reported as
``unclassified``, not dropped. The openFDA data is unvalidated and is not for medical
decisions.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from .base import Evidence, Scalar
from .sources import _iso, _OpenFda, _phrase, _today

__all__ = ["BOXED_WARNING_ORGANS", "FdaLabelSource", "match_boxed_warning"]

BOXED_WARNING_ORGANS: Mapping[str, tuple[str, ...]] = {
    "liver": (
        "hepatotoxicity", "hepatic failure", "liver failure", "liver injury", "hepatic injury",
        "liver damage", "hepatic necrosis", "hepatitis", "hepatic toxicity", "liver toxicity",
        "drug-induced liver",
    ),
    "heart": (
        "cardiomyopathy", "heart failure", "cardiac failure", "myocardial infarction",
        "cardiotoxicity", "qt prolongation", "qt interval prolongation", "torsade",
        "ventricular arrhythmia", "cardiac arrest", "sudden cardiac death", "cardiac toxicity",
        "left ventricular dysfunction", "cardiovascular events", "cardiovascular thrombotic",
    ),
    "blood and bone marrow": (
        "myelosuppression", "bone marrow suppression", "bone marrow failure", "neutropenia",
        "thrombocytopenia", "agranulocytosis", "aplastic anemia", "pancytopenia",
        "hemolytic anemia", "cytopenia", "hematologic toxicity", "severe anemia",
    ),
    "kidney": (
        "nephrotoxicity", "renal failure", "kidney failure", "kidney injury", "renal toxicity",
        "acute kidney",
    ),
    "lung": (
        "pulmonary toxicity", "interstitial lung disease", "pneumonitis", "pulmonary fibrosis",
        "respiratory depression", "pulmonary hypertension", "respiratory failure",
        "bronchospasm", "pulmonary embolism",
    ),
    "brain and nerves": (
        "neurotoxicity", "encephalopathy", "progressive multifocal leukoencephalopathy",
        "peripheral neuropathy", "seizure", "neurologic toxicity", "neurological toxicity",
    ),
    "pregnancy": (
        "embryo-fetal toxicity", "embryo-fetal", "embryofetal", "fetal harm", "fetal toxicity",
        "birth defects", "teratogen", "pregnancy loss", "fetal death", "congenital malformation",
    ),
    "serious infection": (
        "serious infection", "opportunistic infection", "tuberculosis", "sepsis",
        "hepatitis b virus reactivation", "hepatitis b reactivation", "fungal infection",
    ),
    "cancer": (
        "malignancy", "malignancies", "lymphoma", "secondary cancer", "carcinogenic",
        "tumor development", "new primary cancer",
    ),
    "clots and bleeding": (
        "thromboembolic", "thromboembolism", "thrombosis", "arterial occlusi",
        "venous occlusi", "hemorrhage", "haemorrhage", "serious bleeding", "bleeding events",
        "stroke",
    ),
    "mental health": (
        "suicidal thoughts", "suicidal ideation", "suicidality", "suicide", "psychiatric events",
        "neuropsychiatric",
    ),
    "skin": (
        "stevens-johnson", "toxic epidermal necrolysis", "severe cutaneous",
        "serious skin reactions", "exfoliative dermatitis", "severe dermatologic",
    ),
    "gut": (
        "gastrointestinal perforation", "gastrointestinal bleeding", "intestinal perforation",
        "ischemic colitis", "pancreatitis",
    ),
    "allergy": ("anaphylaxis", "anaphylactic", "serious allergic reactions"),
    "dependence and misuse": ("addiction", "abuse and misuse", "physical dependence"),
    "mortality": (
        "increased mortality", "increased risk of death", "risk of death", "fatal",
    ),
}  # fmt: skip
"""Body systems and the phrases that put a boxed warning under them.

Matching is case-insensitive. A space in a phrase also matches a hyphen or a line break. A
phrase must start at a word boundary but may be followed by more letters, so ``seizure`` finds
``seizures`` and ``arterial occlusi`` finds both ``arterial occlusion`` and ``arterial
occlusive events``. One sentence can name several systems. It is a plain constant: pass your own
mapping to :class:`FdaLabelSource` to change it."""


def _pattern(phrase: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in re.split(r"[\s\-]+", phrase.strip()) if w]
    return re.compile(r"(?<![a-z])" + r"[\s\-]+".join(words) + r"[a-z]*", re.IGNORECASE)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_MAX_SENTENCE = 400


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _MAX_SENTENCE else text[: _MAX_SENTENCE - 1].rstrip() + "…"


def _sentence_at(text: str, start: int) -> str:
    """The sentence of ``text`` that contains the character at ``start``."""
    begin = 0
    for m in _SENTENCE_END.finditer(text):
        if m.end() > start:
            return _clip(text[begin : m.start() + 1])
        begin = m.end()
    return _clip(text[begin:])


def match_boxed_warning(
    text: str, organs: Mapping[str, tuple[str, ...]] = BOXED_WARNING_ORGANS
) -> dict[str, tuple[str, str]]:
    """Body systems named in a boxed warning: ``{system: (matched phrase, its sentence)}``,
    the earliest match for each system, in the order of ``organs``."""
    found: dict[str, tuple[str, str]] = {}
    for organ, phrases in organs.items():
        best: tuple[int, str] | None = None
        for phrase in phrases:
            m = _pattern(phrase).search(text)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), m.group(0))
        if best is not None:
            found[organ] = (" ".join(best[1].split()), _sentence_at(text, best[0]))
    return found


class FdaLabelSource(_OpenFda):
    """Boxed-warning flags from the drug's FDA labels, via openFDA ``drug/label``.

    Three outcomes, in ``state``:

    - ``boxed_warning``: at least one label has a boxed warning. ``organs`` lists the body
      systems matched (``"heart|liver"``); anything the keywords miss shows as
      ``unclassified``.
    - ``no_boxed_warning``: labels exist and none has a boxed warning. Not a safety claim.
    - ``no_label``: openFDA has no US label for this name (a drug sold only abroad, or in
      development, or a name that is not an FDA generic name).

    Metrics: ``state``, ``boxed_warning`` (bool), ``n_labels`` (all US labels for the name),
    ``n_boxed`` (those with a boxed warning), ``n_inspected`` (boxed labels read, newest first,
    at most ``max_labels``) and ``organs``.

    Items: one per body system flagged, with ``organ``, ``phrase`` (the words that matched),
    ``sentence``, ``set_id`` and ``effective`` (date, ``YYYY-MM-DD``) of the label the first
    match came from, and ``n_labels`` (how many inspected labels name that system). Several
    labels of one drug (brands, generics, repackagers) are combined: a system is flagged if any
    inspected label flags it.

    Args:
        max_labels: how many boxed-warning labels to read per drug (a label record is large).
        organs: the keyword map; defaults to :data:`BOXED_WARNING_ORGANS`.
        api_key: optional openFDA key (raises the daily limit).
    """

    name = "fda_label"

    def __init__(
        self,
        *,
        max_labels: int = 10,
        organs: Mapping[str, tuple[str, ...]] | None = None,
        **kw: Any,
    ) -> None:
        super().__init__(**kw)
        self.max_labels = max(1, min(max_labels, 50))
        self.organs = dict(organs) if organs is not None else dict(BOXED_WARNING_ORGANS)

    def fetch(self, drug: str) -> Evidence:
        search = f"openfda.generic_name:{_phrase(drug)}"
        labels = self._query("drug/label.json", search, limit="0")
        n_labels = self._total(labels)
        url = f"https://dailymed.nlm.nih.gov/dailymed/search.cfm?labeltype=all&query={quote(drug)}"
        if n_labels == 0:
            return self._evidence(
                drug,
                state="no_label",
                n_labels=0,
                n_boxed=0,
                n_inspected=0,
                items=[],
                url=url,
                updated=None,
            )
        page = self._query(
            "drug/label.json",
            f"{search} AND _exists_:boxed_warning",
            limit=str(self.max_labels),
            sort="effective_time:desc",
        )
        n_boxed = self._total(page)
        updated = self._updated(page, labels)
        if page is None or n_boxed == 0:
            return self._evidence(
                drug,
                state="no_boxed_warning",
                n_labels=n_labels,
                n_boxed=0,
                n_inspected=0,
                items=[],
                url=url,
                updated=updated,
            )
        records = page.get("results") or []
        items: dict[str, dict[str, Scalar]] = {}
        for record in records:
            text = " ".join(str(t) for t in record.get("boxed_warning") or [])
            set_id = str(record.get("set_id") or "")
            effective = _iso(str(record.get("effective_time") or ""))
            matches = match_boxed_warning(text, self.organs) or {
                "unclassified": ("", _sentence_at(text, 0))
            }
            for organ, (phrase, sentence) in matches.items():
                item = items.get(organ)
                if item is None:
                    items[organ] = {
                        "organ": organ,
                        "phrase": phrase,
                        "sentence": sentence,
                        "set_id": set_id,
                        "effective": effective,
                        "n_labels": 1,
                    }
                else:
                    item["n_labels"] = int(item["n_labels"] or 0) + 1
        ordered = [items[o] for o in [*self.organs, "unclassified"] if o in items]
        return self._evidence(
            drug,
            state="boxed_warning",
            n_labels=n_labels,
            n_boxed=n_boxed,
            n_inspected=len(records),
            items=ordered,
            url=url,
            updated=updated,
        )

    def _evidence(
        self,
        drug: str,
        *,
        state: str,
        n_labels: int,
        n_boxed: int,
        n_inspected: int,
        items: list[dict[str, Scalar]],
        url: str,
        updated: str | None,
    ) -> Evidence:
        metrics: dict[str, Scalar] = {
            "state": state,
            "boxed_warning": state == "boxed_warning",
            "n_labels": n_labels,
            "n_boxed": n_boxed,
            "n_inspected": n_inspected,
            "organs": "|".join(str(i["organ"]) for i in items),
        }
        return Evidence(
            self.name,
            drug,
            metrics,
            items=tuple(items),
            url=url,
            data_updated=updated,
            retrieved=_today(),
        )
