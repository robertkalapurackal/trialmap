# SPDX-License-Identifier: Apache-2.0
"""Evidence caches. The default is SQLite next to the resolution cache, e.g.
``~/Library/Caches/trialmap/rwe.sqlite3`` (macOS) or ``~/.cache/trialmap/rwe.sqlite3`` (Linux).

Evidence changes faster than drug names, so entries expire after 30 days by default.
Transient errors are never cached.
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

from .base import Evidence

__all__ = ["EvidenceCache", "MemoryEvidenceCache", "SQLiteEvidenceCache", "default_rwe_cache_path"]


def default_rwe_cache_path() -> Path:
    return Path(platformdirs.user_cache_dir("trialmap")) / "rwe.sqlite3"


class EvidenceCache(Protocol):
    def get(self, source: str, key: str) -> Evidence | None: ...

    def set(self, source: str, key: str, value: Evidence) -> None: ...


class MemoryEvidenceCache:
    """In-process cache (no expiry)."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], Evidence] = {}

    def get(self, source: str, key: str) -> Evidence | None:
        return self._data.get((source, key))

    def set(self, source: str, key: str, value: Evidence) -> None:
        self._data[(source, key)] = value


class SQLiteEvidenceCache:
    """Persistent cache.

    Args:
        path: database file; defaults to :func:`default_rwe_cache_path`.
        ttl: how long an entry stays valid (``None`` = forever).
    """

    def __init__(
        self, path: str | Path | None = None, *, ttl: timedelta | None = timedelta(days=30)
    ) -> None:
        self.path = Path(path) if path else default_rwe_cache_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        with self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS evidence ("
                " source TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,"
                " created REAL NOT NULL, PRIMARY KEY (source, key))"
            )

    def get(self, source: str, key: str) -> Evidence | None:
        with self._lock:
            row = self._db.execute(
                "SELECT value, created FROM evidence WHERE source = ? AND key = ?", (source, key)
            ).fetchone()
        if row is None:
            return None
        value, created = row
        if self.ttl is not None and time.time() - created > self.ttl.total_seconds():
            return None
        return Evidence.from_dict(json.loads(value))

    def set(self, source: str, key: str, value: Evidence) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO evidence (source, key, value, created) VALUES (?, ?, ?, ?)",
                (source, key, json.dumps(value.to_dict()), time.time()),
            )

    def info(self) -> dict[str, int]:
        """Entry counts per source."""
        with self._lock:
            rows = self._db.execute(
                "SELECT source, COUNT(*) FROM evidence GROUP BY source ORDER BY source"
            ).fetchall()
        return {str(s): int(n) for s, n in rows}

    def clear(self, source: str | None = None) -> int:
        """Delete all entries (or one source's). Returns the number removed."""
        with self._lock, self._db:
            if source is None:
                cur = self._db.execute("DELETE FROM evidence")
            else:
                cur = self._db.execute("DELETE FROM evidence WHERE source = ?", (source,))
        return cur.rowcount

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> SQLiteEvidenceCache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
