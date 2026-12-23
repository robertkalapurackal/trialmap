"""Open Targets diseases: search, exact resolution, associated targets, linked drugs and
indications. The mock server is in ``repurposing_world``; pinned to the response shapes of
December 2026, since the schema can change."""

from __future__ import annotations

import pytest

from tests.conftest import Recorder
from tests.unit import repurposing_world as world
from trialmap._http import HttpClient
from trialmap.targets import (
    CLINICAL_DATATYPES,
    INHIBITING_ACTIONS,
    AmbiguousDiseaseError,
    Disease,
    DiseaseNotFoundError,
    DiseaseResolutionError,
    DrugInfo,
    OpenTargetsClient,
    OpenTargetsError,
    Target,
    TargetAssociation,
    action_matcher,
    stage_rank,
)


@pytest.fixture
def server() -> world.Server:
    return world.Server()


@pytest.fixture
def ot(server: world.Server) -> OpenTargetsClient:
    rec = Recorder(server)
    return OpenTargetsClient(
        http=HttpClient(transport=rec.transport, rate_limit=None, max_retries=0)
    )


# ---------------------------------------------------------------- finding a disease


def test_find_disease_returns_ranked_hits(ot: OpenTargetsClient) -> None:
    hits = ot.find_disease("chronic myeloid leukemia")
    assert [h.id for h in hits] == ["MONDO_0011996", "MONDO_0004643", "MONDO_0018874"]
    assert hits[0] == Disease("MONDO_0011996", "chronic myeloid leukemia")
    assert hits[0].url.endswith("/disease/MONDO_0011996")


def test_find_disease_respects_size_and_empty_queries(
    ot: OpenTargetsClient, server: world.Server
) -> None:
    assert len(ot.find_disease("chronic myeloid leukemia", size=2)) == 2
    assert ot.find_disease("   ") == []
    assert ot.find_disease("nothing like this") == []
    assert len(server.queries("search(queryString")) == 2  # the blank query sent nothing


def test_get_disease_has_exact_synonyms_only(ot: OpenTargetsClient) -> None:
    found = ot.get_disease("MONDO_0011996")
    assert found is not None
    assert found.name == "chronic myeloid leukemia"
    assert "CML" in found.synonyms
    assert "leukemia, chronic myeloid" not in found.synonyms  # a related synonym, not exact
    assert ot.get_disease("MONDO_9999999") is None


# ---------------------------------------------------------------- exact resolution


@pytest.mark.parametrize(
    "query",
    ["chronic myeloid leukemia", "Chronic Myeloid Leukemia", "  chronic-myeloid leukemia "],
)
def test_resolve_by_exact_name_ignores_case_and_punctuation(
    ot: OpenTargetsClient, query: str
) -> None:
    assert ot.resolve_disease(query).id == "MONDO_0011996"


def test_resolve_by_id_and_by_object(ot: OpenTargetsClient, server: world.Server) -> None:
    by_id = ot.resolve_disease("MONDO_0011996")
    assert by_id.name == "chronic myeloid leukemia"
    assert "CML" in by_id.synonyms
    same = Disease("MONDO_0011996", "chronic myeloid leukemia")
    assert ot.resolve_disease(same) is same
    assert len(server.requests) == 1  # the object needed no request


def test_a_name_that_is_not_exact_is_ambiguous_and_carries_the_hits(
    ot: OpenTargetsClient,
) -> None:
    """Open Targets ranks the right disease first for "CML", but ranking is not matching."""
    with pytest.raises(AmbiguousDiseaseError) as caught:
        ot.resolve_disease("CML")
    err = caught.value
    assert err.query == "CML"
    assert [h.id for h in err.hits] == ["MONDO_0011996", "MONDO_0006115", "MONDO_0004643"]
    assert all(isinstance(h, Disease) for h in err.hits)
    assert "chronic myeloid leukemia (MONDO_0011996)" in str(err)  # and in the message too
    assert isinstance(err, DiseaseResolutionError)
    assert isinstance(err, OpenTargetsError)


def test_two_exact_names_are_ambiguous_too(ot: OpenTargetsClient) -> None:
    with pytest.raises(AmbiguousDiseaseError, match="matches several diseases exactly") as caught:
        ot.resolve_disease("twin disease")
    assert [h.id for h in caught.value.hits] == ["MONDO_0000101", "EFO_0000101"]


def test_unknown_name_and_unknown_id_are_not_found(ot: OpenTargetsClient) -> None:
    with pytest.raises(DiseaseNotFoundError) as caught:
        ot.resolve_disease("zzzz")
    assert caught.value.hits == ()
    with pytest.raises(DiseaseNotFoundError, match="MONDO_9999999"):
        ot.resolve_disease("MONDO_9999999")


def test_resolve_with_hits_returns_the_search_for_alternatives(ot: OpenTargetsClient) -> None:
    disease, hits = ot.resolve_disease_with_hits("chronic myeloid leukemia")
    assert disease.id == "MONDO_0011996"
    assert len(hits) == 3
    assert ot.resolve_disease_with_hits("MONDO_0011996")[1] == []


# ---------------------------------------------------------------- targets


def test_disease_targets_are_ranked_with_datatypes(ot: OpenTargetsClient) -> None:
    found = ot.disease_targets("MONDO_0011996", size=5)
    assert [a.target.symbol for a in found] == ["ABL1", "BCR", "KIT", "SETBP1", "PDGFRB"]
    abl1 = found[0]
    assert isinstance(abl1, TargetAssociation)
    assert abl1.target == Target("ENSG_ABL1", "ABL1", "abl1 protein")
    assert abl1.score == pytest.approx(0.836)
    assert abl1.datatype_scores["literature"] == 1.0


def test_disease_targets_min_score_and_unknown_disease(ot: OpenTargetsClient) -> None:
    found = ot.disease_targets(Disease("MONDO_0011996", "x"), size=10, min_score=0.7)
    assert [a.target.symbol for a in found] == ["ABL1", "BCR", "KIT"]
    with pytest.raises(DiseaseNotFoundError):
        ot.disease_targets("MONDO_9999999")


def test_support_counts_non_clinical_datatypes_only(ot: OpenTargetsClient) -> None:
    by_symbol = {a.target.symbol: a for a in ot.disease_targets("MONDO_0011996", size=6)}
    # PDGFRB scores 0.99 on "clinical" only: drugs are not evidence for their own target
    assert by_symbol["PDGFRB"].support(0.5) == ()
    assert by_symbol["KIT"].support(0.5) == ("affected_pathway", "literature", "somatic_mutation")
    assert by_symbol["KIT"].support(0.7) == ("literature",)
    assert by_symbol["SETBP1"].support(0.5) == (  # rna_expression is 0.02: below the line
        "genetic_association", "genetic_literature", "somatic_mutation",
    )  # fmt: skip
    assert {"clinical", "known_drug"} == CLINICAL_DATATYPES


# ---------------------------------------------------------------- drugs and indications


def test_disease_drugs_keep_the_furthest_stage_and_the_parent(ot: OpenTargetsClient) -> None:
    drugs = ot.disease_drugs("MONDO_0011996")
    by_name = {d.name: d for d in drugs}
    # INDEVB is listed twice (PHASE_2 and PHASE_1): one entry, the furthest stage
    assert by_name["INDEVB"].max_stage == "PHASE_2"
    assert len([d for d in drugs if d.name == "INDEVB"]) == 1
    salt = by_name["IMATINIB MESYLATE"]
    assert (salt.parent_id, salt.parent_name) == ("CHEMBL1001", "IMATINIB")
    assert (salt.merge_key, salt.display_name) == ("CHEMBL1001", "IMATINIB")
    parent = by_name["IMATINIB"]
    assert parent.parent_id == ""
    assert parent.merge_key == parent.chembl_id
    assert parent.display_name == "IMATINIB"
    ranks = [stage_rank(d.max_stage) for d in drugs]
    assert ranks == sorted(ranks, reverse=True)  # furthest stage first
    with pytest.raises(DiseaseNotFoundError):
        ot.disease_drugs("MONDO_9999999")


def test_target_drugs_now_carry_the_parent_link(ot: OpenTargetsClient) -> None:
    kit = ot.target_drugs(Target("ENSG_KIT", "KIT"))
    sunitinib = next(d for d in kit if d.name == "SUNITINIB MALATE")
    assert sunitinib.parent_id == "CHEMBL2003"


def test_drug_indications_are_batched_sorted_and_complete(
    ot: OpenTargetsClient, server: world.Server
) -> None:
    sunitinib = world.DRUGS["sunitinib"].id
    avapritinib = world.DRUGS["avapritinib"].id
    found = ot.drug_indications([sunitinib, avapritinib, "CHEMBL_UNKNOWN"])
    assert set(found) == {sunitinib, avapritinib}  # the unknown ID is left out
    av = found[avapritinib]
    assert [(i.name, i.stage) for i in av] == [
        ("gastrointestinal stromal tumor", "APPROVAL"),
        ("neoplasm", "APPROVAL"),
        ("systemic mastocytosis", "PHASE_2"),
        ("myeloid neoplasm", "PHASE_1"),
    ]
    assert len(found[sunitinib]) == 21  # nothing is cut off
    assert len(server.queries("indications {")) == 1

    many = [f"CHEMBL{n}" for n in range(45)]
    server.requests.clear()
    ot.drug_indications(many)
    assert len(server.queries("indications {")) == 3  # 20 per request


def test_data_release(ot: OpenTargetsClient) -> None:
    assert ot.data_release() == "26.09"


# ---------------------------------------------------------------- actions and stages


def test_action_matcher_modes() -> None:
    inhibiting = action_matcher("inhibiting")
    assert inhibiting("INHIBITOR")
    assert inhibiting("negative allosteric modulator")
    assert inhibiting("RNAI INHIBITOR")
    assert inhibiting("DEGRADER")
    assert not inhibiting("AGONIST")
    assert not inhibiting("INVERSE AGONIST")
    assert action_matcher("any")("AGONIST")
    explicit = action_matcher(["inverse agonist", "AGONIST"])
    assert explicit("INVERSE AGONIST")
    assert explicit("agonist")
    assert not explicit("INHIBITOR")
    with pytest.raises(ValueError, match="actions must be"):
        action_matcher("inhibitng")


def test_inhibiting_actions_are_the_documented_set() -> None:
    assert {"INHIBITOR", "ANTAGONIST", "BLOCKER", "NEGATIVE ALLOSTERIC MODULATOR", "DEGRADER",
            "ANTISENSE INHIBITOR", "RNAI INHIBITOR"} <= INHIBITING_ACTIONS  # fmt: skip
    assert not {"AGONIST", "PARTIAL AGONIST", "INVERSE AGONIST", "OPENER"} & INHIBITING_ACTIONS


def test_stage_rank_places_unknown_stages_below_everything() -> None:
    assert stage_rank("UNKNOWN") == -1
    assert stage_rank("") == -1
    assert stage_rank("PRECLINICAL") == 0 < stage_rank("PHASE_1") < stage_rank("APPROVAL")
    assert stage_rank("PHASE_4") == stage_rank("APPROVAL")


def test_druginfo_defaults_keep_old_behaviour() -> None:
    drug = DrugInfo("CHEMBL1", "X")
    assert drug.parent_id == ""
    assert drug.merge_key == "CHEMBL1"
    assert drug.display_name == "X"
