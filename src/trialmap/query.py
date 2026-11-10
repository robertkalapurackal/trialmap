# SPDX-License-Identifier: Apache-2.0
"""Search parameters for ``GET /studies``, as typed Python values.

Each ``query.*``, ``filter.*``, ``postFilter.*`` (and a few other) API parameters map to a
snake_case field: ``query.cond`` → ``query_cond``, ``filter.overallStatus`` →
``filter_overall_status``, ``postFilter.geo`` → ``post_filter_geo``. Paging/format parameters
(``pageSize``, ``pageToken``, ``countTotal``, ``format``, ``markupFormat``) are arguments of the
client methods instead, because they differ between pages of the same search.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Literal, TypedDict

from .enums import Status

__all__ = ["QUERY_PARAM_NAMES", "GeoDistance", "StudyQuery", "StudyQueryParams"]

ListParam = str | Sequence[str]
StatusParam = str | Status | Sequence[str | Status]

GEO_PATTERN = re.compile(r"^distance\(-?\d+(\.\d+)?,-?\d+(\.\d+)?,\d+(\.\d+)?(km|mi)?\)$")
GEO_DECAY_PATTERN = re.compile(
    r"^func:(gauss|exp|linear),scale:(\d+(\.\d+)?(km|mi)),offset:(\d+(\.\d+)?(km|mi)),"
    r"decay:(\d+(\.\d+)?)$"
)
_NCT_ONLY = re.compile(r"[\s,]*(NCT\d+[\s,]*)+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class GeoDistance:
    """``distance(lat,lon,radius)`` for ``filter.geo`` / ``postFilter.geo``.

    >>> str(GeoDistance(39.0035707, -77.1013313, 50))
    'distance(39.0035707,-77.1013313,50mi)'
    """

    lat: float
    lon: float
    radius: float
    unit: Literal["mi", "km"] = "mi"

    def __str__(self) -> str:
        return f"distance({_num(self.lat)},{_num(self.lon)},{_num(self.radius)}{self.unit})"


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else repr(float(x))


class StudyQueryParams(TypedDict, total=False):
    """Keyword arguments accepted by the search methods of :class:`~trialmap.CTGovClient`.

    String ``query.*`` values use ClinicalTrials.gov's Essie expression syntax, e.g.
    ``'"atopic dermatitis" OR eczema'`` or ``'AREA[Phase]PHASE3'``.
    """

    query_cond: str
    """Conditions or disease (``query.cond``)."""
    query_term: str
    """Other terms: searches all text (``query.term``)."""
    query_locn: str
    """Location terms (``query.locn``)."""
    query_titles: str
    """Title / acronym (``query.titles``)."""
    query_intr: str
    """Intervention / treatment (``query.intr``)."""
    query_outc: str
    """Outcome measure (``query.outc``)."""
    query_spons: str
    """Sponsor / collaborator (``query.spons``) — matches lead sponsor AND collaborators."""
    query_lead: str
    """Lead sponsor name only (``query.lead``)."""
    query_id: str
    """Study IDs: NCT, org study ID, secondary IDs (``query.id``)."""
    query_patient: str
    """Patient-facing search area (``query.patient``)."""
    filter_overall_status: StatusParam
    """Filter by overall status (``filter.overallStatus``)."""
    filter_geo: GeoDistance | str
    """``distance(lat,lon,radius)`` filter (``filter.geo``)."""
    filter_ids: ListParam
    """Only these NCT IDs (``filter.ids``)."""
    filter_advanced: str
    """Essie expression filter (``filter.advanced``), e.g. ``AREA[Phase](PHASE2 OR PHASE3)``."""
    filter_synonyms: ListParam
    """``area:synonym_id`` pairs (``filter.synonyms``)."""
    post_filter_overall_status: StatusParam
    """``postFilter.overallStatus``."""
    post_filter_geo: GeoDistance | str
    """``postFilter.geo``."""
    post_filter_ids: ListParam
    """``postFilter.ids``."""
    post_filter_advanced: str
    """``postFilter.advanced``."""
    post_filter_synonyms: ListParam
    """``postFilter.synonyms``."""
    agg_filters: str
    """Aggregation filters, e.g. ``"results:with,status:com"`` (``aggFilters``)."""
    geo_decay: str
    """Proximity ranking, e.g. ``"func:exp,scale:300mi,offset:0mi,decay:0.5"`` (``geoDecay``)."""
    fields: ListParam
    """Fields/pieces/areas to return (``fields``); all when omitted."""
    sort: ListParam
    """Sort options, e.g. ``["LastUpdatePostDate:desc"]`` or ``["@relevance"]`` (``sort``)."""


QUERY_PARAM_NAMES: dict[str, str] = {
    "query_cond": "query.cond",
    "query_term": "query.term",
    "query_locn": "query.locn",
    "query_titles": "query.titles",
    "query_intr": "query.intr",
    "query_outc": "query.outc",
    "query_spons": "query.spons",
    "query_lead": "query.lead",
    "query_id": "query.id",
    "query_patient": "query.patient",
    "filter_overall_status": "filter.overallStatus",
    "filter_geo": "filter.geo",
    "filter_ids": "filter.ids",
    "filter_advanced": "filter.advanced",
    "filter_synonyms": "filter.synonyms",
    "post_filter_overall_status": "postFilter.overallStatus",
    "post_filter_geo": "postFilter.geo",
    "post_filter_ids": "postFilter.ids",
    "post_filter_advanced": "postFilter.advanced",
    "post_filter_synonyms": "postFilter.synonyms",
    "agg_filters": "aggFilters",
    "geo_decay": "geoDecay",
    "fields": "fields",
    "sort": "sort",
}
"""Python field name → API parameter name, for every search parameter."""


@dataclass(frozen=True, slots=True)
class StudyQuery:
    """An immutable, reusable set of search parameters (see :class:`StudyQueryParams`).

    >>> q = StudyQuery(query_spons='"Texas A&M University"', filter_overall_status=["RECRUITING"])
    >>> q.to_params()
    {'query.spons': '"Texas A&M University"', 'filter.overallStatus': 'RECRUITING'}
    """

    query_cond: str | None = None
    query_term: str | None = None
    query_locn: str | None = None
    query_titles: str | None = None
    query_intr: str | None = None
    query_outc: str | None = None
    query_spons: str | None = None
    query_lead: str | None = None
    query_id: str | None = None
    query_patient: str | None = None
    filter_overall_status: StatusParam | None = None
    filter_geo: GeoDistance | str | None = None
    filter_ids: ListParam | None = None
    filter_advanced: str | None = None
    filter_synonyms: ListParam | None = None
    post_filter_overall_status: StatusParam | None = None
    post_filter_geo: GeoDistance | str | None = None
    post_filter_ids: ListParam | None = None
    post_filter_advanced: str | None = None
    post_filter_synonyms: ListParam | None = None
    agg_filters: str | None = None
    geo_decay: str | None = None
    fields: ListParam | None = None
    sort: ListParam | None = None

    def __post_init__(self) -> None:
        for name in ("filter_geo", "post_filter_geo"):
            value = getattr(self, name)
            if isinstance(value, str) and not GEO_PATTERN.match(value):
                raise ValueError(
                    f"{name}={value!r} must look like 'distance(lat,lon,radius[mi|km])'"
                )
        if self.geo_decay is not None and not GEO_DECAY_PATTERN.match(self.geo_decay):
            raise ValueError(
                f"geo_decay={self.geo_decay!r} must look like "
                "'func:exp,scale:300mi,offset:0mi,decay:0.5'"
            )

    def replace(self, **changes: object) -> StudyQuery:
        """Return a copy with some parameters changed (``None`` removes a parameter)."""
        unknown = set(changes) - set(QUERY_PARAM_NAMES)
        if unknown:
            raise TypeError(f"unknown search parameter(s): {', '.join(sorted(unknown))}")
        return dataclasses.replace(self, **changes)  # type: ignore[arg-type]

    def to_params(self) -> dict[str, str]:
        """Serialise to API query parameters. Lists are pipe-delimited, per the spec.

        Values are *not* URL-encoded here; httpx encodes them when sending.
        """
        params: dict[str, str] = {}
        for attr, api_name in QUERY_PARAM_NAMES.items():
            value = getattr(self, attr)
            if value is None:
                continue
            text = _serialise(value)
            if text != "":
                params[api_name] = text
        return params

    @property
    def nct_only_query(self) -> bool:
        """True if any ``query.*`` value is only NCT IDs — the API then ignores all filters."""
        return any(
            isinstance(v, str) and _NCT_ONLY.fullmatch(v) is not None
            for k, v in ((k, getattr(self, k)) for k in QUERY_PARAM_NAMES)
            if k.startswith("query_")
        )

    @property
    def has_filters(self) -> bool:
        return any(
            getattr(self, k) is not None
            for k in QUERY_PARAM_NAMES
            if k.startswith(("filter_", "post_filter_")) or k == "agg_filters"
        )


def _serialise(value: object) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, (str, GeoDistance)):
        return str(value)
    if isinstance(value, Sequence):
        return "|".join(_serialise(v) for v in value)
    raise TypeError(f"unsupported parameter value: {value!r}")
