"""trialmap.repurposing: from a disease to hypotheses about existing drugs.

Everything runs against the synthetic server in ``repurposing_world`` and in-memory fake
evidence sources: no network, no real records.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import Recorder
from tests.unit import repurposing_world as world
from trialmap import repurposing
from trialmap._http import HttpClient
from trialmap.exceptions import EvidenceError
from trialmap.repurposing import (
    DISCLAIMER,
    EVIDENCE_KINDS,
    PROGRESS_STEPS,
    Candidate,
    LaneThresholds,
    RepurposingReport,
    repurpose,
)
from trialmap.rwe import Evidence, MemoryEvidenceCache, Scalar
from trialmap.targets import AmbiguousDiseaseError, Disease, OpenTargetsClient

# ---------------------------------------------------------------- fakes


class Fake:
    """An evidence source with canned answers: ``answer(drug)`` returns an Evidence, or raises."""

    def __init__(self, name: str, answer: Callable[[str], Evidence], delay: float = 0.0) -> None:
        self.name = name
        self.answer = answer
        self.delay = delay
        self.calls: list[str] = []
        self._lock = threading.Lock()
        self._active = 0
        self.max_active = 0
        self.closed = False

    def fetch(self, drug: str) -> Evidence:
        with self._lock:
            self.calls.append(drug)
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            if self.delay:
                time.sleep(self.delay)
            return self.answer(drug)
        finally:
            with self._lock:
                self._active -= 1

    def close(self) -> None:
        self.closed = True


TRIALS = {"AVAPRITINIB": 0, "SUNITINIB": 5, "TWOSUP": 1}
PAPERS = {"AVAPRITINIB": 2, "SUNITINIB": 30}


def trials_answer(drug: str) -> Evidence:
    if drug == "ANTIBODYX":
        raise EvidenceError("ctgov_interventional: HTTP 503")
    n = TRIALS.get(drug, 0)
    items = tuple({"nct_id": f"NCT{i:04d}"} for i in range(n))
    return Evidence(
        "ctgov_interventional",
        drug,
        {"n_studies": n, "status_counts": ""},
        items,
        url="https://clinicaltrials.gov/search?intr=" + drug,
        data_updated="2026-12-21T10:00:04",
        retrieved="2026-12-22",
    )


def papers_answer(drug: str) -> Evidence:
    n = PAPERS.get(drug, 0)
    query = f'"{drug}"[tiab] AND "chronic myeloid leukemia"[tiab]'
    return Evidence("pubmed", drug, {"n_articles": n, "n_rwe": 0, "query": query},
                    retrieved="2026-12-22")  # fmt: skip


def label_answer(drug: str) -> Evidence:
    if drug == "SUNITINIB":
        items: tuple[dict[str, Scalar], ...] = (
            {"organ": "liver", "phrase": "Hepatotoxicity", "sentence": "Severe hepatotoxicity.",
             "set_id": "set-1", "effective": "2026-08-14", "n_labels": 2},
            {"organ": "heart", "phrase": "heart failure", "sentence": "Heart failure occurred.",
             "set_id": "set-1", "effective": "2026-08-14", "n_labels": 1},
        )  # fmt: skip
        metrics: dict[str, Scalar] = {
            "state": "boxed_warning",
            "n_labels": 3,
            "n_boxed": 2,
            "n_inspected": 2,
        }
        return Evidence("fda_label", drug, metrics, items, data_updated="2026-12-20")
    state = "no_boxed_warning" if drug == "AVAPRITINIB" else "no_label"
    return Evidence("fda_label", drug, {"state": state, "n_labels": int(state != "no_label")})


def exclusivity_answer(drug: str) -> Evidence:
    metrics: dict[str, Scalar]
    if drug == "SUNITINIB":
        metrics = {
            "listed_in": "orange_book",
            "generics_marketed": True,
            "protected_until": "2032-07-09",
            "core_expiry": "2027-01-01",
        }
    elif drug == "AVAPRITINIB":
        metrics = {
            "listed_in": "orange_book",
            "generics_marketed": False,
            "protected_until": "2042-03-08",
            "core_expiry": "2036-01-01",
        }
    else:
        metrics = {"listed_in": ""}
    return Evidence("fda_exclusivity", drug, metrics, data_updated="2026-11-13")


def fakes(**delays: float) -> dict[str, Fake]:
    return {
        "trials": Fake("ctgov_interventional", trials_answer, delays.get("trials", 0.0)),
        "literature": Fake("pubmed", papers_answer),
        "labels": Fake("fda_label", label_answer),
        "exclusivity": Fake("fda_exclusivity", exclusivity_answer),
    }


@pytest.fixture
def server() -> world.Server:
    return world.Server()


@pytest.fixture
def ot(server: world.Server) -> OpenTargetsClient:
    rec = Recorder(server)
    return OpenTargetsClient(
        http=HttpClient(transport=rec.transport, rate_limit=None, max_retries=0)
    )


def run(
    ot: OpenTargetsClient, sources: dict[str, Fake] | None = None, **kw: Any
) -> RepurposingReport:
    kw.setdefault("sources", sources if sources is not None else fakes())
    return repurpose("MONDO_0011996", client=ot, **kw)


def candidate(report: RepurposingReport, name: str) -> Candidate:
    return next(c for c in report.candidates if c.drug == name)


def names(items: Any) -> list[str]:
    return [i.drug for i in items]


# ---------------------------------------------------------------- acceptance: CML


def test_cml_targets_and_drug_groups(ot: OpenTargetsClient) -> None:
    report = run(ot, targets=5)
    top5 = [a.target.symbol for a in report.targets]
    assert top5 == ["ABL1", "BCR", "KIT", "SETBP1", "PDGFRB"]
    assert report.disease == Disease("MONDO_0011996", "chronic myeloid leukemia")
    # imatinib, dasatinib, nilotinib, bosutinib, ponatinib and asciminib are approved for CML
    approved = names(report.approved)
    for drug in ("IMATINIB", "DASATINIB ANHYDROUS", "NILOTINIB", "BOSUTINIB", "PONATINIB",
                 "ASCIMINIB"):  # fmt: skip
        assert drug in approved
    assert "OLDDRUG" in approved  # phase 4 counts as marketed (Open Targets ranks it so)
    assert names(report.in_development) == ["INDEVA", "INDEVB"]
    assert [d.stage for d in report.in_development] == ["PHASE_3", "PHASE_2"]
    # avapritinib acts on KIT and has no CML indication: a candidate
    avapritinib = candidate(report, "AVAPRITINIB")
    assert [t.target.symbol for t in avapritinib.targets] == ["KIT"]
    assert avapritinib.max_stage == "APPROVAL"
    # nothing linked to CML is also a candidate
    assert not set(approved + names(report.in_development)) & set(names(report.candidates))


def test_salt_variants_merge_by_parent_molecule(ot: OpenTargetsClient) -> None:
    report = run(ot)
    approved = {d.drug: d for d in report.approved}
    imatinib = approved["IMATINIB"]
    assert imatinib.chembl_id == "CHEMBL1001"  # the parent's ID
    assert imatinib.salts == ("IMATINIB MESYLATE",)
    assert "IMATINIB MESYLATE" not in approved  # one entry, not two
    assert approved["BOSUTINIB"].salts == ("BOSUTINIB MONOHYDRATE",)  # only the salt was listed
    assert approved["ASCIMINIB"].chembl_id == "CHEMBL1011"
    assert approved["IMATINIB"].target_symbols == ("ABL1", "KIT", "PDGFRB")
    # the parent keeps the display name even when the salt has the shorter name
    assert approved["DASATINIB ANHYDROUS"].salts == ("DASATINIB",)
    # and the same in the candidates
    sunitinib = candidate(report, "SUNITINIB")
    assert sunitinib.salts == ("SUNITINIB MALATE",)
    assert sunitinib.chembl_id == "CHEMBL2003"
    assert sum(c.drug.startswith("SUNITINIB") for c in report.candidates) == 1


def test_lookups_use_the_shortest_name_of_the_molecule(ot: OpenTargetsClient) -> None:
    sources = fakes()
    report = run(ot, sources)
    lookupx = candidate(report, "LOOKUPX ANHYDROUS")  # the parent's name is for display
    assert lookupx.salts == ("LOOKUPX",)
    assert lookupx.lookup_name == "LOOKUPX"
    assert "LOOKUPX" in sources["trials"].calls
    assert "LOOKUPX ANHYDROUS" not in sources["trials"].calls
    assert candidate(report, "SUNITINIB").lookup_name == "SUNITINIB"


def test_agonists_are_left_out_by_default(ot: OpenTargetsClient) -> None:
    report = run(ot)
    assert "BECAPLERMIN" not in names(report.candidates)  # a PDGF agonist is not a CML candidate
    assert "INVAGO" not in names(report.candidates)  # an inverse agonist is not in the default set
    assert report.excluded["action_not_allowed"] == 2


def test_the_action_filter_is_per_drug_and_target_pair(ot: OpenTargetsClient) -> None:
    """MULTIACT agonises BCR (not allowed) but inhibits KIT: it stays, with KIT only."""
    report = run(ot)
    multi = candidate(report, "MULTIACT")
    assert [t.target.symbol for t in multi.targets] == ["KIT"]
    assert multi.action_types == ("INHIBITOR",)


@pytest.mark.parametrize(
    ("actions", "expect_in", "expect_out"),
    [
        ("any", {"BECAPLERMIN", "INVAGO"}, set()),
        ({"AGONIST"}, {"BECAPLERMIN"}, {"INVAGO", "AVAPRITINIB"}),
        (["inverse agonist", "inhibitor"], {"INVAGO", "AVAPRITINIB"}, {"BECAPLERMIN"}),
        ("inhibiting", {"AVAPRITINIB"}, {"BECAPLERMIN", "INVAGO"}),
    ],
)
def test_actions_parameter(
    ot: OpenTargetsClient, actions: Any, expect_in: set[str], expect_out: set[str]
) -> None:
    got = set(names(run(ot, actions=actions, evidence=()).candidates))
    assert expect_in <= got
    assert not expect_out & got


def test_unknown_stage_preclinical_and_no_mechanism_are_excluded_and_counted(
    ot: OpenTargetsClient,
) -> None:
    report = run(ot)
    candidates = names(report.candidates)
    for left_out in ("PRECLINX", "UNKNOWNX", "NOMECHX"):
        assert left_out not in candidates
    assert report.excluded == {
        "action_not_allowed": 2,
        "below_min_stage": 2,
        "no_mechanism_data": 1,
    }
    assert any("no mechanism" in w for w in report.warnings)
    assert "EARLYX" in candidates  # early phase 1 is not below phase 1


def test_min_stage(ot: OpenTargetsClient) -> None:
    report = run(ot, min_stage="PHASE_3", evidence=())
    assert {c.max_stage for c in report.candidates} <= {"PHASE_3", "APPROVAL"}
    assert "EARLYX" not in names(report.candidates)
    assert report.excluded["below_min_stage"] >= 5
    report = run(ot, min_stage="PRECLINICAL", evidence=())
    assert "PRECLINX" in names(report.candidates)
    assert "UNKNOWNX" not in names(report.candidates)  # an unknown stage ranks below everything


def test_candidates_are_ordered_by_stage_then_supported_targets_then_name(
    ot: OpenTargetsClient,
) -> None:
    report = run(ot, evidence=())
    assert names(report.candidates) == [
        "AVAPRITINIB", "SUNITINIB",  # APPROVAL; one supported target each, so by name
        "ANTIBODYX", "LOOKUPX ANHYDROUS",  # PHASE_3
        "TWOSUP",  # PHASE_2, two supported targets beats one...
        "DEGRADEX", "MULTIACT",  # ...and the rest by name
        "EARLYX", "BLOCKX",  # PHASE_1: one supported target beats none
    ]  # fmt: skip
    again = run(ot, evidence=())
    assert names(again.candidates) == names(report.candidates)  # deterministic


# ---------------------------------------------------------------- the target lane


def test_target_lane_returns_the_target_and_its_datatypes(ot: OpenTargetsClient) -> None:
    kit = candidate(run(ot, evidence=()), "AVAPRITINIB")
    lane = kit.lane("target")
    assert (lane.status, lane.value, lane.threshold) == ("supported", 1, 1)
    (support,) = lane.targets
    assert support.target.symbol == "KIT"
    assert support.action_type == "INHIBITOR"
    assert support.association_score == pytest.approx(0.709)
    assert support.datatypes == ("affected_pathway", "literature", "somatic_mutation")
    assert "clinical" not in support.datatypes  # a drug is not independent evidence


def test_a_target_backed_only_by_clinical_evidence_is_not_supported(ot: OpenTargetsClient) -> None:
    blockx = candidate(run(ot, evidence=()), "BLOCKX")  # PDGFRB: 0.99 clinical, little else
    assert blockx.lane("target").status == "not_supported"
    assert blockx.lane("target").value == 0
    (support,) = blockx.targets
    assert not support.supported
    assert support.datatypes == ()
    assert blockx.lane("target").targets == ()  # the lane lists supporting targets only


def test_thresholds_are_parameters(ot: OpenTargetsClient) -> None:
    strict = run(ot, evidence=(), thresholds=LaneThresholds(min_datatypes=4))
    assert candidate(strict, "AVAPRITINIB").lane("target").status == "not_supported"
    loose = run(ot, evidence=(), thresholds=LaneThresholds(datatype_score=0.3))
    blockx = candidate(loose, "BLOCKX").lane("target")  # animal_model .32 and somatic .3
    assert blockx.status == "supported"
    assert blockx.targets[0].datatypes == ("animal_model", "somatic_mutation")
    papers = run(ot, thresholds=LaneThresholds(min_papers=2))
    assert candidate(papers, "AVAPRITINIB").lane("literature").status == "supported"
    trials = run(ot, thresholds=LaneThresholds(min_trials=6))
    assert candidate(trials, "SUNITINIB").lane("trial").status == "not_supported"
    assert trials.settings["thresholds"]["min_trials"] == 6


def test_top_targets_param_limits_the_search(ot: OpenTargetsClient) -> None:
    report = run(ot, targets=2, evidence=())
    assert [a.target.symbol for a in report.targets] == ["ABL1", "BCR"]
    # only drugs acting on ABL1 or BCR can be candidates, and only by an allowed action
    assert names(report.candidates) == ["ANTIBODYX"]
    assert report.excluded["action_not_allowed"] >= 1  # MULTIACT agonises BCR
    assert [a.target.symbol for a in run(ot, min_score=0.7, evidence=()).targets] == [
        "ABL1", "BCR", "KIT",
    ]  # fmt: skip


# ---------------------------------------------------------------- the evidence lanes


def test_a_lane_distinguishes_zero_found_from_failed_from_not_looked_up(
    ot: OpenTargetsClient,
) -> None:
    report = run(ot, max_candidates=3)
    assert [c.drug for c in report.candidates[:3]] == ["AVAPRITINIB", "SUNITINIB", "ANTIBODYX"]
    avapritinib = candidate(report, "AVAPRITINIB")
    zero = avapritinib.lane("trial")  # asked, answered, found nothing
    assert (zero.status, zero.value, zero.has_data) == ("not_supported", 0, True)
    assert zero.summary == "0 studies"
    paper = avapritinib.lane("literature")
    assert (paper.status, paper.value) == ("not_supported", 2)  # 2 papers, 3 needed
    failed = candidate(report, "ANTIBODYX").lane("trial")  # the lookup broke
    assert (failed.status, failed.value, failed.has_data) == ("failed", None, False)
    assert "503" in failed.note
    assert failed.summary == "no data (lookup failed)"
    skipped = candidate(report, "TWOSUP").lane("trial")  # past max_candidates
    assert (skipped.status, skipped.value, skipped.has_data) == ("not_looked_up", None, False)
    assert skipped.summary == "no data (not looked up)"
    sunitinib = candidate(report, "SUNITINIB")
    assert [lane.status for lane in sunitinib.lanes] == ["supported"] * 3
    assert sunitinib.lanes_agreeing == 3
    # a failed lookup does not count as agreeing, and not as disagreeing either
    assert avapritinib.lanes_agreeing == 1
    assert candidate(report, "ANTIBODYX").lanes_agreeing == 1  # the target lane only


def test_max_candidates_enriches_the_top_and_reports_the_rest(ot: OpenTargetsClient) -> None:
    sources = fakes()
    report = run(ot, sources, max_candidates=3)
    assert len(report.candidates) == 9
    assert report.not_enriched == 6
    assert sorted(sources["trials"].calls) == ["ANTIBODYX", "AVAPRITINIB", "SUNITINIB"]
    assert [c.enriched for c in report.candidates] == [True] * 3 + [False] * 6
    # the cheap Open Targets fields exist for every candidate, enriched or not
    last = report.candidates[-1]
    assert last.targets
    assert last.lane("target").has_data
    assert last.max_stage
    assert last.flags.state == "not_looked_up"
    assert last.exclusivity.state == "not_looked_up"
    assert report.settings["max_candidates"] == 3
    assert run(ot, max_candidates=0).not_enriched == 9


def test_everything_is_enriched_under_the_cap(ot: OpenTargetsClient) -> None:
    report = run(ot, max_candidates=50)
    assert report.not_enriched == 0
    assert all(c.enriched for c in report.candidates)


def test_evidence_subset_runs_only_what_was_asked(ot: OpenTargetsClient) -> None:
    sources = fakes()
    report = run(ot, sources, evidence=("trials",))
    assert sources["trials"].calls
    assert not sources["literature"].calls
    assert not sources["labels"].calls
    assert not sources["exclusivity"].calls
    c = candidate(report, "SUNITINIB")
    assert c.lane("trial").status == "supported"
    assert c.lane("literature").status == "not_looked_up"
    assert c.flags.state == "not_looked_up"
    none = run(ot, fakes(), evidence=())
    assert none.not_enriched == 0  # nothing was asked for, so nothing was skipped
    assert all(not c.enriched for c in none.candidates)
    assert set(EVIDENCE_KINDS) == {"trials", "literature", "labels", "exclusivity"}


def test_boxed_warning_and_exclusivity_are_carried_with_their_states(
    ot: OpenTargetsClient,
) -> None:
    report = run(ot)
    sunitinib = candidate(report, "SUNITINIB")
    assert sunitinib.flags.state == "boxed_warning"
    assert sunitinib.flags.organs == ("liver", "heart")
    liver = sunitinib.flags.flags[0]
    assert (liver.phrase, liver.set_id, liver.effective, liver.n_labels) == (
        "Hepatotoxicity", "set-1", "2026-08-14", 2,
    )  # fmt: skip
    assert (sunitinib.flags.n_labels, sunitinib.flags.n_boxed) == (3, 2)
    assert sunitinib.exclusivity.state == "listed"
    assert sunitinib.exclusivity.generic_available is True
    assert sunitinib.exclusivity.protected_until == "2032-07-09"
    avapritinib = candidate(report, "AVAPRITINIB")
    assert avapritinib.flags.state == "no_boxed_warning"
    assert avapritinib.flags.flags == ()
    assert avapritinib.exclusivity.generic_available is False
    assert avapritinib.exclusivity.protected_until == "2042-03-08"
    other = candidate(report, "TWOSUP")
    assert other.flags.state == "no_label"
    assert other.exclusivity.state == "not_listed"
    assert other.exclusivity.generic_available is None


def test_failed_label_and_exclusivity_lookups_say_so(ot: OpenTargetsClient) -> None:
    def boom(drug: str) -> Evidence:
        raise EvidenceError("openFDA is down")

    sources = fakes()
    sources["labels"] = Fake("fda_label", boom)
    sources["exclusivity"] = Fake("fda_exclusivity", boom)
    c = candidate(run(ot, sources), "SUNITINIB")
    assert c.flags.state == "failed"
    assert "down" in c.flags.note
    assert c.exclusivity.state == "failed"
    assert "down" in c.exclusivity.note


def test_links_point_at_the_sources(ot: OpenTargetsClient) -> None:
    c = candidate(run(ot), "SUNITINIB")
    assert c.links.opentargets == "https://platform.opentargets.org/drug/CHEMBL2003"
    assert c.links.nct_ids == ("NCT0000", "NCT0001", "NCT0002", "NCT0003", "NCT0004")
    assert c.links.ctgov == "https://clinicaltrials.gov/search?intr=SUNITINIB"
    assert c.links.pubmed.startswith("https://pubmed.ncbi.nlm.nih.gov/?term=")
    assert "SUNITINIB" in c.links.pubmed
    assert "chronic+myeloid+leukemia" in c.links.pubmed
    bare = candidate(run(ot, evidence=()), "SUNITINIB")
    assert bare.links.nct_ids == ()
    assert bare.links.pubmed == ""


# ---------------------------------------------------------------- indications elsewhere


def test_other_indications_are_sorted_capped_and_counted(ot: OpenTargetsClient) -> None:
    report = run(ot, evidence=(), max_indications=15)
    avapritinib = candidate(report, "AVAPRITINIB")
    # an ancestor of CML ("neoplasm", "myeloid neoplasm") is listed here, not treated as CML
    assert [(i.name, i.stage) for i in avapritinib.indications_elsewhere] == [
        ("gastrointestinal stromal tumor", "APPROVAL"),
        ("neoplasm", "APPROVAL"),
        ("systemic mastocytosis", "PHASE_2"),
        ("myeloid neoplasm", "PHASE_1"),
    ]
    assert avapritinib.n_indications == 4
    sunitinib = candidate(report, "SUNITINIB")  # the salt's PHASE_3 entry does not outrank APPROVAL
    assert sunitinib.n_indications == 21
    assert len(sunitinib.indications_elsewhere) == 15
    assert sunitinib.indications_elsewhere[0].name == "renal cell carcinoma"
    capped = candidate(run(ot, evidence=(), max_indications=3), "SUNITINIB")
    assert len(capped.indications_elsewhere) == 3
    assert capped.n_indications == 21
    assert candidate(report, "EARLYX").indications_elsewhere == ()


# ---------------------------------------------------------------- resolving the disease


def test_an_ambiguous_name_raises_with_structured_hits_and_does_no_more_work(
    ot: OpenTargetsClient, server: world.Server
) -> None:
    with pytest.raises(AmbiguousDiseaseError) as caught:
        repurpose("CML", client=ot, sources=fakes())
    assert caught.value.hits[0].id == "MONDO_0011996"
    assert not server.queries("associatedTargets")  # nothing ran past the picker


def test_name_id_and_object_inputs_agree(ot: OpenTargetsClient) -> None:
    by_name = repurpose("Chronic Myeloid Leukemia", client=ot, sources=fakes(), evidence=())
    by_id = run(ot, evidence=())
    by_object = repurpose(Disease("MONDO_0011996", "chronic myeloid leukemia"), client=ot,
                          sources=fakes(), evidence=())  # fmt: skip
    assert names(by_name.candidates) == names(by_id.candidates) == names(by_object.candidates)
    assert [d.id for d in by_name.alternatives] == ["MONDO_0004643", "MONDO_0018874"]
    assert by_id.alternatives == ()


def test_a_disease_with_no_targets_gives_an_empty_report_with_a_warning() -> None:
    server = world.Server(associations=[])
    rec = Recorder(server)
    ot = OpenTargetsClient(http=HttpClient(transport=rec.transport, rate_limit=None, max_retries=0))
    report = repurpose("MONDO_0011996", client=ot, sources=fakes())
    assert report.targets == ()
    assert report.candidates == ()
    assert report.approved
    assert any("no targets" in w for w in report.warnings)


# ---------------------------------------------------------------- plumbing


def test_progress_reports_each_step_in_order_from_the_calling_thread(
    ot: OpenTargetsClient,
) -> None:
    events: list[tuple[str, int, int, int]] = []
    run(ot, progress=lambda s, d, n: events.append((s, d, n, threading.get_ident())))
    order = [s for s, _ in PROGRESS_STEPS]
    seen = list(dict.fromkeys(e[0] for e in events))
    assert seen == order  # every step ran, in order
    assert {e[3] for e in events} == {threading.get_ident()}
    for step in order:
        done = [d for s, d, _, _ in events if s == step]
        total = {n for s, _, n, _ in events if s == step}
        assert len(total) == 1
        assert done == sorted(done)
        assert done[0] == 0
        assert done[-1] == total.pop()
    skipped = []
    run(ot, evidence=("labels",), progress=lambda s, d, n: skipped.append(s))
    assert "trials" not in skipped
    assert "labels" in skipped


def test_lookups_run_in_parallel_but_never_beyond_workers(ot: OpenTargetsClient) -> None:
    sources = fakes(trials=0.02)
    run(ot, sources, workers=2)
    assert sources["trials"].max_active == 2
    serial = fakes(trials=0.005)
    run(ot, serial, workers=1)
    assert serial["trials"].max_active == 1


def test_a_cache_serves_repeat_lookups_and_never_stores_failures(ot: OpenTargetsClient) -> None:
    cache = MemoryEvidenceCache()
    first = fakes()
    run(ot, first, cache=cache)
    n_first = len(first["trials"].calls)
    second = fakes()
    again = run(ot, second, cache=cache)
    assert second["trials"].calls == ["ANTIBODYX"]  # only the failed one is tried again
    assert not second["literature"].calls
    assert not second["labels"].calls
    assert candidate(again, "SUNITINIB").lane("trial").value == 5  # from the cache
    assert candidate(again, "ANTIBODYX").lane("trial").status == "failed"
    assert n_first == 9


def test_report_is_json_ready_and_has_flat_rows(ot: OpenTargetsClient) -> None:
    report = run(ot)
    data = json.loads(json.dumps(report.to_dict()))
    assert data["disease"]["id"] == "MONDO_0011996"
    assert data["notice"] == DISCLAIMER
    assert "medical, legal or investment advice" in DISCLAIMER
    rows = report.candidate_rows()
    assert len(rows) == 9
    row = next(r for r in rows if r["drug"] == "SUNITINIB")
    assert row["lanes_agreeing"] == 3
    assert row["trial_status"] == "supported"
    assert row["trial_value"] == 5
    assert row["boxed_warning_organs"] == "liver; heart"
    assert row["generic_available"] is True
    assert row["protected_until"] == "2032-07-09"
    failed = next(r for r in rows if r["drug"] == "ANTIBODYX")
    assert failed["trial_status"] == "failed"
    assert failed["trial_value"] is None


def test_data_dates_cover_every_source_used(ot: OpenTargetsClient) -> None:
    dates = run(ot).data_dates
    assert dates["open_targets"] == "26.09"
    assert dates["ctgov_interventional"] == "2026-12-21T10:00:04"
    assert dates["fda_label"] == "2026-12-20"
    assert dates["fda_exclusivity"] == "2026-11-13"
    assert dates["pubmed"] == "2026-12-22"  # no publication date of its own: when it was read
    assert list(dates) == sorted(dates)


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"targets": 0}, "targets"),
        ({"min_stage": "PHASE_9"}, "min_stage"),
        ({"evidence": ("trials", "gossip")}, "unknown evidence"),
        ({"workers": 0}, "workers"),
        ({"max_candidates": -1}, "max_candidates"),
        ({"actions": "inhibitng"}, "actions must be"),
        ({"sources": {"gossip": None}}, "unknown evidence"),
    ],
)
def test_bad_parameters_fail_before_any_request(
    ot: OpenTargetsClient, server: world.Server, kw: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        repurpose("MONDO_0011996", client=ot, **kw)
    assert not server.requests


# ---------------------------------------------------------------- default sources


class Recording:
    """Stands in for a source class: remembers how it was built and whether it was closed."""

    built: list[Recording] = []  # noqa: RUF012

    def __init__(self, name: str, **kwargs: Any) -> None:
        self.name = name
        self.kwargs = kwargs
        self.closed = False
        Recording.built.append(self)

    def fetch(self, drug: str) -> Evidence:
        return Evidence(self.name, drug, {"n_studies": 0, "n_articles": 0, "state": "no_label"})

    def close(self) -> None:
        self.closed = True


def recording(name: str) -> Callable[..., Recording]:
    return lambda **kw: Recording(name, **kw)


@pytest.fixture
def recording_sources(monkeypatch: pytest.MonkeyPatch) -> list[Recording]:
    Recording.built = []
    monkeypatch.setattr(repurposing, "CtgovInterventionalSource", recording("ctgov_interventional"))
    monkeypatch.setattr(repurposing, "PubMedSource", recording("pubmed"))
    monkeypatch.setattr(repurposing, "FdaLabelSource", recording("fda_label"))
    monkeypatch.setattr(repurposing, "FdaExclusivitySource", recording("fda_exclusivity"))
    return Recording.built


def test_default_sources_are_scoped_to_the_disease_and_closed(
    ot: OpenTargetsClient, recording_sources: list[Recording]
) -> None:
    repurpose("MONDO_0011996", client=ot, disease_synonyms=2, user_agent="test-agent")
    by_name = {r.name: r for r in recording_sources}
    assert set(by_name) == {"ctgov_interventional", "pubmed", "fda_label", "fda_exclusivity"}
    assert by_name["ctgov_interventional"].kwargs["condition"] == "chronic myeloid leukemia"
    assert by_name["pubmed"].kwargs["condition"] == "chronic myeloid leukemia"
    assert by_name["pubmed"].kwargs["condition_synonyms"] == (
        "BCR-ABL positive CML",
        "chronic myelogenous leukemia",
    )
    assert all(r.kwargs["user_agent"] == "test-agent" for r in recording_sources)
    assert all(r.closed for r in recording_sources)


def test_no_synonyms_unless_asked_and_only_requested_sources_are_built(
    ot: OpenTargetsClient, recording_sources: list[Recording]
) -> None:
    repurpose("MONDO_0011996", client=ot, evidence=("literature",))
    assert [r.name for r in recording_sources] == ["pubmed"]
    assert recording_sources[0].kwargs["condition_synonyms"] == ()


def test_your_own_source_replaces_the_default_and_is_not_closed(
    ot: OpenTargetsClient, recording_sources: list[Recording]
) -> None:
    mine = Fake("pubmed", papers_answer)
    repurpose("MONDO_0011996", client=ot, sources={"literature": mine})
    assert "pubmed" not in [r.name for r in recording_sources]
    assert mine.calls
    assert not mine.closed
