# SPDX-License-Identifier: Apache-2.0
"""Chain resolvers, cache their answers, and map interventions to assets."""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

import httpx

from ..exceptions import APIError, ResolverError
from ..models import Intervention
from .base import Resolution, Resolver
from .cache import MemoryCache, ResolutionCache, SQLiteCache
from .names import (
    candidate_names,
    clean_name,
    is_drug_intervention,
    is_non_asset,
    lookup_key,
    normalize_key,
    split_combination,
)

if TYPE_CHECKING:
    from types import TracebackType

    from typing_extensions import Self

__all__ = ["DEFAULT_WORKERS", "AssetResolver", "DrugMatch", "drug_parts", "unresolved_match"]

log = logging.getLogger("trialmap.assets")

DEFAULT_WORKERS = 8
"""Drugs looked up at the same time by :meth:`AssetResolver.resolve_many`. Each resolver's own
rate limit still applies, so this only overlaps the time spent waiting for answers."""

_T = TypeVar("_T")
_R = TypeVar("_R")


@dataclass(frozen=True, slots=True)
class DrugMatch:
    """The outcome of resolving one drug intervention.

    Attributes:
        intervention: the intervention name as registered.
        code: the cleaned primary name (what an unresolved asset is called).
        candidates: every name that was tried, in order.
        resolution: the hit, or ``None``.
        errors: resolvers that failed transiently for this drug (result may be incomplete).
    """

    intervention: str
    code: str
    candidates: tuple[str, ...]
    resolution: Resolution | None
    errors: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.resolution is not None

    @property
    def asset_name(self) -> str:
        """Resolved name, or the cleaned code itself when unresolved."""
        return self.resolution.asset_name if self.resolution else self.code

    @property
    def asset_key(self) -> str:
        """Grouping key: punctuation/case-insensitive, so ``ABC-2113`` and ``ABC 2113`` merge."""
        return normalize_key(self.asset_name)

    @property
    def needs_review(self) -> bool:
        return self.resolution is None

    def to_row(self, sep: str = "|") -> dict[str, Any]:
        r = self.resolution
        return {
            "intervention": self.intervention,
            "code": self.code,
            "candidates": sep.join(self.candidates),
            "asset": self.asset_name,
            "resolved": self.resolved,
            "source": r.source if r else "unresolved",
            "source_id": r.source_id if r else None,
            "url": r.url if r else None,
            "matched_on": r.matched_on if r else None,
            "molecule_type": r.molecule_type if r else None,
            "max_phase": r.max_phase if r else None,
            "synonyms": sep.join(r.synonyms) if r else None,
            "errors": sep.join(self.errors),
        }


class AssetResolver:
    """Resolve drug codes to named assets by trying resolvers in order.

    For each candidate name (intervention name first, then its ``otherNames``), every resolver
    is tried in order; the first hit wins.

    Args:
        resolvers: the chain. Default: ``[ChemblResolver(), PubChemResolver()]``.
        cache: ``True`` → persistent :class:`SQLiteCache` in the user cache dir;
            ``False`` → in-memory only; or any :class:`ResolutionCache` instance.
        user_agent: passed to the default resolvers.
        workers: how many drugs :meth:`resolve_many` and :meth:`resolve_interventions` look up
            at the same time (default 8; 1 = one at a time). Each resolver's rate limit still
            applies, and a resolver with a ``max_concurrency`` attribute (ChEMBL: 3) never gets
            more requests than that at once.

    >>> with AssetResolver() as r:                                   # doctest: +SKIP
    ...     r.resolve("NSC 740").asset_name
    'methotrexate'
    """

    def __init__(
        self,
        resolvers: Sequence[Resolver] | None = None,
        *,
        cache: ResolutionCache | bool = True,
        user_agent: str | None = None,
        workers: int = DEFAULT_WORKERS,
    ) -> None:
        if workers < 1:
            raise ValueError("workers must be at least 1")
        self.workers = workers
        if resolvers is None:
            from .sources import ChemblResolver, PubChemResolver

            resolvers = [
                ChemblResolver(user_agent=user_agent),
                PubChemResolver(user_agent=user_agent),
            ]
        if not resolvers:
            raise ValueError("at least one resolver is required")
        names = [r.name for r in resolvers]
        if len(set(names)) != len(names):
            raise ValueError(f"resolver names must be unique (they key the cache): {names}")
        self.resolvers: list[Resolver] = list(resolvers)
        if cache is True:
            self.cache: ResolutionCache = SQLiteCache()
        elif cache is False:
            self.cache = MemoryCache()
        else:
            self.cache = cache
        self._memo = MemoryCache()
        self._gates: dict[str, threading.BoundedSemaphore] = {}
        for r in self.resolvers:
            limit = getattr(r, "max_concurrency", None)
            if isinstance(limit, int) and limit > 0:
                self._gates[r.name] = threading.BoundedSemaphore(limit)

    # ------------------------------------------------------------------ lifecycle

    def close(self) -> None:
        for r in self.resolvers:
            close = getattr(r, "close", None)
            if callable(close):
                close()
        close_cache = getattr(self.cache, "close", None)
        if callable(close_cache):
            close_cache()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ lookups

    def _lookup_one(self, resolver: Resolver, name: str) -> Resolution | None:
        """Cached lookup of one name in one resolver. Raises ResolverError on failure."""
        key = lookup_key(name)
        for cache in (self._memo, self.cache):
            found, value = cache.get(resolver.name, key)
            if found:
                if cache is not self._memo:
                    self._memo.set(resolver.name, key, value)
                return value
        gate = self._gates.get(resolver.name)
        try:
            if gate is None:
                value = resolver.lookup(name)
            else:
                with gate:
                    value = resolver.lookup(name)
        except (ResolverError, httpx.HTTPError, APIError) as exc:
            raise ResolverError(str(exc)) from exc
        self._memo.set(resolver.name, key, value)
        self.cache.set(resolver.name, key, value)
        return value

    def resolve_candidates(
        self, candidates: Sequence[str]
    ) -> tuple[Resolution | None, tuple[str, ...]]:
        """Try each candidate on each resolver. Returns ``(resolution, failed_resolvers)``."""
        errors: list[str] = []
        for cand in candidates:
            for resolver in self.resolvers:
                try:
                    hit = self._lookup_one(resolver, cand)
                except ResolverError as exc:
                    log.warning("%s lookup of %r failed: %s", resolver.name, cand, exc)
                    if resolver.name not in errors:
                        errors.append(resolver.name)
                    continue
                if hit is not None:
                    return dataclasses.replace(hit, matched_on=cand), tuple(errors)
        return None, tuple(errors)

    def resolve(self, name: str, other_names: Sequence[str] = ()) -> DrugMatch:
        """Resolve one drug name (and optional synonyms/codes for the same drug).

        >>> r.resolve("10-1074").asset_name                           # doctest: +SKIP
        'zinlirvimab'
        """
        candidates = candidate_names(name, other_names)
        # No candidates means the name was only noise ("10 mg", "Placebo"): code stays empty.
        code = candidates[0] if candidates else ""
        resolution, errors = self.resolve_candidates(candidates)
        return DrugMatch(
            intervention=name,
            code=code,
            candidates=tuple(candidates),
            resolution=resolution,
            errors=errors,
        )

    def resolve_intervention(
        self, intervention: Intervention | Mapping[str, Any]
    ) -> list[DrugMatch]:
        """Resolve a study intervention to zero or more assets (see :func:`drug_parts`)."""
        matches = (self.resolve(name, others) for name, others in drug_parts(intervention))
        return [m for m in matches if m.code]

    # ------------------------------------------------------------------ batches

    def _map(self, fn: Callable[[_T], _R], items: Sequence[_T]) -> list[_R]:
        if self.workers == 1 or len(items) < 2:
            return [fn(i) for i in items]
        with ThreadPoolExecutor(
            max_workers=min(self.workers, len(items)), thread_name_prefix="trialmap-resolve"
        ) as pool:
            return list(pool.map(fn, items))

    def resolve_many(self, drugs: Iterable[tuple[str, Sequence[str]]]) -> list[DrugMatch]:
        """Resolve several drugs at once: ``[(name, other_names), ...]``.

        Same results, in the same order, as calling :meth:`resolve` for each, but up to
        ``workers`` drugs are looked up at the same time and repeated names only once. Within
        one drug the candidates are still tried in order, so the first hit still wins.

        A drug left unresolved because a resolver failed (``errors``, e.g. a busy server) is
        looked up once more, one at a time, after the parallel pass.
        """
        items = [(name, tuple(others)) for name, others in drugs]
        unique = list(dict.fromkeys(items))
        results = self._map(lambda item: self.resolve(item[0], item[1]), unique)
        if self.workers > 1:
            for i, m in enumerate(results):
                if m.errors and not m.resolved:
                    log.info("retrying %r after %s failed", m.intervention, ", ".join(m.errors))
                    results[i] = self.resolve(*unique[i])
        by_item = dict(zip(unique, results, strict=True))
        return [by_item[item] for item in items]

    def resolve_interventions(
        self, interventions: Iterable[Intervention | Mapping[str, Any]]
    ) -> list[list[DrugMatch]]:
        """:meth:`resolve_intervention` for each intervention, looked up in parallel."""
        parts = [drug_parts(iv) for iv in interventions]
        flat = self.resolve_many(p for ps in parts for p in ps)
        out: list[list[DrugMatch]] = []
        i = 0
        for ps in parts:
            out.append([m for m in flat[i : i + len(ps)] if m.code])
            i += len(ps)
        return out


def drug_parts(intervention: Intervention | Mapping[str, Any]) -> list[tuple[str, tuple[str, ...]]]:
    """The drug name(s) in an intervention, each with the synonyms that apply to it.

    Returns ``[]`` for non-drug types (devices, procedures, behavioural...) and for
    placebo/vehicle/standard-of-care/sham. Multi-product names (``"A + B"``,
    ``"NSC 740; Placebo"``) are split and placebo-like parts dropped; ``otherNames`` are only
    kept when a single product remains, since otherwise it is unknown which one they belong to.
    """
    iv = (
        intervention
        if isinstance(intervention, Intervention)
        else Intervention.from_raw(intervention)
    )
    if not is_drug_intervention(iv.type) or not iv.name:
        return []
    parts = [p for p in split_combination(iv.name) if clean_name(p) and not is_non_asset(p)]
    if len(parts) == 1:
        return [(parts[0], iv.other_names)]
    return [(part, ()) for part in parts]


def unresolved_match(name: str, other_names: Sequence[str] = ()) -> DrugMatch:
    """A :class:`DrugMatch` without any lookup: the asset is the cleaned code."""
    candidates = candidate_names(name, other_names)
    return DrugMatch(name, candidates[0] if candidates else "", tuple(candidates), None)
