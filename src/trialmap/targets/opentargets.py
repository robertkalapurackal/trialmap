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

Diseases work the same way, and feed :mod:`trialmap.repurposing`::

    with OpenTargetsClient() as ot:
        ot.find_disease("chronic myeloid leukemia")        # [Disease('MONDO_0011996', ...), ...]
        cml = ot.resolve_disease("MONDO_0011996")           # an id, or an exact name
        [a.target.symbol for a in ot.disease_targets(cml, size=5)]   # ['ABL1', 'BCR', ...]
        [d.name for d in ot.disease_drugs(cml)]             # drugs already linked to CML

A disease name that is not an exact match (``"CML"``) raises :class:`AmbiguousDiseaseError`,
which carries the ranked hits in ``.hits`` so an application can show a picker.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from .._http import HttpClient
from ..exceptions import TrialmapError

__all__ = [
    "CLINICAL_DATATYPES",
    "INHIBITING_ACTIONS",
    "OPEN_TARGETS_URL",
    "STAGE_ORDER",
    "AmbiguousDiseaseError",
    "Disease",
    "DiseaseNotFoundError",
    "DiseaseResolutionError",
    "DrugInfo",
    "Indication",
    "Mechanism",
    "OpenTargetsClient",
    "OpenTargetsError",
    "Target",
    "TargetAssociation",
    "action_matcher",
    "stage_rank",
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
_INDICATION_BATCH = 20  # drugs with hundreds of indications each: keep responses small

INHIBITING_ACTIONS: frozenset[str] = frozenset(
    {
        "INHIBITOR",
        "ANTAGONIST",
        "BLOCKER",
        "NEGATIVE ALLOSTERIC MODULATOR",
        "ALLOSTERIC ANTAGONIST",
        "NEGATIVE MODULATOR",
        "DEGRADER",
        "ANTISENSE INHIBITOR",
        "RNAI INHIBITOR",
    }
)
"""ChEMBL action types (as Open Targets reports them) that reduce the activity of a target.
Checked against the values present in Open Targets in December 2026. ``INVERSE AGONIST`` also
lowers activity but is left out of the default (pass it in an explicit set to include it)."""

CLINICAL_DATATYPES: frozenset[str] = frozenset({"clinical", "known_drug"})
"""Datatypes of an association that come from drugs and trials. They are circular for drug
repurposing (a drug is evidence for its own target), so they are not counted as support.
``known_drug`` is the name Open Targets used before 2026."""


def stage_rank(stage: str) -> int:
    """Rank of a clinical stage (see :data:`STAGE_ORDER`); ``-1`` for an unknown stage such
    as ``"UNKNOWN"`` or an empty string."""
    return STAGE_ORDER.get(stage, -1)


def action_matcher(actions: str | Iterable[str]) -> Callable[[str], bool]:
    """A test for action types: ``"any"`` (everything), ``"inhibiting"``
    (:data:`INHIBITING_ACTIONS`) or an explicit collection of names (case-insensitive)."""
    if isinstance(actions, str):
        mode = actions.strip().casefold()
        if mode == "any":
            return lambda _action: True
        if mode == "inhibiting":
            return lambda action: action.upper() in INHIBITING_ACTIONS
        raise ValueError(f'actions must be "inhibiting", "any" or a collection, not {actions!r}')
    allowed = {a.strip().upper() for a in actions}
    return lambda action: action.upper() in allowed


class OpenTargetsError(TrialmapError):
    """Open Targets answered with an error (a failed query, or the API changed). Transient
    network errors and 5xx responses raise :class:`~trialmap.exceptions.APIError` or an
    ``httpx`` error instead."""


@dataclass(frozen=True, slots=True)
class Disease:
    """A disease or phenotype from the EFO / MONDO ontologies: ``Disease("MONDO_0011996",
    "chronic myeloid leukemia")``. ``synonyms`` (Open Targets' exact synonyms) are filled in by
    :meth:`OpenTargetsClient.get_disease`, not by a search."""

    id: str
    name: str
    synonyms: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def url(self) -> str:
        return f"https://platform.opentargets.org/disease/{self.id}"


class DiseaseResolutionError(OpenTargetsError):
    """A disease name or id did not resolve to exactly one disease.

    Attributes:
        query: what was asked for.
        hits: Open Targets' ranked hits for it (:class:`Disease`), empty when there are none.
            Show them as a picker; never take the first one for the user.
    """

    def __init__(self, message: str, query: str, hits: Sequence[Disease] = ()) -> None:
        super().__init__(message)
        self.query = query
        self.hits: tuple[Disease, ...] = tuple(hits)


class AmbiguousDiseaseError(DiseaseResolutionError):
    """The name is not the exact name of exactly one disease (it matches none exactly, or
    several). ``"CML"`` is such a name: Open Targets ranks "chronic myeloid leukemia" first,
    but that is a search result, not a match, so the caller has to choose."""


class DiseaseNotFoundError(DiseaseResolutionError):
    """No disease matches: an unknown id, or a name with no hits at all."""


@dataclass(frozen=True, slots=True)
class TargetAssociation:
    """How strongly Open Targets links a target to a disease.

    Attributes:
        target: the gene.
        score: the overall association score, 0..1. It ranks evidence; it is not a probability.
        datatype_scores: the score per evidence type (``genetic_association``,
            ``somatic_mutation``, ``literature``, ``animal_model``, ``clinical``...).
    """

    target: Target
    score: float
    datatype_scores: dict[str, float] = field(default_factory=dict)

    def support(self, min_score: float = 0.5) -> tuple[str, ...]:
        """The non-clinical datatypes with a score of at least ``min_score``, sorted by name.

        ``clinical`` is left out (see :data:`CLINICAL_DATATYPES`): drugs are not independent
        evidence that their own target matters."""
        return tuple(
            sorted(
                d
                for d, s in self.datatype_scores.items()
                if d not in CLINICAL_DATATYPES and s >= min_score
            )
        )


@dataclass(frozen=True, slots=True)
class Indication:
    """One disease a drug has been taken to, and how far (``stage``, see :data:`STAGE_ORDER`)."""

    disease_id: str
    name: str
    stage: str = ""

    @property
    def rank(self) -> int:
        return stage_rank(self.stage)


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
        parent_id, parent_name: for a salt or other form (``"IMATINIB MESYLATE"``), the parent
            molecule (``"CHEMBL941"``, ``"IMATINIB"``); empty for a parent molecule. Only the
            salt carries the link: a parent lists its salts nowhere in this object.
    """

    chembl_id: str
    name: str
    drug_type: str = ""
    max_stage: str = ""
    mechanisms: tuple[Mechanism, ...] = ()
    synonyms: tuple[str, ...] = field(default=(), repr=False)
    trade_names: tuple[str, ...] = field(default=(), repr=False)
    parent_id: str = ""
    parent_name: str = ""

    @property
    def merge_key(self) -> str:
        """The ChEMBL ID that identifies the molecule: the parent's, or the drug's own. Salt
        forms of one drug share it."""
        return self.parent_id or self.chembl_id

    @property
    def display_name(self) -> str:
        """The parent's name when this is a salt form (``"IMATINIB"``), else its own."""
        return self.parent_name or self.name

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
    f"{_MOA} parentMolecule {{ id name {_MOA} }}"
)
_DRUG_NAMES = "id name drugType synonyms { label } tradeNames { label } parentMolecule { id name }"
Q_MAP = (
    "query($terms: [String!]!, $entities: [String!]!) { mapIds(queryTerms: $terms, "
    "entityNames: $entities) { mappings { term hits { id name entity } } } }"
)
Q_DRUGS = f"query($ids: [String!]!) {{ drugs(chemblIds: $ids) {{ {_DRUG_FIELDS} }} }}"
Q_TARGET_INFO = "query($id: String!) { target(ensemblId: $id) { id approvedSymbol approvedName } }"
Q_TARGET = (
    "query($id: String!) { target(ensemblId: $id) { id approvedSymbol approvedName "
    "drugAndClinicalCandidates { count rows { maxClinicalStage drug { "
    f"{_DRUG_NAMES} }} }} }} }} }}"
)
Q_SEARCH_DISEASE = (
    'query($q: String!, $size: Int!) { search(queryString: $q, entityNames: ["disease"], '
    "page: {index: 0, size: $size}) { hits { id name entity } } }"
)
Q_DISEASE = "query($id: String!) { disease(efoId: $id) { id name synonyms { relation terms } } }"
Q_DISEASE_TARGETS = (
    "query($id: String!, $size: Int!) { disease(efoId: $id) { id associatedTargets("
    "page: {index: 0, size: $size}) { count rows { score datatypeScores { id score } "
    "target { id approvedSymbol approvedName } } } } }"
)
Q_DISEASE_DRUGS = (
    "query($id: String!) { disease(efoId: $id) { id drugAndClinicalCandidates { count rows { "
    f"maxClinicalStage drug {{ {_DRUG_NAMES} }} }} }} }} }}"
)
Q_INDICATIONS = (
    "query($ids: [String!]!) { drugs(chemblIds: $ids) { id indications { count rows { "
    "maxClinicalStage disease { id name } } } } }"
)
Q_META = "{ meta { name dataVersion { year month iteration } } }"
_DISEASE_ID = re.compile(r"^[A-Za-z]{2,10}_\d{3,}$")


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
    parent = node.get("parentMolecule") or {}
    return DrugInfo(
        chembl_id=str(node["id"]),
        name=str(node.get("name") or ""),
        drug_type=str(node.get("drugType") or ""),
        max_stage=str(stage or node.get("maximumClinicalStage") or ""),
        mechanisms=mechanisms,
        synonyms=_labels(node.get("synonyms")),
        trade_names=_labels(node.get("tradeNames")),
        parent_id=str(parent.get("id") or ""),
        parent_name=str(parent.get("name") or ""),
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

    # ------------------------------------------------------------ diseases

    def find_disease(self, query: str, *, size: int = 5) -> list[Disease]:
        """Open Targets' search hits for a disease name, best first. Search results, not
        matches: use :meth:`resolve_disease` to get exactly one disease."""
        query = query.strip()
        if not query:
            return []
        data = self.query(Q_SEARCH_DISEASE, {"q": query, "size": size})
        hits = (data.get("search") or {}).get("hits") or []
        return [
            Disease(str(h["id"]), str(h.get("name") or ""))
            for h in hits
            if h.get("id") and h.get("entity", "disease") == "disease"
        ]

    def get_disease(self, disease_id: str) -> Disease | None:
        """One disease by ontology ID (``"MONDO_0011996"``), with its exact synonyms
        (``"CML"``...), or ``None`` for an unknown ID."""
        data = self.query(Q_DISEASE, {"id": disease_id.strip()})
        node = data.get("disease")
        if not node:
            return None
        exact: list[str] = []
        for syn in node.get("synonyms") or []:
            if syn.get("relation") == "hasExactSynonym":
                exact.extend(str(t) for t in syn.get("terms") or [])
        return Disease(str(node["id"]), str(node.get("name") or ""),
                       tuple(sorted(dict.fromkeys(exact), key=str.casefold)))  # fmt: skip

    def resolve_disease(self, disease: str | Disease, *, size: int = 5) -> Disease:
        """Exactly one disease from an ID, a :class:`Disease` or an exact name.

        A name matches when it equals a hit's name, ignoring case and punctuation. The first
        search hit is never taken on trust.

        Raises:
            AmbiguousDiseaseError: no hit has exactly this name, or several do. The ranked
                hits are in ``.hits``.
            DiseaseNotFoundError: an unknown ID, or a name with no hits.
        """
        return self.resolve_disease_with_hits(disease, size=size)[0]

    def resolve_disease_with_hits(
        self, disease: str | Disease, *, size: int = 5
    ) -> tuple[Disease, list[Disease]]:
        """Like :meth:`resolve_disease`, and also the search hits it looked at (empty when
        given an ID or a :class:`Disease`), for showing "did you mean" alternatives."""
        if isinstance(disease, Disease):
            return disease, []
        query = disease.strip()
        if _DISEASE_ID.match(query):
            found = self.get_disease(query)
            if found is None:
                raise DiseaseNotFoundError(f"Open Targets has no disease {query!r}.", query)
            return found, []
        hits = self.find_disease(query, size=size)
        if not hits:
            raise DiseaseNotFoundError(f"No disease found for {query!r}.", query)
        exact = [h for h in hits if _norm(h.name) == _norm(query)]
        if len(exact) == 1:
            return exact[0], hits
        listing = "; ".join(f"{h.name} ({h.id})" for h in hits)
        why = "matches several diseases exactly" if exact else "is not the exact name of a disease"
        raise AmbiguousDiseaseError(f"{query!r} {why}. Choose one: {listing}.", query, hits)

    def disease_targets(
        self, disease: Disease | str, *, size: int = 10, min_score: float = 0.0
    ) -> list[TargetAssociation]:
        """The targets most associated with a disease, highest score first.

        Args:
            disease: a :class:`Disease` or an ontology ID.
            size: how many of the top-ranked targets to ask for.
            min_score: drop associations scoring below this (0..1).
        """
        disease_id = disease.id if isinstance(disease, Disease) else disease.strip()
        data = self.query(Q_DISEASE_TARGETS, {"id": disease_id, "size": size})
        node = data.get("disease")
        if not node:
            raise DiseaseNotFoundError(f"Open Targets has no disease {disease_id!r}.", disease_id)
        rows = (node.get("associatedTargets") or {}).get("rows") or []
        out = [
            TargetAssociation(
                target=Target(
                    str(r["target"]["id"]),
                    str(r["target"].get("approvedSymbol") or ""),
                    str(r["target"].get("approvedName") or ""),
                ),
                score=float(r.get("score") or 0.0),
                datatype_scores={
                    str(d["id"]): float(d.get("score") or 0.0)
                    for d in r.get("datatypeScores") or []
                    if d.get("id")
                },
            )
            for r in rows
            if r.get("target") and r["target"].get("id")
        ]
        out = [a for a in out if a.score >= min_score]
        out.sort(key=lambda a: (-a.score, a.target.symbol))
        return out

    def disease_drugs(self, disease: Disease | str) -> list[DrugInfo]:
        """Every drug and clinical candidate already linked to a disease (or any of its
        descendants), furthest stage first. ``max_stage`` is the stage *for this disease*.

        The drugs carry names and their parent molecule, not mechanisms; call :meth:`drugs`
        for those."""
        disease_id = disease.id if isinstance(disease, Disease) else disease.strip()
        data = self.query(Q_DISEASE_DRUGS, {"id": disease_id})
        node = data.get("disease")
        if not node:
            raise DiseaseNotFoundError(f"Open Targets has no disease {disease_id!r}.", disease_id)
        rows = (node.get("drugAndClinicalCandidates") or {}).get("rows") or []
        drugs: dict[str, DrugInfo] = {}
        for r in rows:
            drug_node = r.get("drug") or {}
            if not drug_node.get("id"):
                continue
            d = _drug(drug_node, stage=r.get("maxClinicalStage"))
            old = drugs.get(d.chembl_id)
            if old is None or stage_rank(d.max_stage) > stage_rank(old.max_stage):
                drugs[d.chembl_id] = d
        return sorted(drugs.values(), key=lambda d: (-stage_rank(d.max_stage), d.name))

    def drug_indications(self, chembl_ids: Sequence[str]) -> dict[str, list[Indication]]:
        """ChEMBL IDs → every disease each drug has been taken to, furthest stage first.
        Batched; unknown IDs are left out."""
        out: dict[str, list[Indication]] = {}
        for chunk in _chunks(list(dict.fromkeys(chembl_ids)), _INDICATION_BATCH):
            data = self.query(Q_INDICATIONS, {"ids": list(chunk)})
            for node in data.get("drugs") or []:
                if not node or not node.get("id"):
                    continue
                rows = (node.get("indications") or {}).get("rows") or []
                items = [
                    Indication(
                        str(r["disease"]["id"]),
                        str(r["disease"].get("name") or ""),
                        str(r.get("maxClinicalStage") or ""),
                    )
                    for r in rows
                    if r.get("disease") and r["disease"].get("id")
                ]
                items.sort(key=lambda i: (-i.rank, i.name.casefold()))
                out[str(node["id"])] = items
        return out

    def data_release(self) -> str:
        """The Open Targets data release this API serves (``"26.06"``), or ``""`` when it does
        not say. Keep it with your results: associations change between releases."""
        node = (self.query(Q_META).get("meta") or {}).get("dataVersion") or {}
        year, month = node.get("year"), node.get("month")
        if not year or not month:
            return ""
        return f"{str(year)[-2:]}.{int(month):02d}"
