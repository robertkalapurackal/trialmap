from __future__ import annotations

import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from trialmap.assets import (
    AssetResolver,
    MappingResolver,
    MemoryCache,
    Resolution,
    Resolver,
    SQLiteCache,
)
from trialmap.exceptions import ResolverError


class Fake:
    """A resolver answering from a dict; records calls; can fail N times."""

    def __init__(self, name: str, table: dict[str, str], fail: int = 0) -> None:
        self.name = name
        self.table = table
        self.fail = fail
        self.calls: list[str] = []

    def lookup(self, name: str) -> Resolution | None:
        self.calls.append(name)
        if self.fail:
            self.fail -= 1
            raise ResolverError("temporarily down")
        asset = self.table.get(name.upper())
        return (
            Resolution(asset, source=self.name, source_id=f"{self.name}:{asset}") if asset else None
        )


def test_fake_satisfies_protocol() -> None:
    assert isinstance(Fake("x", {}), Resolver)
    assert isinstance(MappingResolver({}), Resolver)


def test_first_resolver_wins_and_records_matched_on() -> None:
    a = Fake("a", {"NSC 740": "methotrexate"})
    b = Fake("b", {"NSC 740": "other"})
    m = AssetResolver([a, b], cache=False).resolve("NSC 740 (5 mg)")
    assert m.resolution is not None
    assert (m.asset_name, m.resolution.source, m.resolution.matched_on) == (
        "methotrexate",
        "a",
        "NSC 740",
    )
    assert b.calls == []


def test_candidates_tried_in_order_across_resolvers() -> None:
    a = Fake("a", {})
    b = Fake("b", {"XYZ-235": "fooximab"})
    m = AssetResolver([a, b], cache=False).resolve("ABC-123456", ["XYZ-21235,", "XYZ-235"])
    assert m.asset_name == "fooximab"
    assert m.code == "ABC-123456"
    assert a.calls == ["ABC-123456", "XYZ-21235", "XYZ-235"]
    assert b.calls == ["ABC-123456", "XYZ-21235", "XYZ-235"]


def test_unresolved_keeps_cleaned_code_and_needs_review() -> None:
    m = AssetResolver([Fake("a", {})], cache=False).resolve("XYZ-123 10 mg")
    assert (m.resolved, m.asset_name, m.needs_review) == (False, "XYZ-123", True)
    assert m.to_row()["source"] == "unresolved"


def test_errors_are_not_cached_but_misses_are() -> None:
    flaky = Fake("flaky", {"ABC-1": "abcmab"}, fail=1)
    resolver = AssetResolver([flaky], cache=MemoryCache())
    first = resolver.resolve("ABC-1")
    assert not first.resolved
    assert first.errors == ("flaky",)
    second = resolver.resolve("ABC-1")  # retried, not served from cache
    assert second.asset_name == "abcmab"

    miss = Fake("miss", {})
    resolver = AssetResolver([miss], cache=MemoryCache())
    resolver.resolve("NOPE-1")
    resolver.resolve("nope-1")  # same lookup key → cached miss
    assert miss.calls == ["NOPE-1"]


def test_persistent_cache_shared_between_instances(tmp_path: Path) -> None:
    db = tmp_path / "c.sqlite3"
    a = Fake("a", {"X-1": "xmab"})
    with AssetResolver([a], cache=SQLiteCache(db)) as r:
        r.resolve("X-1")
    a2 = Fake("a", {})
    with AssetResolver([a2], cache=SQLiteCache(db)) as r:
        m = r.resolve("x-1")
    assert m.asset_name == "xmab"
    assert a2.calls == []


def test_sqlite_cache_ttl_and_clear(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = SQLiteCache(
        tmp_path / "c.sqlite3", hit_ttl=timedelta(days=10), miss_ttl=timedelta(days=1)
    )
    hit = Resolution("methotrexate", "chembl", "CHEMBL34259", synonyms=("NSC 740",), max_phase=4.0)
    cache.set("chembl", "nsc 740", hit)
    cache.set("chembl", "nope", None)
    assert cache.get("chembl", "nsc 740") == (True, hit)
    assert cache.get("chembl", "nope") == (True, None)
    assert cache.get("pubchem", "nsc 740") == (False, None)
    assert cache.info() == {"hits": 1, "misses": 1}

    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 2 * 86400)
    assert cache.get("chembl", "nope") == (False, None)  # miss expired
    assert cache.get("chembl", "nsc 740")[0] is True  # hit still valid

    assert cache.clear("chembl") == 2
    cache.close()


def test_resolver_names_must_be_unique() -> None:
    with pytest.raises(ValueError, match="unique"):
        AssetResolver([Fake("a", {}), Fake("a", {})], cache=False)


def test_resolve_intervention_rules() -> None:
    r = AssetResolver(
        [Fake("a", {"NSC 740": "methotrexate", "CYTARABINE": "cytarabine"})], cache=False
    )
    assert r.resolve_intervention({"type": "DEVICE", "name": "NSC 740"}) == []
    assert r.resolve_intervention({"type": "DRUG", "name": "Placebo"}) == []
    (m,) = r.resolve_intervention({"type": "DRUG", "name": "NSC 740; Placebo"})
    assert m.asset_name == "methotrexate"
    combo = r.resolve_intervention({"type": "BIOLOGICAL", "name": "NSC 740 + Cytarabine"})
    assert [c.asset_name for c in combo] == ["methotrexate", "cytarabine"]
    assert r.resolve_intervention({"type": "DRUG", "name": "10 mg"}) == []
    # a part that cleans to nothing doesn't make this a combination: otherNames still apply
    (m,) = r.resolve_intervention(
        {"type": "DRUG", "name": "XYZ-1 10 mg, oral", "otherNames": ["NSC 740"]}
    )
    assert m.asset_name == "methotrexate"


def test_mapping_resolver(tmp_path: Path) -> None:
    csv_path = tmp_path / "pipeline.csv"
    csv_path.write_text("name,asset,notes\nABC-2113,fooximab,oral\nXYZ-943,barinib,x\n")
    r = MappingResolver.from_csv(csv_path, name="internal")
    hit = r.lookup("abc 2113")
    assert hit is not None
    assert (hit.asset_name, hit.source) == ("fooximab", "internal")
    assert r.lookup("unknown") is None
    with pytest.raises(ValueError, match="missing column"):
        MappingResolver.from_csv(csv_path, asset_column="inn")


class SlowFake(Fake):
    """A Fake that takes a little time per lookup and records the peak concurrency."""

    def __init__(self, name: str, table: dict[str, str], delay: float = 0.05) -> None:
        super().__init__(name, table)
        self.delay = delay
        self.active = 0
        self.peak = 0
        self._lock = threading.Lock()

    def lookup(self, name: str) -> Resolution | None:
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delay)
            return super().lookup(name)
        finally:
            with self._lock:
                self.active -= 1


TABLE = {f"DRUG-{i}": f"drugimab {i}" for i in range(8)}


def test_resolve_many_matches_sequential_order_and_dedupes() -> None:
    items = [(f"DRUG-{i}", ()) for i in (3, 1, 3, 7, 0)] + [("UNKNOWN-9", ("DRUG-5",))]
    par = AssetResolver([Fake("f", TABLE)], cache=False, workers=4)
    seq = AssetResolver([Fake("f", TABLE)], cache=False, workers=1)
    got = par.resolve_many(items)
    assert [m.asset_name for m in got] == [m.asset_name for m in seq.resolve_many(items)]
    assert [m.asset_name for m in got] == [
        "drugimab 3",
        "drugimab 1",
        "drugimab 3",
        "drugimab 7",
        "drugimab 0",
        "drugimab 5",  # first candidate misses, the synonym hits
    ]
    assert got[0] is got[2]  # the repeated drug was looked up once
    fake = par.resolvers[0]
    assert isinstance(fake, Fake)
    assert fake.calls.count("DRUG-3") == 1


@pytest.mark.parametrize(("workers", "max_peak"), [(1, 1), (4, 4)])
def test_resolve_many_runs_workers_at_a_time(workers: int, max_peak: int) -> None:
    slow = SlowFake("slow", TABLE)
    resolver = AssetResolver([slow], cache=False, workers=workers)
    matches = resolver.resolve_many((name, ()) for name in TABLE)
    assert all(m.resolved for m in matches)
    assert 1 <= slow.peak <= max_peak
    if workers > 1:
        assert slow.peak > 1


def test_resolve_interventions_groups_per_intervention() -> None:
    resolver = AssetResolver([Fake("f", TABLE)], cache=False, workers=3)
    ivs = [
        {"type": "DRUG", "name": "DRUG-1 + DRUG-2"},
        {"type": "DEVICE", "name": "Pump"},
        {"type": "DRUG", "name": "Placebo"},
        {"type": "BIOLOGICAL", "name": "DRUG-4"},
    ]
    got = resolver.resolve_interventions(ivs)
    assert [[m.asset_name for m in ms] for ms in got] == [
        ["drugimab 1", "drugimab 2"],
        [],
        [],
        ["drugimab 4"],
    ]
    assert got == [resolver.resolve_intervention(iv) for iv in ivs]


def test_workers_must_be_positive() -> None:
    with pytest.raises(ValueError, match="workers"):
        AssetResolver([Fake("f", {})], cache=False, workers=0)


def test_max_concurrency_caps_one_resolver() -> None:
    slow = SlowFake("slow", TABLE)
    slow.max_concurrency = 2  # type: ignore[attr-defined]
    resolver = AssetResolver([slow], cache=False, workers=8)
    assert all(m.resolved for m in resolver.resolve_many((n, ()) for n in TABLE))
    assert slow.peak == 2


def test_failed_lookups_are_retried_after_the_parallel_pass() -> None:
    flaky = Fake("flaky", TABLE, fail=3)  # the first 3 lookups fail (busy server)
    resolver = AssetResolver([flaky], cache=False, workers=4)
    matches = resolver.resolve_many((n, ()) for n in TABLE)
    assert all(m.resolved for m in matches)
    assert not any(m.errors for m in matches)
    # no retry pass when looking up one at a time: the failure is reported instead
    one = AssetResolver([Fake("flaky", TABLE, fail=1)], cache=False, workers=1)
    first = one.resolve_many([("DRUG-0", ())])[0]
    assert (first.resolved, first.errors) == (False, ("flaky",))
