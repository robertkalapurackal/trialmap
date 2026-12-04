# SPDX-License-Identifier: Apache-2.0
"""Exception hierarchy: everything trialmap raises deliberately derives from `TrialmapError`."""

from __future__ import annotations


class TrialmapError(Exception):
    """Base class for all trialmap errors."""


class APIError(TrialmapError):
    """A non-success HTTP response from an upstream API.

    ``message`` is the body the server returned (ClinicalTrials.gov sends a plain-text reason
    for 400/404, e.g. an unknown field name).
    """

    def __init__(self, status_code: int, message: str, url: str) -> None:
        self.status_code = status_code
        self.message = message
        self.url = url
        super().__init__(f"HTTP {status_code} for {url}: {message[:500]}")


class NotFoundError(APIError):
    """HTTP 404."""


class RateLimitedError(APIError):
    """HTTP 429 that persisted after all retries."""


class ResolverError(TrialmapError):
    """A drug resolver failed transiently (network, 5xx). The lookup is retried next time,
    and never cached as a miss."""


class DownloadError(TrialmapError):
    """A bulk data file (Orange Book, Purple Book) could not be downloaded or read, and no
    earlier copy is cached. Download it by hand and load it from the file instead."""


class EvidenceError(TrialmapError):
    """A real-world-evidence source failed transiently (network, 5xx, rate limit). Never
    cached; the next collection tries again."""
