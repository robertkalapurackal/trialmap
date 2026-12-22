# SPDX-License-Identifier: Apache-2.0
"""Collect evidence for drugs from several sources, and join it onto a pipeline."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..exceptions import EvidenceError
from .base import Evidence, EvidenceSource, Scalar
from .cache import EvidenceCache, MemoryEvidenceCache, SQLiteEvidenceCache
from .sources import (
    CtgovObservationalSource,
    FdaAdverseEventsSource,
    FdaApprovalsSource,
    PubMedSource,
)

if TYPE_CHECKING:
    import pandas as pd

    from ..pipeline import Pipeline

__all__ = ["RweCollector", "RweProfile", "pipeline_rwe"]

log = logging.getLogger("trialmap.rwe")


def _key(drug: str) -> str:
    return " ".join(drug.casefold().split())


def _cache_key(source: EvidenceSource, drug: str) -> str:
    """The cache key: the drug, plus the source's ``cache_scope`` when it has one. A source
    whose answer depends on more than the drug (``PubMedSource(condition=...)``) sets it, so
    two searches never share an entry; the source name stays the same."""
    scope = getattr(source, "cache_scope", None)
    return f"{_key(drug)}|{scope}" if scope else _key(drug)


@dataclass(frozen=True, slots=True)
class RweProfile:
    """Everything collected for one drug: one :class:`Evidence` per source that answered,
    plus the names of sources that failed (``errors``)."""

    drug: str
    evidence: tuple[Evidence, ...] = ()
    errors: tuple[str, ...] = ()

    def get(self, source: str) -> Evidence | None:
        return next((e for e in self.evidence if e.source == source), None)

    def to_row(self) -> dict[str, Any]:
        """One flat row: ``drug``, then ``<source>_<metric>`` columns, then ``rwe_errors``."""
        row: dict[str, Any] = {"drug": self.drug}
        for e in self.evidence:
            for metric, value in e.metrics.items():
                row[f"{e.source}_{metric}"] = value
        row["rwe_errors"] = "|".join(self.errors)
        return row


class RweCollector:
    """Runs a chain of :class:`EvidenceSource` s for each drug, with caching.

    Args:
        sources: default: ClinicalTrials.gov observational studies, FDA approvals, FAERS
            adverse events and PubMed.
        cache: ``True`` → persistent :class:`SQLiteEvidenceCache`; ``False`` → in-memory only;
            or any :class:`EvidenceCache`.
        user_agent: passed to the default sources.

    A source that fails is recorded in :attr:`RweProfile.errors` and tried again next time;
    the other sources still run.

    >>> with RweCollector() as rwe:                                  # doctest: +SKIP
    ...     rwe.collect("methotrexate").get("fda_approvals").metrics["approved_us"]
    True
    """

    def __init__(
        self,
        sources: Sequence[EvidenceSource] | None = None,
        *,
        cache: bool | EvidenceCache = True,
        user_agent: str | None = None,
    ) -> None:
        self.sources: list[EvidenceSource] = (
            list(sources)
            if sources is not None
            else [
                CtgovObservationalSource(user_agent=user_agent),
                FdaApprovalsSource(user_agent=user_agent),
                FdaAdverseEventsSource(user_agent=user_agent),
                PubMedSource(user_agent=user_agent),
            ]
        )
        names = [s.name for s in self.sources]
        if len(set(names)) != len(names):
            raise ValueError(f"source names must be unique: {names}")
        self.cache: EvidenceCache
        if cache is True:
            self.cache = SQLiteEvidenceCache()
        elif cache is False:
            self.cache = MemoryEvidenceCache()
        else:
            self.cache = cache

    def collect(self, drug: str) -> RweProfile:
        found: list[Evidence] = []
        errors: list[str] = []
        for source in self.sources:
            key = _cache_key(source, drug)
            cached = self.cache.get(source.name, key)
            if cached is not None:
                found.append(cached)
                continue
            try:
                evidence = source.fetch(drug)
            except EvidenceError as exc:
                log.warning("%s failed for %r: %s", source.name, drug, exc)
                errors.append(source.name)
                continue
            self.cache.set(source.name, key, evidence)
            found.append(evidence)
        return RweProfile(drug=drug, evidence=tuple(found), errors=tuple(errors))

    def collect_many(self, drugs: Iterable[str]) -> list[RweProfile]:
        """One profile per distinct drug (ignoring case), in first-seen order."""
        seen: dict[str, str] = {}
        for d in drugs:
            seen.setdefault(_key(d), d)
        return [self.collect(d) for d in seen.values()]

    def close(self) -> None:
        for s in self.sources:
            close = getattr(s, "close", None)
            if callable(close):
                close()
        close_cache = getattr(self.cache, "close", None)
        if callable(close_cache):
            close_cache()

    def __enter__(self) -> RweCollector:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


@dataclass(frozen=True, slots=True)
class PipelineRwe:
    """Result of :func:`pipeline_rwe`: one row per pipeline asset, and the profiles."""

    rows: tuple[dict[str, Scalar], ...]
    profiles: tuple[RweProfile, ...]

    def to_frame(self) -> pd.DataFrame:
        from ..frame import require_pandas

        frame: pd.DataFrame = require_pandas().DataFrame(list(self.rows))
        return frame


def pipeline_rwe(
    pipeline: Pipeline, collector: RweCollector, *, include_unresolved: bool = False
) -> PipelineRwe:
    """Add real-world evidence to each company × asset row of a pipeline.

    Each distinct asset is looked up once. Unresolved assets are skipped unless
    ``include_unresolved`` is set: a research code (``ABC-123``) is rarely in FDA or PubMed
    data, so looking it up mostly costs requests.
    """
    assets = [a for a in pipeline.assets if a.resolved or include_unresolved]
    by_key = {_key(p.drug): p for p in collector.collect_many(a.asset for a in assets)}
    rows: list[dict[str, Scalar]] = []
    for a in assets:
        profile = by_key[_key(a.asset)]
        row: dict[str, Scalar] = {
            "company": a.company,
            "asset": a.asset,
            "resolved": a.resolved,
            "n_trials": a.n_trials,
            "highest_phase": a.highest_phase,
        }
        row.update({k: v for k, v in profile.to_row().items() if k != "drug"})
        rows.append(row)
    return PipelineRwe(rows=tuple(rows), profiles=tuple(by_key.values()))
