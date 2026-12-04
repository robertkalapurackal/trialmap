"""Open Targets client, MechanismSource, target search and the target dimension.

The mock GraphQL server answers with the shapes Open Targets returned in December 2026 (after
its schema changes: ``drugAndClinicalCandidates``, ``maximumClinicalStage``)."""

from __future__ import annotations

import datetime as dt
import importlib
import json
from typing import Any, ClassVar

import httpx
import pytest

from tests.conftest import Recorder
from tests.unit.test_loe import ROWS, row
from tests.unit.test_regulatory import EXCLUSIVITY, PATENTS, PB_NEW, PB_OLD, PRODUCTS
from trialmap import cli
from trialmap._http import HttpClient
from trialmap.exceptions import EvidenceError
from trialmap.landscape import Landscape, landscape
from trialmap.loe import loe_report
from trialmap.query import StudyQuery
from trialmap.regulatory import OrangeBook, PurpleBook
from trialmap.rwe import Evidence, FdaExclusivitySource, MechanismSource, RweCollector
from trialmap.targets import OpenTargetsClient, OpenTargetsError, Target

IL13 = "ENSG00000169194"
landscape_module = importlib.import_module("trialmap.landscape")  # not the function


def moa(description: str, *symbols: str, action: str = "INHIBITOR") -> dict[str, Any]:
    return {
        "mechanismOfAction": description,
        "actionType": action,
        "targets": [
            {"id": f"ENSG_{s}", "approvedSymbol": s, "approvedName": s.lower()} for s in symbols
        ],
    }


DRUGS: dict[str, dict[str, Any]] = {
    "CHEMBL2108675": {
        "id": "CHEMBL2108675", "name": "DUPILUMAB", "drugType": "Antibody",
        "maximumClinicalStage": "APPROVAL",
        "synonyms": [{"label": "REGN-668"}], "tradeNames": [{"label": "Dupixent"}],
        "mechanismsOfAction": {"rows": [moa("Interleukin-4 receptor subunit alpha antagonist",
                                            "IL4R", action="ANTAGONIST")]},
        "parentMolecule": None,
    },
    "CHEMBL1743035": {
        "id": "CHEMBL1743035", "name": "LEBRIKIZUMAB", "drugType": "Antibody",
        "maximumClinicalStage": "APPROVAL",
        "synonyms": [{"label": "MILR-1444A"}, {"label": "Lebrikizumab-lbkz"}],
        "tradeNames": [{"label": "Ebglyss"}],
        "mechanismsOfAction": {"rows": [moa("Interleukin-13 inhibitor", "IL13")]},
        "parentMolecule": None,
    },
    "CHEMBL3244648": {  # a salt: the mechanism is on the parent
        "id": "CHEMBL3244648", "name": "METHOTREXATE SODIUM", "drugType": "Small molecule",
        "maximumClinicalStage": "APPROVAL", "synonyms": [], "tradeNames": [],
        "mechanismsOfAction": {"rows": []},
        "parentMolecule": {"id": "CHEMBL34", "mechanismsOfAction": {"rows": [
            moa("Dihydrofolate reductase inhibitor", "DHFR")]}},
    },
    "CHEMBL5095324": {  # no recorded mechanism at all
        "id": "CHEMBL5095324", "name": "STAPOKIBART", "drugType": "Antibody",
        "maximumClinicalStage": "APPROVAL", "synonyms": [], "tradeNames": [],
        "mechanismsOfAction": None, "parentMolecule": None,
    },
}  # fmt: skip

DRUG_MAP = {
    "dupilumab": [{"id": "CHEMBL2108675", "name": "DUPILUMAB", "entity": "drug"}],
    "Dupixent": [{"id": "CHEMBL2108675", "name": "DUPILUMAB", "entity": "drug"}],
    "lebrikizumab": [{"id": "CHEMBL1743035", "name": "LEBRIKIZUMAB", "entity": "drug"}],
    "methotrexate sodium": [
        {"id": "CHEMBL3244648", "name": "METHOTREXATE SODIUM", "entity": "drug"}
    ],
    "stapokibart": [{"id": "CHEMBL5095324", "name": "STAPOKIBART", "entity": "drug"}],
    "insulin": [
        {"id": "CHEMBL1201497", "name": "INSULIN GLARGINE", "entity": "drug"},
        {"id": "CHEMBL1201538", "name": "INSULIN LISPRO", "entity": "drug"},
    ],
    "Insulin Glargine": [
        {"id": "CHEMBL1201497", "name": "INSULIN GLARGINE", "entity": "drug"},
        {"id": "CHEMBL2104391", "name": "INSULIN DETEMIR", "entity": "drug"},
    ],
}
TARGET_MAP = {
    "IL-13": [{"id": IL13, "name": "IL13", "entity": "target"}],
    "IL13": [{"id": IL13, "name": "IL13", "entity": "target"}],
    "JAK": [
        {"id": "ENSG00000162434", "name": "JAK1", "entity": "target"},
        {"id": "ENSG00000096968", "name": "JAK2", "entity": "target"},
    ],
}


def candidate(chembl: str, name: str, stage: str, *synonyms: str) -> dict[str, Any]:
    return {
        "maxClinicalStage": stage,
        "drug": {"id": chembl, "name": name, "drugType": "Antibody",
                 "synonyms": [{"label": s} for s in synonyms], "tradeNames": []},
    }  # fmt: skip


IL13_ROWS = [
    candidate("CHEMBL1743035", "LEBRIKIZUMAB", "PHASE_3", "MILR-1444A"),
    candidate("CHEMBL1743035", "LEBRIKIZUMAB", "PHASE_4", "MILR-1444A"),  # same drug, later
    candidate("CHEMBL4594300", "CENDAKIMAB", "PHASE_3", "CC-93538", "RPC4046"),
    candidate("CHEMBL1743081", "TRALOKINUMAB", "PHASE_4"),
    candidate("CHEMBL9", "QAX-576", "PHASE_2", "QA"),  # too-short synonym dropped
]


def graphql(req: httpx.Request) -> httpx.Response:
    body = json.loads(req.content)
    query, variables = body["query"], body["variables"]
    if "mapIds" in query:
        table = TARGET_MAP if variables["entities"] == ["target"] else DRUG_MAP
        mappings = [{"term": t, "hits": table.get(t, [])} for t in variables["terms"]]
        return httpx.Response(200, json={"data": {"mapIds": {"mappings": mappings}}})
    if "drugs(chemblIds" in query:
        found = [DRUGS[i] for i in variables["ids"] if i in DRUGS]
        return httpx.Response(200, json={"data": {"drugs": found}})
    if "target(ensemblId" in query:
        if variables["id"] != IL13:
            return httpx.Response(200, json={"data": {"target": None}})
        node: dict[str, Any] = {"id": IL13, "approvedSymbol": "IL13",
                                "approvedName": "interleukin 13"}  # fmt: skip
        if "drugAndClinicalCandidates" in query:
            node["drugAndClinicalCandidates"] = {"count": len(IL13_ROWS), "rows": IL13_ROWS}
        return httpx.Response(200, json={"data": {"target": node}})
    raise AssertionError(query)


@pytest.fixture
def rec() -> Recorder:
    return Recorder(graphql)


@pytest.fixture
def ot(rec: Recorder) -> OpenTargetsClient:
    http = HttpClient(transport=rec.transport, rate_limit=None, max_retries=0)
    return OpenTargetsClient(http=http)


# ---------------------------------------------------------------- client


def test_drugs_by_name(ot: OpenTargetsClient, rec: Recorder) -> None:
    found = ot.drugs_by_name(["dupilumab", "Dupixent", "methotrexate sodium", "stapokibart",
                              "insulin", "nothing"])  # fmt: skip
    assert len(rec.requests) == 2  # one mapIds, one drugs: batched
    dupi = found["dupilumab"]
    assert dupi is not None
    assert dupi.target_symbols == ("IL4R",)
    assert dupi.action_types == ("ANTAGONIST",)
    assert dupi.url.endswith("/drug/CHEMBL2108675")
    assert found["Dupixent"] == dupi  # a brand name
    mtx = found["methotrexate sodium"]
    assert mtx is not None
    assert mtx.target_symbols == ("DHFR",)  # from the parent molecule
    stapo = found["stapokibart"]
    assert stapo is not None
    assert stapo.mechanisms == ()
    assert found["insulin"] is None  # two hits, neither exact: ambiguous, not guessed
    assert found["nothing"] is None


def test_exact_name_wins_among_several_hits(ot: OpenTargetsClient) -> None:
    assert ot.map_drugs(["Insulin Glargine"]) == {"Insulin Glargine": "CHEMBL1201497"}


def test_find_target(ot: OpenTargetsClient, rec: Recorder) -> None:
    il13 = ot.find_target("IL-13")
    assert il13 == Target(IL13, "IL13", "interleukin 13")
    assert il13.url.endswith(IL13)
    n = len(rec.requests)
    assert ot.find_target(IL13) == il13
    assert len(rec.requests) == n + 1  # an Ensembl ID skips the name lookup
    assert ot.find_target("JAK") is None  # ambiguous
    assert ot.find_target("ENSG00000000001") is None


def test_target_drugs(ot: OpenTargetsClient) -> None:
    drugs = ot.target_drugs("IL13")
    assert [(d.name, d.max_stage) for d in drugs] == [
        ("LEBRIKIZUMAB", "PHASE_4"),  # the later of its two rows
        ("TRALOKINUMAB", "PHASE_4"),
        ("CENDAKIMAB", "PHASE_3"),
        ("QAX-576", "PHASE_2"),
    ]
    assert drugs[2].search_terms() == ("CENDAKIMAB", "CC-93538", "RPC4046")
    assert drugs[3].search_terms() == ("QAX-576",)
    assert ot.target_drugs("JAK") == []


def test_graphql_errors_raise(rec: Recorder) -> None:
    broken = Recorder(lambda req: httpx.Response(
        200, json={"errors": [{"message": "Cannot query field 'x' on type 'Drug'"}]}))  # fmt: skip
    http = HttpClient(transport=broken.transport, rate_limit=None, max_retries=0)
    with OpenTargetsClient(http=http) as client, pytest.raises(OpenTargetsError, match="field"):
        client.drug("dupilumab")


# ---------------------------------------------------------------- evidence source


def test_mechanism_source(ot: OpenTargetsClient, rec: Recorder) -> None:
    src = MechanismSource(client=ot)
    src.prefetch(["dupilumab", "lebrikizumab", "insulin"])
    assert len(rec.requests) == 2
    e = src.fetch("lebrikizumab")
    assert len(rec.requests) == 2  # served from the prefetch
    assert e.metrics["matched"] is True
    assert e.metrics["targets"] == "IL13"
    assert e.metrics["description"] == "Interleukin-13 inhibitor"
    assert e.metrics["max_clinical_stage"] == "APPROVAL"
    assert e.items[0]["target"] == "IL13"
    assert e.url is not None
    missing = src.fetch("insulin")
    assert missing.metrics["matched"] is False
    assert missing.metrics["n_targets"] == 0
    src.fetch("stapokibart")  # not prefetched: looked up on its own
    assert len(rec.requests) == 4


def test_mechanism_source_errors_are_transient() -> None:
    down = Recorder(lambda req: httpx.Response(503, text="down"))
    http = HttpClient(transport=down.transport, rate_limit=None, max_retries=0)
    src = MechanismSource(client=OpenTargetsClient(http=http))
    src.prefetch(["dupilumab"])  # swallowed
    with pytest.raises(EvidenceError, match="mechanism"):
        src.fetch("dupilumab")
    with RweCollector([src], cache=False) as c:
        assert c.collect("dupilumab").errors == ("mechanism",)


# ---------------------------------------------------------------- landscape


def test_target_search_builds_intervention_query(
    monkeypatch: pytest.MonkeyPatch, ot: OpenTargetsClient
) -> None:
    seen: dict[str, Any] = {}

    def fake_search(keywords: str, **kw: Any) -> list[Any]:
        seen["keywords"] = keywords
        seen.update(kw)
        return []

    monkeypatch.setattr(landscape_module, "companies_for_keywords", fake_search)
    result = landscape("IL-13", by="target", condition='"atopic dermatitis"',
                       targets_client=ot, client=object())  # type: ignore[arg-type]  # fmt: skip
    assert seen["field"] == "intr"
    assert seen["keywords"] == (
        '"LEBRIKIZUMAB" OR "MILR-1444A" OR "TRALOKINUMAB" OR "CENDAKIMAB" OR "CC-93538" '
        'OR "RPC4046" OR "QAX-576"'
    )
    query: StudyQuery = seen["query"]
    assert query.to_params()["query.cond"] == '"atopic dermatitis"'
    assert result.target is not None
    assert result.target.symbol == "IL13"
    assert len(result.target_drugs) == 4
    capped = landscape("IL13", by="target", targets_client=ot, max_target_drugs=1,
                       client=object())  # type: ignore[arg-type]  # fmt: skip
    assert capped is not None
    assert seen["keywords"] == '"LEBRIKIZUMAB" OR "MILR-1444A"'


def test_target_search_errors(ot: OpenTargetsClient) -> None:
    with pytest.raises(ValueError, match="no target matching 'JAK'"):
        landscape("JAK", by="target", targets_client=ot)
    with pytest.raises(ValueError, match="put the disease in query"):
        landscape("x", by="disease", condition="y")


class FakeMechanism:
    """Targets by drug name, without Open Targets."""

    name = "mechanism"
    TARGETS: ClassVar[dict[str, str]] = {
        "dupilumab": "IL4R",
        "upadacitinib": "JAK1; JAK2",
        "ABC-123": "IL4R",
        "rocatinlimab": "TNFRSF4",
        "adalimumab": "TNF",
    }

    def __init__(self) -> None:
        self.prefetched: list[str] = []

    def prefetch(self, drugs: list[str]) -> None:
        self.prefetched.extend(drugs)

    def fetch(self, drug: str) -> Evidence:
        targets = self.TARGETS.get(drug, "")
        return Evidence(self.name, drug, {"matched": bool(targets), "targets": targets})


def test_target_dimension_and_prefetch() -> None:
    fake = FakeMechanism()
    base = Landscape(query="q", by="disease", rows=ROWS)
    with RweCollector([fake], cache=False) as c:
        ls = base.add_evidence(c, include_unresolved=True)
    assert "ABC-123" in fake.prefetched  # one batch before the per-drug fetches
    table = {r["target"]: r["total"] for r in ls.pivot("target")}
    assert table["IL4R"] == 3  # dupilumab's two trials + ABC-123's one
    assert table["JAK1"] == table["JAK2"] == 1  # a drug counts under each of its targets
    assert table["(no target data)"] == 3  # crisaborole, earlydrug, stopdrug: no targets
    assert table["(no drug)"] == 1
    assert ls.targets_of("Upadacitinib") == ("JAK1", "JAK2")
    assert ls.targets_of("unknown") == ()
    by_phase = {r["target"]: r for r in ls.pivot("target", "phase")}
    assert by_phase["IL4R"]["PHASE3"] == 2


# ---------------------------------------------------------------- loss of exclusivity


def test_loe_same_target() -> None:
    ob = OrangeBook.from_texts(PRODUCTS, PATENTS, EXCLUSIVITY)
    pb = PurpleBook.from_text(PB_OLD + PB_NEW.split("\n", 1)[1])
    today = dt.date(2026, 12, 4)
    patents = FdaExclusivitySource(orange_book=ob, purple_book=pb, today=today)
    base = Landscape(query="q", by="disease", rows=ROWS)
    with RweCollector([patents, FakeMechanism()], cache=False) as c:
        ls = base.add_evidence(c, include_unresolved=True)
    report = loe_report(ls, today=today)
    dupi = next(d for d in report.drugs if d.drug == "dupilumab")
    assert dupi.targets == "IL4R"
    by_name = {c.drug: c for c in report.challengers}
    assert by_name["ABC-123"].targets == "IL4R"
    assert by_name["ABC-123"].same_target_as == "dupilumab (expiring)"
    assert by_name["rocatinlimab"].same_target_as == ""  # OX40: no approved drug shares it
    only = loe_report(ls, same_target_only=True, today=today)
    assert [c.drug for c in only.challengers] == ["ABC-123"]


def test_loe_same_target_lists_expiring_first() -> None:
    rows = (*ROWS, row("NCT20", "XYZ-9", company="Newco"))
    FakeMechanism.TARGETS["XYZ-9"] = "IL4R; TNF; JAK1"
    try:
        ob = OrangeBook.from_texts(PRODUCTS, PATENTS, EXCLUSIVITY)
        pb = PurpleBook.from_text(PB_OLD + PB_NEW.split("\n", 1)[1])
        today = dt.date(2026, 12, 4)
        patents = FdaExclusivitySource(orange_book=ob, purple_book=pb, today=today)
        with RweCollector([patents, FakeMechanism()], cache=False) as c:
            ls = Landscape(query="q", by="disease", rows=rows).add_evidence(
                c, include_unresolved=True
            )
        xyz = next(c for c in loe_report(ls, today=today).challengers if c.drug == "XYZ-9")
        assert xyz.same_target_as == (
            "dupilumab (expiring); upadacitinib (protected); adalimumab (already_open)"
        )
    finally:
        del FakeMechanism.TARGETS["XYZ-9"]


# ---------------------------------------------------------------- CLI


def test_cli_target(
    monkeypatch: pytest.MonkeyPatch, ot: OpenTargetsClient, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "OpenTargetsClient", lambda **kw: ot)
    assert cli.main(["target", "IL-13"]) == 0
    out = capsys.readouterr().out
    assert "IL13 (interleukin 13)" in out
    assert "4 drugs and candidates" in out
    assert "cendakimab" in out
    assert "CC-93538" in out
    assert cli.main(["target", "IL13", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["target"]["symbol"] == "IL13"
    assert cli.main(["target", "JAK"]) == 2


def test_cli_landscape_target_options() -> None:
    args = cli.build_parser().parse_args(
        ["landscape", "IL13", "--by", "target", "--condition", "x", "--same-target-only"]
    )
    assert args.by == "target"
    assert args.condition == "x"
    assert args.same_target_only
    assert "mechanism" not in cli.DEFAULT_RWE_SOURCES.split(",")
