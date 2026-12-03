# SPDX-License-Identifier: Apache-2.0
"""Group trials into a pipeline: company → asset → trials."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .assets.names import normalize_key
from .assets.resolver import AssetResolver, DrugMatch, drug_parts, unresolved_match
from .companies import TrialSponsor
from .frame import require_pandas

if TYPE_CHECKING:
    import pandas as pd

    from .models import Intervention

__all__ = ["PHASE_ORDER", "Pipeline", "PipelineAsset", "build_pipeline", "resolve_all"]

PHASE_ORDER = {"EARLY_PHASE1": 0, "PHASE1": 1, "PHASE2": 2, "PHASE3": 3, "PHASE4": 4, "NA": -1}


def _phase_sort(phases: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(phases), key=lambda p: (PHASE_ORDER.get(p, 99), p)))


@dataclass(frozen=True, slots=True)
class PipelineAsset:
    """One company × asset row of the pipeline."""

    company: str
    asset: str
    asset_key: str
    resolved: bool
    source: str
    source_id: str | None
    molecule_type: str | None
    codes: tuple[str, ...]
    nct_ids: tuple[str, ...]
    phases: tuple[str, ...]
    conditions: tuple[str, ...]
    roles: tuple[str, ...]

    @property
    def n_trials(self) -> int:
        return len(self.nct_ids)

    @property
    def highest_phase(self) -> str | None:
        ranked = [p for p in self.phases if PHASE_ORDER.get(p, -1) >= 0]
        return ranked[-1] if ranked else None

    @property
    def needs_review(self) -> bool:
        """Unresolved: the asset is just its (cleaned) code."""
        return not self.resolved

    def to_row(self, sep: str = "|") -> dict[str, Any]:
        return {
            "company": self.company,
            "asset": self.asset,
            "resolved": self.resolved,
            "needs_review": self.needs_review,
            "source": self.source,
            "source_id": self.source_id,
            "molecule_type": self.molecule_type,
            "codes": sep.join(self.codes),
            "n_trials": self.n_trials,
            "highest_phase": self.highest_phase,
            "phases": sep.join(self.phases),
            "roles": sep.join(self.roles),
            "conditions": sep.join(self.conditions),
            "nct_ids": sep.join(self.nct_ids),
        }


@dataclass(frozen=True, slots=True)
class Pipeline:
    """Result of :func:`build_pipeline`: the assets, plus the drug-level matches behind them."""

    assets: tuple[PipelineAsset, ...]
    drugs: tuple[DrugMatch, ...] = field(default=())

    def asset_rows(self, sep: str = "|") -> list[dict[str, Any]]:
        return [a.to_row(sep) for a in self.assets]

    def drug_rows(self, sep: str = "|") -> list[dict[str, Any]]:
        return [d.to_row(sep) for d in self.drugs]

    def to_frame(self) -> pd.DataFrame:
        pandas = require_pandas()
        frame: pd.DataFrame = pandas.DataFrame(self.asset_rows())
        return frame

    def for_company(self, company: str) -> list[PipelineAsset]:
        key = company.casefold()
        return [a for a in self.assets if a.company.casefold() == key]


InterventionKey = tuple[str, tuple[str, ...], str | None]


def intervention_key(iv: Intervention) -> InterventionKey:
    return (iv.name, iv.other_names, iv.type)


def _unresolved(iv: Intervention) -> list[DrugMatch]:
    """No resolver: every drug stays its cleaned code."""
    matches = (unresolved_match(name, others) for name, others in drug_parts(iv))
    return [m for m in matches if m.code]


def resolve_all(
    trials: Iterable[TrialSponsor], resolver: AssetResolver | None
) -> dict[InterventionKey, list[DrugMatch]]:
    """Resolve every distinct intervention in ``trials`` once (in parallel with a resolver)."""
    distinct: dict[InterventionKey, Intervention] = {}
    for row in trials:
        for iv in row.study.interventions:
            distinct.setdefault(intervention_key(iv), iv)
    if resolver is None:
        return {k: _unresolved(iv) for k, iv in distinct.items()}
    results = resolver.resolve_interventions(distinct.values())
    return dict(zip(distinct, results, strict=True))


@dataclass
class _Acc:
    company: str
    match: DrugMatch
    codes: dict[str, None] = field(default_factory=dict)
    nct_ids: set[str] = field(default_factory=set)
    phases: set[str] = field(default_factory=set)
    conditions: dict[str, None] = field(default_factory=dict)
    roles: set[str] = field(default_factory=set)


def build_pipeline(
    trials: Iterable[TrialSponsor],
    resolver: AssetResolver | None = None,
) -> Pipeline:
    """Group (trial, company, role) rows into company × asset.

    Args:
        trials: from :func:`~trialmap.companies.trials_for_companies` or
            :func:`~trialmap.companies.companies_for_keywords`.
        resolver: resolves drug codes to named assets. Without one, no network lookups are
            made and every asset is its cleaned code (flagged ``needs_review``).

    Drugs that resolve to the same asset merge (``NSC 740`` and ``methotrexate`` → one row);
    unresolved codes merge when equal ignoring case/punctuation.
    """
    trials = list(trials)
    memo = resolve_all(trials, resolver)
    drugs: dict[tuple[str, tuple[str, ...]], DrugMatch] = {}
    groups: dict[tuple[str, str], _Acc] = {}

    for row in trials:
        study = row.study
        for iv in study.interventions:
            for match in memo[intervention_key(iv)]:
                drugs.setdefault((match.intervention, match.candidates), match)
                gkey = (row.company.casefold(), match.asset_key)
                acc = groups.get(gkey)
                if acc is None:
                    acc = groups[gkey] = _Acc(company=row.company, match=match)
                acc.codes[match.code] = None
                if study.nct_id:
                    acc.nct_ids.add(study.nct_id)
                acc.phases.update(study.phases)
                acc.conditions.update(dict.fromkeys(study.conditions))
                acc.roles.add(row.role)

    assets = []
    for (_, key), acc in groups.items():
        r = acc.match.resolution
        assets.append(
            PipelineAsset(
                company=acc.company,
                asset=acc.match.asset_name,
                asset_key=key,
                resolved=r is not None,
                source=r.source if r else "unresolved",
                source_id=r.source_id if r else None,
                molecule_type=r.molecule_type if r else None,
                codes=tuple(sorted(acc.codes, key=normalize_key)),
                nct_ids=tuple(sorted(acc.nct_ids)),
                phases=_phase_sort(acc.phases),
                conditions=tuple(sorted(acc.conditions, key=str.casefold)),
                roles=tuple(sorted(acc.roles)),
            )
        )
    assets.sort(key=lambda a: (a.company.casefold(), -a.n_trials, a.asset_key))
    return Pipeline(assets=tuple(assets), drugs=tuple(drugs.values()))
