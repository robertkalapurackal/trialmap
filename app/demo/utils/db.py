# SPDX-License-Identifier: Apache-2.0
"""Lightweight SQLite history store for the demo app.

Records every search so researchers can review what they looked up.
Path is controlled by the DEMO_DB_PATH env var (default: ~/.local/share/trialmap/demo.db).
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DEFAULT = Path(os.environ.get("DEMO_DB_PATH", "~/.local/share/trialmap/demo.db")).expanduser()

_DDL = """
CREATE TABLE IF NOT EXISTS history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL,
    search_type TEXT    NOT NULL,
    query_json  TEXT    NOT NULL,
    result_count INTEGER,
    duration_ms  INTEGER
);
"""


def connect(path: Path = _DEFAULT) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(_DDL)
    conn.commit()
    return conn


def record(
    conn: sqlite3.Connection,
    search_type: str,
    query: dict[str, Any],
    result_count: int,
    duration_ms: int,
) -> None:
    conn.execute(
        "INSERT INTO history (created_at, search_type, query_json, result_count, duration_ms)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            search_type,
            json.dumps(query, default=str),
            result_count,
            duration_ms,
        ),
    )
    conn.commit()


def get_history(conn: sqlite3.Connection, limit: int = 25) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, created_at, search_type, query_json, result_count, duration_ms"
        " FROM history ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        d["query"] = json.loads(d.pop("query_json"))
        result.append(d)
    return result


def clear_history(conn: sqlite3.Connection) -> int:
    cur = conn.execute("DELETE FROM history")
    conn.commit()
    return cur.rowcount
