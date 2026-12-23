"""A small, synthetic stand-in for Open Targets, for the repurposing tests.

The names are real generic drug names so the acceptance cases read naturally (imatinib and its
salt, an agonist that must be left out, a drug with no CML indication), but every number, ID and
association below is invented for these tests. No real records.

The server answers the GraphQL documents :class:`~trialmap.targets.OpenTargetsClient` sends,
with the response shapes Open Targets returned in December 2026.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

DISEASE_ID = "MONDO_0011996"
DISEASE_NAME = "chronic myeloid leukemia"

# (symbol, overall score, {datatype: score}); ordered as Open Targets returns them
ASSOCIATIONS: list[tuple[str, float, dict[str, float]]] = [
    ("ABL1", 0.836, {"clinical": 0.99, "literature": 1.0, "somatic_mutation": 0.72,
                     "affected_pathway": 0.97, "genetic_association": 0.86}),
    ("BCR", 0.829, {"clinical": 0.99, "literature": 0.99, "somatic_mutation": 0.76,
                    "genetic_literature": 0.61}),
    ("KIT", 0.709, {"clinical": 0.99, "literature": 0.81, "affected_pathway": 0.61,
                    "somatic_mutation": 0.53}),
    ("SETBP1", 0.678, {"genetic_association": 0.87, "somatic_mutation": 0.72,
                       "genetic_literature": 0.61, "rna_expression": 0.02}),
    ("PDGFRB", 0.651, {"clinical": 0.99, "literature": 0.15, "animal_model": 0.32,
                       "somatic_mutation": 0.3}),
    ("TET2", 0.637, {"literature": 0.7, "animal_model": 0.49, "genetic_association": 0.71,
                     "somatic_mutation": 0.72}),
]  # fmt: skip

SEARCH_HITS: dict[str, list[tuple[str, str]]] = {
    "chronic myeloid leukemia": [
        (DISEASE_ID, DISEASE_NAME),
        ("MONDO_0004643", "myeloid leukemia"),
        ("MONDO_0018874", "acute myeloid leukemia"),
    ],
    "cml": [
        (DISEASE_ID, DISEASE_NAME),
        ("MONDO_0006115", "chronic myelomonocytic leukemia"),
        ("MONDO_0004643", "myeloid leukemia"),
    ],
    "twin disease": [("MONDO_0000101", "twin disease"), ("EFO_0000101", "Twin Disease")],
}

SYNONYMS = [
    {
        "relation": "hasExactSynonym",
        "terms": ["CML", "chronic myelogenous leukemia", "BCR-ABL positive CML"],
    },
    {"relation": "hasRelatedSynonym", "terms": ["leukemia, chronic myeloid"]},
]  # fmt: skip


def moa(description: str, action: str, *symbols: str) -> dict[str, Any]:
    return {
        "mechanismOfAction": description,
        "actionType": action,
        "targets": [
            {"id": f"ENSG_{s}", "approvedSymbol": s, "approvedName": f"{s.lower()} protein"}
            for s in symbols
        ],
    }


def inhibitor(*symbols: str) -> list[dict[str, Any]]:
    return [moa(f"{s} inhibitor", "INHIBITOR", s) for s in symbols]


class Drug:
    def __init__(
        self,
        chembl_id: str,
        name: str,
        stage: str,
        mechanisms: list[dict[str, Any]] | None = None,
        *,
        parent: Drug | None = None,
        drug_type: str = "Small molecule",
    ) -> None:
        self.id = chembl_id
        self.name = name
        self.stage = stage
        self.mechanisms = mechanisms or []
        self.parent = parent
        self.drug_type = drug_type

    def names(self) -> dict[str, Any]:
        """The fields target and disease lists carry (no mechanisms)."""
        return {
            "id": self.id,
            "name": self.name,
            "drugType": self.drug_type,
            "synonyms": [{"label": f"{self.name.title()} synonym"}],
            "tradeNames": [],
            "parentMolecule": {"id": self.parent.id, "name": self.parent.name}
            if self.parent
            else None,
        }

    def full(self) -> dict[str, Any]:
        """The record ``drugs(chemblIds: ...)`` returns: a salt carries no mechanisms of its
        own, but its parent does."""
        node = self.names()
        node["maximumClinicalStage"] = self.stage
        node["mechanismsOfAction"] = {"rows": [] if self.parent else self.mechanisms}
        if self.parent:
            node["parentMolecule"] = {
                **node["parentMolecule"],
                "mechanismsOfAction": {"rows": self.parent.mechanisms},
            }
        return node


def build_drugs() -> dict[str, Drug]:
    d: dict[str, Drug] = {}

    def add(
        key: str,
        chembl: str,
        name: str,
        stage: str,
        mechs: list[dict[str, Any]] | None = None,
        *,
        parent: str | None = None,
        drug_type: str = "Small molecule",
    ) -> None:
        d[key] = Drug(
            chembl, name, stage, mechs, parent=d[parent] if parent else None, drug_type=drug_type
        )

    add("imatinib", "CHEMBL1001", "IMATINIB", "APPROVAL", inhibitor("ABL1", "KIT", "PDGFRB"))
    add("imatinib_salt", "CHEMBL1002", "IMATINIB MESYLATE", "APPROVAL", parent="imatinib")
    add("dasatinib", "CHEMBL1003", "DASATINIB ANHYDROUS", "APPROVAL", inhibitor("ABL1"))
    add("dasatinib_salt", "CHEMBL1004", "DASATINIB", "APPROVAL", parent="dasatinib")
    add("nilotinib", "CHEMBL1005", "NILOTINIB", "APPROVAL", inhibitor("ABL1"))
    add("nilotinib_salt", "CHEMBL1006", "NILOTINIB HYDROCHLORIDE MONOHYDRATE", "APPROVAL",
        parent="nilotinib")  # fmt: skip
    add("bosutinib", "CHEMBL1007", "BOSUTINIB", "APPROVAL", inhibitor("ABL1"))
    add("bosutinib_salt", "CHEMBL1008", "BOSUTINIB MONOHYDRATE", "APPROVAL", parent="bosutinib")
    add("ponatinib", "CHEMBL1009", "PONATINIB", "APPROVAL", inhibitor("ABL1"))
    add("ponatinib_salt", "CHEMBL1010", "PONATINIB HYDROCHLORIDE", "APPROVAL", parent="ponatinib")
    add("asciminib", "CHEMBL1011", "ASCIMINIB", "APPROVAL", inhibitor("ABL1"))
    add("asciminib_salt", "CHEMBL1012", "ASCIMINIB HYDROCHLORIDE", "APPROVAL", parent="asciminib")
    add("hydroxyurea", "CHEMBL1013", "HYDROXYUREA", "APPROVAL", inhibitor("RRM1"))
    add("olddrug", "CHEMBL1014", "OLDDRUG", "PHASE_4", inhibitor("ABL1"))
    add("indev_a", "CHEMBL1015", "INDEVA", "PHASE_3", inhibitor("BCR"))
    add("indev_b", "CHEMBL1016", "INDEVB", "PHASE_2", inhibitor("KIT"))

    add("avapritinib", "CHEMBL2001", "AVAPRITINIB", "APPROVAL", inhibitor("KIT", "PDGFRA"))
    add("becaplermin", "CHEMBL2002", "BECAPLERMIN", "APPROVAL",
        [moa("PDGF receptor beta agonist", "AGONIST", "PDGFRB")], drug_type="Protein")  # fmt: skip
    add("sunitinib", "CHEMBL2003", "SUNITINIB", "APPROVAL", inhibitor("KIT", "PDGFRB"))
    add("sunitinib_salt", "CHEMBL2004", "SUNITINIB MALATE", "APPROVAL", parent="sunitinib")
    add("lookupx", "CHEMBL2005", "LOOKUPX ANHYDROUS", "PHASE_3", inhibitor("KIT"))
    add("lookupx_salt", "CHEMBL2006", "LOOKUPX", "PHASE_3", parent="lookupx")
    add("earlyx", "CHEMBL2007", "EARLYX", "EARLY_PHASE_1", inhibitor("KIT"))
    add("preclinx", "CHEMBL2008", "PRECLINX", "PRECLINICAL", inhibitor("KIT"))
    add("unknownx", "CHEMBL2009", "UNKNOWNX", "UNKNOWN", inhibitor("KIT"))
    add("nomechx", "CHEMBL2010", "NOMECHX", "PHASE_2", [])
    add(
        "degradex",
        "CHEMBL2011",
        "DEGRADEX",
        "PHASE_2",
        [moa("SETBP1 degrader", "DEGRADER", "SETBP1")],
    )
    kit_inverse = [moa("KIT inverse agonist", "INVERSE AGONIST", "KIT")]
    add("invago", "CHEMBL2012", "INVAGO", "PHASE_2", kit_inverse)
    add("blockx", "CHEMBL2013", "BLOCKX", "PHASE_1", [moa("PDGFRB blocker", "BLOCKER", "PDGFRB")])
    bcr_antagonist = [moa("BCR antagonist", "ANTAGONIST", "BCR")]
    add("antibodyx", "CHEMBL2014", "ANTIBODYX", "PHASE_3", bcr_antagonist, drug_type="Antibody")
    mixed = [moa("BCR agonist", "AGONIST", "BCR"), moa("KIT inhibitor", "INHIBITOR", "KIT")]
    add("multiact", "CHEMBL2015", "MULTIACT", "PHASE_2", mixed)
    add("twosup", "CHEMBL2016", "TWOSUP", "PHASE_2", inhibitor("KIT", "SETBP1"))
    return d


DRUGS = build_drugs()

LINKED: list[tuple[str, str]] = [  # (drug, stage for CML), salts and parents listed apart
    ("imatinib_salt", "APPROVAL"), ("imatinib", "APPROVAL"),
    ("dasatinib_salt", "APPROVAL"), ("dasatinib", "APPROVAL"),
    ("nilotinib", "APPROVAL"), ("nilotinib_salt", "APPROVAL"),
    ("bosutinib_salt", "APPROVAL"),
    ("ponatinib_salt", "APPROVAL"), ("ponatinib", "APPROVAL"),
    ("asciminib_salt", "APPROVAL"), ("asciminib", "APPROVAL"),
    ("hydroxyurea", "APPROVAL"), ("olddrug", "PHASE_4"),
    ("indev_a", "PHASE_3"), ("indev_b", "PHASE_2"), ("indev_b", "PHASE_1"),
]  # fmt: skip

POOLS: dict[str, list[str]] = {
    "ABL1": ["imatinib", "imatinib_salt", "dasatinib", "dasatinib_salt", "nilotinib",
             "nilotinib_salt", "bosutinib", "bosutinib_salt", "ponatinib", "ponatinib_salt",
             "asciminib", "asciminib_salt", "olddrug"],
    "BCR": ["indev_a", "antibodyx", "multiact"],
    "KIT": ["imatinib", "imatinib_salt", "indev_b", "avapritinib", "sunitinib", "sunitinib_salt",
            "lookupx", "lookupx_salt", "earlyx", "preclinx", "unknownx", "nomechx", "invago",
            "multiact", "twosup"],
    "SETBP1": ["degradex", "twosup"],
    "PDGFRB": ["imatinib", "imatinib_salt", "becaplermin", "sunitinib", "sunitinib_salt",
               "blockx"],
    "TET2": [],
}  # fmt: skip


def _filler(n: int) -> list[tuple[str, str, str]]:
    return [(f"EFO_{i:07d}", f"filler disease {i:02d}", "PHASE_2") for i in range(1, n + 1)]


INDICATIONS: dict[str, list[tuple[str, str, str]]] = {
    "avapritinib": [
        ("MONDO_0011719", "gastrointestinal stromal tumor", "APPROVAL"),
        ("EFO_0000616", "neoplasm", "APPROVAL"),  # an ancestor of the disease
        ("MONDO_0005155", "systemic mastocytosis", "PHASE_2"),
        ("EFO_0000200", "myeloid neoplasm", "PHASE_1"),  # also an ancestor
    ],
    "sunitinib": [("MONDO_0004000", "renal cell carcinoma", "APPROVAL"), *_filler(20)],
    "sunitinib_salt": [("MONDO_0004000", "renal cell carcinoma", "PHASE_3")],
    "imatinib": [(DISEASE_ID, DISEASE_NAME, "APPROVAL")],
}

DATA_VERSION = {"year": 2026, "month": 9, "iteration": 1}


def _candidate_rows(keys: list[str]) -> list[dict[str, Any]]:
    return [{"maxClinicalStage": DRUGS[k].stage, "drug": DRUGS[k].names()} for k in keys]


def by_id() -> dict[str, Drug]:
    return {d.id: d for d in DRUGS.values()}


class Server:
    """Answers GraphQL requests and records them."""

    def __init__(self, *, associations: list[tuple[str, float, dict[str, float]]] | None = None):
        self.requests: list[dict[str, Any]] = []
        self.associations = ASSOCIATIONS if associations is None else associations

    def queries(self, needle: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if needle in r["query"]]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        return httpx.Response(200, json={"data": self.answer(body["query"], body["variables"])})

    def answer(self, query: str, v: dict[str, Any]) -> dict[str, Any]:
        if "search(queryString" in query:
            # like the real search, punctuation and case do not change the hits
            key = " ".join(re.sub(r"[^a-z0-9]+", " ", str(v["q"]).casefold()).split())
            hits = SEARCH_HITS.get(key, [])[: v["size"]]
            return {
                "search": {"hits": [{"id": i, "name": n, "entity": "disease"} for i, n in hits]}
            }
        if "associatedTargets" in query:
            if v["id"] != DISEASE_ID:
                return {"disease": None}
            rows = [
                {
                    "score": score,
                    "datatypeScores": [{"id": k, "score": s} for k, s in scores.items()],
                    "target": {"id": f"ENSG_{sym}", "approvedSymbol": sym,
                               "approvedName": f"{sym.lower()} protein"},
                }
                for sym, score, scores in self.associations
            ]  # fmt: skip
            return {"disease": {"id": DISEASE_ID, "associatedTargets": {
                "count": len(rows), "rows": rows[: v["size"]]}}}  # fmt: skip
        if "disease(efoId" in query and "drugAndClinicalCandidates" in query:
            if v["id"] != DISEASE_ID:
                return {"disease": None}
            rows = [{"maxClinicalStage": stage, "drug": DRUGS[k].names()} for k, stage in LINKED]
            return {"disease": {"id": DISEASE_ID, "drugAndClinicalCandidates": {
                "count": len(rows), "rows": rows}}}  # fmt: skip
        if "disease(efoId" in query:
            if v["id"] != DISEASE_ID:
                return {"disease": None}
            return {"disease": {"id": DISEASE_ID, "name": DISEASE_NAME, "synonyms": SYNONYMS}}
        if "target(ensemblId" in query and "drugAndClinicalCandidates" in query:
            symbol = str(v["id"]).removeprefix("ENSG_")
            if symbol not in POOLS:
                return {"target": None}
            rows = _candidate_rows(POOLS[symbol])
            node = {
                "id": v["id"],
                "approvedSymbol": symbol,
                "approvedName": f"{symbol.lower()} protein",
                "drugAndClinicalCandidates": {"count": len(rows), "rows": rows},
            }
            return {"target": node}
        if "target(ensemblId" in query:
            symbol = str(v["id"]).removeprefix("ENSG_")
            return {"target": {"id": v["id"], "approvedSymbol": symbol,
                               "approvedName": f"{symbol.lower()} protein"}}  # fmt: skip
        if "drugs(chemblIds" in query:
            known = by_id()
            keys = {d.id: k for k, d in DRUGS.items()}
            nodes = []
            for chembl_id in v["ids"]:
                drug = known.get(chembl_id)
                if drug is None:
                    continue
                if "indications {" in query:
                    rows = [
                        {"maxClinicalStage": st, "disease": {"id": i, "name": n}}
                        for i, n, st in INDICATIONS.get(keys[chembl_id], [])
                    ]
                    nodes.append(
                        {"id": chembl_id, "indications": {"count": len(rows), "rows": rows}}
                    )
                else:
                    nodes.append(drug.full())
            return {"drugs": nodes}
        if "meta" in query:
            return {"meta": {"name": "Open Targets", "dataVersion": DATA_VERSION}}
        raise AssertionError(query)
