from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.conftest import MockClientFactory, Recorder, load_json
from tests.unit.test_companies_pipeline import _rows
from tests.unit.test_resolver import Fake
from trialmap import build_pipeline, cli
from trialmap._http import HttpClient
from trialmap.assets import AssetResolver
from trialmap.exceptions import EvidenceError
from trialmap.rwe import (
    CtgovObservationalSource,
    Evidence,
    EvidenceSource,
    FdaAdverseEventsSource,
    FdaApprovalsSource,
    MemoryEvidenceCache,
    PubMedSource,
    RweCollector,
    SQLiteEvidenceCache,
    pipeline_rwe,
)


def total(n: int) -> dict[str, Any]:
    return {"meta": {"last_updated": "2026-10-28", "results": {"total": n}}, "results": []}


def http_for(handler: Any) -> tuple[HttpClient, Recorder]:
    rec = Recorder(handler)
    http = HttpClient(
        base_url="https://example.test/", transport=rec.transport, rate_limit=None, max_retries=0
    )
    return http, rec


NOT_FOUND = httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})


# ---------------------------------------------------------------- FAERS


def test_adverse_events_metrics_and_queries() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if "count" in p:
            return httpx.Response(
                200,
                json={"results": [{"term": "NAUSEA", "count": 7}, {"term": "RASH", "count": 3}]},
            )
        if "seriousnessdeath:1" in p["search"]:
            return httpx.Response(200, json=total(2))
        if "serious:1" in p["search"]:
            return httpx.Response(200, json=total(40))
        return httpx.Response(200, json=total(100))

    http, rec = http_for(handler)
    e = FdaAdverseEventsSource(http=http, api_key="k", top=2).fetch('meth"otrexate')
    assert dict(e.metrics) == {
        "n_reports": 100,
        "n_serious": 40,
        "n_deaths": 2,
        "top_reactions": "NAUSEA (7); RASH (3)",
    }
    assert e.items == ({"reaction": "NAUSEA", "count": 7}, {"reaction": "RASH", "count": 3})
    assert e.data_updated == "2026-10-28"
    assert e.retrieved
    first = rec.params(0)
    # the quote inside the name is removed so it can't break the phrase
    assert first == {
        "search": 'patient.drug.openfda.generic_name:"methotrexate"',
        "limit": "0",
        "api_key": "k",
    }
    assert rec.params(3)["count"] == "patient.reaction.reactionmeddrapt.exact"
    assert rec.params(3)["limit"] == "2"


def test_adverse_events_no_reports_is_zero_not_error() -> None:
    http, rec = http_for(lambda r: NOT_FOUND)
    e = FdaAdverseEventsSource(http=http).fetch("zinlirvimab")
    assert e.metrics["n_reports"] == 0
    assert e.items == ()
    assert len(rec.requests) == 1  # no follow-up queries for a drug with no reports
    assert "api_key" not in rec.params(0)


def test_server_error_raises_evidence_error() -> None:
    http, _ = http_for(lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(EvidenceError, match="fda_adverse_events"):
        FdaAdverseEventsSource(http=http).fetch("x")


# ---------------------------------------------------------------- Drugs@FDA


def app(number: str, *dates: str, status: str = "Prescription") -> dict[str, Any]:
    return {
        "application_number": number,
        "sponsor_name": "SPONSOR",
        "submissions": [
            *(
                {"submission_type": "ORIG", "submission_status": "AP", "submission_status_date": d}
                for d in dates
            ),
            {"submission_type": "SUPPL", "submission_status": "AP", "submission_status_date": "1"},
        ],
        "products": [{"brand_name": "BRAND", "marketing_status": status}],
    }


def test_approvals_metrics_paging_and_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FdaApprovalsSource, "_PAGE", 1)
    apps = [app("ANDA2", "20010102", status="Discontinued"), app("NDA1", "19900101")]

    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.path.endswith("drugsfda.json"):
            skip = int(p["skip"])
            return httpx.Response(200, json={**total(2), "results": apps[skip : skip + 1]})
        if "_exists_:boxed_warning" in p["search"]:
            return httpx.Response(200, json=total(1))
        return httpx.Response(200, json=total(5))

    http, rec = http_for(handler)
    e = FdaApprovalsSource(http=http).fetch("methotrexate")
    assert dict(e.metrics) == {
        "approved_us": True,
        "n_applications": 2,
        "n_nda": 1,
        "n_bla": 0,
        "n_anda": 1,
        "first_approval": "1990-01-01",
        "latest_approval": "2001-01-02",
        "marketed": True,
        "n_labels": 5,
        "boxed_warning": True,
    }
    assert [i["application"] for i in e.items] == ["NDA1", "ANDA2"]  # oldest first
    assert e.items[1]["marketed"] is False
    assert [r.url.path.rsplit("/", 1)[-1] for r in rec.requests] == [
        "drugsfda.json",
        "drugsfda.json",
        "label.json",
        "label.json",
    ]


def test_approvals_not_found() -> None:
    http, rec = http_for(lambda r: NOT_FOUND)
    e = FdaApprovalsSource(http=http).fetch("zinlirvimab")
    assert e.metrics["approved_us"] is False
    assert e.metrics["n_applications"] == 0
    assert e.metrics["first_approval"] is None
    assert e.metrics["boxed_warning"] is False
    assert len(rec.requests) == 2  # drugsfda + label; no boxed-warning query without labels


# ---------------------------------------------------------------- PubMed


def test_pubmed_counts_and_pmids() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params["retmax"] == "0":
            return httpx.Response(200, json={"esearchresult": {"count": "200", "idlist": []}})
        return httpx.Response(200, json={"esearchresult": {"count": "50", "idlist": ["1", "2"]}})

    http, rec = http_for(handler)
    e = PubMedSource(http=http, recent=2).fetch("triapine")
    assert dict(e.metrics) == {"n_articles": 200, "n_rwe": 50, "rwe_share": 0.25}
    assert e.items[0] == {"pmid": "1", "url": "https://pubmed.ncbi.nlm.nih.gov/1/"}
    assert rec.params(0)["term"] == '"triapine"[tiab]'
    assert rec.params(1)["term"].startswith('"triapine"[tiab] AND ("observational study"[pt]')
    assert rec.params(1)["tool"] == "trialmap"
    assert "email" not in rec.params(1)
    assert e.url is not None
    assert e.url.startswith("https://pubmed.ncbi.nlm.nih.gov/?term=")


def test_pubmed_email_only_when_given_and_error_body() -> None:
    http, rec = http_for(
        lambda r: httpx.Response(200, json={"esearchresult": {"ERROR": "bad query"}})
    )
    with pytest.raises(EvidenceError, match="bad query"):
        PubMedSource(http=http, email="team@example.org").fetch("x")
    assert rec.params(0)["email"] == "team@example.org"


def test_pubmed_no_articles_has_no_share() -> None:
    http, _ = http_for(lambda r: httpx.Response(200, json={"esearchresult": {"count": "0"}}))
    assert PubMedSource(http=http).fetch("x").metrics["rwe_share"] is None


# ---------------------------------------------------------------- ClinicalTrials.gov


def obs(nct: str, status: str, start: str | None, n: int | None, registry: bool) -> dict[str, Any]:
    proto: dict[str, Any] = {
        "identificationModule": {"nctId": nct, "briefTitle": f"Study {nct}"},
        "statusModule": {"overallStatus": status},
        "designModule": {"patientRegistry": registry},
    }
    if start:
        proto["statusModule"]["startDateStruct"] = {"date": start}
    if n is not None:
        proto["designModule"]["enrollmentInfo"] = {"count": n}
    return {"protocolSection": proto}


def test_ctgov_observational(mock_client: MockClientFactory) -> None:
    studies = [
        obs("NCT1", "COMPLETED", "2010-01", 100, False),
        obs("NCT2", "RECRUITING", "2024-05-01", 50, True),
        obs("NCT3", "UNKNOWN", None, None, False),
    ]
    client, rec = mock_client(lambda r: httpx.Response(200, json={"studies": studies}))
    e = CtgovObservationalSource(client=client, recent=2).fetch("triapine")
    assert dict(e.metrics) == {
        "n_studies": 3,
        "n_registries": 1,
        "n_active": 1,
        "total_enrollment": 150,
        "latest_start": "2024-05-01",
    }
    assert [i["nct_id"] for i in e.items] == ["NCT2", "NCT1"]  # most recent first
    params = rec.params()
    assert params["query.intr"] == '"triapine"'
    assert params["filter.advanced"] == "AREA[StudyType]OBSERVATIONAL"


def test_ctgov_error_is_evidence_error(mock_client: MockClientFactory) -> None:
    client, _ = mock_client(lambda r: httpx.Response(400, text="bad field"))
    with pytest.raises(EvidenceError, match="ctgov_observational"):
        CtgovObservationalSource(client=client).fetch("x")


# ---------------------------------------------------------------- collector


class FakeSource:
    def __init__(self, name: str, fail: int = 0) -> None:
        self.name = name
        self.fail = fail
        self.calls: list[str] = []

    def fetch(self, drug: str) -> Evidence:
        self.calls.append(drug)
        if self.fail:
            self.fail -= 1
            raise EvidenceError("down")
        return Evidence(self.name, drug, {"n": len(drug), "flag": True})


def test_sources_satisfy_protocol() -> None:
    assert isinstance(FakeSource("x"), EvidenceSource)
    with FdaApprovalsSource() as src:
        assert isinstance(src, EvidenceSource)


def test_collector_caches_and_records_errors() -> None:
    a, flaky = FakeSource("a"), FakeSource("flaky", fail=1)
    with RweCollector([a, flaky], cache=MemoryEvidenceCache()) as rwe:
        first = rwe.collect("Methotrexate")
        assert first.errors == ("flaky",)
        assert first.get("a") is not None
        assert first.get("flaky") is None
        second = rwe.collect("methotrexate ")  # same key: case and spacing ignored
    assert second.errors == ()
    assert a.calls == ["Methotrexate"]  # served from cache the second time
    assert flaky.calls == ["Methotrexate", "methotrexate "]  # the error was not cached
    assert first.to_row() == {
        "drug": "Methotrexate",
        "a_n": 12,
        "a_flag": True,
        "rwe_errors": "flaky",
    }


def test_collect_many_dedupes_and_names_must_be_unique() -> None:
    src = FakeSource("a")
    rwe = RweCollector([src], cache=False)
    profiles = rwe.collect_many(["B", "a", "b"])
    assert [p.drug for p in profiles] == ["B", "a"]
    with pytest.raises(ValueError, match="unique"):
        RweCollector([FakeSource("a"), FakeSource("a")], cache=False)


def test_sqlite_evidence_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "rwe.sqlite3"
    e = Evidence("a", "x", {"n": 1, "s": None}, items=({"k": "v"},), url="u", retrieved="d")
    with SQLiteEvidenceCache(path, ttl=timedelta(days=1)) as cache:
        cache.set("a", "x", e)
        assert cache.get("a", "x") == e
        assert cache.get("b", "x") is None
        assert cache.info() == {"a": 1}
        real_time = time.time
        monkeypatch.setattr(time, "time", lambda: real_time() + 2 * 86400)
        assert cache.get("a", "x") is None  # expired
        assert cache.clear("a") == 1


def test_evidence_round_trip() -> None:
    e = Evidence("s", "q", {"n": 1}, items=({"a": 1},), url="u", data_updated="2026", retrieved="d")
    assert Evidence.from_dict(e.to_dict()) == e


def test_pipeline_rwe_skips_unresolved() -> None:
    rows = _rows("NIAID", load_json("studies_sample.json")[:4])
    resolver = AssetResolver([Fake("fake", {"VRC01": "vrc01"})], cache=False)
    pipeline = build_pipeline(rows, resolver)
    src = FakeSource("a")
    result = pipeline_rwe(pipeline, RweCollector([src], cache=False))
    assert [r["asset"] for r in result.rows] == ["vrc01"]
    assert result.rows[0]["a_n"] == 5
    assert result.rows[0]["company"] == "NIAID"
    assert src.calls == ["vrc01"]
    everything = pipeline_rwe(
        pipeline, RweCollector([FakeSource("a")], cache=False), include_unresolved=True
    )
    assert len(everything.rows) == len(pipeline.assets)


def test_pipeline_rwe_frame() -> None:
    pytest.importorskip("pandas")
    pipeline = build_pipeline(_rows("NIAID", load_json("studies_sample.json")[:2]))
    result = pipeline_rwe(
        pipeline, RweCollector([FakeSource("a")], cache=False), include_unresolved=True
    )
    assert list(result.to_frame()["asset"]) == ["VRC01"]


def test_cli_cache_covers_both_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from trialmap.assets import SQLiteCache

    names, rwe = tmp_path / "resolutions.sqlite3", tmp_path / "rwe.sqlite3"
    monkeypatch.setattr(cli, "default_cache_path", lambda: names)
    monkeypatch.setattr(cli, "default_rwe_cache_path", lambda: rwe)
    monkeypatch.setattr(cli, "default_data_dir", lambda: tmp_path / "fda")
    assert cli.main(["cache", "info"]) == 0
    assert capsys.readouterr().out.count("no cache yet") == 2

    with SQLiteCache(names) as c:
        c.set("chembl", "x", None)
    with SQLiteEvidenceCache(rwe) as c:
        c.set("pubmed", "x", Evidence("pubmed", "x", {}))
        c.set("fda_approvals", "x", Evidence("fda_approvals", "x", {}))
    cli.main(["cache", "info"])
    out = capsys.readouterr().out
    assert "misses: 1" in out
    assert "pubmed: 1" in out
    cli.main(["cache", "clear", "--source", "pubmed"])
    assert capsys.readouterr().out.count("removed 1") == 1  # only the RWE cache was touched
    cli.main(["cache", "clear"])
    assert capsys.readouterr().out.count("removed 1") == 2
