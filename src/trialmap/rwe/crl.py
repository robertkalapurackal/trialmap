# SPDX-License-Identifier: Apache-2.0
"""FDA Complete Response Letters as an evidence source: has FDA turned this drug down, when,
and over what?

Like :class:`~trialmap.rwe.FdaExclusivitySource`, this is a regulatory fact rather than
real-world evidence, and plugs into :class:`~trialmap.rwe.RweCollector`,
:func:`~trialmap.rwe.pipeline_rwe` and :meth:`~trialmap.landscape.Landscape.add_evidence`.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from typing import TypeVar

import httpx

from ..exceptions import DownloadError, EvidenceError
from ..regulatory import (
    CRL_PAGE,
    DEFICIENCY_AREAS,
    CompleteResponseLetters,
    CrlLetter,
    OrangeBook,
    PurpleBook,
)
from ..regulatory._files import DEFAULT_MAX_AGE
from .base import Evidence, Scalar

__all__ = ["FdaCrlSource"]

_T = TypeVar("_T", CompleteResponseLetters, OrangeBook, PurpleBook)


class FdaCrlSource:
    """FDA Complete Response Letters per drug (see :mod:`trialmap.regulatory.crl`).

    A letter counts when it answers one of the drug's NDAs / BLAs, or names the drug, its
    brand name or one of ``names`` in its opening. Applications and brand names come from the
    Orange and Purple Books (``use_books=True``), so approved drugs are found even when the
    letter only says ``"Kisunla (LY3002813)"``. A drug never approved is found only by name:
    pass research codes in ``names``.

    Metrics:

    - ``n_letters``: letters found (0 is an answer, but coverage is mostly 2020 on).
    - ``first_letter``, ``latest_letter``: dates, ``YYYY-MM-DD``.
    - ``approved_after_latest``: whether the application of the latest letter was approved
      later (openFDA's ``approval_status``).
    - ``deficiency_areas``: areas named across the letters (product quality, facility
      inspection, clinical...), from section headings.
    - ``applications``, ``companies``: of the letters found.

    Items: one per letter (date, applications, company, status, areas, file name).

    Args:
        letters, orange_book, purple_book: data already loaded; by default each is downloaded
            on first use and kept for ``max_age``.
        use_books: look up applications and brand names in the Orange and Purple Books.
        names: extra names per drug, e.g. ``{"donanemab": ["LY3002813"]}``.
        user_agent: sent with the downloads.
    """

    name = "fda_crl"

    def __init__(
        self,
        *,
        letters: CompleteResponseLetters | None = None,
        orange_book: OrangeBook | None = None,
        purple_book: PurpleBook | None = None,
        use_books: bool = True,
        names: Mapping[str, Sequence[str]] | None = None,
        max_age: timedelta | None = DEFAULT_MAX_AGE,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
        today: dt.date | None = None,
    ) -> None:
        self._letters = letters
        self._orange = orange_book
        self._purple = purple_book
        self.use_books = use_books
        self.names = {k.casefold(): tuple(v) for k, v in (names or {}).items()}
        self.max_age = max_age
        self.user_agent = user_agent
        self._transport = transport
        self._today = today
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    def _load(self, current: _T | None, loader: Callable[..., _T]) -> _T:
        if current is not None:
            return current
        try:
            return loader(max_age=self.max_age, user_agent=self.user_agent,
                          transport=self._transport)  # fmt: skip
        except DownloadError as exc:
            raise EvidenceError(f"{self.name}: {exc}") from exc

    @property
    def letters(self) -> CompleteResponseLetters:
        with self._lock:
            self._letters = self._load(self._letters, CompleteResponseLetters.load)
            return self._letters

    def _books(self) -> tuple[OrangeBook, PurpleBook]:
        with self._lock:
            self._orange = self._load(self._orange, OrangeBook.load)
            self._purple = self._load(self._purple, PurpleBook.load)
            return self._orange, self._purple

    def fetch(self, drug: str) -> Evidence:
        crl = self.letters
        applications: list[str] = []
        names: list[str] = list(self.names.get(drug.casefold(), ()))
        if self.use_books:
            ob, pb = self._books()
            small = ob.protection(drug)
            bio = pb.protection(drug)
            applications += [*small.applications, *bio.applications]
            names += [*small.trade_names, *bio.proprietary_names]
        found = crl.for_drug(drug, applications=applications, names=names)
        today = (self._today or dt.date.today()).isoformat()
        return Evidence(
            self.name,
            drug,
            _metrics(found),
            items=tuple(_item(x) for x in found),
            url=CRL_PAGE,
            data_updated=crl.data_date,
            retrieved=today,
        )


def _metrics(found: list[CrlLetter]) -> dict[str, Scalar]:
    dates = [x.letter_date for x in found if x.letter_date]
    areas = {a for x in found for a in x.deficiency_areas}
    return {
        "n_letters": len(found),
        "first_letter": min(dates, default=None),
        "latest_letter": max(dates, default=None),
        "approved_after_latest": found[-1].approved_later if found else None,
        "deficiency_areas": "; ".join(a for a in DEFICIENCY_AREAS if a in areas),
        "applications": "; ".join(dict.fromkeys(a for x in found for a in x.applications)),
        "companies": "; ".join(dict.fromkeys(x.company for x in found if x.company)),
    }


def _item(x: CrlLetter) -> dict[str, Scalar]:
    return {"kind": "complete_response_letter", **x.to_row()}
