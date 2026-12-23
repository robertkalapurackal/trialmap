# SPDX-License-Identifier: Apache-2.0
"""One search across every module: trials → companies → drugs → (optional) evidence.

:func:`landscape` runs a search, resolves the drugs in each trial and, optionally, collects
real-world evidence for the most-studied drugs. The result is one row per
(trial, company, drug), which you can count and pivot any way::

    from trialmap.landscape import landscape

    ls = landscape('"atopic dermatitis"', by="disease", max_studies=200)
    ls.summary()                      # {'trials': 180, 'companies': 64, 'drugs': 91, ...}
    ls.pivot("company", "phase")      # distinct trial counts, one dict per company
    ls.to_csv("ad_landscape.csv")

Counts are of *distinct* trials, drugs or companies, so a trial with two sponsors or two drugs
is still one trial.
"""

from __future__ import annotations

import csv
import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .assets.names import normalize_key
from .assets.resolver import AssetResolver, DrugMatch
from .client import CTGovClient
from .companies import Company, TrialSponsor, companies_for_keywords, trials_for_companies
from .enums import AgencyClass
from .frame import require_pandas
from .hints import intervention_text, modality_hints, route_hints
from .pipeline import PHASE_ORDER, intervention_key, resolve_all
from .query import StudyQuery

if TYPE_CHECKING:
    import pandas as pd

    from .loe import LoeReport
    from .models import Intervention, Study
    from .rwe import RweCollector, RweProfile
    from .targets import DrugInfo, OpenTargetsClient, Target

__all__ = [
    "DIMENSIONS",
    "MEASURES",
    "SEARCH_BY",
    "Landscape",
    "LandscapeRow",
    "landscape",
]

log = logging.getLogger("trialmap.landscape")

SearchBy = Literal["keyword", "disease", "drug", "company", "target"]
Measure = Literal["trials", "enrollment", "drugs", "companies"]

SEARCH_BY: dict[str, str] = {
    "keyword": "term",
    "disease": "cond",
    "drug": "intr",
    "company": "spons",
    "target": "intr",
}
"""What each ``by`` value searches on ClinicalTrials.gov (``query.<field>``). ``target`` looks
the target up in Open Targets and searches the interventions for every drug acting on it."""

DIMENSIONS: tuple[str, ...] = (
    "company",
    "role",
    "sponsor_class",
    "drug",
    "resolved",
    "molecule_type",
    "phase",
    "status",
    "study_type",
    "start_year",
    "route",
    "modality_hint",
    "arm_role",
    "masking",
    "healthy_volunteers",
    "condition",
    "country",
    "target",
)
"""What :meth:`Landscape.pivot` can group by. ``condition`` splits a trial across each of its
conditions, and ``country`` across each country with a site; ``target`` splits a drug across
each of its targets, and needs mechanism evidence (:class:`~trialmap.rwe.MechanismSource`).
``route`` and ``modality_hint`` are read from the record's free text (see
:mod:`trialmap.hints`). ``arm_role`` says whether the drug is in an experimental arm or only a
comparator arm."""

MECHANISM = "mechanism"  # the MechanismSource's name
NO_TARGET_DATA = "(no target data)"

MEASURES: tuple[str, ...] = ("trials", "enrollment", "drugs", "companies")
"""What :meth:`Landscape.pivot` can count: distinct trials, total enrollment of those trials,
distinct drugs, distinct companies."""

NO_DRUG = "(no drug)"
NOT_GIVEN = "(not given)"


def _phase_label(phases: Iterable[str]) -> str:
    ranked = sorted(
        {p for p in phases if p and p != "NA"}, key=lambda p: (PHASE_ORDER.get(p, 99), p)
    )
    if ranked:
        return "/".join(ranked)
    return "NA" if "NA" in phases else NOT_GIVEN


@dataclass(frozen=True, slots=True)
class LandscapeRow:
    """One (trial, company, drug) fact. ``drug`` is empty for trials with no drug or biologic."""

    nct_id: str
    company: str
    sponsor_name: str
    role: str
    sponsor_class: str | None
    drug: str
    drug_key: str
    resolved: bool
    source: str
    molecule_type: str | None
    phase: str
    status: str | None
    study_type: str | None
    start_year: str | None
    enrollment: int | None
    conditions: tuple[str, ...]
    title: str | None
    url: str | None
    official_title: str | None = None
    acronym: str | None = None
    route: str | None = None
    """How the drug is given, read from its intervention text, e.g. ``intravenous``; several
    routes are joined with ``/``. A hint (see :mod:`trialmap.hints`)."""
    modality_hint: str | None = None
    """The most specific modality named for the drug, e.g. ``T-cell engager``. Read from its
    intervention text; for a drug that did not resolve, from the trial titles when its own text
    names none. A hint: prefer ``molecule_type`` when the drug resolved."""
    arm_role: str | None = None
    """``experimental`` (in an arm that tests it, alone or combined), ``comparator`` (only in
    active, placebo or sham comparator arms), or another arm type; ``None`` when the record does
    not link the drug to its arms."""
    masking: str | None = None
    healthy_volunteers: bool | None = None
    age_groups: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    site_count: int | None = None
    primary_outcomes: tuple[str, ...] = ()

    def value(self, dim: str) -> str:
        """The row's label for a dimension (never empty, so it can be a pivot key)."""
        if dim == "drug":
            return self.drug or NO_DRUG
        if dim == "resolved":
            return "yes" if self.resolved else ("no" if self.drug else NO_DRUG)
        if dim == "healthy_volunteers":
            return (
                NOT_GIVEN
                if self.healthy_volunteers is None
                else ("yes" if self.healthy_volunteers else "no")
            )
        v = getattr(self, dim)
        return str(v) if v not in (None, "") else NOT_GIVEN

    def to_row(self, sep: str = "|") -> dict[str, Any]:
        return {
            "nct_id": self.nct_id,
            "company": self.company,
            "sponsor_name": self.sponsor_name,
            "role": self.role,
            "sponsor_class": self.sponsor_class,
            "drug": self.drug,
            "resolved": self.resolved,
            "source": self.source,
            "molecule_type": self.molecule_type,
            "phase": self.phase,
            "status": self.status,
            "study_type": self.study_type,
            "start_year": self.start_year,
            "enrollment": self.enrollment,
            "conditions": sep.join(self.conditions),
            "title": self.title,
            "official_title": self.official_title,
            "acronym": self.acronym,
            "route": self.route,
            "modality_hint": self.modality_hint,
            "arm_role": self.arm_role,
            "masking": self.masking,
            "healthy_volunteers": self.healthy_volunteers,
            "age_groups": sep.join(self.age_groups),
            "countries": sep.join(self.countries),
            "site_count": self.site_count,
            "primary_outcomes": sep.join(
                " ".join(o.replace(sep, " ").split()) for o in self.primary_outcomes
            ),
            "url": self.url,
        }


def _measure(name: str) -> Callable[[list[LandscapeRow]], int]:
    if name == "trials":
        return lambda rows: len({r.nct_id for r in rows})
    if name == "drugs":
        return lambda rows: len({r.drug_key for r in rows if r.drug_key})
    if name == "companies":
        return lambda rows: len({r.company.casefold() for r in rows})
    if name == "enrollment":

        def enrollment(rows: list[LandscapeRow]) -> int:
            per_trial = {r.nct_id: r.enrollment or 0 for r in rows}
            return sum(per_trial.values())

        return enrollment
    raise ValueError(f"unknown measure {name!r}; choose from {', '.join(MEASURES)}")


@dataclass(frozen=True, slots=True)
class Landscape:
    """Result of :func:`landscape`.

    Attributes:
        query: what was searched.
        by: how it was searched (``keyword``, ``disease``, ``drug``, ``company`` or
            ``target``).
        rows: one :class:`LandscapeRow` per (trial, company, drug).
        evidence: real-world evidence per drug key, for the drugs that were looked up.
        target: for a target search, the target found.
        target_drugs: for a target search, every drug Open Targets knows for the target,
            including those with no trial in the results.
    """

    query: str
    by: str
    rows: tuple[LandscapeRow, ...]
    evidence: dict[str, RweProfile] = field(default_factory=dict)
    target: Target | None = None
    target_drugs: tuple[DrugInfo, ...] = ()

    # ---------------------------------------------------------------- evidence

    def add_evidence(
        self, collector: RweCollector, *, top: int | None = None, include_unresolved: bool = False
    ) -> Landscape:
        """A copy with ``collector``'s evidence added for the drugs with the most trials.

        Evidence already collected is kept; a source collected again replaces the old answer.
        This is how to look up cheap sources for every drug and slow ones for a few::

            ls = landscape(query, resolver=r, collector=RweCollector(), rwe_top=10)
            ls = ls.add_evidence(RweCollector([FdaExclusivitySource()]))  # every drug

        Args:
            top: only this many drugs, by number of trials (default: all).
            include_unresolved: also look up drugs that were not resolved to a name. Off by
                default: FDA and PubMed don't know research codes.
        """
        evidence = dict(self.evidence)
        todo = _drugs_by_trials(self.rows, top, include_unresolved=include_unresolved)
        for source in getattr(collector, "sources", ()):  # batch lookups where supported
            prefetch = getattr(source, "prefetch", None)
            if callable(prefetch):
                prefetch([name for _, name in todo])
        for key, name in todo:
            new = collector.collect(name)
            evidence[key] = _merge(evidence.get(key), new)
        return replace(self, evidence=evidence)

    def loe_report(self, within_years: float = 3, **kw: Any) -> LoeReport:
        """Shortcut for :func:`trialmap.loe.loe_report`."""
        from .loe import loe_report

        return loe_report(self, within_years, **kw)

    # ---------------------------------------------------------------- summaries

    def summary(self) -> dict[str, int]:
        rows = list(self.rows)
        drugs = {r.drug_key for r in rows if r.drug_key}
        out = {
            "trials": _measure("trials")(rows),
            "companies": _measure("companies")(rows),
            "drugs": len(drugs),
            "resolved_drugs": len({r.drug_key for r in rows if r.drug_key and r.resolved}),
            "conditions": len({c.casefold() for r in rows for c in r.conditions}),
        }
        # Approved = openFDA lists an approval, or the drug is in the Orange/Purple Book.
        checked = [
            (p.get("fda_approvals"), p.get("fda_exclusivity")) for p in self.evidence.values()
        ]
        checked = [(a, x) for a, x in checked if a is not None or x is not None]
        if checked:
            out["fda_approved"] = sum(
                bool(a is not None and a.metrics.get("approved_us"))
                or bool(x is not None and x.metrics.get("listed_in"))
                for a, x in checked
            )
        return out

    def pivot(
        self,
        index: str,
        columns: str | None = None,
        measure: str = "trials",
        *,
        top: int | None = None,
    ) -> list[dict[str, Any]]:
        """Count ``measure`` for each ``index`` value (and each ``columns`` value, if given).

        Returns one dict per ``index`` value, largest total first: ``{index: value, <column
        value>: count, ..., "total": count}``. Totals count distinct trials/drugs/companies, so
        they can be smaller than the sum of the cells.

        Args:
            index, columns: names from :data:`DIMENSIONS`.
            measure: one of :data:`MEASURES`.
            top: keep only this many ``index`` values.
        """
        for dim in (index, columns):
            if dim is not None and dim not in DIMENSIONS:
                raise ValueError(f"unknown dimension {dim!r}; choose from {', '.join(DIMENSIONS)}")
        count = _measure(measure)

        targets = self._targets() if "target" in (index, columns) else {}

        def keyed(dim: str) -> Iterable[tuple[str, LandscapeRow]]:
            for r in self.rows:
                if dim == "condition":
                    for c in r.conditions or (NOT_GIVEN,):
                        yield c, r
                elif dim == "country":
                    for c in r.countries or (NOT_GIVEN,):
                        yield c, r
                elif dim == "target":
                    if not r.drug_key:
                        yield NO_DRUG, r
                    else:
                        for t in targets.get(r.drug_key) or (NO_TARGET_DATA,):
                            yield t, r
                else:
                    yield r.value(dim), r

        by_index: dict[str, list[LandscapeRow]] = defaultdict(list)
        for k, r in keyed(index):
            by_index[k].append(r)
        col_values = self._ordered(columns, [k for k, _ in keyed(columns)]) if columns else []

        out = []
        for k, rows in by_index.items():
            row: dict[str, Any] = {index: k}
            if columns:
                cells: dict[str, list[LandscapeRow]] = defaultdict(list)
                ids = {id(r) for r in rows}
                for ck, r in keyed(columns):
                    if id(r) in ids:
                        cells[ck].append(r)
                for cv in col_values:
                    row[cv] = count(cells[cv]) if cells.get(cv) else 0
            row["total"] = count(rows)
            out.append(row)
        out.sort(key=lambda d: (-d["total"], str(d[index]).casefold()))
        if index in ("phase", "start_year"):
            order = self._ordered(index, list(by_index))
            out.sort(key=lambda d: order.index(d[index]))
        return out[:top] if top else out

    def _targets(self) -> dict[str, tuple[str, ...]]:
        """Drug key → target symbols, from mechanism evidence."""
        out: dict[str, tuple[str, ...]] = {}
        for key, profile in self.evidence.items():
            ev = profile.get(MECHANISM)
            if ev is not None:
                symbols = str(ev.metrics.get("targets") or "")
                out[key] = tuple(s for s in symbols.split("; ") if s)
        return out

    def targets_of(self, drug: str) -> tuple[str, ...]:
        """A drug's target symbols, if mechanism evidence was collected (else ``()``)."""
        return self._targets().get(normalize_key(drug), ())

    @staticmethod
    def _ordered(dim: str | None, values: Sequence[str]) -> list[str]:
        uniq = list(dict.fromkeys(values))
        if dim == "phase":
            # real phases in order, then "NA" (not applicable), then no phase given
            last = {"NA": 98, NOT_GIVEN: 99}
            return sorted(
                uniq, key=lambda p: (last.get(p, PHASE_ORDER.get(p.split("/")[-1], 97)), p)
            )
        if dim == "start_year":
            return sorted(uniq)
        freq = Counter(values)
        return sorted(uniq, key=lambda v: (-freq[v], v.casefold()))

    def drug_rows(self) -> list[dict[str, Any]]:
        """One row per drug: trial and company counts, highest phase, and evidence if collected."""
        groups: dict[str, list[LandscapeRow]] = defaultdict(list)
        for r in self.rows:
            if r.drug_key:
                groups[r.drug_key].append(r)
        out = []
        for key, rows in groups.items():
            first = rows[0]
            phases = {p for r in rows for p in r.phase.split("/")}
            ranked = sorted(
                (p for p in phases if p in PHASE_ORDER and PHASE_ORDER[p] >= 0),
                key=lambda p: PHASE_ORDER[p],
            )
            companies = Counter(r.company for r in rows)
            row: dict[str, Any] = {
                "drug": first.drug,
                "resolved": first.resolved,
                "source": first.source,
                "molecule_type": first.molecule_type,
                "n_trials": len({r.nct_id for r in rows}),
                "n_companies": len(companies),
                "highest_phase": ranked[-1] if ranked else None,
                "companies": "|".join(c for c, _ in companies.most_common()),
            }
            profile = self.evidence.get(key)
            if profile is not None:
                row.update({k: v for k, v in profile.to_row().items() if k != "drug"})
            out.append(row)
        out.sort(key=lambda d: (-d["n_trials"], str(d["drug"]).casefold()))
        return out

    def trial_rows(self) -> list[dict[str, Any]]:
        """One row per trial, with its companies and drugs joined."""
        groups: dict[str, list[LandscapeRow]] = defaultdict(list)
        for r in self.rows:
            groups[r.nct_id].append(r)
        out = []
        for nct, rows in groups.items():
            first = rows[0]
            leads = dict.fromkeys(r.company for r in rows if r.role == "lead")
            collabs = dict.fromkeys(r.company for r in rows if r.role != "lead")
            out.append(
                {
                    "nct_id": nct,
                    "title": first.title,
                    "phase": first.phase,
                    "status": first.status,
                    "start_year": first.start_year,
                    "enrollment": first.enrollment,
                    "lead": "|".join(leads),
                    "collaborators": "|".join(c for c in collabs if c not in leads),
                    "drugs": "|".join(dict.fromkeys(r.drug for r in rows if r.drug)),
                    "conditions": "|".join(first.conditions),
                    "url": first.url,
                }
            )
        return out

    # ---------------------------------------------------------------- export

    def to_rows(self, sep: str = "|") -> list[dict[str, Any]]:
        """Flat dicts (one per row), with evidence columns joined on by drug."""
        out = []
        for r in self.rows:
            row = r.to_row(sep)
            profile = self.evidence.get(r.drug_key) if r.drug_key else None
            if profile is not None:
                row.update({k: v for k, v in profile.to_row().items() if k != "drug"})
            out.append(row)
        return out

    def to_csv(self, path: str | Path) -> Path:
        rows = self.to_rows()
        fieldnames: dict[str, None] = {}
        for r in rows:
            fieldnames.update(dict.fromkeys(r))
        p = Path(path)
        with p.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(fieldnames))
            writer.writeheader()
            writer.writerows(rows)
        return p

    def to_frame(self) -> pd.DataFrame:
        frame: pd.DataFrame = require_pandas().DataFrame(self.to_rows())
        return frame


# -------------------------------------------------------------------- building


_MAX_TERMS = 150  # keeps the intervention query well inside URL limits


def _target_query(
    query: str, client: OpenTargetsClient | None, max_drugs: int
) -> tuple[Target, tuple[DrugInfo, ...], str]:
    """The target, its drugs and an intervention query (Essie) for their names."""
    from .targets import OpenTargetsClient

    ot = client or OpenTargetsClient()
    try:
        target = ot.find_target(query)
        if target is None:
            raise ValueError(f"Open Targets has no target matching {query!r}")
        drugs = tuple(ot.target_drugs(target))
    finally:
        if client is None:
            ot.close()
    if not drugs:
        raise ValueError(f"Open Targets lists no drugs for {target.symbol}")
    if len(drugs) > max_drugs:
        log.warning("%s has %d drugs; searching the %d at the furthest stage",
                    target.symbol, len(drugs), max_drugs)  # fmt: skip
    terms: dict[str, str] = {}
    for d in drugs[:max_drugs]:
        for t in d.search_terms():
            if len(terms) >= _MAX_TERMS:
                break
            terms.setdefault(t.casefold(), '"' + t.replace('"', "") + '"')
    return target, drugs, " OR ".join(terms.values())


def _drugs_by_trials(
    rows: Iterable[LandscapeRow], top: int | None, *, include_unresolved: bool = False
) -> list[tuple[str, str]]:
    """``(drug key, name)`` pairs, the drugs with the most distinct trials first."""
    trial_counts: dict[str, set[str]] = defaultdict(set)
    names: dict[str, str] = {}
    for r in rows:
        if r.drug_key and (r.resolved or include_unresolved):
            trial_counts[r.drug_key].add(r.nct_id)
            names.setdefault(r.drug_key, r.drug)
    ranked = sorted(trial_counts, key=lambda k: (-len(trial_counts[k]), k))
    return [(k, names[k]) for k in (ranked[:top] if top is not None else ranked)]


def _merge(old: RweProfile | None, new: RweProfile) -> RweProfile:
    if old is None:
        return new
    fresh = {e.source for e in new.evidence}
    evidence = tuple(e for e in old.evidence if e.source not in fresh) + new.evidence
    found = {e.source for e in evidence}
    errors = tuple(dict.fromkeys(e for e in (*old.errors, *new.errors)
                                 if e not in found or e in new.errors))  # fmt: skip
    return replace(old, evidence=evidence, errors=errors)


def _facts(trials: Iterable[TrialSponsor], resolver: AssetResolver | None) -> list[LandscapeRow]:
    trials = list(trials)
    memo = resolve_all(trials, resolver)
    names: dict[str, str] = {}  # drug key -> first name seen, so labels stay consistent
    out: list[LandscapeRow] = []
    seen: set[tuple[str, str, str, str]] = set()

    for t in trials:
        study: Study = t.study
        if not study.nct_id:
            continue
        drugs: list[tuple[str, str, DrugMatch | None, Intervention | None]] = []
        for item in study.interventions:
            for m in memo[intervention_key(item)]:
                k = normalize_key(m.asset_name)
                if k:
                    drugs.append((names.setdefault(k, m.asset_name), k, m, item))
        if not drugs:
            drugs = [("", "", None, None)]
        title_modalities = modality_hints(study.brief_title, study.official_title)

        start = study.start_date.date[:4] if study.start_date and study.start_date.date else None
        for name, k, match, iv in drugs:
            dedupe = (study.nct_id, t.company.casefold(), t.role, k)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            r = match.resolution if match else None
            own = intervention_text(iv) if iv else ()
            routes = route_hints(*own)
            modalities = modality_hints(*own) or (title_modalities if match and not r else ())
            out.append(
                LandscapeRow(
                    nct_id=study.nct_id,
                    company=t.company,
                    sponsor_name=t.sponsor_name,
                    role=t.role,
                    sponsor_class=t.sponsor_class,
                    drug=name,
                    drug_key=k,
                    resolved=r is not None,
                    source=r.source if r else ("unresolved" if match else ""),
                    molecule_type=r.molecule_type if r else None,
                    phase=_phase_label(study.phases),
                    status=study.overall_status,
                    study_type=study.study_type,
                    start_year=start,
                    enrollment=study.enrollment,
                    conditions=study.conditions,
                    title=study.brief_title,
                    url=study.url,
                    official_title=study.official_title,
                    acronym=study.acronym,
                    route="/".join(routes) or None,
                    modality_hint=modalities[0] if modalities else None,
                    arm_role=study.arm_role(iv) if iv else None,
                    masking=study.masking,
                    healthy_volunteers=study.healthy_volunteers,
                    age_groups=study.std_ages,
                    countries=study.countries,
                    site_count=study.site_count,
                    primary_outcomes=study.primary_outcomes,
                )
            )
    return out


def landscape(
    query: str,
    by: SearchBy | str = "keyword",
    *,
    client: CTGovClient | None = None,
    resolver: AssetResolver | None = None,
    collector: RweCollector | None = None,
    rwe_top: int = 25,
    max_studies: int | None = 200,
    sponsor_classes: Iterable[str] | None = (AgencyClass.INDUSTRY,),
    study_query: StudyQuery | None = None,
    condition: str | None = None,
    targets_client: OpenTargetsClient | None = None,
    max_target_drugs: int = 40,
) -> Landscape:
    """Search once and join trials, companies, drugs and (optionally) evidence.

    Args:
        query: what to search for. Keyword, disease and drug searches accept Essie syntax
            (``'"atopic dermatitis" OR eczema'``). A company search takes a name with optional
            aliases after ``|`` (``"Novartis | Novartis Pharmaceuticals"``).
        by: ``keyword`` (all text), ``disease``, ``drug``, ``company`` or ``target``. A
            target search (``"IL13"``, ``"IL-13"``, ``"JAK1"``, an Ensembl ID) finds every drug
            acting on the target in Open Targets and searches trials for their names,
            synonyms and research codes.
        client: reuse a client (default: a new one).
        resolver: resolves drug codes to named drugs. Without one, no lookups are made and each
            drug keeps its cleaned code (``resolved=False``).
        collector: collect real-world evidence for the ``rwe_top`` resolved drugs with the most
            trials. Without one, no evidence is collected.
        max_studies: cap on trials fetched.
        sponsor_classes: for keyword, disease and drug searches, keep sponsors of these classes
            (default industry; ``None`` keeps all, including universities and NIH). A company
            search always keeps the named company.
        study_query: extra search parameters, e.g.
            ``StudyQuery(filter_advanced="AREA[Phase](PHASE2 OR PHASE3)")``.
        condition: only trials for this condition (Essie syntax, ``'"atopic dermatitis"'``).
            For ``by="disease"`` put the disease in ``query`` instead.
        targets_client: for ``by="target"``, reuse an Open Targets client.
        max_target_drugs: for ``by="target"``, search for at most this many drugs (furthest
            clinical stage first), to keep the query a reasonable size.

    Raises:
        ValueError: an empty query, an unknown ``by``, or a target Open Targets doesn't know.
    """
    if not query.strip():
        raise ValueError("query is empty")
    if by not in SEARCH_BY:
        raise ValueError(f"unknown search type {by!r}; choose from {', '.join(SEARCH_BY)}")
    if condition:
        if by == "disease":
            raise ValueError("for by='disease', put the disease in query, not condition")
        study_query = (study_query or StudyQuery()).replace(query_cond=condition)

    found_target: Target | None = None
    target_drugs: tuple[DrugInfo, ...] = ()
    keywords = query
    if by == "target":
        found_target, target_drugs, keywords = _target_query(
            query, targets_client, max_target_drugs
        )

    own_client = client is None
    ct = client or CTGovClient()
    try:
        trials: list[TrialSponsor]
        if by == "company":
            trials = trials_for_companies(
                [Company.parse(query)], client=ct, query=study_query, max_studies=max_studies
            )
        else:
            trials = companies_for_keywords(
                keywords,
                field=SEARCH_BY[by],  # type: ignore[arg-type]
                client=ct,
                query=study_query,
                max_studies=max_studies,
                sponsor_classes=sponsor_classes,
            )
    finally:
        if own_client:
            ct.close()

    rows = _facts(trials, resolver)
    log.info("%s (%s): %d trial rows → %d landscape rows", query, by, len(trials), len(rows))

    result = Landscape(
        query=query, by=by, rows=tuple(rows), target=found_target, target_drugs=target_drugs
    )
    if collector is not None and rwe_top > 0:
        result = result.add_evidence(collector, top=rwe_top)
    return result
