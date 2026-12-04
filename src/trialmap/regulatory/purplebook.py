# SPDX-License-Identifier: Apache-2.0
"""The FDA Purple Book: licensed biologics, their exclusivities and their biosimilars.

FDA publishes a monthly CSV. Its first section lists that month's changes and the second
every licensed product; both are read, and duplicates dropped. Column names and date formats
have changed between releases (``BLA Type`` became ``License Type``; ``31-Dec-02`` became
``December 31, 2002``); both are accepted. :meth:`PurpleBook.load` finds
the newest file on the downloads page, downloads it once and keeps it for 30 days.

Example::

    from trialmap.regulatory import PurpleBook

    pb = PurpleBook.load()
    p = pb.protection("adalimumab")
    p.reference_exclusivity_expiry   # 12-year exclusivity of the reference product
    p.n_biosimilars, p.n_interchangeable

Biologic *patents* are not in this file (FDA lists them only after biosimilar litigation
starts), so for biologics the exclusivity dates and biosimilar approvals are the signal.
The data is public domain (U.S. FDA).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import httpx

from ..exceptions import DownloadError
from ._files import (
    DEFAULT_MAX_AGE,
    default_data_dir,
    fetch_file,
    make_http,
    month_number,
    parse_date,
)

__all__ = [
    "PURPLE_BOOK_DOWNLOADS",
    "BiologicProtection",
    "PbProduct",
    "PurpleBook",
    "biologic_key",
]

PURPLE_BOOK_DOWNLOADS = "https://purplebooksearch.fda.gov/downloads"
_CSV_LINK = re.compile(
    r"https://www\.accessdata\.fda\.gov/drugsatfda_docs/PurpleBook/(\d{4})/"
    r"purplebook-search-([A-Za-z]+)-data-download\.csv"
)


def biologic_key(name: str) -> str:
    """Normalise a proper name for matching: lower case, single spaces, and the four-letter
    suffix FDA gives biosimilars and newer biologics removed (``"adalimumab-atto"`` →
    ``"adalimumab"``)."""
    name = re.sub(r"\s+", " ", name.casefold().replace("–", "-")).strip()
    return re.sub(r"-[a-z]{4}$", "", name)


@dataclass(frozen=True, slots=True)
class PbProduct:
    """One product row of the Purple Book."""

    applicant: str
    bla_number: str
    proprietary_name: str
    proper_name: str
    bla_type: str  # "351(a)", "351(k) Biosimilar", "351(k) Interchangeable"
    strength: str
    dosage_form: str
    route: str
    marketing_status: str  # "Rx", "OTC", "Disc"...
    licensure: str  # "Licensed", "Revoked", "Voluntarily Revoked"
    approval_date: str | None
    ref_proper_name: str
    ref_proprietary_name: str
    product_number: str
    center: str  # CDER or CBER
    first_licensure: str | None
    exclusivity_expiry: str | None
    first_interchangeable_exclusivity_expiry: str | None
    ref_product_exclusivity_expiry: str | None
    orphan_exclusivity_expiry: str | None
    patent_list_provided: str = ""  # newer files only

    @property
    def application(self) -> str:
        return f"BLA{self.bla_number}"

    @property
    def is_biosimilar(self) -> bool:
        return self.bla_type.startswith("351(k)")

    @property
    def is_interchangeable(self) -> bool:
        return "interchangeable" in self.bla_type.casefold()

    @property
    def licensed(self) -> bool:
        return self.licensure.casefold() == "licensed"


@dataclass(frozen=True, slots=True)
class BiologicProtection:
    """What the Purple Book says protects one biologic.

    Attributes:
        drug: the name looked up.
        applications: the reference product's BLAs (351(a)).
        proprietary_names: their brand names.
        first_licensure: the date the 12-year exclusivity counts from.
        reference_exclusivity_expiry: the 12-year reference-product exclusivity: no
            biosimilar can be licensed before it. FDA lists this date for only a few products;
            when it is blank, it is estimated as first licensure + 12 years and
            ``reference_exclusivity_estimated`` is set.
        reference_exclusivity_estimated: whether the date above was calculated, not listed.
        orphan_exclusivity_expiry: the latest orphan exclusivity (for the orphan indication).
        protected_until: the later of the two.
        n_biosimilars: licensed biosimilar BLAs that name this reference product (or share the
            proper name), interchangeable ones included.
        n_interchangeable: of those, interchangeable.
        first_biosimilar_approval: the earliest biosimilar approval.
    """

    drug: str
    applications: tuple[str, ...]
    proprietary_names: tuple[str, ...]
    first_licensure: str | None
    reference_exclusivity_expiry: str | None
    reference_exclusivity_estimated: bool
    orphan_exclusivity_expiry: str | None
    protected_until: str | None
    n_biosimilars: int
    n_interchangeable: int
    first_biosimilar_approval: str | None
    biosimilars: tuple[PbProduct, ...] = ()

    @property
    def found(self) -> bool:
        return bool(self.applications) or self.n_biosimilars > 0


REFERENCE_EXCLUSIVITY_YEARS = 12
"""Biosimilars cannot be licensed until 12 years after the reference product's first
licensure (42 U.S.C. 262(k)(7))."""


def _add_years(iso: str, years: int) -> str:
    d = dt.date.fromisoformat(iso)
    try:
        return d.replace(year=d.year + years).isoformat()
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28).isoformat()


def _latest(dates: Sequence[str | None]) -> str | None:
    return max((d for d in dates if d), default=None)


class PurpleBook:
    """The Purple Book products, indexed by proper and proprietary name.

    Build one with :meth:`load` (download and cache) or :meth:`from_file` (a CSV you
    downloaded yourself from :data:`PURPLE_BOOK_DOWNLOADS`).
    """

    def __init__(self, products: Sequence[PbProduct], *, data_date: str | None = None) -> None:
        self._products = tuple(products)
        self.data_date = data_date
        """The month of the file (``YYYY-MM``), if known."""
        self._by_key: dict[str, list[PbProduct]] = {}
        for p in self._products:
            keys = {biologic_key(p.proper_name), biologic_key(p.proprietary_name)}
            if p.is_biosimilar and p.ref_proper_name not in ("", "N/A"):
                keys.add(biologic_key(p.ref_proper_name))
            for key in keys - {""}:
                self._by_key.setdefault(key, []).append(p)

    def __repr__(self) -> str:
        return f"PurpleBook({len(self._products)} products, data_date={self.data_date!r})"

    # ------------------------------------------------------------ construction

    @classmethod
    def load(
        cls,
        path: str | Path | None = None,
        *,
        max_age: timedelta | None = DEFAULT_MAX_AGE,
        refresh: bool = False,
        downloads_page: str = PURPLE_BOOK_DOWNLOADS,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> PurpleBook:
        """Download the newest monthly CSV (unless a copy younger than ``max_age`` exists) and
        parse it.

        Args:
            path: where the CSV is kept; default ``<cache dir>/fda/purplebook.csv``.
            max_age: re-download when the copy is older (``None`` = never).
            refresh: re-download now.
            user_agent: sent with the download (default: trialmap's).

        Raises:
            DownloadError: the download failed and there is no earlier copy.
        """
        target = Path(path) if path else default_data_dir() / "purplebook.csv"

        def download() -> bytes:
            with make_http(user_agent, transport) as http:
                url = latest_csv_url(http.get(downloads_page).text)
                return http.get(url).content

        fetch_file(target, download, max_age=max_age, refresh=refresh,
                   validate=_check_csv, what="Purple Book")  # fmt: skip
        return cls.from_file(target)

    @classmethod
    def from_file(cls, path: str | Path) -> PurpleBook:
        """Parse a Purple Book CSV ("Data download" on the Purple Book site)."""
        return cls.from_text(Path(path).read_bytes().decode("utf-8-sig", errors="replace"))

    @classmethod
    def from_text(cls, text: str) -> PurpleBook:
        rows = list(csv.reader(io.StringIO(text)))
        data_date = None
        if rows and rows[0]:
            m = re.search(r"([A-Za-z]+)\s+(\d{4})\s*$", rows[0][0])
            if m and (month := month_number(m[1])):
                data_date = f"{m[2]}-{month:02d}"
        products: list[PbProduct] = []
        seen: set[tuple[str, ...]] = set()
        header: list[str] | None = None
        for row in rows:
            cells = [c.strip() for c in row]
            if "BLA Number" in cells:
                header = cells
                continue
            if header is None or len(cells) < len(header):
                continue
            record = dict(zip(header, cells, strict=False))
            if not record.get("BLA Number", "").isdigit():
                continue
            # The changes section repeats rows of the full list, with an N/R/U flag in front.
            identity = tuple(cells[1:])
            if identity in seen:
                continue
            seen.add(identity)
            products.append(_product(record))
        if header is None:
            raise DownloadError("not a Purple Book CSV: no 'BLA Number' header row")
        return cls(products, data_date=data_date)

    # ------------------------------------------------------------ lookups

    def products(self, drug: str) -> list[PbProduct]:
        """Every product of the biologic: the reference product and its biosimilars. ``drug``
        is a proper name (``"adalimumab"``) or a brand (``"Humira"``)."""
        key = biologic_key(drug)
        direct = self._by_key.get(key, [])
        # A brand name: widen to its proper name, to pick up the biosimilars too.
        proper = {biologic_key(p.proper_name) for p in direct
                  if biologic_key(p.proprietary_name) == key and not p.is_biosimilar}  # fmt: skip
        out = list(direct)
        for k in proper - {key}:
            out.extend(p for p in self._by_key.get(k, []) if p not in out)
        return out

    def protection(self, drug: str) -> BiologicProtection:
        """Exclusivities and biosimilar competition for one biologic. See
        :class:`BiologicProtection`."""
        products = self.products(drug)
        refs = [p for p in products if not p.is_biosimilar]
        sims = [p for p in products if p.is_biosimilar and p.licensed]
        sim_blas = {p.bla_number for p in sims}
        interchangeable = {p.bla_number for p in sims if p.is_interchangeable}
        first = min(
            (d for p in refs for d in (p.first_licensure, p.approval_date) if d), default=None
        )
        ref_excl = _latest([p.ref_product_exclusivity_expiry for p in refs])
        estimated = ref_excl is None and first is not None
        if estimated and first:
            ref_excl = _add_years(first, REFERENCE_EXCLUSIVITY_YEARS)
        orphan = _latest([p.orphan_exclusivity_expiry for p in refs])
        return BiologicProtection(
            drug=drug,
            applications=tuple(sorted({p.application for p in refs})),
            proprietary_names=tuple(sorted({p.proprietary_name for p in refs})),
            first_licensure=first,
            reference_exclusivity_expiry=ref_excl,
            reference_exclusivity_estimated=estimated,
            orphan_exclusivity_expiry=orphan,
            protected_until=_latest([ref_excl, orphan]),
            n_biosimilars=len(sim_blas),
            n_interchangeable=len(interchangeable),
            first_biosimilar_approval=min(
                (p.approval_date for p in sims if p.approval_date), default=None
            ),
            biosimilars=tuple(sorted(sims, key=lambda p: (p.approval_date or "", p.bla_number))),
        )


# ---------------------------------------------------------------- parsing


def latest_csv_url(page: str) -> str:
    """The newest monthly CSV linked from the Purple Book downloads page."""
    found = {
        (int(m[1]), month, m[0]) for m in _CSV_LINK.finditer(page) if (month := month_number(m[2]))
    }
    if not found:
        raise DownloadError(
            f"no CSV link found on {PURPLE_BOOK_DOWNLOADS}; download the file by hand and use "
            "PurpleBook.from_file(path)"
        )
    return max(found)[2]


def _check_csv(content: bytes) -> None:
    if b"BLA Number" not in content[:20000]:
        raise DownloadError(
            "FDA did not send a Purple Book CSV. Download it from "
            f"{PURPLE_BOOK_DOWNLOADS} and use PurpleBook.from_file(path)."
        )


def _na(value: str) -> str:
    return "" if value.upper() == "N/A" else value


def _product(r: Mapping[str, str]) -> PbProduct:
    def date(col: str, *, past: bool = False) -> str | None:
        return parse_date(r.get(col, ""), past=past)

    return PbProduct(
        applicant=r.get("Applicant", ""),
        bla_number=r.get("BLA Number", ""),
        proprietary_name=r.get("Proprietary Name", ""),
        proper_name=r.get("Proper Name", ""),
        bla_type=r.get("License Type") or r.get("BLA Type", ""),
        strength=r.get("Strength", ""),
        dosage_form=r.get("Dosage Form", ""),
        route=r.get("Route of Administration", ""),
        marketing_status=r.get("Marketing Status", ""),
        licensure=r.get("Licensure", ""),
        approval_date=date("Approval Date", past=True),
        ref_proper_name=_na(r.get("Ref. Product Proper Name", "")),
        ref_proprietary_name=_na(r.get("Ref. Product Proprietary Name", "")),
        product_number=r.get("Product Number", ""),
        center=r.get("Center", ""),
        first_licensure=date("Date of First Licensure", past=True),
        exclusivity_expiry=date("Exclusivity Expiration Date"),
        first_interchangeable_exclusivity_expiry=date(
            "First Interchangeable Exclusivity Exp. Date"
        ),
        ref_product_exclusivity_expiry=date("Ref. Product Exclusivity Exp. Date"),
        orphan_exclusivity_expiry=date("Orphan Exclusivity Exp. Date"),
        patent_list_provided=r.get("Patent List Provided", ""),
    )
