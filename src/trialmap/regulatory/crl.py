# SPDX-License-Identifier: Apache-2.0
"""FDA Complete Response Letters: the letters FDA sends when it will not approve an NDA or BLA
as submitted, and why.

openFDA publishes them as one bulk file (a few hundred letters, about 1 MB zipped).
:meth:`CompleteResponseLetters.load` downloads it once, keeps it for 30 days and searches it
locally, like the Orange and Purple Books.

Example::

    from trialmap.regulatory import CompleteResponseLetters

    crl = CompleteResponseLetters.load()
    for letter in crl.for_drug("lebrikizumab"):
        letter.letter_date, letter.company, letter.applications, letter.deficiency_areas
    # ('2023-09-28', 'Eli Lilly and Company', ('BLA761306',), ('facility inspection', ...))

Coverage is incomplete: FDA has published letters mostly from 2020 on, plus letters for
applications approved later. "No letter found" does not mean a drug was never rejected.
Commercial and trade-secret details are redacted. Letters do not name the drug in a field of
their own, and often call it by its brand name or research code (``"Kisunla (LY3002813)"``),
so :meth:`~CompleteResponseLetters.for_drug` searches the letter's opening for every name you
give it, and matches the application numbers when you give them.
:class:`~trialmap.rwe.FdaCrlSource` adds the brand names and applications from the Orange and
Purple Books automatically. ``deficiency_areas`` comes from the letter's section
headings: a guide to what FDA objected to, not a full reading. The data is public domain
(U.S. FDA, via openFDA).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx

from ..exceptions import APIError, DownloadError
from ._files import DEFAULT_MAX_AGE, default_data_dir, fetch_file, make_http

__all__ = [
    "CRL_DOWNLOAD_INDEX",
    "CRL_PAGE",
    "CRL_URL",
    "DEFICIENCY_AREAS",
    "CompleteResponseLetters",
    "CrlLetter",
    "normalize_crl_application",
]

CRL_URL = "https://download.open.fda.gov/transparency/crl/transparency-crl-0001-of-0001.json.zip"
"""The bulk file, used when the openFDA download index cannot be read."""
CRL_DOWNLOAD_INDEX = "https://api.fda.gov/download.json"
CRL_PAGE = "https://open.fda.gov/crltable/"
"""Where a person can browse the letters and open each one as a PDF."""

DEFICIENCY_AREAS: tuple[str, ...] = (
    "product quality",
    "facility inspection",
    "clinical",
    "clinical pharmacology",
    "nonclinical",
    "device / human factors",
    "REMS",
)
"""What :attr:`CrlLetter.deficiency_areas` can contain."""

# Section heading (upper case, as FDA writes them) → area. Checked in order; one heading can
# name several areas ("PRODUCT QUALITY/FACILITY INSPECTIONS", "CLINICAL/CLINICAL
# PHARMACOLOGY"). Labeling, safety-update and proprietary-name sections are left out: almost
# every letter has them, as instructions for the resubmission.
_HEADING_AREAS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"PRODUCT QUALITY|CHEMISTRY,? MANUFACTURING|\bCMC\b|MICROBIOLOGY|"
                r"^DRUG (PRODUCT|SUBSTANCE)|^PROCESS$"), "product quality"),
    (re.compile(r"FACILIT"), "facility inspection"),
    (re.compile(r"(?<!NON)CLINICAL PHARMACOLOGY|BIOPHARMACEUTIC"), "clinical pharmacology"),
    (re.compile(r"(?<!NON)CLINICAL(?! PHARMACOLOGY)|STATISTIC|EFFICACY|^SAFETY$|"
                r"CONFIRMATORY EVIDENCE"), "clinical"),
    (re.compile(r"NONCLINICAL|PHARMACOLOGY/TOXICOLOGY|TOXICOLOGY"), "nonclinical"),
    (re.compile(r"HUMAN FACTORS|^DEVICE|USE-RELATED RISK"),
     "device / human factors"),
    (re.compile(r"RISK EVALUATION AND MITIGATION"), "REMS"),
)  # fmt: skip
_HEADING = re.compile(r"^[ \t]*(?:\d+\.\s*)?([A-Z][A-Z ,/&()\-]{3,80}?)[ \t]*:?[ \t]*$", re.M)
_OPENING_CHARS = 2500  # the letter's first part: addressee and "...for <drug> injection"


def normalize_crl_application(text: str) -> str | None:
    """``"BLA 761306/Original 1"`` → ``"BLA761306"``; ``"BL 125557"`` → ``"BLA125557"``;
    ``"NDA 213586/S-012"`` → ``"NDA213586"``. The same form as the Orange and Purple Book
    applications in trialmap. ``None`` when there is no NDA/BLA number."""
    m = re.search(r"\b(NDA|BLA|BL|ANDA)\s*0*(\d{3,7})", text.upper())
    if not m:
        return None
    kind = "BLA" if m[1] in ("BL", "BLA") else m[1]
    return f"{kind}{int(m[2]):06d}"


def deficiency_areas(text: str) -> tuple[str, ...]:
    """The areas named by a letter's section headings, in :data:`DEFICIENCY_AREAS` order."""
    found: set[str] = set()
    for heading in _HEADING.findall(text):
        for pattern, area in _HEADING_AREAS:
            if pattern.search(heading.strip()):
                found.add(area)
    return tuple(a for a in DEFICIENCY_AREAS if a in found)


def _iso_date(text: str | None) -> str | None:
    """``"09/28/2023"`` → ``"2023-09-28"``."""
    if not text:
        return None
    try:
        return dt.datetime.strptime(text.strip(), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class CrlLetter:
    """One Complete Response Letter.

    Attributes:
        letter_date: ``YYYY-MM-DD``.
        applications: the NDAs / BLAs it answers (``"BLA761306"``).
        company: the applicant, as written in the letter.
        letter_type: almost always ``"COMPLETE RESPONSE"``; a few are tentative approvals,
            refusals to file or rescissions.
        approval_status: openFDA's ``Approved`` (the application was approved later) or
            ``Unapproved``.
        deficiency_areas: see :func:`deficiency_areas`.
        center: the FDA division and office that wrote it.
        file_name: the PDF's name on openFDA (open it from :data:`CRL_PAGE`).
        text: the letter, as text (redacted, from a scan: expect OCR errors).
    """

    letter_date: str | None
    applications: tuple[str, ...]
    company: str
    letter_type: str
    approval_status: str
    deficiency_areas: tuple[str, ...]
    center: tuple[str, ...]
    file_name: str
    text: str = field(repr=False)

    @property
    def approved_later(self) -> bool:
        """Whether the application was approved after this letter."""
        return self.approval_status.casefold() == "approved"

    @property
    def opening(self) -> str:
        """The start of the letter, which names the drug it is about."""
        return self.text[:_OPENING_CHARS]

    def to_row(self, sep: str = "; ") -> dict[str, Any]:
        return {
            "letter_date": self.letter_date,
            "applications": sep.join(self.applications),
            "company": self.company,
            "letter_type": self.letter_type,
            "approval_status": self.approval_status,
            "deficiency_areas": sep.join(self.deficiency_areas),
            "file_name": self.file_name,
        }

    @classmethod
    def from_record(cls, r: Mapping[str, Any]) -> CrlLetter:
        apps = r.get("application_number") or []
        if isinstance(apps, str):  # the API returns some lists as their Python repr
            apps = re.findall(r"[A-Z]{2,4}\s*\d{3,7}[^,'\]]*", apps)
        normalized = (normalize_crl_application(a) for a in apps)
        text = str(r.get("text") or "")
        center = r.get("approver_center") or []
        return cls(
            letter_date=_iso_date(r.get("letter_date")),
            applications=tuple(dict.fromkeys(a for a in normalized if a)),
            company=str(r.get("company_name") or "").strip(),
            letter_type=str(r.get("letter_type") or "").strip(),
            approval_status=str(r.get("approval_status") or "").strip(),
            deficiency_areas=deficiency_areas(text),
            center=tuple(center) if isinstance(center, list) else (str(center),),
            file_name=str(r.get("file_name") or ""),
            text=text,
        )


def _name_pattern(name: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive; any run of spaces or line breaks between words; FDA's
    four-letter biologic suffix allowed (``"mirikizumab"`` finds ``"mirikizumab-mrkz"``)."""
    name = re.sub(r"-[a-z]{4}$", "", name.strip(), flags=re.I)  # "lebrikizumab-lbkz" too
    words = [re.escape(w) for w in name.split()]
    return re.compile(r"(?<![\w-])" + r"\s+".join(words) + r"(?:-[a-z]{4})?(?![\w-])", re.I)


class CompleteResponseLetters:
    """The published Complete Response Letters, searchable by drug, application or company.

    Build with :meth:`load` (download and cache), :meth:`from_file` or :meth:`from_records`.
    """

    def __init__(self, letters: Iterable[CrlLetter], *, data_date: str | None = None) -> None:
        self.letters: tuple[CrlLetter, ...] = tuple(
            sorted(letters, key=lambda x: (x.letter_date or "", x.file_name))
        )
        self.data_date = data_date
        self._by_app: dict[str, list[CrlLetter]] = {}
        for letter in self.letters:
            for app in letter.applications:
                self._by_app.setdefault(app, []).append(letter)

    def __len__(self) -> int:
        return len(self.letters)

    def __repr__(self) -> str:
        return f"CompleteResponseLetters({len(self)} letters, data {self.data_date})"

    # ------------------------------------------------------------ building

    @classmethod
    def load(
        cls,
        path: str | Path | None = None,
        *,
        max_age: timedelta | None = DEFAULT_MAX_AGE,
        refresh: bool = False,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> CompleteResponseLetters:
        """Download the bulk file (unless a copy younger than ``max_age`` exists) and read it.

        Args:
            path: where the zip is kept; default ``<cache dir>/fda/crl.json.zip``.
            max_age: re-download when the copy is older (``None`` = never).
            refresh: re-download now.
            user_agent: sent with the download (default: trialmap's).

        Raises:
            DownloadError: the download failed and there is no earlier copy.
        """
        target = Path(path) if path else default_data_dir() / "crl.json.zip"

        def download() -> bytes:
            with make_http(user_agent, transport) as http:
                return http.get(_bulk_url(http)).content

        fetch_file(target, download, max_age=max_age, refresh=refresh,
                   validate=_check_zip, what="Complete Response Letters file")  # fmt: skip
        return cls.from_file(target)

    @classmethod
    def from_file(cls, path: str | Path) -> CompleteResponseLetters:
        """Read the openFDA bulk file: the ``.json.zip`` as downloaded, or the ``.json``."""
        raw = Path(path).read_bytes()
        if raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                name = next(n for n in zf.namelist() if n.endswith(".json"))
                raw = zf.read(name)
        doc = json.loads(raw)
        meta = doc.get("meta") or {}
        return cls.from_records(doc.get("results") or [], data_date=meta.get("last_updated"))

    @classmethod
    def from_records(
        cls, records: Iterable[Mapping[str, Any]], *, data_date: str | None = None
    ) -> CompleteResponseLetters:
        """From openFDA records (the bulk file's ``results``, or API ``results``)."""
        return cls((CrlLetter.from_record(r) for r in records), data_date=data_date)

    # ------------------------------------------------------------ searching

    def for_application(self, application: str) -> list[CrlLetter]:
        """Letters for one NDA / BLA (``"BLA761306"``, ``"BLA 761306"``, ``"NDA 213586"``)."""
        app = normalize_crl_application(application)
        return list(self._by_app.get(app, [])) if app else []

    def for_drug(
        self,
        drug: str,
        *,
        applications: Sequence[str] = (),
        names: Sequence[str] = (),
        anywhere: bool = False,
    ) -> list[CrlLetter]:
        """Letters about a drug, oldest first.

        A letter is about the drug when it answers one of ``applications`` (from
        :meth:`OrangeBook.protection` or :meth:`PurpleBook.protection`), or names the drug (or
        one of ``names``, such as a brand name or research code) in its opening, where FDA
        states what the application is for. With ``anywhere=True`` a mention anywhere in the
        letter counts; that also finds letters that only cite the drug, e.g. as a comparator.
        """
        apps = {a for a in (normalize_crl_application(x) for x in applications) if a}
        patterns = [_name_pattern(n) for n in (drug, *names) if n.strip()]
        out = []
        for letter in self.letters:
            if apps & set(letter.applications):
                out.append(letter)
                continue
            text = letter.text if anywhere else letter.opening
            if any(p.search(text) for p in patterns):
                out.append(letter)
        return out

    def for_company(self, company: str) -> list[CrlLetter]:
        """Letters to a company, matched as :class:`~trialmap.Company` matches sponsors
        (whole words, legal form ignored: ``"Eli Lilly"`` finds ``"Eli Lilly and Company"``)."""
        from ..companies import Company  # here, not at import time: companies needs the client

        c = Company.parse(company)
        return [x for x in self.letters if c.matches(x.company)]


def _bulk_url(http: Any) -> str:
    """The bulk file's current URL, from openFDA's download index (fixed URL as fallback)."""
    try:
        index = http.get(CRL_DOWNLOAD_INDEX).json()
        parts = index["results"]["transparency"]["crl"]["partitions"]
        return str(parts[0]["file"])
    except (httpx.HTTPError, APIError, KeyError, IndexError, TypeError, ValueError):
        return CRL_URL


def _check_zip(content: bytes) -> None:
    if content[:2] != b"PK":
        raise DownloadError("the Complete Response Letters download is not a zip file")
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        if not any(n.endswith(".json") for n in zf.namelist()):
            raise DownloadError("the Complete Response Letters zip has no JSON file")
