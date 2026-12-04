# SPDX-License-Identifier: Apache-2.0
"""Patents and exclusivities as an evidence source: the Orange Book (small molecules) and the
Purple Book (biologics), joined into one :class:`~trialmap.rwe.Evidence` per drug.

Strictly these are regulatory facts, not real-world evidence, but they answer the same kind of
question ("what is known about this drug?") and plug into :class:`~trialmap.rwe.RweCollector`,
:func:`~trialmap.rwe.pipeline_rwe` and :func:`~trialmap.landscape.landscape` the same way.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import TypeVar

import httpx

from ..exceptions import DownloadError, EvidenceError
from ..regulatory import (
    EXCLUSIVITY_KINDS,
    PURPLE_BOOK_SITE,
    BiologicProtection,
    DrugProtection,
    OrangeBook,
    PurpleBook,
    orange_book_url,
)
from ..regulatory._files import DEFAULT_MAX_AGE
from .base import Evidence, Scalar

__all__ = ["FdaExclusivitySource"]

_Book = TypeVar("_Book", OrangeBook, PurpleBook)


class FdaExclusivitySource:
    """US patents, exclusivities and generic/biosimilar competition per drug.

    Metrics (dates are ``YYYY-MM-DD``; blank when nothing applies):

    - ``listed_in``: ``orange_book``, ``purple_book``, ``both`` or blank (not found).
    - ``applications``, ``brand_names``: the brand NDAs / BLAs that matched.
    - ``n_patents``, ``substance_patent_expiry``, ``last_patent_expiry``: listed patents
      (Orange Book only; biologic patents are not listed).
    - ``last_exclusivity_expiry``, ``active_exclusivities``: brand exclusivities (NCE, orphan,
      new indication...); for biologics, the 12-year reference-product exclusivity and orphan
      exclusivity. ``exclusivity_estimated`` is true when the 12-year date was calculated
      from first licensure because FDA leaves it blank.
    - ``protected_until``: the latest listed patent or exclusivity: after it, nothing listed
      blocks a generic or biosimilar. An estimate, not a forecast: see the README.
    - ``reference_exclusivity_expiry``: a biologic's 12-year reference-product exclusivity.
    - ``core_expiry``: the date usually meant by "loss of exclusivity": the drug-substance
      patent for a small molecule, the 12-year exclusivity for a biologic. Earlier than
      ``protected_until`` whenever formulation, method-of-use or orphan protection runs longer.
    - ``n_generics``, ``generics_marketed``, ``first_generic_approval``,
      ``generic_exclusivity_until`` (180-day first-generic exclusivity).
    - ``n_biosimilars``, ``n_interchangeable``, ``first_biosimilar_approval``.

    Items: one per patent (deduplicated across products), exclusivity and biosimilar.

    When generics are already marketed, later dates usually protect a newer form (a new
    formulation or strength), not the molecule.

    Args:
        orange_book, purple_book: books already loaded; by default each is downloaded on first
            use and kept for ``max_age`` (FDA updates them monthly).
        include_combinations: count combination products (``A; B``) too.
        user_agent: sent with the downloads.
    """

    name = "fda_exclusivity"

    def __init__(
        self,
        *,
        orange_book: OrangeBook | None = None,
        purple_book: PurpleBook | None = None,
        include_combinations: bool = False,
        max_age: timedelta | None = DEFAULT_MAX_AGE,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
        today: dt.date | None = None,
    ) -> None:
        self._orange = orange_book
        self._purple = purple_book
        self.include_combinations = include_combinations
        self.max_age = max_age
        self.user_agent = user_agent
        self._transport = transport
        self._today = today
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    # ------------------------------------------------------------ books

    def _load(self, current: _Book | None, loader: Callable[[], _Book]) -> _Book:
        if current is not None:
            return current
        try:
            return loader()
        except DownloadError as exc:
            raise EvidenceError(f"{self.name}: {exc}") from exc

    @property
    def orange_book(self) -> OrangeBook:
        """The Orange Book, downloaded (or read from the cache) on first use."""
        with self._lock:
            self._orange = self._load(self._orange, self._load_orange)
            return self._orange

    @property
    def purple_book(self) -> PurpleBook:
        """The Purple Book, downloaded (or read from the cache) on first use."""
        with self._lock:
            self._purple = self._load(self._purple, self._load_purple)
            return self._purple

    def _load_orange(self) -> OrangeBook:
        return OrangeBook.load(
            max_age=self.max_age, user_agent=self.user_agent, transport=self._transport
        )

    def _load_purple(self) -> PurpleBook:
        return PurpleBook.load(
            max_age=self.max_age, user_agent=self.user_agent, transport=self._transport
        )

    # ------------------------------------------------------------ evidence

    def fetch(self, drug: str) -> Evidence:
        ob = self.orange_book
        pb = self.purple_book
        small = ob.protection(drug, include_combinations=self.include_combinations,
                              today=self._today)  # fmt: skip
        bio = pb.protection(drug)
        listed = {(True, True): "both", (True, False): "orange_book",
                  (False, True): "purple_book"}.get((small.found, bio.found), "")  # fmt: skip
        today = (self._today or dt.date.today()).isoformat()
        metrics = _metrics(small, bio, listed, today)
        if small.applications:
            url = orange_book_url(small.applications[0])
        elif listed == "purple_book":
            url = PURPLE_BOOK_SITE
        else:
            url = None
        dates = [d for d in (ob.data_date, pb.data_date) if d]
        return Evidence(
            self.name,
            drug,
            metrics,
            items=tuple(_items(small, bio)),
            url=url,
            data_updated=max(dates) if dates else None,
            retrieved=today,
        )


def _latest(*dates: str | None) -> str | None:
    return max((d for d in dates if d), default=None)


def _metrics(
    small: DrugProtection, bio: BiologicProtection, listed: str, today: str
) -> dict[str, Scalar]:
    active = list(small.active_exclusivities)
    if bio.reference_exclusivity_expiry:
        label = (
            "12-year reference, estimated"
            if bio.reference_exclusivity_estimated
            else ("12-year reference")
        )
        active.append(f"{label} ({bio.reference_exclusivity_expiry})")
    if bio.orphan_exclusivity_expiry:
        active.append(f"orphan ({bio.orphan_exclusivity_expiry})")
    active = [a for a in active if a.rsplit("(", 1)[1].rstrip(")") >= today]
    return {
        "listed_in": listed,
        "applications": "; ".join(small.applications + bio.applications),
        "brand_names": "; ".join(small.trade_names + bio.proprietary_names),
        "n_patents": small.n_patents,
        "substance_patent_expiry": small.substance_patent_expiry,
        "last_patent_expiry": small.last_patent_expiry,
        "last_exclusivity_expiry": _latest(
            small.last_exclusivity_expiry,
            bio.reference_exclusivity_expiry,
            bio.orphan_exclusivity_expiry,
        ),
        "exclusivity_estimated": bio.reference_exclusivity_estimated,
        "active_exclusivities": "; ".join(active),
        "protected_until": _latest(small.protected_until, bio.protected_until),
        "reference_exclusivity_expiry": bio.reference_exclusivity_expiry,
        "core_expiry": _latest(small.substance_patent_expiry, bio.reference_exclusivity_expiry),
        "n_generics": small.n_generic_applications,
        "generics_marketed": small.generics_marketed,
        "first_generic_approval": small.first_generic_approval,
        "generic_exclusivity_until": small.generic_exclusivity_until,
        "n_biosimilars": bio.n_biosimilars,
        "n_interchangeable": bio.n_interchangeable,
        "first_biosimilar_approval": bio.first_biosimilar_approval,
    }


def _items(small: DrugProtection, bio: BiologicProtection) -> list[dict[str, Scalar]]:
    items: list[dict[str, Scalar]] = []
    patents: dict[str, dict[str, Scalar]] = {}
    for pa in small.patents:
        row = patents.setdefault(pa.patent_no, {
            "kind": "patent", "id": pa.patent_no, "applications": "", "expires": None,
            "substance": False, "product": False, "use_codes": "", "pediatric": False,
        })  # fmt: skip
        apps = set(filter(None, str(row["applications"]).split("; "))) | {pa.application}
        uses = set(filter(None, str(row["use_codes"]).split("; "))) | ({pa.use_code} - {""})
        row["applications"] = "; ".join(sorted(apps))
        row["use_codes"] = "; ".join(sorted(uses))
        row["expires"] = _latest(str(row["expires"] or ""), pa.expires)
        row["substance"] = bool(row["substance"]) or pa.drug_substance
        row["product"] = bool(row["product"]) or pa.drug_product
        row["pediatric"] = bool(row["pediatric"]) or pa.pediatric_extension
    items.extend(sorted(patents.values(), key=lambda r: (str(r["expires"] or ""), str(r["id"]))))
    for ex in small.exclusivities:
        items.append({
            "kind": "generic_exclusivity" if ex.held_by_generic else "exclusivity",
            "id": ex.code, "applications": ex.application, "expires": ex.expires,
            "description": ex.description,
        })  # fmt: skip
    biologics = "; ".join(bio.applications)
    if bio.reference_exclusivity_expiry:
        items.append({
            "kind": "reference_exclusivity", "id": "12-year", "applications": biologics,
            "expires": bio.reference_exclusivity_expiry,
            "description": "estimated from first licensure" if bio.reference_exclusivity_estimated
            else "listed by FDA",
        })  # fmt: skip
    if bio.orphan_exclusivity_expiry:
        items.append({
            "kind": "exclusivity", "id": "ODE", "applications": biologics,
            "expires": bio.orphan_exclusivity_expiry, "description": EXCLUSIVITY_KINDS["ODE"],
        })  # fmt: skip
    seen: set[str] = set()
    for s in bio.biosimilars:
        if s.application in seen:
            continue
        seen.add(s.application)
        items.append({
            "kind": "biosimilar", "id": s.application, "applications": s.application,
            "name": f"{s.proprietary_name} ({s.proper_name})", "approved": s.approval_date,
            "description": s.bla_type, "company": s.applicant,
        })  # fmt: skip
    return items
