# SPDX-License-Identifier: Apache-2.0
"""Drug mechanisms and targets from the Open Targets Platform (GraphQL API).

Open Targets takes drug mechanisms from ChEMBL and links each target to a gene. It answers in
well under a second, and takes many drugs per request, so a whole landscape is a few calls.

Example::

    from trialmap.targets import OpenTargetsClient

    with OpenTargetsClient() as ot:
        ot.drug("dupilumab").target_symbols        # ('IL4R',)
        il13 = ot.find_target("IL-13")             # Target('ENSG00000169194', 'IL13', ...)
        [d.name for d in ot.target_drugs(il13)]    # ['LEBRIKIZUMAB', 'TRALOKINUMAB', ...]

Names are matched exactly (case-insensitive), never guessed: "insulin" matches eight insulins
in Open Targets, so it is reported as ambiguous and gets no targets. Open Targets data is
CC0; the mechanisms come from ChEMBL (attribute ChEMBL when you publish them).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from .._http import HttpClient
from ..exceptions import TrialmapError

__all__ = [
    "OPEN_TARGETS_URL",
    "STAGE_ORDER",
    "DrugInfo",
    "Mechanism",
    "OpenTargetsClient",
    "OpenTargetsError",
    "Target",
]

log = logging.getLogger("trialmap.targets")

OPEN_TARGETS_URL = "https://api.platform.opentargets.org/api/v4/graphql"

STAGE_ORDER: Mapping[str, int] = {
    "PRECLINICAL": 0,
    "EARLY_PHASE_1": 1,
    "PHASE_1": 1,
    "PHASE_1_2": 2,
    "PHASE_2": 2,
    "PHASE_2_3": 3,
    "PHASE_3": 3,
    "PREAPPROVAL": 4,
    "APPROVAL": 5,
    "PHASE_4": 5,
}
"""Open Targets' clinical stages, ranked (approved and phase 4 both mean marketed)."""

_BATCH = 50  # names or IDs per request; keeps queries well under the server's limits


class OpenTargetsError(TrialmapError):
    """Open Targets answered with an error (a failed query, or the API changed). Transient
    network errors and 5xx responses raise :class:`~trialmap.exceptions.APIError` or an
    ``httpx`` error instead."""


@dataclass(frozen=True, slots=True)
class Target:
    """A drug target, identified by its gene: ``Target("ENSG00000169194", "IL13", ...)``."""

    id: str  # Ensembl gene ID
    symbol: str  # HGNC symbol, e.g. "IL13"
    name: str = ""  # e.g. "interleukin 13"

    @property
    def url(self) -> str:
        return f"https://platform.opentargets.org/target/{self.id}"


@dataclass(frozen=True, slots=True)
class Mechanism:
    """One mechanism of action: ``"Interleukin-13 inhibitor"``, ``INHIBITOR``, ``(IL13,)``.

    A mechanism can name several targets (a protein complex) or none (e.g. a vaccine)."""

    description: str
    action_type: str
    targets: tuple[Target, ...] = ()


@dataclass(frozen=True, slots=True)
class DrugInfo:
    """A drug as Open Targets knows it.

    Attributes:
        chembl_id: ``"CHEMBL2108675"``.
        name: Open Targets' name, upper case (``"DUPILUMAB"``).
        drug_type: ``"Antibody"``, ``"Small molecule"``, ``"Protein"``...
        max_stage: the furthest clinical stage reached for any indication (see
            :data:`STAGE_ORDER`), e.g. ``"APPROVAL"`` or ``"PHASE_3"``.
        mechanisms: empty when Open Targets has none (common for very new drugs).
        synonyms, trade_names: other names, including research codes; useful as search terms.
    """

    chembl_id: str
    name: str
    drug_type: str = ""
    max_stage: str = ""
    mechanisms: tuple[Mechanism, ...] = ()
    synonyms: tuple[str, ...] = field(default=(), repr=False)
    trade_names: tuple[str, ...] = field(default=(), repr=False)

    @property
    def targets(self) -> tuple[Target, ...]:
        """Every distinct target, in the order first seen."""
        seen: dict[str, Target] = {}
        for m in self.mechanisms:
            for t in m.targets:
                seen.setdefault(t.id, t)
        return tuple(seen.values())

    @property
    def target_symbols(self) -> tuple[str, ...]:
        return tuple(sorted({t.symbol for t in self.targets if t.symbol}))

    @property
    def action_types(self) -> tuple[str, ...]:
        return tuple(sorted({m.action_type for m in self.mechanisms if m.action_type}))

    @property
    def url(self) -> str:
        return f"https://platform.opentargets.org/drug/{self.chembl_id}"

    def search_terms(self) -> tuple[str, ...]:
        """The name, synonyms and brand names, for searching trial interventions."""
        terms = [self.name, *self.synonyms, *self.trade_names]
        out: dict[str, str] = {}
        for term in terms:
            clean = term.strip()
            if len(clean) > 2:
                out.setdefault(clean.casefold(), clean)
        return tuple(out.values())


# ---------------------------------------------------------------- GraphQL documents

_MOA = "mechanismsOfAction { rows { mechanismOfAction actionType targets { id approvedSymbol approvedName } } }"  # noqa: E501
_DRUG_FIELDS = (
    "id name drugType maximumClinicalStage synonyms { label } tradeNames { label } "
    f"{_MOA} parentMolecule {{ id {_MOA} }}"
)
Q_MAP = (
    "query($terms: [String!]!, $entities: [String!]!) { mapIds(queryTerms: $terms, "
    "entityNames: $entities) { mappings { term hits { id name entity } } } }"
)
Q_DRUGS = f"query($ids: [String!]!) {{ drugs(chemblIds: $ids) {{ {_DRUG_FIELDS} }} }}"
Q_TARGET_INFO = "query($id: String!) { target(ensemblId: $id) { id approvedSymbol approvedName } }"
Q_TARGET = (
    "query($id: String!) { target(ensemblId: $id) { id approvedSymbol approvedName "
    "drugAndClinicalCandidates { count rows { maxClinicalStage drug { id name drugType "
    "synonyms { label } tradeNames { label } } } } } }"
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.casefold())


def _pick(term: str, hits: Sequence[Mapping[str, Any]]) -> str | None:
    """The one hit a term means: the only hit, or the only one whose name equals the term.
    Several candidates → ``None`` (ambiguous; never guessed)."""
    if len(hits) == 1:
        return str(hits[0]["id"])
    exact = [h for h in hits if _norm(str(h.get("name") or "")) == _norm(term)]
    return str(exact[0]["id"]) if len(exact) == 1 else None


def _mechanisms(node: Mapping[str, Any] | None) -> tuple[Mechanism, ...]:
    rows = ((node or {}).get("mechanismsOfAction") or {}).get("rows") or []
    return tuple(
        Mechanism(
            description=str(r.get("mechanismOfAction") or ""),
            action_type=str(r.get("actionType") or ""),
            targets=tuple(
                Target(
                    str(t["id"]),
                    str(t.get("approvedSymbol") or ""),
                    str(t.get("approvedName") or ""),
                )
                for t in r.get("targets") or []
            ),
        )
        for r in rows
    )


def _labels(items: Iterable[Mapping[str, Any]] | None) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(i["label"]) for i in items or () if i.get("label")))


def _drug(node: Mapping[str, Any], stage: str | None = None) -> DrugInfo:
    mechanisms = _mechanisms(node)
    if not mechanisms:  # a salt form ("METHOTREXATE SODIUM"): use the parent's mechanisms
        mechanisms = _mechanisms(node.get("parentMolecule"))
    return DrugInfo(
        chembl_id=str(node["id"]),
        name=str(node.get("name") or ""),
        drug_type=str(node.get("drugType") or ""),
        max_stage=str(stage or node.get("maximumClinicalStage") or ""),
        mechanisms=mechanisms,
        synonyms=_labels(node.get("synonyms")),
        trade_names=_labels(node.get("tradeNames")),
    )


def _chunks(items: Sequence[str], size: int = _BATCH) -> Iterable[Sequence[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class OpenTargetsClient:
    """A small client for the Open Targets Platform GraphQL API.

    Args:
        url: the GraphQL endpoint.
        rate_limit: requests per second (default 5; one request covers up to 50 drugs).
        user_agent: sent with every request (default: trialmap's).
    """

    def __init__(
        self,
        *,
        url: str = OPEN_TARGETS_URL,
        http: HttpClient | None = None,
        rate_limit: float = 5.0,
        timeout: float = 30.0,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = url
        self._owns_http = http is None
        self.http = http or HttpClient(
            timeout=timeout,
            rate_limit=rate_limit,
            user_agent=user_agent,
            transport=transport,
            max_retries=3,
        )

    def close(self) -> None:
        if self._owns_http:
            self.http.close()

    def __enter__(self) -> OpenTargetsClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    # ------------------------------------------------------------ plumbing

    def query(self, document: str, variables: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Run one GraphQL query and return its ``data``.

        Raises:
            OpenTargetsError: the response carries GraphQL errors (often: the API changed).
        """
        response = self.http.request(
            "POST", self.url, json={"query": document, "variables": dict(variables or {})}
        )
        body: dict[str, Any] = response.json()
        if body.get("errors"):
            message = "; ".join(str(e.get("message", e)) for e in body["errors"])
            raise OpenTargetsError(f"Open Targets query failed: {message[:500]}")
        data: dict[str, Any] = body.get("data") or {}
        return data

    def _map(self, terms: Sequence[str], entity: str) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        unique = list(dict.fromkeys(t for t in terms if t.strip()))
        for chunk in _chunks(unique):
            data = self.query(Q_MAP, {"terms": list(chunk), "entities": [entity]})
            for m in (data.get("mapIds") or {}).get("mappings") or []:
                hits = [h for h in m.get("hits") or [] if h.get("entity", entity) == entity]
                out[str(m["term"])] = _pick(str(m["term"]), hits)
        return {t: out.get(t) for t in unique}

    # ------------------------------------------------------------ drugs

    def map_drugs(self, names: Sequence[str]) -> dict[str, str | None]:
        """Drug names (INN, brand, research code) → ChEMBL IDs; ``None`` when there is no
        match or more than one."""
        return self._map(names, "drug")

    def drugs(self, chembl_ids: Sequence[str]) -> dict[str, DrugInfo]:
        """ChEMBL IDs → drugs with their mechanisms. Unknown IDs are left out."""
        out: dict[str, DrugInfo] = {}
        for chunk in _chunks(list(dict.fromkeys(chembl_ids))):
            data = self.query(Q_DRUGS, {"ids": list(chunk)})
            for node in data.get("drugs") or []:
                if node and node.get("id"):
                    out[str(node["id"])] = _drug(node)
        return out

    def drugs_by_name(self, names: Sequence[str]) -> dict[str, DrugInfo | None]:
        """Names → drugs, in two batched calls per 50 names."""
        ids = self.map_drugs(names)
        found = self.drugs([i for i in ids.values() if i])
        return {name: found.get(i) if i else None for name, i in ids.items()}

    def drug(self, name: str) -> DrugInfo | None:
        """One drug by name, or ``None`` (not found, or ambiguous)."""
        return self.drugs_by_name([name]).get(name)

    # ------------------------------------------------------------ targets

    def find_target(self, query: str) -> Target | None:
        """A target by gene symbol, name or Ensembl ID (``"IL13"``, ``"IL-13"``,
        ``"interleukin 13"``, ``"ENSG00000169194"``); ``None`` if not found or ambiguous."""
        query = query.strip()
        target_id = query if re.fullmatch(r"ENSG\d{11}", query) else self._map(
            [query], "target"
        ).get(query)  # fmt: skip
        if not target_id:
            return None
        data = self.query(Q_TARGET_INFO, {"id": target_id})
        node = data.get("target")
        if not node:
            return None
        return Target(str(node["id"]), str(node.get("approvedSymbol") or ""),
                      str(node.get("approvedName") or ""))  # fmt: skip

    def target_drugs(self, target: Target | str) -> list[DrugInfo]:
        """Every drug and clinical candidate acting on a target, furthest stage first.

        The drugs carry names, synonyms and their stage, not their mechanisms (they all act on
        ``target``); call :meth:`drugs` for the full mechanisms."""
        found = target if isinstance(target, Target) else self.find_target(target)
        if found is None:
            return []
        data = self.query(Q_TARGET, {"id": found.id})
        rows = (((data.get("target") or {}).get("drugAndClinicalCandidates") or {})
                .get("rows") or [])  # fmt: skip
        drugs: dict[str, DrugInfo] = {}
        for r in rows:
            node = r.get("drug") or {}
            if not node.get("id"):
                continue
            d = _drug(node, stage=r.get("maxClinicalStage"))
            old = drugs.get(d.chembl_id)
            if old is None or STAGE_ORDER.get(d.max_stage, -1) > STAGE_ORDER.get(old.max_stage, -1):
                drugs[d.chembl_id] = d
        return sorted(drugs.values(),
                      key=lambda d: (-STAGE_ORDER.get(d.max_stage, -1), d.name))  # fmt: skip
