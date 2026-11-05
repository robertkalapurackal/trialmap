# SPDX-License-Identifier: Apache-2.0
"""The resolver interface: implement :class:`Resolver` to plug in your own source."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

__all__ = ["Resolution", "Resolver"]


@dataclass(frozen=True, slots=True)
class Resolution:
    """A drug name resolved to a named asset.

    Attributes:
        asset_name: preferred name, e.g. ``"methotrexate"`` (INN where the source has one).
        source: resolver that produced it (``"chembl"``, ``"pubchem"``, ``"nci_evs"``...).
        source_id: identifier in that source (``CHEMBL2364648``, ``CID162462321``, ``C150390``),
            for attribution and follow-up.
        url: human-readable page for ``source_id``.
        molecule_type: e.g. ``"Antibody"``, ``"Small molecule"`` (ChEMBL only).
        max_phase: highest development phase in the source (ChEMBL only; 4 = approved).
        synonyms: other names/codes the source knows.
        matched_on: which candidate name produced the hit (set by :class:`AssetResolver`).
    """

    asset_name: str
    source: str
    source_id: str | None = None
    url: str | None = None
    molecule_type: str | None = None
    max_phase: float | None = None
    synonyms: tuple[str, ...] = ()
    matched_on: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["synonyms"] = list(self.synonyms)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Resolution:
        fields = {f.name for f in dataclasses.fields(cls)}
        kwargs = {k: v for k, v in d.items() if k in fields}
        kwargs["synonyms"] = tuple(kwargs.get("synonyms") or ())
        return cls(**kwargs)


@runtime_checkable
class Resolver(Protocol):
    """Anything with a ``name`` and a ``lookup`` method.

    ``lookup`` gets one already-cleaned candidate name and returns:

    * a :class:`Resolution` on a match,
    * ``None`` for a definite "not found" (cached as a miss),
    * or raises :class:`~trialmap.exceptions.ResolverError` for transient failures (not cached;
      the next resolver in the chain is tried).

    Example — an internal pipeline list::

        class InternalPipeline:
            name = "internal"

            def lookup(self, name: str) -> Resolution | None:
                asset = MY_TABLE.get(name.upper())
                return Resolution(asset, source=self.name) if asset else None
    """

    @property
    def name(self) -> str: ...

    def lookup(self, name: str) -> Resolution | None: ...
