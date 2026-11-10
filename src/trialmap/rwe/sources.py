# SPDX-License-Identifier: Apache-2.0
"""Built-in real-world-evidence sources. All are free, public and need no account.

=========================  ==============================================  ===================
Source (``name``)          What it counts                                  Provider
=========================  ==============================================  ===================
``ctgov_observational``    observational studies and patient registries    ClinicalTrials.gov
``fda_approvals``          US approvals (NDA/BLA/ANDA), boxed warnings     openFDA (drugsfda,
                                                                           label)
``fda_adverse_events``     spontaneous adverse-event reports (FAERS)       openFDA (event)
``pubmed``                 observational / real-world-data publications    NCBI E-utilities
=========================  ==============================================  ===================

Read the numbers for what they are. FAERS counts *reports*, not patients or rates: a drug that
is widely used, or often co-prescribed, collects more reports. A report lists every drug the
patient took, so a count for one drug includes reports where it was only a concomitant. These
are signals for a person to review, not risk estimates.

Data-source terms (see README): openFDA data is public domain, with a disclaimer that it is
unvalidated and must not be used for medical decisions; NCBI E-utilities ask for ≤ 3 requests
per second without an API key (10 with one); ClinicalTrials.gov terms apply to trial records.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from .._http import HttpClient
from ..client import CTGovClient
from ..exceptions import APIError, EvidenceError
from .base import Evidence, Scalar

__all__ = [
    "CtgovObservationalSource",
    "FdaAdverseEventsSource",
    "FdaApprovalsSource",
    "PubMedSource",
]

log = logging.getLogger("trialmap.rwe")

_ACTIVE = frozenset({"RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION",
                     "ACTIVE_NOT_RECRUITING"})  # fmt: skip


def _today() -> str:
    return dt.date.today().isoformat()


def _phrase(drug: str) -> str:
    """The drug name as a quoted phrase, with characters that break query syntax removed."""
    return '"' + re.sub(r'["\\]', "", drug).strip() + '"'


class _HttpSource:
    """Shared plumbing for the HTTP sources: owns an :class:`HttpClient` unless one is given."""

    name: str = ""
    base_url: str = ""
    default_rate_limit: float = 3.0

    def __init__(
        self,
        *,
        api_key: str | None = None,
        http: HttpClient | None = None,
        base_url: str | None = None,
        rate_limit: float | None = None,
        timeout: float = 30.0,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self._owns_http = http is None
        self.http = http or HttpClient(
            base_url=(base_url or self.base_url).rstrip("/") + "/",
            timeout=timeout,
            rate_limit=rate_limit if rate_limit is not None else self.default_rate_limit,
            user_agent=user_agent,
            transport=transport,
            max_retries=3,
        )

    def fetch(self, drug: str) -> Evidence:  # pragma: no cover - abstract
        raise NotImplementedError

    def _get(
        self, url: str, params: Mapping[str, str], ok: frozenset[int] = frozenset()
    ) -> httpx.Response:
        query = dict(params)
        if self.api_key:
            query["api_key"] = self.api_key
        try:
            return self.http.get(url, params=query, ok_statuses=ok)
        except (httpx.HTTPError, APIError) as exc:
            raise EvidenceError(f"{self.name}: {exc}") from exc

    def close(self) -> None:
        if self._owns_http:
            self.http.close()

    def __enter__(self) -> _HttpSource:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


# ---------------------------------------------------------------- openFDA


class _OpenFda(_HttpSource):
    base_url = "https://api.fda.gov"
    # openFDA allows 240 requests/minute without a key; stay well under it.
    default_rate_limit = 3.0

    def _query(self, endpoint: str, search: str, **extra: str) -> dict[str, Any] | None:
        """One openFDA call; ``None`` when nothing matches (openFDA answers 404).

        Count-only calls pass ``limit=0``: the total is in ``meta`` and no records are sent
        (a single label record is ~170 KB).
        """
        response = self._get(endpoint, {"search": search, **extra}, ok=frozenset({404}))
        if response.status_code == 404:
            return None
        data: dict[str, Any] = response.json()
        return data

    @staticmethod
    def _total(data: Mapping[str, Any] | None) -> int:
        if not data:
            return 0
        return int(data.get("meta", {}).get("results", {}).get("total") or 0)

    @staticmethod
    def _updated(*datas: Mapping[str, Any] | None) -> str | None:
        return next((str(d["meta"]["last_updated"]) for d in datas if d and "meta" in d
                     and d["meta"].get("last_updated")), None)  # fmt: skip


class FdaAdverseEventsSource(_OpenFda):
    """FAERS adverse-event reports that mention the drug, via openFDA ``drug/event``.

    Metrics: ``n_reports``, ``n_serious``, ``n_deaths``, ``top_reactions`` (the most reported
    MedDRA preferred terms, ``"TERM (count); ..."``). Items: ``{"reaction", "count"}``.

    Args:
        field: the openFDA field matched against the drug name. The default,
            ``patient.drug.openfda.generic_name``, matches FDA's harmonised generic names
            (``"methotrexate"`` also matches ``METHOTREXATE SODIUM``).
        top: how many reactions to return.
        api_key: optional openFDA key (raises the daily limit).
    """

    name = "fda_adverse_events"

    def __init__(
        self, *, field: str = "patient.drug.openfda.generic_name", top: int = 10, **kw: Any
    ) -> None:
        super().__init__(**kw)
        self.field = field
        self.top = top

    def fetch(self, drug: str) -> Evidence:
        base = f"{self.field}:{_phrase(drug)}"
        reports = self._query("drug/event.json", base, limit="0")
        if reports is None:
            metrics: dict[str, Scalar] = {
                "n_reports": 0, "n_serious": 0, "n_deaths": 0, "top_reactions": ""
            }  # fmt: skip
            return Evidence(self.name, drug, metrics, retrieved=_today(), url=self._url(drug))
        serious = self._query("drug/event.json", f"{base} AND serious:1", limit="0")
        deaths = self._query("drug/event.json", f"{base} AND seriousnessdeath:1", limit="0")
        counts = self._query(
            "drug/event.json",
            base,
            count="patient.reaction.reactionmeddrapt.exact",
            limit=str(self.top),
        )
        reactions: list[dict[str, Scalar]] = [
            {"reaction": str(r["term"]), "count": int(r["count"])}
            for r in (counts or {}).get("results", [])
        ]
        metrics = {
            "n_reports": self._total(reports),
            "n_serious": self._total(serious),
            "n_deaths": self._total(deaths),
            "top_reactions": "; ".join(f"{r['reaction']} ({r['count']})" for r in reactions),
        }
        return Evidence(
            self.name,
            drug,
            metrics,
            items=tuple(reactions),
            url=self._url(drug),
            data_updated=self._updated(reports),
            retrieved=_today(),
        )

    def _url(self, drug: str) -> str:
        search = quote(f"{self.field}:{_phrase(drug)}")
        return f"https://api.fda.gov/drug/event.json?search={search}&limit=0"


_AP_TYPES = ("NDA", "BLA", "ANDA")


class FdaApprovalsSource(_OpenFda):
    """US approvals from Drugs@FDA, plus boxed warnings from FDA labels, via openFDA.

    Metrics: ``approved_us``, ``n_applications`` and per type ``n_nda``/``n_bla``/``n_anda``
    (ANDA = generics), ``first_approval`` and ``latest_approval`` (original approvals,
    ``YYYY-MM-DD``), ``marketed`` (any product currently Prescription or OTC), ``n_labels``,
    ``boxed_warning``. Items: one per application (number, type, sponsor, first approval,
    brand names).

    The drug is matched on ``openfda.generic_name``, so biosimilars and salts of the same
    substance count too (``"bevacizumab"`` includes ``bevacizumab-awwb``).
    """

    name = "fda_approvals"
    _PAGE = 100
    _MAX = 1000

    def fetch(self, drug: str) -> Evidence:
        search = f"openfda.generic_name:{_phrase(drug)}"
        apps: list[Mapping[str, Any]] = []
        first: dict[str, Any] | None = None
        while len(apps) < self._MAX:
            page = self._query(
                "drug/drugsfda.json", search, limit=str(self._PAGE), skip=str(len(apps))
            )
            if page is None:
                break
            first = first or page
            results = page.get("results", [])
            apps.extend(results)
            if len(results) < self._PAGE or len(apps) >= self._total(page):
                break
        labels = self._query("drug/label.json", search, limit="0")
        boxed = (
            self._query("drug/label.json", f"{search} AND _exists_:boxed_warning", limit="0")
            if labels
            else None
        )

        items = [_application_item(a) for a in apps]
        dates = sorted(str(i["first_approval"]) for i in items if i["first_approval"])
        metrics: dict[str, Scalar] = {
            "approved_us": bool(dates),
            "n_applications": len(items),
            **{f"n_{t.lower()}": sum(i["type"] == t for i in items) for t in _AP_TYPES},
            "first_approval": dates[0] if dates else None,
            "latest_approval": dates[-1] if dates else None,
            "marketed": any(bool(i["marketed"]) for i in items),
            "n_labels": self._total(labels),
            "boxed_warning": self._total(boxed) > 0,
        }
        items.sort(key=lambda i: (str(i["first_approval"] or "9999"), str(i["application"])))
        return Evidence(
            self.name,
            drug,
            metrics,
            items=tuple(items),
            url=f"https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=BasicSearch.process&searchterm={quote(drug)}",
            data_updated=self._updated(first, labels),
            retrieved=_today(),
        )


def _application_item(app: Mapping[str, Any]) -> dict[str, Scalar]:
    number = str(app.get("application_number") or "")
    kind = next((t for t in _AP_TYPES if number.startswith(t)), "OTHER")
    originals = sorted(
        str(s["submission_status_date"])
        for s in app.get("submissions") or []
        if s.get("submission_type") == "ORIG"
        and s.get("submission_status") == "AP"
        and s.get("submission_status_date")
    )
    products = app.get("products") or []
    brands = sorted({str(p["brand_name"]) for p in products if p.get("brand_name")})
    return {
        "application": number,
        "type": kind,
        "sponsor": app.get("sponsor_name"),
        "first_approval": _iso(originals[0]) if originals else None,
        "brand_names": "; ".join(brands),
        "marketed": any(
            p.get("marketing_status") in ("Prescription", "Over-the-counter") for p in products
        ),
    }


def _iso(yyyymmdd: str) -> str:
    return f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:8]}" if len(yyyymmdd) == 8 else yyyymmdd


# ---------------------------------------------------------------- PubMed


RWE_FILTER = (
    '"observational study"[pt] OR "real-world"[tiab] OR "real world"[tiab] OR registry[tiab]'
    ' OR "retrospective cohort"[tiab] OR "claims data"[tiab] OR "electronic health records"[tiab]'
)
"""The PubMed filter for real-world-evidence publications. Pass your own to
:class:`PubMedSource` to tighten or widen it."""


class PubMedSource(_HttpSource):
    """PubMed publication counts, via NCBI E-utilities ``esearch``.

    Metrics: ``n_articles`` (the drug in title/abstract), ``n_rwe`` (those also matching
    :data:`RWE_FILTER`), ``rwe_share``. Items: the most recent RWE articles' PMIDs and URLs.

    Only counts and PMIDs are read; no abstracts are stored.

    Args:
        rwe_filter: PubMed query ANDed with the drug to select RWE papers.
        recent: how many recent PMIDs to return.
        api_key: optional NCBI key (10 instead of 3 requests/second).
        email: optional contact NCBI may use about heavy traffic. Not sent unless given.
    """

    name = "pubmed"
    base_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    default_rate_limit = 2.5

    def __init__(
        self,
        *,
        rwe_filter: str = RWE_FILTER,
        recent: int = 5,
        email: str | None = None,
        **kw: Any,
    ) -> None:
        super().__init__(**kw)
        self.rwe_filter = rwe_filter
        self.recent = recent
        self.email = email

    def _esearch(self, term: str, retmax: int) -> Mapping[str, Any]:
        params = {
            "db": "pubmed",
            "term": term,
            "retmode": "json",
            "retmax": str(retmax),
            "sort": "pub_date",
            "tool": "trialmap",
        }
        if self.email:
            params["email"] = self.email
        result: Mapping[str, Any] = (
            self._get("esearch.fcgi", params).json().get("esearchresult", {})
        )
        if result.get("ERROR"):
            raise EvidenceError(f"pubmed: {result['ERROR']}")
        return result

    def fetch(self, drug: str) -> Evidence:
        drug_term = f"{_phrase(drug)}[tiab]"
        rwe_term = f"{drug_term} AND ({self.rwe_filter})"
        everything = self._esearch(drug_term, 0)
        rwe = self._esearch(rwe_term, self.recent)
        n_articles = int(everything.get("count") or 0)
        n_rwe = int(rwe.get("count") or 0)
        pmids: Iterable[str] = rwe.get("idlist") or []
        return Evidence(
            self.name,
            drug,
            {
                "n_articles": n_articles,
                "n_rwe": n_rwe,
                "rwe_share": round(n_rwe / n_articles, 3) if n_articles else None,
            },
            items=tuple(
                {"pmid": str(p), "url": f"https://pubmed.ncbi.nlm.nih.gov/{p}/"} for p in pmids
            ),
            url="https://pubmed.ncbi.nlm.nih.gov/?" + urlencode({"term": rwe_term}),
            retrieved=_today(),
        )


# ---------------------------------------------------------------- ClinicalTrials.gov


class CtgovObservationalSource:
    """Observational studies and patient registries on ClinicalTrials.gov that list the drug
    as an intervention/exposure.

    Metrics: ``n_studies``, ``n_registries``, ``n_active`` (recruiting, not yet recruiting,
    enrolling by invitation, or active), ``total_enrollment`` (sum of reported enrollment),
    ``latest_start``. Items: the most recently started studies.

    Args:
        client: a :class:`~trialmap.CTGovClient` to reuse; one is created otherwise.
        max_studies: cap on studies read per drug.
        recent: how many recent studies to return as items.
    """

    name = "ctgov_observational"
    _FIELDS = ("NCTId", "BriefTitle", "OverallStatus", "PatientRegistry", "EnrollmentCount",
               "StartDate")  # fmt: skip

    def __init__(
        self,
        *,
        client: CTGovClient | None = None,
        max_studies: int = 5000,
        recent: int = 5,
        user_agent: str | None = None,
    ) -> None:
        self._owns_client = client is None
        self.client = client or CTGovClient(user_agent=user_agent)
        self.max_studies = max_studies
        self.recent = recent

    def fetch(self, drug: str) -> Evidence:
        try:
            studies = list(
                self.client.iter_studies(
                    query_intr=_phrase(drug),
                    filter_advanced="AREA[StudyType]OBSERVATIONAL",
                    fields=list(self._FIELDS),
                    max_studies=self.max_studies,
                )
            )
        except (httpx.HTTPError, APIError) as exc:
            raise EvidenceError(f"{self.name}: {exc}") from exc

        rows = []
        for s in studies:
            design = s.raw.get("protocolSection", {}).get("designModule", {})
            rows.append(
                {
                    "nct_id": s.nct_id,
                    "title": s.brief_title,
                    "status": s.overall_status,
                    "start_date": s.start_date.date if s.start_date else None,
                    "enrollment": s.enrollment,
                    "registry": bool(design.get("patientRegistry")),
                }
            )
        starts = sorted(str(r["start_date"]) for r in rows if r["start_date"])
        rows.sort(key=lambda r: str(r["start_date"] or ""), reverse=True)
        metrics: dict[str, Scalar] = {
            "n_studies": len(rows),
            "n_registries": sum(bool(r["registry"]) for r in rows),
            "n_active": sum(r["status"] in _ACTIVE for r in rows),
            "total_enrollment": sum(int(r["enrollment"] or 0) for r in rows),
            "latest_start": starts[-1] if starts else None,
        }
        url = "https://clinicaltrials.gov/search?" + urlencode(
            {"intr": drug, "term": "AREA[StudyType]OBSERVATIONAL"}
        )
        return Evidence(
            self.name,
            drug,
            metrics,
            items=tuple(rows[: self.recent]),
            url=url,
            retrieved=_today(),
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"
