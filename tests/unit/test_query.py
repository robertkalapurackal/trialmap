from __future__ import annotations

import dataclasses
import typing
from pathlib import Path

import pytest
import yaml

from trialmap import GeoDistance, Phase, Status, StudyQuery, StudyQueryParams
from trialmap.query import QUERY_PARAM_NAMES

SPEC = Path(__file__).resolve().parents[2] / "spec" / "ctgov-oas-v2.yaml"
PAGING = {"format", "markupFormat", "countTotal", "pageSize", "pageToken"}


@pytest.fixture(scope="module")
def spec() -> dict[str, typing.Any]:
    return typing.cast("dict[str, typing.Any]", yaml.safe_load(SPEC.read_text()))


def _param_names(spec: dict[str, typing.Any], path: str) -> set[str]:
    return {
        p["name"] for p in spec["paths"][path]["get"].get("parameters", []) if p["in"] == "query"
    }


def test_every_spec_search_parameter_is_exposed(spec: dict[str, typing.Any]) -> None:
    api = _param_names(spec, "/studies")
    exposed = set(QUERY_PARAM_NAMES.values()) | PAGING
    assert api - exposed == set(), "spec parameters with no Python argument"
    assert exposed - api == set(), "Python arguments that the spec doesn't have"


def test_query_dataclass_typeddict_and_mapping_agree() -> None:
    fields = {f.name for f in dataclasses.fields(StudyQuery)}
    typed = set(typing.get_type_hints(StudyQueryParams))
    assert fields == typed == set(QUERY_PARAM_NAMES)


def test_spec_endpoints_are_all_covered(spec: dict[str, typing.Any]) -> None:
    assert set(spec["paths"]) == {
        "/studies",
        "/studies/{nctId}",
        "/studies/metadata",
        "/studies/search-areas",
        "/studies/enums",
        "/stats/size",
        "/stats/field/values",
        "/stats/field/sizes",
        "/version",
    }


def test_status_enum_matches_spec(spec: dict[str, typing.Any]) -> None:
    assert [s.value for s in Status] == spec["components"]["schemas"]["Status"]["enum"]


def test_to_params_serialises_lists_enums_and_geo() -> None:
    q = StudyQuery(
        query_spons='"Texas A&M University"',
        filter_overall_status=[Status.RECRUITING, "COMPLETED"],
        filter_geo=GeoDistance(39.0035707, -77.1013313, 50),
        filter_ids=["NCT01", "NCT02"],
        fields="NCTId|BriefTitle",
        sort=["LastUpdatePostDate:desc"],
        filter_advanced=f"AREA[Phase]{Phase.PHASE3}",
    )
    assert q.to_params() == {
        "query.spons": '"Texas A&M University"',
        "filter.overallStatus": "RECRUITING|COMPLETED",
        "filter.geo": "distance(39.0035707,-77.1013313,50mi)",
        "filter.ids": "NCT01|NCT02",
        "filter.advanced": "AREA[Phase]PHASE3",
        "fields": "NCTId|BriefTitle",  # a str is passed through, not split into characters
        "sort": "LastUpdatePostDate:desc",
    }


def test_single_enum_value_is_accepted() -> None:
    assert StudyQuery(filter_overall_status=Status.RECRUITING).to_params() == {
        "filter.overallStatus": "RECRUITING"
    }


def test_empty_values_are_dropped() -> None:
    assert StudyQuery(filter_ids=[], query_term="").to_params() == {}


@pytest.mark.parametrize("bad", ["50mi", "distance(1,2)", "distance(a,b,10mi)"])
def test_invalid_geo_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="distance"):
        StudyQuery(filter_geo=bad)


def test_geo_string_accepted() -> None:
    assert StudyQuery(post_filter_geo="distance(1.5,-2,10km)").to_params() == {
        "postFilter.geo": "distance(1.5,-2,10km)"
    }


def test_geo_decay_validated() -> None:
    StudyQuery(geo_decay="func:gauss,scale:100km,offset:0mi,decay:0.3")
    with pytest.raises(ValueError, match="geo_decay"):
        StudyQuery(geo_decay="exp")


def test_replace_rejects_unknown_parameters() -> None:
    with pytest.raises(TypeError, match="query_sponsor"):
        StudyQuery().replace(query_sponsor="x")


def test_replace_none_removes_parameter() -> None:
    q = StudyQuery(query_cond="asthma").replace(query_cond=None, query_intr="x")
    assert q.to_params() == {"query.intr": "x"}


@pytest.mark.parametrize(
    ("value", "expected"),
    [("NCT01234567", True), ("NCT01234567, NCT07654321", True), ("NCT0123 asthma", False)],
)
def test_nct_only_detection(value: str, expected: bool) -> None:
    assert StudyQuery(query_term=value).nct_only_query is expected
