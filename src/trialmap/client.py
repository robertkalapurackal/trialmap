# SPDX-License-Identifier: Apache-2.0
"""Client for the ClinicalTrials.gov v2 REST API (https://clinicaltrials.gov/data-api/api)."""

from __future__ import annotations

import logging
import warnings
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any, Literal, cast, overload

import httpx

from ._http import HttpClient
from .enums import FieldStatsType
from .models import (
    EnumInfoDict,
    FieldNodeDict,
    FieldValuesStatsDict,
    GzipStatsDict,
    ListSizesDict,
    PagedStudiesDict,
    SearchDocumentDict,
    StudiesPage,
    Study,
    StudyDict,
    VersionDict,
)
from .query import StudyQuery, StudyQueryParams, _serialise

if TYPE_CHECKING:
    from types import TracebackType

    from typing_extensions import Self, Unpack

__all__ = ["BASE_URL", "MAX_PAGE_SIZE", "CTGovClient"]

log = logging.getLogger("trialmap.client")

BASE_URL = "https://clinicaltrials.gov/api/v2"
MAX_PAGE_SIZE = 1000
"""The API silently coerces larger ``pageSize`` values down to this."""

MarkupFormat = Literal["markdown", "legacy"]
SingleStudyFormat = Literal["json", "csv", "json.zip", "fhir.json", "ris"]


class CTGovClient:
    """ClinicalTrials.gov v2 API client.

    >>> with CTGovClient() as ct:   # doctest: +SKIP
    ...     for study in ct.iter_studies(query_intr="methotrexate", max_studies=50):
    ...         print(study.nct_id, study.overall_status, study.phases)

    Args:
        user_agent: optional; sent with every request. Defaults to ``trialmap/<version> ...``.
        timeout: per-request timeout in seconds.
        max_retries: retries on HTTP 429/5xx and network errors, with exponential backoff
            (``Retry-After`` honoured).
        backoff_factor: base of the exponential backoff, in seconds.
        rate_limit: max requests per second (``None`` disables). The API's limit is not
            published in machine-readable form; the conservative default avoids 429s.
        base_url: override for testing/mirrors.
        transport: custom httpx transport (e.g. ``httpx.MockTransport`` in tests).
    """

    def __init__(
        self,
        *,
        user_agent: str | None = None,
        timeout: float = 60.0,
        max_retries: int = 4,
        backoff_factor: float = 1.0,
        rate_limit: float | None = 2.0,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.http = HttpClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=timeout,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            rate_limit=rate_limit,
            user_agent=user_agent,
            transport=transport,
        )

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ================================================================== /studies

    @staticmethod
    def _build_query(query: StudyQuery | None, kwargs: StudyQueryParams) -> StudyQuery:
        q = query or StudyQuery()
        if kwargs:
            q = q.replace(**kwargs)
        if q.nct_only_query and q.has_filters:
            warnings.warn(
                "a query.* parameter contains only NCT IDs, so the API ignores all filter.*, "
                "postFilter.* and aggFilters parameters",
                UserWarning,
                stacklevel=3,
            )
        return q

    @staticmethod
    def _paging_params(
        *,
        page_size: int | None,
        page_token: str | None,
        count_total: bool,
        markup_format: MarkupFormat | None,
        fmt: str,
    ) -> dict[str, str]:
        params = {"format": fmt}
        if page_size is not None:
            if page_size < 0:
                raise ValueError("page_size must be >= 0")
            params["pageSize"] = str(page_size)
        if page_token:
            params["pageToken"] = page_token
        if count_total:
            params["countTotal"] = "true"
        if markup_format:
            params["markupFormat"] = markup_format
        return params

    @overload
    def search_studies_raw(
        self,
        query: StudyQuery | None = None,
        *,
        format: Literal["json"] = "json",
        page_size: int | None = None,
        page_token: str | None = None,
        count_total: bool = False,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> PagedStudiesDict: ...

    @overload
    def search_studies_raw(
        self,
        query: StudyQuery | None = None,
        *,
        format: Literal["csv"],
        page_size: int | None = None,
        page_token: str | None = None,
        count_total: bool = False,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> str: ...

    def search_studies_raw(
        self,
        query: StudyQuery | None = None,
        *,
        format: Literal["json", "csv"] = "json",
        page_size: int | None = None,
        page_token: str | None = None,
        count_total: bool = False,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> PagedStudiesDict | str:
        """One page of ``GET /studies`` as the API returns it.

        ``format="json"`` returns the parsed ``{"studies": [...], "nextPageToken": ...}``
        dict; ``format="csv"`` returns CSV text (the total count, if requested, is in the
        ``x-total-count`` header and therefore not available here — use :meth:`count_studies`).
        """
        response = self._fetch_page(
            self._build_query(query, kwargs),
            fmt=format,
            page_size=page_size,
            page_token=page_token,
            count_total=count_total,
            markup_format=markup_format,
        )
        if format == "csv":
            return response.text
        return cast("PagedStudiesDict", response.json())

    def _fetch_page(
        self,
        q: StudyQuery,
        *,
        fmt: str,
        page_size: int | None,
        page_token: str | None,
        count_total: bool,
        markup_format: MarkupFormat | None,
    ) -> httpx.Response:
        params = {
            **q.to_params(),
            **self._paging_params(
                page_size=page_size,
                page_token=page_token,
                count_total=count_total,
                markup_format=markup_format,
                fmt=fmt,
            ),
        }
        return self.http.get("studies", params=params)

    def search_studies(
        self,
        query: StudyQuery | None = None,
        *,
        page_size: int | None = None,
        page_token: str | None = None,
        count_total: bool = False,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> StudiesPage:
        """One page of ``GET /studies`` as typed :class:`~trialmap.models.Study` objects.

        Pass the returned ``next_page_token`` back as ``page_token`` together with the *same*
        search parameters to get the next page — or just use :meth:`iter_studies`.
        """
        data = self.search_studies_raw(
            query,
            page_size=page_size,
            page_token=page_token,
            count_total=count_total,
            markup_format=markup_format,
            **kwargs,
        )
        return StudiesPage(
            studies=tuple(Study.from_raw(s) for s in data.get("studies", [])),
            next_page_token=data.get("nextPageToken"),
            total_count=data.get("totalCount"),
        )

    def iter_pages(
        self,
        query: StudyQuery | None = None,
        *,
        page_size: int = MAX_PAGE_SIZE,
        max_studies: int | None = None,
        count_total: bool = False,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> Iterator[PagedStudiesDict]:
        """Yield raw result pages, following ``nextPageToken`` until the last page.

        ``max_studies`` stops after that many studies in total (the last page is requested
        with a smaller ``pageSize`` so no data is fetched and thrown away).
        """
        if max_studies is not None and max_studies <= 0:
            return
        q = self._build_query(query, kwargs)
        page_size = min(max(page_size, 1), MAX_PAGE_SIZE)
        token: str | None = None
        seen = 0
        while True:
            size = page_size if max_studies is None else min(page_size, max_studies - seen)
            page = cast(
                "PagedStudiesDict",
                self._fetch_page(
                    q,
                    fmt="json",
                    page_size=size,
                    page_token=token,
                    count_total=count_total and token is None,
                    markup_format=markup_format,
                ).json(),
            )
            studies = page.get("studies", [])
            if max_studies is not None and seen + len(studies) > max_studies:
                page = {**page, "studies": studies[: max_studies - seen]}
            seen += len(page.get("studies", []))
            log.debug("page: %d studies (total so far %d)", len(studies), seen)
            yield page
            token = page.get("nextPageToken")
            # A page may legitimately be empty; only a missing token marks the end.
            if not token or (max_studies is not None and seen >= max_studies):
                return

    @overload
    def iter_studies(
        self,
        query: StudyQuery | None = None,
        *,
        raw: Literal[False] = False,
        page_size: int = MAX_PAGE_SIZE,
        max_studies: int | None = None,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> Iterator[Study]: ...

    @overload
    def iter_studies(
        self,
        query: StudyQuery | None = None,
        *,
        raw: Literal[True],
        page_size: int = MAX_PAGE_SIZE,
        max_studies: int | None = None,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> Iterator[StudyDict]: ...

    def iter_studies(
        self,
        query: StudyQuery | None = None,
        *,
        raw: bool = False,
        page_size: int = MAX_PAGE_SIZE,
        max_studies: int | None = None,
        markup_format: MarkupFormat | None = None,
        **kwargs: Unpack[StudyQueryParams],
    ) -> Iterator[Study] | Iterator[StudyDict]:
        """Yield every matching study across all pages.

        >>> for s in ct.iter_studies(query_spons='"National Cancer Institute"',   # doctest: +SKIP
        ...                          filter_overall_status=[Status.RECRUITING]):
        ...     ...

        Args:
            raw: yield the JSON dicts instead of :class:`~trialmap.models.Study` objects.
            page_size: studies per request (max 1000).
            max_studies: stop after this many studies.
        """
        pages = self.iter_pages(
            query,
            page_size=page_size,
            max_studies=max_studies,
            markup_format=markup_format,
            **kwargs,
        )
        if raw:
            return (s for page in pages for s in page.get("studies", []))
        return (Study.from_raw(s) for page in pages for s in page.get("studies", []))

    def count_studies(
        self, query: StudyQuery | None = None, **kwargs: Unpack[StudyQueryParams]
    ) -> int:
        """Number of studies matching a search (one small request)."""
        q = self._build_query(query, kwargs).replace(fields=["NCTId"])
        response = self._fetch_page(
            q, fmt="json", page_size=1, page_token=None, count_total=True, markup_format=None
        )
        return int(response.json().get("totalCount", 0))

    # ================================================================== /studies/{nctId}

    @overload
    def get_study_raw(
        self,
        nct_id: str,
        *,
        format: Literal["json"] = "json",
        fields: str | Sequence[str] | None = None,
        markup_format: MarkupFormat | None = None,
    ) -> StudyDict: ...

    @overload
    def get_study_raw(
        self,
        nct_id: str,
        *,
        format: Literal["fhir.json"],
        fields: str | Sequence[str] | None = None,
        markup_format: MarkupFormat | None = None,
    ) -> dict[str, Any]: ...

    @overload
    def get_study_raw(
        self,
        nct_id: str,
        *,
        format: Literal["csv", "ris"],
        fields: str | Sequence[str] | None = None,
        markup_format: MarkupFormat | None = None,
    ) -> str: ...

    @overload
    def get_study_raw(
        self,
        nct_id: str,
        *,
        format: Literal["json.zip"],
        fields: str | Sequence[str] | None = None,
        markup_format: MarkupFormat | None = None,
    ) -> bytes: ...

    def get_study_raw(
        self,
        nct_id: str,
        *,
        format: SingleStudyFormat = "json",
        fields: str | Sequence[str] | None = None,
        markup_format: MarkupFormat | None = None,
    ) -> StudyDict | dict[str, Any] | str | bytes:
        """``GET /studies/{nctId}`` in any supported format.

        Alias NCT IDs are redirected (HTTP 301) to the current record automatically.
        Raises :class:`~trialmap.exceptions.NotFoundError` for unknown IDs.
        """
        params: dict[str, str] = {"format": format}
        if fields:
            params["fields"] = _serialise(fields)
        if markup_format:
            params["markupFormat"] = markup_format
        response = self.http.get(f"studies/{nct_id.strip().upper()}", params=params)
        if format in ("json", "fhir.json"):
            return cast("dict[str, Any]", response.json())
        if format == "json.zip":
            return response.content
        return response.text

    def get_study(
        self,
        nct_id: str,
        *,
        fields: str | Sequence[str] | None = None,
        markup_format: MarkupFormat | None = None,
    ) -> Study:
        """``GET /studies/{nctId}`` as a typed :class:`~trialmap.models.Study`."""
        return Study.from_raw(
            self.get_study_raw(nct_id, fields=fields, markup_format=markup_format)
        )

    # ================================================================== metadata

    def metadata(
        self, *, include_indexed_only: bool = False, include_historic_only: bool = False
    ) -> list[FieldNodeDict]:
        """``GET /studies/metadata``: the tree of every field in the study data structure."""
        params = {}
        if include_indexed_only:
            params["includeIndexedOnly"] = "true"
        if include_historic_only:
            params["includeHistoricOnly"] = "true"
        return cast("list[FieldNodeDict]", self.http.get("studies/metadata", params=params).json())

    def search_areas(self) -> list[SearchDocumentDict]:
        """``GET /studies/search-areas``: which fields each ``query.*`` parameter searches."""
        return cast("list[SearchDocumentDict]", self.http.get("studies/search-areas").json())

    def enums(self) -> list[EnumInfoDict]:
        """``GET /studies/enums``: every enum type, its values and the fields that use it."""
        return cast("list[EnumInfoDict]", self.http.get("studies/enums").json())

    # ================================================================== /stats

    def size_stats(self) -> GzipStatsDict:
        """``GET /stats/size``: distribution of gzipped study record sizes."""
        return cast("GzipStatsDict", self.http.get("stats/size").json())

    def field_values(
        self,
        fields: str | Sequence[str] | None = None,
        *,
        types: FieldStatsType | str | Sequence[FieldStatsType | str] | None = None,
    ) -> list[FieldValuesStatsDict]:
        """``GET /stats/field/values``: value statistics (top values, counts) per leaf field."""
        params = {}
        if fields:
            params["fields"] = _serialise(fields)
        if types:
            params["types"] = _serialise(types)
        return cast(
            "list[FieldValuesStatsDict]", self.http.get("stats/field/values", params=params).json()
        )

    def field_sizes(self, fields: str | Sequence[str] | None = None) -> list[ListSizesDict]:
        """``GET /stats/field/sizes``: size statistics for list/array fields."""
        params = {"fields": _serialise(fields)} if fields else {}
        return cast("list[ListSizesDict]", self.http.get("stats/field/sizes", params=params).json())

    # ================================================================== /version

    def version(self) -> VersionDict:
        """``GET /version``: API version and data timestamp."""
        return cast("VersionDict", self.http.get("version").json())
