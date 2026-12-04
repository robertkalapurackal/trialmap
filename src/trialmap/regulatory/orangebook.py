# SPDX-License-Identifier: Apache-2.0
"""The FDA Orange Book: small-molecule drug products, their listed patents and exclusivities.

FDA publishes the data files monthly as one zip of three ``~``-separated text files
(``products.txt``, ``patent.txt``, ``exclusivity.txt``), joined on application type, number and
product number. :meth:`OrangeBook.load` downloads the zip once and keeps it for 30 days.

Example::

    from trialmap.regulatory import OrangeBook

    ob = OrangeBook.load()
    p = ob.protection("upadacitinib")
    p.substance_patent_expiry   # '2031-01-15'
    p.protected_until           # latest listed patent or exclusivity
    ob.patents("NDA211675")     # every listed patent of RINVOQ

What the dates mean, and don't: only patents a company chooses to list are here (process
patents never are), and litigation or settlements can move generic entry earlier or later.
The data is public domain (U.S. FDA).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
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
    parse_long_date,
)

__all__ = [
    "EXCLUSIVITY_KINDS",
    "ORANGE_BOOK_PAGE",
    "ORANGE_BOOK_URL",
    "DrugProtection",
    "ObExclusivity",
    "ObPatent",
    "ObProduct",
    "OrangeBook",
    "ingredient_key",
    "normalize_application",
]

ORANGE_BOOK_URL = "https://www.fda.gov/media/76860/download"
ORANGE_BOOK_PAGE = "https://www.fda.gov/drugs/drug-approvals-and-databases/orange-book-data-files"
_FILES = ("products.txt", "patent.txt", "exclusivity.txt")

# Salt and hydrate words FDA appends to the active moiety
# ("METHOTREXATE SODIUM", "IMATINIB MESYLATE"). Stripped from both sides before matching,
# so "methotrexate" finds "METHOTREXATE SODIUM". Chosen from the words that end ingredient
# names most often in the Orange Book itself.
_SALTS = frozenset({
    "hydrochloride", "hcl", "dihydrochloride", "hydrobromide", "sodium", "disodium", "trisodium",
    "potassium", "dipotassium", "calcium", "magnesium", "zinc", "sulfate", "mesylate",
    "dimesylate", "maleate", "citrate", "chloride", "bromide", "iodide", "fumarate",
    "hemifumarate", "tartrate", "bitartrate", "succinate", "tosylate", "lactate", "meglumine",
    "dimeglumine", "besylate", "carbonate", "pamoate", "tromethamine", "gluconate", "phosphate",
    "diphosphate", "nitrate", "malate", "oxalate", "acetate", "monohydrate", "dihydrate",
    "trihydrate", "hemihydrate", "sesquihydrate", "anhydrous",
})  # fmt: skip

_GENERIC_EXCLUSIVITY = frozenset({"PC", "CGT"})  # held by a generic (ANDA), 180 days

EXCLUSIVITY_KINDS: Mapping[str, str] = {
    "NCE": "new chemical entity (5 years)",
    "ODE": "orphan drug (7 years, for the orphan indication)",
    "NP": "new product (3 years)",
    "NPP": "new patient population (3 years)",
    "I": "new indication (3 years, for that indication)",
    "D": "new dosing schedule (3 years)",
    "NS": "new strength (3 years)",
    "M": "miscellaneous (3 years)",
    "PED": "pediatric (6 months added)",
    "GAIN": "qualified infectious disease product (5 years added)",
    "PC": "first generic: patent challenge (180 days)",
    "CGT": "competitive generic therapy (180 days)",
}


def ingredient_key(name: str) -> str:
    """Normalise an ingredient or drug name for matching: lower case, punctuation removed,
    trailing salt and hydrate words dropped (``"Imatinib Mesylate"`` → ``"imatinib"``)."""
    words = re.sub(r"[^\w\s-]", " ", name.casefold()).split()
    while len(words) > 1 and words[-1] in _SALTS:
        words.pop()
    return " ".join(words)


def _application(appl_type: str, appl_no: str) -> str:
    """``("N", "021436")`` → ``"NDA021436"``, the form openFDA uses."""
    return ("NDA" if appl_type == "N" else "ANDA") + appl_no


def normalize_application(application: str) -> str:
    """Accept ``"NDA021436"``, ``"N021436"``, ``"021436"`` or ``"21436"``; numbers alone are
    taken to be NDAs. Returns ``"NDA021436"``."""
    m = re.fullmatch(r"\s*(ANDA|NDA|A|N)?\s*0*(\d+)\s*", application.upper())
    if not m:
        raise ValueError(f"not an NDA/ANDA number: {application!r}")
    kind = "ANDA" if m[1] in ("ANDA", "A") else "NDA"
    return f"{kind}{int(m[2]):06d}"


@dataclass(frozen=True, slots=True)
class ObProduct:
    """One row of ``products.txt``: a product (strength and form) of an application."""

    ingredient: str
    trade_name: str
    applicant: str
    applicant_full_name: str
    application: str  # "NDA211675" / "ANDA218866"
    product_no: str
    dosage_form_route: str
    strength: str
    approval_date: str | None  # None for "Approved Prior to Jan 1, 1982"
    te_code: str
    reference_listed_drug: bool
    reference_standard: bool
    marketing: str  # "RX", "OTC" or "DISCN" (discontinued)

    @property
    def is_generic(self) -> bool:
        return self.application.startswith("ANDA")

    @property
    def marketed(self) -> bool:
        return self.marketing in ("RX", "OTC")

    @property
    def ingredients(self) -> tuple[str, ...]:
        """The ingredient keys (see :func:`ingredient_key`); more than one = combination."""
        return tuple(ingredient_key(c) for c in self.ingredient.split(";") if c.strip())


@dataclass(frozen=True, slots=True)
class ObPatent:
    """One row of ``patent.txt``.

    FDA lists a pediatric extension as a second row, ``"8039451*PED"``, six months later and
    with the flags blank; here that row has ``patent_no="8039451"`` and
    ``pediatric_extension=True``.
    """

    application: str
    product_no: str
    patent_no: str
    expires: str | None
    drug_substance: bool  # claims the active ingredient: the strongest kind
    drug_product: bool  # claims the formulation
    use_code: str  # "U-1932": claims a method of use (see FDA's use-code list)
    delisted: bool  # the company asked to delist it
    submitted: str | None
    pediatric_extension: bool = False


@dataclass(frozen=True, slots=True)
class ObExclusivity:
    """One row of ``exclusivity.txt``."""

    application: str
    product_no: str
    code: str  # "NCE", "ODE-481", "I-919", "PC"...
    expires: str | None

    @property
    def kind(self) -> str:
        """``"ODE-481"`` → ``"ODE"``."""
        return self.code.split("-")[0].rstrip("*")

    @property
    def description(self) -> str:
        return EXCLUSIVITY_KINDS.get(self.kind, "other")

    @property
    def held_by_generic(self) -> bool:
        """The 180-day exclusivities that reward a first generic, not the brand."""
        return self.kind in _GENERIC_EXCLUSIVITY


@dataclass(frozen=True, slots=True)
class DrugProtection:
    """What the Orange Book lists as protecting one drug from generics.

    Dates are ISO strings, ``None`` when nothing applies.

    Attributes:
        drug: the name looked up.
        applications: the brand NDAs that matched.
        trade_names: their brand names.
        n_patents: distinct listed patents across those NDAs (delisted ones excluded).
        substance_patent_expiry: the latest drug-substance patent expiry, pediatric extension
            included. Usually the patent that keeps generics out.
        last_patent_expiry: the latest expiry of any listed patent: substance, product
            (formulation) or method of use.
        last_exclusivity_expiry: the latest brand exclusivity (NCE, orphan, new indication...).
        active_exclusivities: unexpired brand exclusivities, ``"ODE-481 (2031-04-26)"``.
        protected_until: the latest of every patent and exclusivity above: the date after
            which nothing listed blocks a generic. Generics can come earlier (a method-of-use
            patent can be avoided by leaving that use off the label; patents can be challenged
            or settled) or later (unlisted patents, litigation).
        n_generic_applications: ANDAs for the same ingredient, approved at any time.
        generics_marketed: whether any of those is on the market now.
        first_generic_approval: the earliest ANDA approval.
        generic_exclusivity_until: the latest 180-day first-generic exclusivity (PC/CGT).
    """

    drug: str
    applications: tuple[str, ...]
    trade_names: tuple[str, ...]
    n_patents: int
    substance_patent_expiry: str | None
    last_patent_expiry: str | None
    last_exclusivity_expiry: str | None
    active_exclusivities: tuple[str, ...]
    protected_until: str | None
    n_generic_applications: int
    generics_marketed: bool
    first_generic_approval: str | None
    generic_exclusivity_until: str | None
    patents: tuple[ObPatent, ...] = ()
    exclusivities: tuple[ObExclusivity, ...] = ()

    @property
    def found(self) -> bool:
        return bool(self.applications) or self.n_generic_applications > 0


def _latest(dates: Iterable[str | None]) -> str | None:
    return max((d for d in dates if d), default=None)


class OrangeBook:
    """The Orange Book data files, indexed by ingredient and application.

    Build one with :meth:`load` (download and cache) or :meth:`from_file` (a zip or folder you
    downloaded yourself from :data:`ORANGE_BOOK_PAGE`).
    """

    def __init__(
        self,
        products: Sequence[ObProduct],
        patents: Sequence[ObPatent],
        exclusivities: Sequence[ObExclusivity],
        *,
        data_date: str | None = None,
    ) -> None:
        self._products = tuple(products)
        self._patents = tuple(patents)
        self._exclusivities = tuple(exclusivities)
        self.data_date = data_date
        """When FDA produced the files (``YYYY-MM-DD``), if known."""
        by_ingredient: dict[str, list[ObProduct]] = defaultdict(list)
        by_trade: dict[str, set[str]] = defaultdict(set)
        for p in self._products:
            for key in p.ingredients:
                by_ingredient[key].append(p)
            by_trade[ingredient_key(p.trade_name)].update(p.ingredients)
        self._by_ingredient = dict(by_ingredient)
        self._by_trade = dict(by_trade)
        self._patents_by_app: dict[str, list[ObPatent]] = defaultdict(list)
        for pa in self._patents:
            self._patents_by_app[pa.application].append(pa)
        self._excl_by_app: dict[str, list[ObExclusivity]] = defaultdict(list)
        for ex in self._exclusivities:
            self._excl_by_app[ex.application].append(ex)

    def __repr__(self) -> str:
        return (
            f"OrangeBook({len(self._products)} products, {len(self._patents)} patents, "
            f"{len(self._exclusivities)} exclusivities, data_date={self.data_date!r})"
        )

    # ------------------------------------------------------------ construction

    @classmethod
    def load(
        cls,
        path: str | Path | None = None,
        *,
        max_age: timedelta | None = DEFAULT_MAX_AGE,
        refresh: bool = False,
        url: str = ORANGE_BOOK_URL,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> OrangeBook:
        """Download the data files (unless a copy younger than ``max_age`` exists) and parse
        them.

        Args:
            path: where the zip is kept; default ``<cache dir>/fda/orangebook.zip``.
            max_age: re-download when the copy is older (``None`` = never).
            refresh: re-download now.
            user_agent: sent with the download (default: trialmap's).

        Raises:
            DownloadError: the download failed and there is no earlier copy.
        """
        target = Path(path) if path else default_data_dir() / "orangebook.zip"

        def download() -> bytes:
            with make_http(user_agent, transport) as http:
                return http.get(url).content

        fetch_file(target, download, max_age=max_age, refresh=refresh,
                   validate=_check_zip, what="Orange Book")  # fmt: skip
        return cls.from_file(target)

    @classmethod
    def from_file(cls, path: str | Path) -> OrangeBook:
        """Parse the data files from the FDA zip, or from a folder holding the three ``.txt``
        files."""
        path = Path(path)
        texts: dict[str, str] = {}
        data_date: str | None = None
        if path.is_dir():
            for name in _FILES:
                texts[name] = _decode((path / name).read_bytes())
            data_date = dt.date.fromtimestamp((path / _FILES[0]).stat().st_mtime).isoformat()
        else:
            try:
                with zipfile.ZipFile(path) as zf:
                    members = {Path(n).name.casefold(): n for n in zf.namelist()}
                    for name in _FILES:
                        if name not in members:
                            raise DownloadError(f"{path}: no {name} in the Orange Book zip")
                        texts[name] = _decode(zf.read(members[name]))
                    y, m, d, *_ = zf.getinfo(members[_FILES[0]]).date_time
                    data_date = dt.date(y, m, d).isoformat()
            except zipfile.BadZipFile as exc:
                raise DownloadError(f"{path} is not a zip file") from exc
        return cls.from_texts(
            texts["products.txt"], texts["patent.txt"], texts["exclusivity.txt"],
            data_date=data_date,
        )  # fmt: skip

    @classmethod
    def from_texts(
        cls, products: str, patents: str, exclusivities: str, *, data_date: str | None = None
    ) -> OrangeBook:
        """Parse the contents of the three files."""
        return cls(
            [_product(r) for r in _rows(products)],
            [_patent(r) for r in _rows(patents)],
            [_exclusivity(r) for r in _rows(exclusivities)],
            data_date=data_date,
        )

    # ------------------------------------------------------------ lookups

    def _keys_for(self, drug: str) -> set[str]:
        key = ingredient_key(drug)
        if key in self._by_ingredient:
            return {key}
        return set(self._by_trade.get(key, ()))  # a brand name: its ingredients

    def products(self, drug: str, *, include_combinations: bool = False) -> list[ObProduct]:
        """Products whose active ingredient is ``drug`` (an INN, with or without a salt, or a
        brand name). Combination products are left out unless ``include_combinations``."""
        keys = self._keys_for(drug)
        seen: set[int] = set()
        out: list[ObProduct] = []
        for key in sorted(keys):
            for p in self._by_ingredient.get(key, ()):
                if id(p) in seen:
                    continue
                if not include_combinations and len(p.ingredients) > 1:
                    continue
                seen.add(id(p))
                out.append(p)
        return out

    def patents(self, application: str) -> list[ObPatent]:
        """Listed patents of one application (``"NDA211675"``, ``"211675"``...)."""
        return list(self._patents_by_app.get(normalize_application(application), ()))

    def exclusivities(self, application: str) -> list[ObExclusivity]:
        """Exclusivities of one application."""
        return list(self._excl_by_app.get(normalize_application(application), ()))

    def protection(
        self, drug: str, *, include_combinations: bool = False, today: dt.date | None = None
    ) -> DrugProtection:
        """Patents, exclusivities and generic competition for one drug. See
        :class:`DrugProtection` for what each date means."""
        today_iso = (today or dt.date.today()).isoformat()
        products = self.products(drug, include_combinations=include_combinations)
        brands = [p for p in products if not p.is_generic]
        generics = [p for p in products if p.is_generic]
        apps = sorted({p.application for p in brands})

        patents = [pa for a in apps for pa in self._patents_by_app.get(a, ()) if not pa.delisted]
        by_number: dict[str, list[ObPatent]] = defaultdict(list)
        for pa in patents:
            by_number[pa.patent_no].append(pa)
        substance = [
            _latest(r.expires for r in rows)  # pediatric extension included
            for rows in by_number.values()
            if any(r.drug_substance for r in rows)
        ]
        brand_excl = [ex for a in apps for ex in self._excl_by_app.get(a, ())
                      if not ex.held_by_generic]  # fmt: skip
        generic_apps = sorted({p.application for p in generics})
        generic_excl = [ex for a in generic_apps for ex in self._excl_by_app.get(a, ())
                        if ex.held_by_generic]  # fmt: skip

        last_patent = _latest(pa.expires for pa in patents)
        last_excl = _latest(ex.expires for ex in brand_excl)
        active = sorted(
            {f"{ex.code} ({ex.expires})" for ex in brand_excl
             if ex.expires and ex.expires >= today_iso},
            key=lambda s: (s.split("(")[1], s),
        )  # fmt: skip
        return DrugProtection(
            drug=drug,
            applications=tuple(apps),
            trade_names=tuple(sorted({p.trade_name for p in brands})),
            n_patents=len(by_number),
            substance_patent_expiry=_latest(substance),
            last_patent_expiry=last_patent,
            last_exclusivity_expiry=last_excl,
            active_exclusivities=tuple(active),
            protected_until=_latest([last_patent, last_excl]),
            n_generic_applications=len(generic_apps),
            generics_marketed=any(p.marketed for p in generics),
            first_generic_approval=min(
                (p.approval_date for p in generics if p.approval_date), default=None
            ),
            generic_exclusivity_until=_latest(ex.expires for ex in generic_excl),
            patents=tuple(sorted(patents, key=lambda p: (p.expires or "", p.patent_no))),
            exclusivities=tuple(
                sorted(brand_excl + generic_excl, key=lambda e: (e.expires or "", e.code))
            ),
        )


# ---------------------------------------------------------------- parsing


def _check_zip(content: bytes) -> None:
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise DownloadError(
            "FDA did not send the Orange Book zip (got a web page instead). Download the "
            f"data files from {ORANGE_BOOK_PAGE} and use OrangeBook.from_file(path)."
        )


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # older files were Windows-1252
        return raw.decode("cp1252")


def _rows(text: str) -> list[dict[str, str]]:
    reader = csv.reader(io.StringIO(text), delimiter="~", quoting=csv.QUOTE_NONE)
    header = next(reader, None)
    if not header:
        return []
    names = [h.strip() for h in header]
    return [dict(zip(names, (c.strip() for c in row), strict=False))
            for row in reader if any(c.strip() for c in row)]  # fmt: skip


def _flag(value: str) -> bool:
    return value.strip().upper() in ("Y", "YES")


def _product(r: Mapping[str, str]) -> ObProduct:
    return ObProduct(
        ingredient=r.get("Ingredient", ""),
        trade_name=r.get("Trade_Name", ""),
        applicant=r.get("Applicant", ""),
        applicant_full_name=r.get("Applicant_Full_Name", ""),
        application=_application(r.get("Appl_Type", ""), r.get("Appl_No", "")),
        product_no=r.get("Product_No", ""),
        dosage_form_route=r.get("DF;Route", ""),
        strength=r.get("Strength", ""),
        approval_date=parse_long_date(r.get("Approval_Date", "")),
        te_code=r.get("TE_Code", ""),
        reference_listed_drug=_flag(r.get("RLD", "")),
        reference_standard=_flag(r.get("RS", "")),
        marketing=r.get("Type", "").upper(),
    )


def _patent(r: Mapping[str, str]) -> ObPatent:
    number = r.get("Patent_No", "")
    pediatric = number.upper().endswith("*PED")
    return ObPatent(
        application=_application(r.get("Appl_Type", ""), r.get("Appl_No", "")),
        product_no=r.get("Product_No", ""),
        patent_no=number[:-4] if pediatric else number,
        expires=parse_long_date(r.get("Patent_Expire_Date_Text", "")),
        drug_substance=_flag(r.get("Drug_Substance_Flag", "")),
        drug_product=_flag(r.get("Drug_Product_Flag", "")),
        use_code=r.get("Patent_Use_Code", ""),
        delisted=_flag(r.get("Delist_Flag", "")),
        submitted=parse_long_date(r.get("Submission_Date", "")),
        pediatric_extension=pediatric,
    )


def _exclusivity(r: Mapping[str, str]) -> ObExclusivity:
    return ObExclusivity(
        application=_application(r.get("Appl_Type", ""), r.get("Appl_No", "")),
        product_no=r.get("Product_No", ""),
        code=r.get("Exclusivity_Code", ""),
        expires=parse_long_date(r.get("Exclusivity_Date", "")),
    )
