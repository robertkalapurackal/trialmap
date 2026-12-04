# SPDX-License-Identifier: Apache-2.0
"""Loss of exclusivity: which approved drugs in a landscape lose US protection soon, and which
drugs in phase 3 are ready to take their place.

It needs a :class:`~trialmap.landscape.Landscape` with patent evidence
(:class:`~trialmap.rwe.FdaExclusivitySource`) for its drugs::

    from trialmap.landscape import landscape
    from trialmap.loe import loe_report
    from trialmap.rwe import FdaExclusivitySource, RweCollector

    ls = landscape('"atopic dermatitis"', by="disease", resolver=resolver)
    ls = ls.add_evidence(RweCollector([FdaExclusivitySource()]))
    report = loe_report(ls, within_years=3)
    report.expiring      # approved drugs whose protection ends within 3 years
    report.challengers   # drugs not yet approved in the US with phase 3 trials
    report.to_csv("ad")  # ad_loe_drugs.csv, ad_loe_challengers.csv

"Same disease" is not "same mechanism": a challenger is a drug in phase 3 for the landscape's
search, not necessarily a like-for-like replacement. Add mechanism evidence
(:class:`~trialmap.rwe.MechanismSource`) and each drug gets its targets, and each challenger
``same_target_as``: the approved drugs it competes with most directly.

The dates are estimates from listed patents and exclusivities; litigation and settlements are
not in FDA's data.
"""

from __future__ import annotations

import csv
import datetime as dt
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .pipeline import PHASE_ORDER

if TYPE_CHECKING:
    import pandas as pd

    from .landscape import Landscape, LandscapeRow
    from .rwe import Scalar

__all__ = [
    "ACTIVE_STATUSES",
    "Challenger",
    "LoeDrug",
    "LoeReport",
    "loe_report",
]

SOURCE = "fda_exclusivity"

ACTIVE_STATUSES = frozenset(
    {"RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION", "ACTIVE_NOT_RECRUITING"}
)
"""Trial statuses that count as "in phase 3 now". ``COMPLETED`` is added by default too: a
finished phase 3 is the step before filing."""

Group = Literal["expiring", "already_open", "protected", "no_date"]
Basis = Literal["core", "protected_until"]

GROUP_LABELS: Mapping[str, str] = {
    "expiring": "loses protection in the window",
    "already_open": "generics or biosimilars already approved, or protection ended",
    "protected": "protected beyond the window",
    "no_date": "approved, but no listed patent or exclusivity date",
}


@dataclass(frozen=True, slots=True)
class LoeDrug:
    """An approved (US-listed) drug in the landscape, with its protection dates.

    Attributes:
        group: ``expiring`` (the date falls in the window), ``already_open`` (generics or
            biosimilars approved, or the date has passed), ``protected`` (after the window) or
            ``no_date``.
        date: the date the grouping used (see ``basis`` in :func:`loe_report`).
        years_left: from ``today`` to ``date``; negative when it has passed.
    """

    drug: str
    group: str
    date: str | None
    years_left: float | None
    core_expiry: str | None
    protected_until: str | None
    brand_names: str
    applications: str
    listed_in: str
    generics_marketed: bool
    n_generics: int
    n_biosimilars: int
    n_trials: int
    highest_phase: str | None
    companies: str
    targets: str = ""

    def to_row(self) -> dict[str, Scalar]:
        return {f: getattr(self, f) for f in self.__slots__}


@dataclass(frozen=True, slots=True)
class Challenger:
    """A drug with phase 3 trials in the landscape that is not (yet) approved in the US.

    Attributes:
        checked: whether FDA data was looked up for it. Unresolved names are listed because
            pipeline drugs often only have a code; look them up too
            (``add_evidence(..., include_unresolved=True)``) so that an unresolved brand name
            of an approved drug drops out.
        statuses: trial statuses with counts, ``"RECRUITING 3; COMPLETED 1"``.
        targets: gene symbols, when mechanism evidence was collected.
        same_target_as: approved drugs in the landscape that share a target, those losing
            protection in the window first (``"dupilumab (expiring); ..."``).
    """

    drug: str
    resolved: bool
    molecule_type: str | None
    companies: str
    n_phase3_trials: int
    statuses: str
    latest_start_year: str | None
    nct_ids: str
    checked: bool
    targets: str = ""
    same_target_as: str = ""

    def to_row(self) -> dict[str, Scalar]:
        return {f: getattr(self, f) for f in self.__slots__}


@dataclass(frozen=True, slots=True)
class LoeReport:
    """Result of :func:`loe_report`.

    Attributes:
        drugs: every approved drug in the landscape, soonest date first.
        challengers: unapproved drugs with phase 3 trials, most trials first.
        not_checked: resolved drugs without patent evidence (add it with
            :meth:`Landscape.add_evidence`). They are in neither list: they may be approved.
    """

    query: str
    within_years: float
    basis: str
    today: str
    cutoff: str
    drugs: tuple[LoeDrug, ...]
    challengers: tuple[Challenger, ...]
    not_checked: tuple[str, ...] = ()

    @property
    def expiring(self) -> tuple[LoeDrug, ...]:
        return tuple(d for d in self.drugs if d.group == "expiring")

    @property
    def already_open(self) -> tuple[LoeDrug, ...]:
        return tuple(d for d in self.drugs if d.group == "already_open")

    def summary(self) -> dict[str, int]:
        counts = Counter(d.group for d in self.drugs)
        return {
            "expiring": counts["expiring"],
            "already_open": counts["already_open"],
            "protected": counts["protected"],
            "no_date": counts["no_date"],
            "challengers": len(self.challengers),
            "not_checked": len(self.not_checked),
        }

    def drug_rows(self) -> list[dict[str, Scalar]]:
        return [d.to_row() for d in self.drugs]

    def challenger_rows(self) -> list[dict[str, Scalar]]:
        return [c.to_row() for c in self.challengers]

    def to_csv(self, prefix: str | Path) -> tuple[Path, Path]:
        """Write ``<prefix>_loe_drugs.csv`` and ``<prefix>_loe_challengers.csv``."""
        paths = (Path(f"{prefix}_loe_drugs.csv"), Path(f"{prefix}_loe_challengers.csv"))
        for path, rows, fields in (
            (paths[0], self.drug_rows(), LoeDrug.__slots__),
            (paths[1], self.challenger_rows(), Challenger.__slots__),
        ):
            with path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(fields))
                writer.writeheader()
                writer.writerows(rows)
        return paths

    def to_frames(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        """``(drugs, challengers)`` as DataFrames (needs pandas)."""
        from .frame import require_pandas

        pd = require_pandas()
        return (
            pd.DataFrame(self.drug_rows(), columns=list(LoeDrug.__slots__)),
            pd.DataFrame(self.challenger_rows(), columns=list(Challenger.__slots__)),
        )


def _add_years(day: dt.date, years: float) -> dt.date:
    return day + dt.timedelta(days=round(years * 365.25))


def _highest_phase(rows: Iterable[LandscapeRow]) -> str | None:
    phases = {p for r in rows for p in r.phase.split("/") if PHASE_ORDER.get(p, -1) >= 0}
    return max(phases, key=lambda p: PHASE_ORDER[p], default=None)


def _companies(rows: Iterable[LandscapeRow]) -> str:
    """Lead sponsors first, then collaborators, each most trials first."""
    counts: Counter[tuple[int, str]] = Counter()
    for r in {(r.nct_id, r.company, r.role): r for r in rows}.values():
        counts[(0 if r.role == "lead" else 1, r.company)] += 1
    ranked = sorted(counts, key=lambda k: (k[0], -counts[k], k[1].casefold()))
    return "|".join(dict.fromkeys(name for _, name in ranked))


def loe_report(
    landscape: Landscape,
    within_years: float = 3,
    *,
    basis: Basis = "core",
    phases: Iterable[str] = ("PHASE3",),
    statuses: Iterable[str] | None = (*ACTIVE_STATUSES, "COMPLETED"),
    same_target_only: bool = False,
    today: dt.date | None = None,
) -> LoeReport:
    """Approved drugs losing US protection within ``within_years``, and the phase 3
    challengers in the same landscape.

    Args:
        landscape: a landscape with :class:`~trialmap.rwe.FdaExclusivitySource` evidence.
        within_years: the window, from ``today``.
        basis: which date decides the window. ``core`` (default): the drug-substance patent
            or, for a biologic, the 12-year exclusivity; the date generics and biosimilars are
            usually expected. ``protected_until``: the latest listed patent or exclusivity of
            any kind (formulation, method of use, orphan), a later and more cautious date.
            ``core`` falls back to ``protected_until`` when a drug has no core date.
        phases: a trial counts when any of its phases is one of these (a ``PHASE2/PHASE3``
            trial counts as phase 3).
        statuses: trial statuses that count (``None`` = any). Default: active or completed.
        same_target_only: keep only challengers that share a target with a drug losing
            protection in the window (needs mechanism evidence).
        today: for reproducible reports.

    Raises:
        ValueError: no drug in the landscape has patent evidence.
    """
    if basis not in ("core", "protected_until"):
        raise ValueError(f"basis must be 'core' or 'protected_until', not {basis!r}")
    if not any(p.get(SOURCE) for p in landscape.evidence.values()):
        raise ValueError(
            "the landscape has no patent evidence: add it first with "
            "ls.add_evidence(RweCollector([FdaExclusivitySource()]))"
        )
    day = today or dt.date.today()
    today_iso = day.isoformat()
    cutoff = _add_years(day, within_years).isoformat()
    phase_set = set(phases)
    status_set = set(statuses) if statuses is not None else None

    by_drug: dict[str, list[LandscapeRow]] = defaultdict(list)
    for r in landscape.rows:
        if r.drug_key:
            by_drug[r.drug_key].append(r)

    targets = landscape._targets()  # drug key -> gene symbols (mechanism evidence)
    drugs: list[LoeDrug] = []
    challengers: list[Challenger] = []
    not_checked: list[str] = []
    for key, rows in by_drug.items():
        first = rows[0]
        profile = landscape.evidence.get(key)
        evidence = profile.get(SOURCE) if profile is not None else None
        if evidence is None and first.resolved:
            # Unknown: it may well be approved, so it is neither an incumbent nor a challenger.
            not_checked.append(first.drug)
            continue
        m = evidence.metrics if evidence is not None else {}

        if m.get("listed_in"):
            drug = _loe_drug(
                first.drug, m, rows, basis=basis, day=day, today_iso=today_iso, cutoff=cutoff
            )
            drugs.append(replace(drug, targets="; ".join(targets.get(key, ()))))
            continue

        p3 = [r for r in rows
              if phase_set & set(r.phase.split("/"))
              and (status_set is None or (r.status or "") in status_set)]  # fmt: skip
        if not p3:
            continue
        trial_status = {r.nct_id: r.status or "UNKNOWN" for r in p3}
        status_counts = Counter(trial_status.values())
        years = [r.start_year for r in p3 if r.start_year]
        challengers.append(
            Challenger(
                drug=first.drug,
                resolved=first.resolved,
                molecule_type=first.molecule_type,
                companies=_companies(p3),
                n_phase3_trials=len(trial_status),
                statuses="; ".join(f"{s} {n}" for s, n in status_counts.most_common()),
                latest_start_year=max(years) if years else None,
                nct_ids="|".join(sorted(trial_status)),
                checked=evidence is not None,
                targets="; ".join(targets.get(key, ())),
            )
        )

    challengers = [replace(c, same_target_as=_same_target(c, drugs)) for c in challengers]
    if same_target_only:
        challengers = [c for c in challengers if "(expiring)" in c.same_target_as]

    order = {"expiring": 0, "already_open": 1, "protected": 2, "no_date": 3}
    drugs.sort(key=lambda d: (order[d.group], d.date or "9999", d.drug.casefold()))
    challengers.sort(key=lambda c: (-c.n_phase3_trials, not c.resolved, c.drug.casefold()))
    return LoeReport(
        query=landscape.query,
        within_years=within_years,
        basis=basis,
        today=today_iso,
        cutoff=cutoff,
        drugs=tuple(drugs),
        challengers=tuple(challengers),
        not_checked=tuple(sorted(not_checked, key=str.casefold)),
    )


def _same_target(challenger: Challenger, drugs: Iterable[LoeDrug]) -> str:
    mine = set(filter(None, challenger.targets.split("; ")))
    if not mine:
        return ""
    shared = [d for d in drugs if mine & set(filter(None, d.targets.split("; ")))]
    order = {"expiring": 0, "protected": 1, "no_date": 2, "already_open": 3}
    shared.sort(key=lambda d: (order[d.group], d.date or "9999", d.drug.casefold()))
    return "; ".join(f"{d.drug} ({d.group})" for d in shared)


def _loe_drug(
    name: str,
    m: Mapping[str, Any],
    rows: list[LandscapeRow],
    *,
    basis: str,
    day: dt.date,
    today_iso: str,
    cutoff: str,
) -> LoeDrug:
    protected = m.get("protected_until") or None
    core = m.get("core_expiry") or None
    date = (core or protected) if basis == "core" else protected
    competition = bool(m.get("generics_marketed")) or int(m.get("n_biosimilars") or 0) > 0
    group: Group
    if competition or (date is not None and date < today_iso):
        group = "already_open"
    elif date is None:
        group = "no_date"
    elif date <= cutoff:
        group = "expiring"
    else:
        group = "protected"
    years_left = (
        round((dt.date.fromisoformat(date) - day).days / 365.25, 1) if date is not None else None
    )
    return LoeDrug(
        drug=name,
        group=group,
        date=date,
        years_left=years_left,
        core_expiry=core,
        protected_until=protected,
        brand_names=str(m.get("brand_names") or ""),
        applications=str(m.get("applications") or ""),
        listed_in=str(m.get("listed_in") or ""),
        generics_marketed=bool(m.get("generics_marketed")),
        n_generics=int(m.get("n_generics") or 0),
        n_biosimilars=int(m.get("n_biosimilars") or 0),
        n_trials=len({r.nct_id for r in rows}),
        highest_phase=_highest_phase(rows),
        companies=_companies(rows),
    )
