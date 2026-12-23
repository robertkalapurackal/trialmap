# SPDX-License-Identifier: Apache-2.0
"""Drug repurposing hypotheses: from a disease to existing drugs that were not developed for it.

Given a disease, :func:`repurpose` finds the proteins (targets) Open Targets links to it, the
drugs that act on those targets, and splits those drugs into the ones already approved for the
disease, the ones already in development for it, and the rest: the **candidates**. Each
candidate carries three independent-looking lines of support (its *lanes*) and some context
(boxed warnings, exclusivity, other diseases it is used for).

**What this is, and is not.** The output is a list of hypotheses for experts to review. It is
not evidence that a drug works for the disease, and it is not medical, legal or investment
advice. Read the numbers for what they are:

- *Target lane.* The drug acts on a target in the disease's top list, in a way that lowers the
  target's activity, and at least two kinds of non-clinical evidence (genetics, somatic
  mutation, literature, animal models...) tie that target to the disease. The default action
  filter assumes inhibition is the right direction, which is wrong for loss-of-function
  diseases (there the right drug *restores* activity). Open Targets' association scores rank
  evidence; they are not probabilities.
- *Trial lane.* At least one interventional trial on ClinicalTrials.gov tests the drug in the
  disease. A trial is a registration, not a result.
- *Literature lane.* At least a few PubMed papers mention both drug and disease in the title or
  abstract. Mentions are not findings.
- The lanes are not independent. Trials produce papers, and Open Targets' indications come
  from trials, so agreement of lanes is weaker evidence than it looks. ``lanes_agreeing`` is a
  count for sorting and reading, not a score.
- A lane with no answer says so (``failed`` or ``not_looked_up``); that is different from a
  lookup that found nothing (``not_supported`` with a value of 0).
- No boxed-warning flag, and no exclusivity entry, is a statement about safety or freedom to
  operate.

Everything is deterministic: no model scores or guesses, names are matched exactly, and the same
inputs and the same upstream data give the same report. Open Targets data is CC0; its mechanisms
come from ChEMBL (CC BY-SA 3.0, attribute ChEMBL and the release); openFDA data is public domain
and unvalidated. See the README.

Example::

    from trialmap.repurposing import repurpose
    from trialmap.targets import OpenTargetsClient

    with OpenTargetsClient() as ot:
        report = repurpose("chronic myeloid leukemia", client=ot, targets=10)
    [d.drug for d in report.approved]              # ['IMATINIB', 'DASATINIB ANHYDROUS', ...]
    for c in report.candidates[:5]:
        print(c.drug, c.max_stage, c.lanes_agreeing, [t.target.symbol for t in c.targets])
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import httpx

from .exceptions import APIError, EvidenceError
from .rwe.base import Evidence, EvidenceSource, Scalar
from .rwe.cache import EvidenceCache
from .rwe.collector import _cache_key
from .rwe.exclusivity import FdaExclusivitySource
from .rwe.label import FdaLabelSource
from .rwe.sources import CtgovInterventionalSource, PubMedSource
from .targets.opentargets import (
    STAGE_ORDER,
    Disease,
    DrugInfo,
    Indication,
    OpenTargetsClient,
    Target,
    TargetAssociation,
    action_matcher,
    stage_rank,
)

__all__ = [
    "DISCLAIMER",
    "EVIDENCE_KINDS",
    "PROGRESS_STEPS",
    "Candidate",
    "DiseaseDrug",
    "Exclusivity",
    "LabelFlag",
    "LabelFlags",
    "Lane",
    "LaneThresholds",
    "Links",
    "RepurposingReport",
    "TargetSupport",
    "repurpose",
]

log = logging.getLogger("trialmap.repurposing")

DISCLAIMER = (
    "These are hypotheses for expert review. A candidate is not evidence that a drug works for "
    "the disease, and nothing here is medical, legal or investment advice."
)

EVIDENCE_KINDS: tuple[str, ...] = ("trials", "literature", "labels", "exclusivity")
"""The lookups that can be switched on or off with ``evidence=``, in the order they run:
``trials`` (ClinicalTrials.gov), ``literature`` (PubMed), ``labels`` (FDA boxed warnings) and
``exclusivity`` (FDA Orange and Purple Books)."""

PROGRESS_STEPS: tuple[tuple[str, str], ...] = (
    ("disease", "Finding the disease"),
    ("targets", "Finding the disease's targets"),
    ("linked_drugs", "Finding drugs already linked to the disease"),
    ("target_drugs", "Finding drugs that act on those targets"),
    ("drug_details", "Reading what the drugs do"),
    ("indications", "Reading what else the drugs are used for"),
    ("trials", "Looking for trials of each drug in the disease"),
    ("literature", "Counting papers on each drug and the disease"),
    ("labels", "Reading boxed warnings on FDA labels"),
    ("exclusivity", "Checking exclusivity and generics"),
)
"""The ``step`` values :func:`repurpose` reports to its ``progress`` callback, with a label for
a stepper. A step that is skipped (``evidence=`` without it) is not reported."""

ProgressCallback = Callable[[str, int, int], None]

_APPROVED_RANK = STAGE_ORDER["APPROVAL"]

LaneStatus = Literal["supported", "not_supported", "failed", "not_looked_up"]


# ---------------------------------------------------------------- result types


@dataclass(frozen=True, slots=True)
class LaneThresholds:
    """When a lane counts as agreeing. All are parameters of :func:`repurpose`.

    Attributes:
        min_datatypes: target lane, how many non-clinical kinds of evidence a target needs.
        datatype_score: target lane, the score each kind must reach (0..1).
        min_trials: trial lane, interventional trials of the drug in the disease.
        min_papers: literature lane, papers naming both drug and disease.
    """

    min_datatypes: int = 2
    datatype_score: float = 0.5
    min_trials: int = 1
    min_papers: int = 3


@dataclass(frozen=True, slots=True)
class TargetSupport:
    """One disease target a candidate acts on, and how well the disease side backs it.

    Attributes:
        target: the gene.
        action_type: what the drug does to it (``"INHIBITOR"``); when it has several allowed
            actions on this target, the first by name.
        association_score: Open Targets' overall score for target and disease (0..1).
        datatypes: the non-clinical evidence types at or above the score threshold.
        supported: ``len(datatypes)`` reaches ``LaneThresholds.min_datatypes``.
    """

    target: Target
    action_type: str
    association_score: float
    datatypes: tuple[str, ...]
    supported: bool


@dataclass(frozen=True, slots=True)
class Lane:
    """One line of support for a candidate.

    ``status`` is the only field to branch on:

    - ``supported``: ``value`` reached ``threshold``.
    - ``not_supported``: it was looked up and fell short; ``value`` is the count (0 means the
      source answered and found nothing).
    - ``failed``: the lookup did not work (``note`` says why). Nothing is known.
    - ``not_looked_up``: the lookup was not run (past ``max_candidates``, or switched off).
      Nothing is known.

    ``has_data`` is true for the first two. ``evidence`` is what the source returned (trial and
    literature lanes), and ``targets`` the supporting targets (target lane).
    """

    name: Literal["target", "trial", "literature"]
    status: LaneStatus
    value: int | None
    threshold: int
    unit: str
    note: str = ""
    evidence: Evidence | None = None
    targets: tuple[TargetSupport, ...] = ()

    @property
    def supported(self) -> bool:
        return self.status == "supported"

    @property
    def has_data(self) -> bool:
        return self.status in ("supported", "not_supported")

    @property
    def summary(self) -> str:
        """A short plain-English line: ``"3 studies"``, ``"0 papers"`` or ``"no data (failed)"``."""
        if self.value is None:
            reason = "lookup failed" if self.status == "failed" else "not looked up"
            return f"no data ({reason})"
        return f"{self.value} {self.unit}"


@dataclass(frozen=True, slots=True)
class LabelFlag:
    """A body system named in a boxed warning, with the words that put it there.

    ``phrase`` is what matched, ``sentence`` the sentence it is in, ``set_id`` and ``effective``
    identify the label (DailyMed set ID and date), and ``n_labels`` is how many of the inspected
    labels name this system."""

    organ: str
    phrase: str
    sentence: str
    set_id: str
    effective: str
    n_labels: int


@dataclass(frozen=True, slots=True)
class LabelFlags:
    """What the drug's US labels say in their boxed warnings.

    ``state``: ``boxed_warning`` (see ``flags``), ``no_boxed_warning`` (labels exist, none has
    one; not a safety claim), ``no_label`` (no US label under this name), ``failed`` or
    ``not_looked_up`` (no data).
    """

    state: Literal["boxed_warning", "no_boxed_warning", "no_label", "failed", "not_looked_up"]
    flags: tuple[LabelFlag, ...] = ()
    n_labels: int | None = None
    n_boxed: int | None = None
    n_inspected: int | None = None
    note: str = ""

    @property
    def organs(self) -> tuple[str, ...]:
        return tuple(f.organ for f in self.flags)


@dataclass(frozen=True, slots=True)
class Exclusivity:
    """US exclusivity and generic competition, from the FDA Orange and Purple Books.

    ``state``: ``listed``, ``not_listed`` (the books have no entry under this name),
    ``failed`` or ``not_looked_up``. ``generic_available`` is true when a generic (small
    molecule) or biosimilar is marketed or approved, and ``None`` when the drug is not listed.
    ``protected_until`` is the last listed patent or exclusivity date and ``core_expiry`` the
    drug-substance one (see :class:`~trialmap.rwe.FdaExclusivitySource`).
    """

    state: Literal["listed", "not_listed", "failed", "not_looked_up"]
    generic_available: bool | None = None
    protected_until: str | None = None
    core_expiry: str | None = None
    listed_in: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Links:
    """Places a person can check the numbers: Open Targets, ClinicalTrials.gov (a search and
    the NCT IDs of the most recent trials of the drug in the disease) and PubMed (the query)."""

    opentargets: str
    ctgov: str = ""
    nct_ids: tuple[str, ...] = ()
    pubmed: str = ""


@dataclass(frozen=True, slots=True)
class DiseaseDrug:
    """A drug already linked to the disease (approved, or in development for it).

    ``stage`` is the furthest stage *for this disease* (``APPROVAL``, ``PHASE_3``...). Salt forms
    are merged into one entry named after the parent molecule."""

    drug: str
    chembl_id: str
    stage: str
    salts: tuple[str, ...] = ()
    drug_type: str = ""
    target_symbols: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Candidate:
    """A drug that acts on a disease target but is not developed for the disease.

    Attributes:
        drug: the parent molecule's name (``"IMATINIB"``).
        chembl_id: the parent molecule's ChEMBL ID.
        lookup_name: the name used to search PubMed, ClinicalTrials.gov and openFDA: the shortest
            name among the parent and its salt forms (``"DASATINIB"`` for ``"DASATINIB
            ANHYDROUS"``).
        salts: names of the other forms merged into this entry.
        synonyms, drug_type: from Open Targets.
        targets: the disease targets it acts on, with an allowed action.
        action_types: the allowed actions across those targets.
        max_stage: the furthest stage it has reached for any disease.
        indications_elsewhere: other diseases it has been taken to, furthest stage first,
            capped at ``max_indications``; ``n_indications`` is the full count. Broader
            parent diseases of the disease (``"neoplasm"``) appear here too.
        lanes: the target, trial and literature lanes, in that order.
        lanes_agreeing: how many lanes are ``supported`` (0 to 3). A count, not a score; the
            lanes are not independent.
        flags: boxed-warning body systems from US labels.
        exclusivity: generic availability and protection dates.
        links: where to check it.
        enriched: whether the trial, literature, label and exclusivity lookups were run for it
            (candidates past ``max_candidates`` get only the Open Targets fields).
    """

    drug: str
    chembl_id: str
    lookup_name: str
    salts: tuple[str, ...]
    synonyms: tuple[str, ...]
    drug_type: str
    targets: tuple[TargetSupport, ...]
    action_types: tuple[str, ...]
    max_stage: str
    indications_elsewhere: tuple[Indication, ...]
    n_indications: int
    lanes: tuple[Lane, Lane, Lane]
    lanes_agreeing: int
    flags: LabelFlags
    exclusivity: Exclusivity
    links: Links
    enriched: bool

    def lane(self, name: str) -> Lane:
        """One lane by name: ``"target"``, ``"trial"`` or ``"literature"``."""
        for lane in self.lanes:
            if lane.name == name:
                return lane
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class RepurposingReport:
    """The result of :func:`repurpose`. Read :data:`DISCLAIMER` before using it.

    Attributes:
        disease: the disease that was resolved.
        alternatives: other diseases the name search returned (empty when an ID was given).
        targets: the top targets Open Targets associates with the disease, best first.
        approved: drugs approved for the disease.
        in_development: drugs in clinical development for it, furthest stage first.
        candidates: drugs that act on the targets but are not linked to the disease, ordered by
            furthest stage, then number of supported targets, then name.
        data_dates: when each source's data was published or retrieved.
        settings: the parameters that produced this report.
        excluded: drugs on the targets that were left out, and why (``below_min_stage``,
            ``action_not_allowed``, ``no_mechanism_data``).
        not_enriched: candidates that got no trial, literature, label or exclusivity lookup
            because of ``max_candidates``.
        warnings: plain-English notes on anything that limits the result.
        notice: the disclaimer.
    """

    disease: Disease
    alternatives: tuple[Disease, ...]
    targets: tuple[TargetAssociation, ...]
    approved: tuple[DiseaseDrug, ...]
    in_development: tuple[DiseaseDrug, ...]
    candidates: tuple[Candidate, ...]
    data_dates: dict[str, str] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    excluded: dict[str, int] = field(default_factory=dict)
    not_enriched: int = 0
    warnings: tuple[str, ...] = ()
    notice: str = DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        """Everything as plain dicts, lists and scalars (for JSON)."""
        return asdict(self)

    def candidate_rows(self) -> list[dict[str, Any]]:
        """One flat row per candidate, for a CSV or a data frame."""
        rows: list[dict[str, Any]] = []
        for c in self.candidates:
            row: dict[str, Any] = {
                "drug": c.drug,
                "chembl_id": c.chembl_id,
                "max_stage": c.max_stage,
                "targets": "; ".join(t.target.symbol for t in c.targets),
                "actions": "; ".join(c.action_types),
                "lanes_agreeing": c.lanes_agreeing,
                "boxed_warning": c.flags.state,
                "boxed_warning_organs": "; ".join(c.flags.organs),
                "generic_available": c.exclusivity.generic_available,
                "protected_until": c.exclusivity.protected_until,
                "n_indications": c.n_indications,
                "enriched": c.enriched,
            }
            for lane in c.lanes:
                row[f"{lane.name}_status"] = lane.status
                row[f"{lane.name}_value"] = lane.value
            row["opentargets"] = c.links.opentargets
            row["nct_ids"] = "; ".join(c.links.nct_ids)
            row["pubmed"] = c.links.pubmed
            rows.append(row)
        return rows


# ---------------------------------------------------------------- merging salts


@dataclass(slots=True)
class _Group:
    """The forms of one molecule (the parent and its salts) that Open Targets lists apart."""

    key: str
    members: dict[str, DrugInfo] = field(default_factory=dict)

    def add(self, drug: DrugInfo) -> None:
        old = self.members.get(drug.chembl_id)
        # the full record (with mechanisms) wins over the light one from a target or disease list
        if old is None or (drug.mechanisms and not old.mechanisms):
            self.members[drug.chembl_id] = drug

    @property
    def name(self) -> str:
        own = self.members.get(self.key)
        if own is not None and own.name:
            return own.name
        named = sorted({m.parent_name for m in self.members.values() if m.parent_name})
        if named:
            return named[0]
        return sorted(m.name for m in self.members.values())[0]

    @property
    def other_names(self) -> tuple[str, ...]:
        main = self.name.casefold()
        names = {m.name for m in self.members.values() if m.name and m.name.casefold() != main}
        return tuple(sorted(names, key=str.casefold))

    @property
    def lookup_name(self) -> str:
        names = [self.name, *self.other_names]
        return min(names, key=lambda n: (len(n), n.casefold())).strip()

    @property
    def synonyms(self) -> tuple[str, ...]:
        out: dict[str, str] = {}
        for m in self.members.values():
            for s in (*m.synonyms, *m.trade_names):
                out.setdefault(s.casefold(), s)
        return tuple(sorted(out.values(), key=str.casefold))

    @property
    def drug_type(self) -> str:
        return next((m.drug_type for m in self.members.values() if m.drug_type), "")

    @property
    def max_stage(self) -> str:
        best = ""
        for m in self.members.values():
            if stage_rank(m.max_stage) > stage_rank(best):
                best = m.max_stage
        return best

    def mechanisms(self) -> list[Any]:
        seen: set[tuple[str, str, tuple[str, ...]]] = set()
        out = []
        for m in self.members.values():
            for mech in m.mechanisms:
                key = (mech.description, mech.action_type, tuple(t.id for t in mech.targets))
                if key not in seen:
                    seen.add(key)
                    out.append(mech)
        return out


def _best_stage(stages: Iterable[str]) -> str:
    best = ""
    for s in stages:
        if stage_rank(s) > stage_rank(best) or (
            stage_rank(s) == stage_rank(best) and s == "APPROVAL"
        ):
            best = s
    return best


# ---------------------------------------------------------------- evidence


def _default_sources(
    kinds: Collection[str],
    disease: Disease,
    synonyms: Sequence[str],
    user_agent: str | None,
) -> dict[str, EvidenceSource]:
    sources: dict[str, EvidenceSource] = {}
    if "trials" in kinds:
        sources["trials"] = CtgovInterventionalSource(
            condition=disease.name, recent=10, user_agent=user_agent
        )
    if "literature" in kinds:
        sources["literature"] = PubMedSource(
            condition=disease.name, condition_synonyms=synonyms, user_agent=user_agent
        )
    if "labels" in kinds:
        sources["labels"] = FdaLabelSource(user_agent=user_agent)
    if "exclusivity" in kinds:
        sources["exclusivity"] = FdaExclusivitySource(user_agent=user_agent)
    return sources


@dataclass(frozen=True, slots=True)
class _Outcome:
    evidence: Evidence | None = None
    error: str = ""


def _fetch(
    source: EvidenceSource, drug: str, cache: EvidenceCache | None, lock: threading.Lock
) -> _Outcome:
    key = _cache_key(source, drug)
    if cache is not None:
        with lock:
            cached = cache.get(source.name, key)
        if cached is not None:
            return _Outcome(cached)
    try:
        evidence = source.fetch(drug)
    except (EvidenceError, httpx.HTTPError, APIError) as exc:
        log.warning("%s failed for %r: %s", source.name, drug, exc)
        return _Outcome(error=str(exc) or type(exc).__name__)
    if cache is not None:
        with lock:
            cache.set(source.name, key, evidence)
    return _Outcome(evidence)


def _count_lane(
    name: Literal["trial", "literature"],
    unit: str,
    threshold: int,
    outcome: _Outcome | None,
    metric: str,
) -> Lane:
    if outcome is None:
        return Lane(name, "not_looked_up", None, threshold, unit, note="not looked up")
    if outcome.evidence is None:
        return Lane(name, "failed", None, threshold, unit, note=outcome.error)
    value = _int(outcome.evidence.metrics.get(metric))
    status: LaneStatus = "supported" if value >= threshold else "not_supported"
    return Lane(name, status, value, threshold, unit, evidence=outcome.evidence)


def _int(value: Scalar) -> int:
    """A metric as a count: numbers are truncated, anything else (``None``, text) is 0."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return int(value)


def _label_flags(outcome: _Outcome | None) -> LabelFlags:
    if outcome is None:
        return LabelFlags("not_looked_up", note="not looked up")
    if outcome.evidence is None:
        return LabelFlags("failed", note=outcome.error)
    ev = outcome.evidence
    state = str(ev.metrics.get("state") or "")
    if state == "boxed_warning":
        kind: Literal["boxed_warning", "no_boxed_warning", "no_label"] = "boxed_warning"
    elif state == "no_boxed_warning":
        kind = "no_boxed_warning"
    elif state == "no_label":
        kind = "no_label"
    else:
        return LabelFlags("failed", note=f"unexpected label state {state!r}")
    flags = tuple(
        LabelFlag(
            organ=str(i.get("organ") or ""),
            phrase=str(i.get("phrase") or ""),
            sentence=str(i.get("sentence") or ""),
            set_id=str(i.get("set_id") or ""),
            effective=str(i.get("effective") or ""),
            n_labels=_int(i.get("n_labels")),
        )
        for i in ev.items
    )
    return LabelFlags(
        kind,
        flags,
        n_labels=_int(ev.metrics.get("n_labels")),
        n_boxed=_int(ev.metrics.get("n_boxed")),
        n_inspected=_int(ev.metrics.get("n_inspected")),
    )


def _exclusivity(outcome: _Outcome | None) -> Exclusivity:
    if outcome is None:
        return Exclusivity("not_looked_up", note="not looked up")
    if outcome.evidence is None:
        return Exclusivity("failed", note=outcome.error)
    m = outcome.evidence.metrics
    listed = str(m.get("listed_in") or "")
    if not listed:
        return Exclusivity("not_listed")
    generic = bool(m.get("generics_marketed")) or _int(m.get("n_biosimilars")) > 0
    return Exclusivity(
        "listed",
        generic_available=generic,
        protected_until=str(m["protected_until"]) if m.get("protected_until") else None,
        core_expiry=str(m["core_expiry"]) if m.get("core_expiry") else None,
        listed_in=listed,
    )


def _data_dates(release: str, evidence: Iterable[Evidence]) -> dict[str, str]:
    dates: dict[str, str] = {}
    if release:
        dates["open_targets"] = release
    for ev in evidence:
        stamp = ev.data_updated or ev.retrieved
        if stamp and stamp > dates.get(ev.source, ""):
            dates[ev.source] = stamp
    return dict(sorted(dates.items()))


# ---------------------------------------------------------------- the pipeline


def repurpose(
    disease: str | Disease,
    *,
    client: OpenTargetsClient | None = None,
    targets: int = 10,
    min_score: float = 0.0,
    min_stage: str = "PHASE_1",
    actions: str | Collection[str] = "inhibiting",
    evidence: Collection[str] = EVIDENCE_KINDS,
    thresholds: LaneThresholds | None = None,
    max_candidates: int = 50,
    max_indications: int = 15,
    disease_synonyms: int = 0,
    sources: Mapping[str, EvidenceSource] | None = None,
    cache: EvidenceCache | None = None,
    workers: int = 4,
    progress: ProgressCallback | None = None,
    user_agent: str | None = None,
) -> RepurposingReport:
    """Find existing drugs that act on a disease's targets but are not developed for it.

    The result is a list of hypotheses for expert review: see the module docstring and
    :data:`DISCLAIMER`.

    Args:
        disease: an ontology ID (``"MONDO_0011996"``), a :class:`~trialmap.targets.Disease`, or
            the exact name of a disease. A name that is not an exact match raises
            :class:`~trialmap.targets.AmbiguousDiseaseError` with the hits in ``.hits``.
        client: an Open Targets client to reuse; one is created and closed otherwise.
        targets: how many of the disease's top-scoring targets to use.
        min_score: ignore targets whose association score is lower (0..1).
        min_stage: the least advanced stage a candidate may have reached for any disease
            (a :data:`~trialmap.targets.STAGE_ORDER` key). Drugs with an unknown stage are left
            out and counted in ``excluded``.
        actions: ``"inhibiting"`` (the default: inhibitors, antagonists, blockers, degraders...,
            see :data:`~trialmap.targets.INHIBITING_ACTIONS`), ``"any"``, or an explicit
            collection of action type names. Checked for each drug and target pair.
        evidence: which of :data:`EVIDENCE_KINDS` to look up. The cheap Open Targets fields
            (target lane, stage, indications) are always computed for every candidate.
        thresholds: when each lane counts as agreeing (:class:`LaneThresholds`).
        max_candidates: run the trial, literature, label and exclusivity lookups for this many
            candidates only, in report order. The rest are reported in ``not_enriched``.
        max_indications: how many other indications to list per candidate.
        disease_synonyms: OR this many of the disease's Open Targets exact synonyms into the
            PubMed search (default none). Short abbreviations can match other things.
        sources: your own :class:`~trialmap.rwe.EvidenceSource` for any of
            :data:`EVIDENCE_KINDS`, replacing the default. You are then responsible for scoping
            it to the disease.
        cache: an :class:`~trialmap.rwe.EvidenceCache` for the lookups (errors are never
            cached). Without one, nothing is cached.
        workers: lookups run in parallel on this many threads; each source keeps to its own
            rate limit (NCBI: 3 requests a second, 10 with a key).
        progress: called as ``progress(step, done, total)``; ``step`` is one of
            :data:`PROGRESS_STEPS`. Always called from the calling thread.
        user_agent: sent with the lookups the default sources make.

    Raises:
        DiseaseResolutionError: the disease did not resolve to exactly one.
        ValueError: a parameter is out of range.
    """
    kinds = tuple(dict.fromkeys(evidence))
    _check_params(
        targets=targets, min_stage=min_stage, kinds=kinds, workers=workers,
        max_candidates=max_candidates, sources=sources,
    )  # fmt: skip
    allowed = action_matcher(actions)
    th = thresholds or LaneThresholds()
    step = progress or _no_progress

    owns_client = client is None
    ot = client or OpenTargetsClient(user_agent=user_agent)
    created: dict[str, EvidenceSource] = {}  # default sources made here, closed on the way out
    try:
        step("disease", 0, 1)
        resolved, hits = ot.resolve_disease_with_hits(disease)
        synonyms: tuple[str, ...] = ()
        if disease_synonyms > 0:
            detailed = ot.get_disease(resolved.id)
            if detailed is not None:
                resolved = detailed
                synonyms = detailed.synonyms[:disease_synonyms]
        step("disease", 1, 1)

        step("targets", 0, 1)
        associations = ot.disease_targets(resolved, size=targets, min_score=min_score)
        step("targets", 1, 1)
        warnings: list[str] = []
        if not associations:
            warnings.append("Open Targets lists no targets for this disease at this score.")

        step("linked_drugs", 0, 1)
        linked = ot.disease_drugs(resolved)
        step("linked_drugs", 1, 1)

        pool: dict[str, list[DrugInfo]] = {}
        for i, assoc in enumerate(associations):
            step("target_drugs", i, len(associations))
            pool[assoc.target.id] = ot.target_drugs(assoc.target)
        step("target_drugs", len(associations), len(associations))

        listed = {d.chembl_id: d for d in linked}
        for drugs in pool.values():
            for d in drugs:
                listed.setdefault(d.chembl_id, d)
        detailed_drugs = _read_drugs(ot, list(listed), step)
        # the full record (mechanisms, overall stage) where Open Targets has one
        known = {i: detailed_drugs.get(i, d) for i, d in listed.items()}

        linked_groups = _link_groups(linked, known)
        approved, in_development = _split_linked(linked_groups, known, linked)
        found, excluded = _find_candidates(
            pool,
            known,
            linked_keys=set(linked_groups),
            associations=associations,
            allowed=allowed,
            min_stage=min_stage,
            th=th,
        )
        if excluded.get("no_mechanism_data"):
            warnings.append(
                f"{excluded['no_mechanism_data']} drugs on these targets have no mechanism "
                "recorded in Open Targets, so their action could not be checked."
            )
        ordered = sorted(
            found,
            key=lambda c: (
                -stage_rank(c.group.max_stage),
                -sum(t.supported for t in c.targets),
                c.group.name.casefold(),
                c.group.key,
            ),
        )
        indications = _read_indications(ot, ordered, resolved, step)

        top = ordered[:max_candidates] if kinds else []
        outcomes: dict[str, dict[str, _Outcome]] = {}
        if top:
            created.update(
                _default_sources(
                    [k for k in kinds if k not in (sources or {})], resolved, synonyms, user_agent
                )
            )
            live = {**created, **{k: s for k, s in (sources or {}).items() if k in kinds}}
            outcomes = _enrich(top, kinds, live, cache=cache, workers=workers, report=step)

        candidates = tuple(
            _candidate(
                c,
                indications.get(c.group.key, []),
                max_indications=max_indications,
                outcomes=outcomes,
                kinds=kinds,
                th=th,
            )
            for c in ordered
        )
        gathered = [
            o.evidence for per in outcomes.values() for o in per.values() if o.evidence is not None
        ]
        return RepurposingReport(
            disease=resolved,
            alternatives=tuple(h for h in hits if h.id != resolved.id),
            targets=tuple(associations),
            approved=tuple(approved),
            in_development=tuple(in_development),
            candidates=candidates,
            data_dates=_data_dates(ot.data_release(), gathered),
            settings={
                "targets": targets,
                "min_score": min_score,
                "min_stage": min_stage,
                "actions": actions if isinstance(actions, str) else sorted(actions),
                "evidence": list(kinds),
                "thresholds": asdict(th),
                "max_candidates": max_candidates,
                "max_indications": max_indications,
                "disease_synonyms": list(synonyms),
            },
            excluded=dict(sorted(excluded.items())),
            not_enriched=len(candidates) - len(top) if kinds else 0,
            warnings=tuple(warnings),
        )
    finally:
        for source in created.values():
            close = getattr(source, "close", None)
            if callable(close):
                close()
        if owns_client:
            ot.close()


def _no_progress(step: str, done: int, total: int) -> None:
    return None


def _check_params(
    *,
    targets: int,
    min_stage: str,
    kinds: Sequence[str],
    workers: int,
    max_candidates: int,
    sources: Mapping[str, EvidenceSource] | None,
) -> None:
    if targets < 1:
        raise ValueError("targets must be at least 1")
    if min_stage not in STAGE_ORDER:
        raise ValueError(f"min_stage must be one of {sorted(STAGE_ORDER)}, not {min_stage!r}")
    unknown = [k for k in (*kinds, *(sources or {})) if k not in EVIDENCE_KINDS]
    if unknown:
        raise ValueError(f"unknown evidence {unknown}; choose from {list(EVIDENCE_KINDS)}")
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if max_candidates < 0:
        raise ValueError("max_candidates must be 0 or more")


def _read_drugs(
    ot: OpenTargetsClient, ids: Sequence[str], report: ProgressCallback
) -> dict[str, DrugInfo]:
    out: dict[str, DrugInfo] = {}
    step = 50
    total = max(1, -(-len(ids) // step))
    report("drug_details", 0, total)
    for n, i in enumerate(range(0, len(ids), step), start=1):
        out.update(ot.drugs(ids[i : i + step]))
        report("drug_details", n, total)
    if not ids:
        report("drug_details", 1, total)
    return out


# ---------------------------------------------------------------- classification


def _link_groups(linked: Sequence[DrugInfo], known: Mapping[str, DrugInfo]) -> dict[str, _Group]:
    groups: dict[str, _Group] = {}
    for d in linked:
        drug = known.get(d.chembl_id, d)
        groups.setdefault(drug.merge_key, _Group(drug.merge_key)).add(drug)
    return groups


def _split_linked(
    groups: Mapping[str, _Group],
    known: Mapping[str, DrugInfo],
    linked: Sequence[DrugInfo],
) -> tuple[list[DiseaseDrug], list[DiseaseDrug]]:
    stage_for: dict[str, list[str]] = {}
    for d in linked:
        key = known.get(d.chembl_id, d).merge_key
        stage_for.setdefault(key, []).append(d.max_stage)  # the stage for THIS disease
    approved: list[DiseaseDrug] = []
    developing: list[DiseaseDrug] = []
    for key, group in groups.items():
        stage = _best_stage(stage_for.get(key, []))
        entry = DiseaseDrug(
            drug=group.name,
            chembl_id=group.key,
            stage=stage,
            salts=group.other_names,
            drug_type=group.drug_type,
            target_symbols=tuple(
                sorted({t.symbol for m in group.mechanisms() for t in m.targets if t.symbol})
            ),
        )
        (approved if stage_rank(stage) >= _APPROVED_RANK else developing).append(entry)
    approved.sort(key=lambda e: e.drug.casefold())
    developing.sort(key=lambda e: (-stage_rank(e.stage), e.drug.casefold()))
    return approved, developing


@dataclass(slots=True)
class _Raw:
    group: _Group
    targets: tuple[TargetSupport, ...]


def _find_candidates(
    pool: Mapping[str, Sequence[DrugInfo]],
    known: Mapping[str, DrugInfo],
    *,
    linked_keys: set[str],
    associations: Sequence[TargetAssociation],
    allowed: Callable[[str], bool],
    min_stage: str,
    th: LaneThresholds,
) -> tuple[list[_Raw], dict[str, int]]:
    by_target = {a.target.id: a for a in associations}
    groups: dict[str, _Group] = {}
    for drugs in pool.values():
        for d in drugs:
            drug = known.get(d.chembl_id, d)
            if drug.merge_key not in linked_keys:
                groups.setdefault(drug.merge_key, _Group(drug.merge_key)).add(drug)
    excluded: dict[str, int] = {}
    kept: list[_Raw] = []
    floor = stage_rank(min_stage)
    for key in sorted(groups):
        group = groups[key]
        mechanisms = group.mechanisms()
        if not mechanisms:
            excluded["no_mechanism_data"] = excluded.get("no_mechanism_data", 0) + 1
            continue
        support: list[TargetSupport] = []
        for target_id, assoc in by_target.items():
            actions = sorted(
                {
                    m.action_type
                    for m in mechanisms
                    if any(t.id == target_id for t in m.targets) and allowed(m.action_type)
                }
            )
            if not actions:
                continue
            datatypes = assoc.support(th.datatype_score)
            support.append(
                TargetSupport(
                    target=assoc.target,
                    action_type=actions[0],
                    association_score=assoc.score,
                    datatypes=datatypes,
                    supported=len(datatypes) >= th.min_datatypes,
                )
            )
        if not support:
            excluded["action_not_allowed"] = excluded.get("action_not_allowed", 0) + 1
            continue
        if stage_rank(group.max_stage) < floor:
            excluded["below_min_stage"] = excluded.get("below_min_stage", 0) + 1
            continue
        support.sort(key=lambda s: (-s.association_score, s.target.symbol))
        kept.append(_Raw(group, tuple(support)))
    return kept, excluded


def _read_indications(
    ot: OpenTargetsClient,
    raws: Sequence[_Raw],
    disease: Disease,
    report: ProgressCallback,
) -> dict[str, list[Indication]]:
    report("indications", 0, 1)
    ids = [i for r in raws for i in r.group.members]
    by_id = ot.drug_indications(ids) if ids else {}
    out: dict[str, list[Indication]] = {}
    for r in raws:
        best: dict[str, Indication] = {}
        for member in r.group.members:
            for ind in by_id.get(member, []):
                if ind.disease_id == disease.id:
                    continue
                old = best.get(ind.disease_id)
                if old is None or ind.rank > old.rank:
                    best[ind.disease_id] = ind
        out[r.group.key] = sorted(best.values(), key=lambda i: (-i.rank, i.name.casefold()))
    report("indications", 1, 1)
    return out


# ---------------------------------------------------------------- enrichment


def _enrich(
    top: Sequence[_Raw],
    kinds: Sequence[str],
    sources: Mapping[str, EvidenceSource],
    *,
    cache: EvidenceCache | None,
    workers: int,
    report: ProgressCallback,
) -> dict[str, dict[str, _Outcome]]:
    """Run each requested lookup for each drug in ``top``, a few at a time. Kinds run one after
    another so the progress steps are in order; drugs within a kind run in parallel."""
    out: dict[str, dict[str, _Outcome]] = {r.group.key: {} for r in top}
    lock = threading.Lock()
    for kind in EVIDENCE_KINDS:
        source = sources.get(kind)
        if kind not in kinds or source is None:
            continue
        report(kind, 0, len(top))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(_fetch, source, r.group.lookup_name, cache, lock): r.group.key
                for r in top
            }
            for done, future in enumerate(as_completed(futures), start=1):
                out[futures[future]][kind] = future.result()
                report(kind, done, len(top))
    return out


def _candidate(
    raw: _Raw,
    indications: Sequence[Indication],
    *,
    max_indications: int,
    outcomes: Mapping[str, Mapping[str, _Outcome]],
    kinds: Sequence[str],
    th: LaneThresholds,
) -> Candidate:
    group = raw.group
    got = outcomes.get(group.key, {})
    enriched = bool(got)

    def outcome(kind: str) -> _Outcome | None:
        return got.get(kind) if kind in kinds else None

    n_supported = sum(t.supported for t in raw.targets)
    target_lane = Lane(
        "target",
        "supported" if n_supported >= 1 else "not_supported",
        n_supported,
        1,
        "supported targets",
        targets=tuple(t for t in raw.targets if t.supported),
    )
    trial_lane = _count_lane("trial", "studies", th.min_trials, outcome("trials"), "n_studies")
    paper_lane = _count_lane(
        "literature", "papers", th.min_papers, outcome("literature"), "n_articles"
    )
    lanes = (target_lane, trial_lane, paper_lane)
    trial_ev = trial_lane.evidence
    lit_ev = paper_lane.evidence
    return Candidate(
        drug=group.name,
        chembl_id=group.key,
        lookup_name=group.lookup_name,
        salts=group.other_names,
        synonyms=group.synonyms,
        drug_type=group.drug_type,
        targets=raw.targets,
        action_types=tuple(sorted({t.action_type for t in raw.targets})),
        max_stage=group.max_stage,
        indications_elsewhere=tuple(indications[: max(0, max_indications)]),
        n_indications=len(indications),
        lanes=lanes,
        lanes_agreeing=sum(lane.supported for lane in lanes),
        flags=_label_flags(outcome("labels")),
        exclusivity=_exclusivity(outcome("exclusivity")),
        links=Links(
            opentargets=f"https://platform.opentargets.org/drug/{group.key}",
            ctgov=(trial_ev.url or "") if trial_ev else "",
            nct_ids=tuple(
                str(i["nct_id"]) for i in (trial_ev.items if trial_ev else ()) if i.get("nct_id")
            ),
            pubmed=_pubmed_url(lit_ev),
        ),
        enriched=enriched,
    )


def _pubmed_url(evidence: Evidence | None) -> str:
    if evidence is None:
        return ""
    query = evidence.metrics.get("query")
    if not query:
        return evidence.url or ""
    from urllib.parse import urlencode

    return "https://pubmed.ncbi.nlm.nih.gov/?" + urlencode({"term": str(query)})
