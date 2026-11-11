# SPDX-License-Identifier: Apache-2.0
"""The evidence model and the source interface: implement :class:`EvidenceSource` to add one."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

__all__ = ["Evidence", "EvidenceSource", "Scalar"]

Scalar = str | int | float | bool | None
"""A metric value: anything that fits in one CSV cell."""


@dataclass(frozen=True, slots=True)
class Evidence:
    """What one source says about one drug.

    Attributes:
        source: the source's name (``"fda_adverse_events"``, ``"pubmed"``...).
        query: the drug name that was looked up.
        metrics: flat summary values, e.g. ``{"n_reports": 494382, "n_serious": 360195}``.
            Zero counts are real answers ("no FDA approvals"), not errors.
        items: detail records behind the metrics (top reactions, recent studies...), each a
            flat mapping.
        url: a page where a person can see the same data.
        data_updated: the source's own "last updated" date, when it reports one.
        retrieved: ISO date the data was fetched (keep it with your outputs).
    """

    source: str
    query: str
    metrics: Mapping[str, Scalar]
    items: tuple[Mapping[str, Scalar], ...] = ()
    url: str | None = None
    data_updated: str | None = None
    retrieved: str = field(default="")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "query": self.query,
            "metrics": dict(self.metrics),
            "items": [dict(i) for i in self.items],
            "url": self.url,
            "data_updated": self.data_updated,
            "retrieved": self.retrieved,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Evidence:
        return cls(
            source=str(d["source"]),
            query=str(d["query"]),
            metrics=dict(d.get("metrics") or {}),
            items=tuple(dict(i) for i in d.get("items") or ()),
            url=d.get("url"),
            data_updated=d.get("data_updated"),
            retrieved=str(d.get("retrieved") or ""),
        )


@runtime_checkable
class EvidenceSource(Protocol):
    """Anything with a ``name`` and a ``fetch`` method.

    ``fetch`` gets one drug name (normally an INN from asset resolution, e.g.
    ``"methotrexate"``) and returns an :class:`Evidence`, using zero counts when the source has
    nothing on the drug. It raises :class:`~trialmap.exceptions.EvidenceError` for transient
    failures, which are not cached.

    Example — a licensed in-house dataset::

        class InHouseClaims:
            name = "claims"

            def fetch(self, drug: str) -> Evidence:
                n = MY_DB.count_patients(drug)
                return Evidence(self.name, drug, {"n_patients": n})
    """

    @property
    def name(self) -> str: ...

    def fetch(self, drug: str) -> Evidence: ...
