# SPDX-License-Identifier: Apache-2.0
"""Mechanism of action and targets as an evidence source (Open Targets).

Like :class:`~trialmap.rwe.FdaExclusivitySource`, this is not real-world evidence: it is a fact
about the drug that plugs into :class:`~trialmap.rwe.RweCollector`,
:func:`~trialmap.rwe.pipeline_rwe` and :meth:`~trialmap.landscape.Landscape.add_evidence`, so
targets appear as columns next to trials, pipelines and patents.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Iterable

import httpx

from ..exceptions import APIError, EvidenceError
from ..targets.opentargets import DrugInfo, OpenTargetsClient, OpenTargetsError
from .base import Evidence, Scalar

__all__ = ["MechanismSource"]


class MechanismSource:
    """Mechanism of action and targets per drug, from the Open Targets Platform.

    Metrics: ``matched`` (Open Targets knows the drug), ``chembl_id``, ``drug_type``,
    ``max_clinical_stage``, ``targets`` (gene symbols, ``"IL4R"``), ``target_names``,
    ``description`` (``"Interleukin-4 receptor subunit alpha antagonist"``), ``action_types``,
    ``n_targets``. Items: one per mechanism and target.

    A drug that is not found, or whose name matches several drugs, has ``matched=False``; a
    found drug without a recorded mechanism (common for very new ones) has ``n_targets=0``.

    :meth:`prefetch` looks up many drugs in a few requests;
    :meth:`~trialmap.landscape.Landscape.add_evidence` calls it for you.
    """

    name = "mechanism"

    def __init__(
        self,
        *,
        client: OpenTargetsClient | None = None,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._owns_client = client is None
        self.client = client or OpenTargetsClient(user_agent=user_agent, transport=transport)
        self._memo: dict[str, DrugInfo | None] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    def prefetch(self, drugs: Iterable[str]) -> None:
        """Look up many drugs at once (50 per request) ahead of :meth:`fetch`. Failures are
        ignored here; :meth:`fetch` tries those drugs again one by one."""
        todo = [d for d in dict.fromkeys(drugs) if d not in self._memo]
        if not todo:
            return
        try:
            found = self.client.drugs_by_name(todo)
        except (httpx.HTTPError, APIError, OpenTargetsError):
            return
        with self._lock:
            self._memo.update(found)

    def fetch(self, drug: str) -> Evidence:
        with self._lock:
            known = drug in self._memo
            info = self._memo.get(drug)
        if not known:
            try:
                info = self.client.drug(drug)
            except (httpx.HTTPError, APIError, OpenTargetsError) as exc:
                raise EvidenceError(f"{self.name}: {exc}") from exc
            with self._lock:
                self._memo[drug] = info
        return _evidence(self.name, drug, info)

    def close(self) -> None:
        if self._owns_client:
            self.client.close()


def _evidence(source: str, drug: str, info: DrugInfo | None) -> Evidence:
    today = dt.date.today().isoformat()
    if info is None:
        empty: dict[str, Scalar] = {
            "matched": False, "chembl_id": None, "drug_type": None, "max_clinical_stage": None,
            "targets": "", "target_names": "", "description": "", "action_types": "",
            "n_targets": 0,
        }  # fmt: skip
        return Evidence(source, drug, empty, retrieved=today)
    targets = info.targets
    metrics: dict[str, Scalar] = {
        "matched": True,
        "chembl_id": info.chembl_id,
        "drug_type": info.drug_type,
        "max_clinical_stage": info.max_stage,
        "targets": "; ".join(info.target_symbols),
        "target_names": "; ".join(sorted({t.name for t in targets if t.name})),
        "description": "; ".join(dict.fromkeys(m.description for m in info.mechanisms)),
        "action_types": "; ".join(info.action_types),
        "n_targets": len(info.target_symbols),
    }
    items: list[dict[str, Scalar]] = [
        {
            "mechanism": m.description,
            "action_type": m.action_type,
            "target": t.symbol,
            "target_id": t.id,
            "target_name": t.name,
        }
        for m in info.mechanisms
        for t in m.targets
    ]
    return Evidence(source, drug, metrics, items=tuple(items), url=info.url, retrieved=today)
