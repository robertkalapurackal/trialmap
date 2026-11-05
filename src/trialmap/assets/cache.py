# SPDX-License-Identifier: Apache-2.0
"""Lookup caches. The default is SQLite in the user cache dir, e.g.
``~/Library/Caches/trialmap/resolutions.sqlite3`` (macOS) or ``~/.cache/trialmap/...`` (Linux).

Hits and definite misses are cached; transient errors never are. Misses expire sooner than
hits (new INNs get assigned to research codes).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Protocol

import platformdirs

from .base import Resolution

__all__ = ["MemoryCache", "ResolutionCache", "SQLiteCache", "default_cache_path"]


def default_cache_path() -> Path:
    return Path(platformdirs.user_cache_dir("trialmap")) / "resolutions.sqlite3"


class ResolutionCache(Protocol):
    def get(self, resolver: str, key: str) -> tuple[bool, Resolution | None]:
        """Return ``(found, value)``; ``value`` is ``None`` for a cached miss."""
        ...

    def set(self, resolver: str, key: str, value: Resolution | None) -> None: ...


class MemoryCache:
    """In-process cache (no expiry)."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], Resolution | None] = {}

    def get(self, resolver: str, key: str) -> tuple[bool, Resolution | None]:
        k = (resolver, key)
        return (k in self._data, self._data.get(k))

    def set(self, resolver: str, key: str, value: Resolution | None) -> None:
        self._data[(resolver, key)] = value


class SQLiteCache:
    """Persistent cache.

    Args:
        path: database file; defaults to :func:`default_cache_path`.
        hit_ttl: how long a match stays valid (``None`` = forever).
        miss_ttl: how long a "not found" stays valid (``None`` = forever).
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        hit_ttl: timedelta | None = timedelta(days=180),
        miss_ttl: timedelta | None = timedelta(days=30),
    ) -> None:
        self.path = Path(path) if path else default_cache_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.hit_ttl = hit_ttl
        self.miss_ttl = miss_ttl
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        with self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS resolutions ("
                " resolver TEXT NOT NULL, key TEXT NOT NULL, value TEXT, created REAL NOT NULL,"
                " PRIMARY KEY (resolver, key))"
            )

    def get(self, resolver: str, key: str) -> tuple[bool, Resolution | None]:
        with self._lock:
            row = self._db.execute(
                "SELECT value, created FROM resolutions WHERE resolver = ? AND key = ?",
                (resolver, key),
            ).fetchone()
        if row is None:
            return (False, None)
        value, created = row
        ttl = self.hit_ttl if value is not None else self.miss_ttl
        if ttl is not None and time.time() - created > ttl.total_seconds():
            return (False, None)
        return (True, Resolution.from_dict(json.loads(value)) if value is not None else None)

    def set(self, resolver: str, key: str, value: Resolution | None) -> None:
        payload = json.dumps(value.to_dict()) if value is not None else None
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO resolutions (resolver, key, value, created)"
                " VALUES (?, ?, ?, ?)",
                (resolver, key, payload, time.time()),
            )

    def info(self) -> dict[str, int]:
        """Entry counts: ``{"hits": n, "misses": n}``."""
        with self._lock:
            hits, misses = self._db.execute(
                "SELECT COALESCE(SUM(value IS NOT NULL), 0), COALESCE(SUM(value IS NULL), 0)"
                " FROM resolutions"
            ).fetchone()
        return {"hits": int(hits), "misses": int(misses)}

    def clear(self, resolver: str | None = None) -> int:
        """Delete all entries (or one resolver's). Returns the number removed."""
        with self._lock, self._db:
            if resolver is None:
                cur = self._db.execute("DELETE FROM resolutions")
            else:
                cur = self._db.execute("DELETE FROM resolutions WHERE resolver = ?", (resolver,))
        return cur.rowcount

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> SQLiteCache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
