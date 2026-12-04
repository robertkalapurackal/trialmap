# SPDX-License-Identifier: Apache-2.0
"""Shared plumbing for FDA bulk files: download once, keep a copy, refresh when it is old."""

from __future__ import annotations

import datetime as dt
import logging
import os
import re
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx
import platformdirs

from .._http import HttpClient
from ..exceptions import APIError, DownloadError

log = logging.getLogger("trialmap.regulatory")

DEFAULT_MAX_AGE = timedelta(days=30)
"""FDA publishes both books monthly, so a copy younger than this is current enough."""


def default_data_dir() -> Path:
    """Where downloaded FDA files are kept, e.g. ``~/Library/Caches/trialmap/fda`` (macOS)."""
    return Path(platformdirs.user_cache_dir("trialmap")) / "fda"


def make_http(user_agent: str | None, transport: httpx.BaseTransport | None) -> HttpClient:
    # Bulk files are a single request each, so no rate limit; a long read timeout.
    return HttpClient(timeout=120.0, max_retries=3, user_agent=user_agent, transport=transport)


def is_fresh(path: Path, max_age: timedelta | None) -> bool:
    if not path.exists():
        return False
    return max_age is None or time.time() - path.stat().st_mtime < max_age.total_seconds()


def fetch_file(
    path: Path,
    download: Callable[[], bytes],
    *,
    max_age: timedelta | None,
    refresh: bool,
    validate: Callable[[bytes], None],
    what: str,
) -> Path:
    """Return ``path``, downloading it first when it is missing, older than ``max_age`` or
    ``refresh`` is set.

    If a download fails but an older copy exists, the older copy is used (with a warning):
    month-old patent data is better than none. ``validate`` raises :class:`DownloadError` when
    the bytes are not the expected file (e.g. an HTML error page sent with status 200).
    """
    if not refresh and is_fresh(path, max_age):
        return path
    try:
        content = download()
        validate(content)
    except (httpx.HTTPError, APIError, DownloadError) as exc:
        if path.exists():
            log.warning("could not refresh the %s (%s); using the copy from %s", what, exc,
                        dt.date.fromtimestamp(path.stat().st_mtime).isoformat())  # fmt: skip
            return path
        if isinstance(exc, DownloadError):
            raise
        raise DownloadError(f"could not download the {what}: {exc}") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(content)
    os.replace(tmp, path)  # atomic: a reader never sees half a file
    return path


# ---------------------------------------------------------------- dates

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
)}  # fmt: skip


def month_number(name: str) -> int | None:
    return _MONTHS.get(name[:3].casefold())


def parse_long_date(text: str) -> str | None:
    """``"Jan 15, 2031"`` or ``"January 15, 2031"`` → ``"2031-01-15"``. Anything else
    (blank, ``"Approved Prior to Jan 1, 1982"``) → ``None``."""
    m = re.fullmatch(r"([A-Za-z]{3,})\.?\s+(\d{1,2}),\s*(\d{4})", text.strip())
    if not m or not (month := month_number(m[1])):
        return None
    try:
        return dt.date(int(m[3]), month, int(m[2])).isoformat()
    except ValueError:
        return None


def parse_date(text: str, *, past: bool = False) -> str | None:
    """Either form FDA uses: ``"31-Dec-02"`` (see :func:`parse_short_date`) or
    ``"December 31, 2002"``."""
    return parse_short_date(text, past=past) or parse_long_date(text)


def parse_short_date(text: str, *, past: bool = False) -> str | None:
    """Purple Book dates: ``"31-Dec-02"`` → ``"2002-12-31"``.

    Two-digit years are read as 19xx when ``past`` is set (approval and licensure dates) and
    the 20xx reading would be in the future: ``"1-Jan-44"`` → ``1944``. Expiry dates
    (``past=False``) are always 20xx.
    """
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{2}|\d{4})", text.strip())
    if not m or not (month := month_number(m[2])):
        return None
    year = int(m[3])
    if year < 100:
        year += 2000
        if past and year > dt.date.today().year:
            year -= 100
    try:
        return dt.date(year, month, int(m[1])).isoformat()
    except ValueError:
        return None
