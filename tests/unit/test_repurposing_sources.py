"""The evidence sources behind drug repurposing: PubMed with a condition, interventional
ClinicalTrials.gov studies, and FDA label boxed warnings. Synthetic fixtures only."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.conftest import MockClientFactory
from tests.unit.test_rwe import http_for, total
from trialmap.exceptions import EvidenceError
from trialmap.rwe import (
    BOXED_WARNING_ORGANS,
    CtgovInterventionalSource,
    FdaLabelSource,
    MemoryEvidenceCache,
    PubMedSource,
    RweCollector,
    match_boxed_warning,
)

# ---------------------------------------------------------------- PubMed with a condition


def esearch(counts: dict[str, int], ids: list[str] | None = None) -> Any:
    """A PubMed handler: the count depends on whether the RWE filter is in the term."""

    def handler(req: httpx.Request) -> httpx.Response:
        term = req.url.params["term"]
        n = counts["rwe"] if "observational study" in term else counts["all"]
        listing = ids or [] if req.url.params["retmax"] != "0" else []
        return httpx.Response(200, json={"esearchresult": {"count": str(n), "idlist": listing}})

    return handler


def test_pubmed_with_a_condition_searches_drug_and_disease() -> None:
    http, rec = http_for(esearch({"all": 7, "rwe": 2}, ["11", "12"]))
    src = PubMedSource(http=http, condition="chronic myeloid leukemia", recent=2)
    e = src.fetch("avapritinib")
    assert e.metrics["n_articles"] == 7
    assert e.metrics["n_rwe"] == 2
    assert e.metrics["query"] == '"avapritinib"[tiab] AND "chronic myeloid leukemia"[tiab]'
    terms = [rec.params(i)["term"] for i in range(2)]
    assert '"avapritinib"[tiab] AND "chronic myeloid leukemia"[tiab]' in terms
    assert any("observational study" in t for t in terms)
    # the recent papers are those on drug AND disease
    assert [i["pmid"] for i in e.items] == ["11", "12"]


def test_pubmed_condition_synonyms_are_ored_with_the_disease_name() -> None:
    http, rec = http_for(esearch({"all": 1, "rwe": 0}))
    src = PubMedSource(http=http, condition="chronic myeloid leukemia", condition_synonyms=["CML"])
    e = src.fetch("imatinib")
    assert e.metrics["query"] == (
        '"imatinib"[tiab] AND ("chronic myeloid leukemia"[tiab] OR "CML"[tiab])'
    )
    assert rec.params(0)["term"] == e.metrics["query"]


def test_pubmed_without_a_condition_is_unchanged() -> None:
    http, rec = http_for(esearch({"all": 200, "rwe": 50}, ["1"]))
    src = PubMedSource(http=http)
    e = src.fetch("triapine")
    assert dict(e.metrics) == {"n_articles": 200, "n_rwe": 50, "rwe_share": 0.25}  # no "query"
    assert src.cache_scope is None
    assert rec.params(0)["term"] == '"triapine"[tiab]'


def test_plain_and_conditioned_pubmed_counts_do_not_collide_in_the_cache() -> None:
    """Same source name ("pubmed"), same drug, one cache: each search gets its own entry."""
    cache = MemoryEvidenceCache()
    plain_http, _ = http_for(esearch({"all": 9000, "rwe": 900}))
    cond_http, _ = http_for(esearch({"all": 2, "rwe": 0}))
    plain = PubMedSource(http=plain_http)
    cml = PubMedSource(http=cond_http, condition="chronic myeloid leukemia")
    other = PubMedSource(http=cond_http, condition="asthma")
    assert plain.name == cml.name == "pubmed"  # provenance is unchanged

    with RweCollector([plain], cache=cache) as a:
        assert a.collect("avapritinib").get("pubmed").metrics["n_articles"] == 9000  # type: ignore[union-attr]
    with RweCollector([cml], cache=cache) as b:
        got = b.collect("avapritinib").get("pubmed")
        assert got is not None
        assert got.metrics["n_articles"] == 2  # not the cached 9000
    with RweCollector([plain], cache=cache) as c:
        assert c.collect("avapritinib").get("pubmed").metrics["n_articles"] == 9000  # type: ignore[union-attr]
    # a different condition does not reuse the CML entry either
    assert cml.cache_scope != other.cache_scope
    assert cache.get("pubmed", "avapritinib") is not None
    assert cache.get("pubmed", f"avapritinib|{cml.cache_scope}") is not None
    assert cache.get("pubmed", f"avapritinib|{other.cache_scope}") is None


def test_condition_scope_ignores_case_and_spacing() -> None:
    a = PubMedSource(condition="Chronic  Myeloid Leukemia")
    b = PubMedSource(condition="chronic myeloid leukemia")
    assert a.cache_scope == b.cache_scope
    a.close()
    b.close()


# ---------------------------------------------------------------- CT.gov, interventional


def trial(nct: str, status: str, start: str | None, phases: list[str]) -> dict[str, Any]:
    status_module: dict[str, Any] = {"overallStatus": status}
    if start:
        status_module["startDateStruct"] = {"date": start}
    return {
        "protocolSection": {
            "identificationModule": {"nctId": nct, "briefTitle": f"Trial {nct}"},
            "statusModule": status_module,
            "designModule": {"phases": phases},
        }
    }


def ctgov_handler(studies: list[dict[str, Any]], total_count: int | None = None) -> Any:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/version"):
            return httpx.Response(200, json={"apiVersion": "2.0", "dataTimestamp": "2026-12-21"})
        return httpx.Response(
            200, json={"studies": studies, "totalCount": total_count or len(studies)}
        )

    return handler


def test_interventional_counts_by_status_and_query(mock_client: MockClientFactory) -> None:
    studies = [
        trial("NCT1", "COMPLETED", "2010-01", ["PHASE2"]),
        trial("NCT2", "RECRUITING", "2024-05-01", ["PHASE2", "PHASE3"]),
        trial("NCT3", "TERMINATED", "2015-03", ["PHASE1"]),
        trial("NCT4", "UNKNOWN", None, []),
        trial("NCT5", "COMPLETED", "2012-07", ["PHASE3"]),
    ]
    client, rec = mock_client(ctgov_handler(studies))
    src = CtgovInterventionalSource(condition="chronic myeloid leukemia", client=client, recent=2)
    e = src.fetch("imatinib")
    assert dict(e.metrics) == {
        "n_studies": 5,
        "n_active": 1,
        "n_completed": 2,
        "n_stopped": 1,
        "n_other": 1,
        "status_counts": "COMPLETED: 2; RECRUITING: 1; TERMINATED: 1; UNKNOWN: 1",
        "truncated": False,
        "latest_start": "2024-05-01",
    }
    assert [i["nct_id"] for i in e.items] == ["NCT2", "NCT3"]  # most recently started first
    assert e.items[0]["phase"] == "PHASE2/PHASE3"
    assert e.data_updated == "2026-12-21"
    params = next(r for r in rec.requests if not r.url.path.endswith("/version")).url.params
    assert params["query.intr"] == "imatinib"
    assert params["query.cond"] == "chronic myeloid leukemia"
    assert params["filter.advanced"] == "AREA[StudyType]INTERVENTIONAL"
    assert e.url is not None
    assert "cond=chronic+myeloid+leukemia" in e.url
    assert "studyType%3Aint" in e.url


def test_interventional_zero_is_an_answer_not_an_error(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(ctgov_handler([]))
    e = CtgovInterventionalSource(condition="cml", client=client).fetch("avapritinib")
    assert e.metrics["n_studies"] == 0
    assert e.metrics["latest_start"] is None
    assert e.items == ()


def test_interventional_total_stays_exact_when_status_counts_are_cut(
    mock_client: MockClientFactory,
) -> None:
    studies = [trial("NCT1", "COMPLETED", "2020-01", ["PHASE3"])]
    client, _ = mock_client(ctgov_handler(studies, total_count=4321))
    e = CtgovInterventionalSource(client=client, max_studies=1).fetch("cisplatin")
    assert e.metrics["n_studies"] == 4321
    assert e.metrics["truncated"] is True
    assert e.metrics["n_completed"] == 1  # only the studies that were read


def test_interventional_exact_phrases_and_scope(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(ctgov_handler([]))
    src = CtgovInterventionalSource(
        condition="chronic myeloid leukemia", client=client, exact_phrases=True
    )
    src.fetch('imati"nib')
    params = next(r for r in rec.requests if not r.url.path.endswith("/version")).url.params
    assert params["query.intr"] == '"imati nib"'  # quotes in the name cannot break the phrase
    assert params["query.cond"] == '"chronic myeloid leukemia"'
    plain = CtgovInterventionalSource(client=client)
    assert plain.cache_scope is None
    assert src.cache_scope not in (None, CtgovInterventionalSource(
        condition="chronic myeloid leukemia", client=client).cache_scope)  # fmt: skip


def test_interventional_error_is_an_evidence_error(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(lambda r: httpx.Response(400, text="bad field"))
    with pytest.raises(EvidenceError, match="ctgov_interventional"):
        CtgovInterventionalSource(client=client).fetch("x")


# ---------------------------------------------------------------- label boxed warnings


def label(set_id: str, effective: str, *text: str) -> dict[str, Any]:
    return {
        "set_id": set_id,
        "effective_time": effective,
        "boxed_warning": list(text),
        "openfda": {"generic_name": ["DRUGX"]},
    }


def label_handler(n_labels: int, boxed: list[dict[str, Any]], n_boxed: int | None = None) -> Any:
    def handler(req: httpx.Request) -> httpx.Response:
        search = req.url.params["search"]
        if n_labels == 0:
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
        if "_exists_:boxed_warning" in search:
            if not boxed:
                return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
            n = n_boxed if n_boxed is not None else len(boxed)
            body = total(n)
            body["results"] = boxed
            return httpx.Response(200, json=body)
        return httpx.Response(200, json=total(n_labels))

    return handler


def test_no_us_label_is_its_own_state() -> None:
    http, rec = http_for(label_handler(0, []))
    e = FdaLabelSource(http=http).fetch("catequentinib")
    assert e.metrics["state"] == "no_label"
    assert e.metrics["boxed_warning"] is False
    assert e.items == ()
    assert len(rec.requests) == 1  # no boxed-warning query for a drug with no labels


def test_label_without_a_boxed_warning() -> None:
    http, rec = http_for(label_handler(20, []))
    e = FdaLabelSource(http=http).fetch("imatinib")
    assert e.metrics["state"] == "no_boxed_warning"
    assert (e.metrics["n_labels"], e.metrics["n_boxed"]) == (20, 0)
    assert e.items == ()
    assert rec.params(0)["limit"] == "0"  # the count query reads no label records


def test_boxed_warning_flags_carry_phrase_sentence_and_label() -> None:
    text = (
        "WARNING: HEPATOTOXICITY AND HEART FAILURE. Hepatotoxicity, liver failure and death have "
        "occurred. Heart failure was reported in 8% of patients."
    )
    http, rec = http_for(label_handler(1, [label("set-1", "20260814", text)]))
    e = FdaLabelSource(http=http, max_labels=5).fetch("drugx")
    assert e.metrics["state"] == "boxed_warning"
    assert e.metrics["boxed_warning"] is True
    assert e.metrics["organs"] == "liver|heart"  # "death" alone is not a keyword
    by_organ = {str(i["organ"]): i for i in e.items}
    liver = by_organ["liver"]
    assert str(liver["phrase"]).casefold() == "hepatotoxicity"
    assert str(liver["sentence"]).startswith("WARNING: HEPATOTOXICITY AND HEART FAILURE.")
    assert (liver["set_id"], liver["effective"]) == ("set-1", "2026-08-14")
    assert str(by_organ["heart"]["phrase"]).casefold() == "heart failure"
    boxed_call = rec.params(1)
    assert boxed_call["limit"] == "5"
    assert boxed_call["sort"] == "effective_time:desc"
    assert e.data_updated == "2026-10-28"


def test_several_labels_are_combined() -> None:
    labels = [
        label("new", "20260101", "WARNING: HEPATOTOXICITY. Severe liver injury."),
        label("old", "20200101", "WARNING: HEPATOTOXICITY. Also embryo-fetal toxicity."),
    ]
    http, _ = http_for(label_handler(40, labels, n_boxed=25))
    e = FdaLabelSource(http=http, max_labels=2).fetch("drugx")
    assert (e.metrics["n_labels"], e.metrics["n_boxed"], e.metrics["n_inspected"]) == (40, 25, 2)
    by_organ = {str(i["organ"]): i for i in e.items}
    assert by_organ["liver"]["n_labels"] == 2  # both inspected labels name it
    assert by_organ["liver"]["set_id"] == "new"  # the first (newest) label it came from
    assert by_organ["pregnancy"]["n_labels"] == 1
    assert by_organ["pregnancy"]["set_id"] == "old"


def test_a_boxed_warning_with_no_keyword_is_unclassified_not_dropped() -> None:
    http, _ = http_for(label_handler(1, [label("s", "20260101", "WARNING: SOMETHING NEW. Odd.")]))
    e = FdaLabelSource(http=http).fetch("drugx")
    assert e.metrics["state"] == "boxed_warning"
    assert e.metrics["organs"] == "unclassified"
    assert e.items[0]["sentence"] == "WARNING: SOMETHING NEW."


def test_label_server_error_is_an_evidence_error() -> None:
    http, _ = http_for(lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(EvidenceError, match="fda_label"):
        FdaLabelSource(http=http).fetch("x")


def test_custom_keyword_map() -> None:
    http, _ = http_for(label_handler(1, [label("s", "20260101", "Risk of itching.")]))
    e = FdaLabelSource(http=http, organs={"skin": ("itching",)}).fetch("drugx")
    assert e.metrics["organs"] == "skin"


# ---------------------------------------------------------------- the keyword map


@pytest.mark.parametrize(
    ("text", "organ"),
    [
        ("Risk of hepatotoxicity.", "liver"),
        ("Severe LIVER INJURY occurred.", "liver"),
        ("Arterial occlusive events were reported.", "clots and bleeding"),
        ("Embryo-fetal toxicity: can cause fetal harm.", "pregnancy"),
        ("Embryo fetal toxicity.", "pregnancy"),  # a hyphen and a space are the same
        ("Serious infections, including tuberculosis.", "serious infection"),
        ("QT prolongation and torsades de pointes.", "heart"),
        ("Myelosuppression may be severe.", "blood and bone marrow"),
        ("Increased mortality in elderly patients with dementia.", "mortality"),
        ("Stevens-Johnson syndrome has been reported.", "skin"),
        ("Suicidal thoughts and behaviors.", "mental health"),
    ],
)
def test_keyword_map_matches(text: str, organ: str) -> None:
    assert organ in match_boxed_warning(text)


@pytest.mark.parametrize(
    "text",
    [
        "Dosage must be adjusted in patients with hepatic impairment.",  # context, not harm
        "Take with food.",
        "",
    ],
)
def test_keyword_map_ignores_unrelated_text(text: str) -> None:
    assert match_boxed_warning(text) == {}


def test_match_reports_the_whole_word_and_its_sentence() -> None:
    text = "WARNING. First sentence. Arterial occlusive events occurred. Last one."
    phrase, sentence = match_boxed_warning(text)["clots and bleeding"]
    assert phrase == "Arterial occlusive"
    assert sentence == "Arterial occlusive events occurred."


def test_long_sentences_are_clipped() -> None:
    text = "Hepatotoxicity " + "word " * 200 + "."
    _, sentence = match_boxed_warning(text)["liver"]
    assert len(sentence) <= 400
    assert sentence.endswith("…")


def test_keyword_constant_is_clean() -> None:
    """The map is a public constant: no empty names, blank phrases, duplicates or capitals."""
    assert BOXED_WARNING_ORGANS
    for organ, phrases in BOXED_WARNING_ORGANS.items():
        assert organ == organ.strip()
        assert organ
        assert phrases, organ
        assert len(set(phrases)) == len(phrases), organ
        for phrase in phrases:
            assert phrase == phrase.strip().lower(), (organ, phrase)
            assert len(phrase) > 3, (organ, phrase)
