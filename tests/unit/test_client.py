from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tests.conftest import Handler, MockClientFactory, load_json
from trialmap import Status, Study, StudyQuery


def paged(pages: dict[str | None, Any]) -> Handler:
    """Handler serving pages keyed by the incoming pageToken."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages[request.url.params.get("pageToken")])

    return handler


def study(nct: str) -> dict[str, object]:
    return {"protocolSection": {"identificationModule": {"nctId": nct}}}


def test_query_values_are_url_encoded(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": []}))
    client.search_studies(query_spons='"Texas A&M University"')
    raw_query = rec.requests[0].url.query.decode()
    assert "%26" in raw_query  # '&' inside the value is escaped, so it can't split the query
    assert rec.params()["query.spons"] == '"Texas A&M University"'


def test_iter_studies_follows_tokens_through_empty_pages(mock_client: MockClientFactory) -> None:
    pages = {
        None: {"studies": [study("NCT1"), study("NCT2")], "nextPageToken": "a"},
        "a": {"studies": [], "nextPageToken": "b"},  # empty page is not the end
        "b": {"studies": [study("NCT3")]},  # no token: last page
    }
    client, rec = mock_client(paged(pages))
    ids = [s.nct_id for s in client.iter_studies(query_cond="asthma", page_size=2)]
    assert ids == ["NCT1", "NCT2", "NCT3"]
    assert len(rec.requests) == 3
    # every page repeats the search parameters
    for i in range(3):
        assert rec.params(i)["query.cond"] == "asthma"
        assert rec.params(i)["pageSize"] == "2"
    assert "pageToken" not in rec.params(0)
    assert rec.params(2)["pageToken"] == "b"


def test_max_studies_shrinks_last_page_and_stops(mock_client: MockClientFactory) -> None:
    pages = {
        None: {"studies": [study("NCT1"), study("NCT2")], "nextPageToken": "a"},
        "a": {"studies": [study("NCT3"), study("NCT4")], "nextPageToken": "b"},
        "b": {"studies": [study("NCT5")], "nextPageToken": "c"},
    }
    client, rec = mock_client(paged(pages))
    ids = [s.nct_id for s in client.iter_studies(page_size=2, max_studies=5)]
    assert ids == ["NCT1", "NCT2", "NCT3", "NCT4", "NCT5"]
    assert [rec.params(i)["pageSize"] for i in range(3)] == ["2", "2", "1"]


def test_max_studies_truncates_oversized_page(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(
        lambda r: httpx.Response(200, json={"studies": [study("A"), study("B"), study("C")]})
    )
    assert len(list(client.iter_studies(max_studies=2))) == 2


def test_max_studies_zero_makes_no_request(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(500))
    assert list(client.iter_studies(max_studies=0)) == []
    assert rec.requests == []


def test_page_size_capped_at_1000(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": []}))
    list(client.iter_studies(page_size=5000))
    assert rec.params()["pageSize"] == "1000"


def test_iter_studies_raw_yields_dicts(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(lambda r: httpx.Response(200, json={"studies": [study("NCT9")]}))
    (item,) = client.iter_studies(raw=True)
    assert item == study("NCT9")


def test_count_total_only_on_first_page(mock_client: MockClientFactory) -> None:
    pages = {
        None: {"studies": [study("A")], "nextPageToken": "t", "totalCount": 2},
        "t": {"studies": [study("B")]},
    }
    client, rec = mock_client(paged(pages))
    first = next(client.iter_pages(count_total=True, page_size=1))
    assert first.get("totalCount") == 2
    list(client.iter_pages(count_total=True, page_size=1))
    assert rec.params(1)["countTotal"] == "true"
    assert "countTotal" not in rec.params(2)


def test_search_studies_returns_typed_page(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(
        lambda r: httpx.Response(
            200, json={"studies": [study("NCT1")], "nextPageToken": "x", "totalCount": 10}
        )
    )
    page = client.search_studies(
        StudyQuery(query_intr="triapine"),
        filter_overall_status=[Status.RECRUITING],
        count_total=True,
        page_size=1,
    )
    assert isinstance(page.studies[0], Study)
    assert (page.next_page_token, page.total_count) == ("x", 10)
    assert rec.params() == {
        "query.intr": "triapine",
        "filter.overallStatus": "RECRUITING",
        "format": "json",
        "pageSize": "1",
        "countTotal": "true",
    }


def test_csv_format_returns_text(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, text="NCT Number\nNCT1\n"))
    assert client.search_studies_raw(format="csv", fields=["NCT Number"]).startswith("NCT")
    assert rec.params()["format"] == "csv"


def test_nct_only_query_with_filters_warns_once(mock_client: MockClientFactory) -> None:
    pages = {None: {"studies": [study("A")], "nextPageToken": "t"}, "t": {"studies": []}}
    client, _ = mock_client(paged(pages))
    with pytest.warns(UserWarning, match="ignores all filter") as record:
        list(client.iter_studies(query_term="NCT01234567", filter_overall_status=["RECRUITING"]))
    assert len(record) == 1


def test_count_studies(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": [], "totalCount": 42}))
    assert client.count_studies(query_cond="asthma") == 42
    assert rec.params()["fields"] == "NCTId"
    assert rec.params()["countTotal"] == "true"


@pytest.mark.parametrize(
    ("fmt", "body", "expected"),
    [
        ("json", b'{"protocolSection": {}}', {"protocolSection": {}}),
        ("fhir.json", b'{"resourceType": "ResearchStudy"}', {"resourceType": "ResearchStudy"}),
        ("ris", b"TY  - CTR", "TY  - CTR"),
        ("csv", b"a,b", "a,b"),
        ("json.zip", b"PK\x03\x04", b"PK\x03\x04"),
    ],
)
def test_get_study_raw_formats(
    mock_client: MockClientFactory, fmt: str, body: bytes, expected: object
) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, content=body))
    assert client.get_study_raw(" nct01234567 ", format=fmt) == expected  # type: ignore[call-overload]
    assert rec.requests[0].url.path == "/api/v2/studies/NCT01234567"
    assert rec.params()["format"] == fmt


def test_stats_and_metadata_endpoints(mock_client: MockClientFactory) -> None:
    client, rec = mock_client(lambda r: httpx.Response(200, json=[]))
    client.metadata(include_indexed_only=True)
    client.search_areas()
    client.enums()
    client.field_values(["Phase", "OverallStatus"], types=["ENUM"])
    client.field_sizes("Condition")
    paths = [r.url.path.removeprefix("/api/v2/") for r in rec.requests]
    assert paths == [
        "studies/metadata",
        "studies/search-areas",
        "studies/enums",
        "stats/field/values",
        "stats/field/sizes",
    ]
    assert rec.params(0) == {"includeIndexedOnly": "true"}
    assert rec.params(3) == {"fields": "Phase|OverallStatus", "types": "ENUM"}
    assert rec.params(4) == {"fields": "Condition"}


def test_study_model_from_real_record() -> None:
    raw = next(
        s
        for s in load_json("studies_sample.json")
        if s["protocolSection"]["identificationModule"]["nctId"] == "NCT02256631"
    )
    s = Study.from_raw(raw)
    assert s.nct_id == "NCT02256631"
    assert s.lead_sponsor is not None
    assert s.lead_sponsor.name == "National Institute of Allergy and Infectious Diseases (NIAID)"
    assert s.lead_sponsor.agency_class == "NIH"
    assert s.phases == ("PHASE1",)
    assert s.interventions[0].name == "VRC01"
    assert s.interventions[0].other_names == ("VRC-HIVMAB-060-00-AB", "VRC01 mAb")
    assert s.sponsors == ((s.lead_sponsor, "lead"),)
    assert s.raw is raw
    assert s.url == "https://clinicaltrials.gov/study/NCT02256631"
    assert json.dumps(s.raw)  # raw stays JSON-serialisable


def test_study_model_tolerates_missing_sections() -> None:
    s = Study.from_raw({})
    assert s.nct_id is None
    assert s.interventions == ()
    assert s.sponsors == ()
