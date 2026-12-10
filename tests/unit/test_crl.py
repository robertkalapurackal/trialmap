"""FDA Complete Response Letters: parsing, searching and the evidence source.

The records follow the openFDA bulk file (December 2026): the same fields and formats, with
the letter texts cut down to their opening and section headings.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.conftest import Recorder
from trialmap import cli
from trialmap.exceptions import DownloadError
from trialmap.regulatory import (
    CompleteResponseLetters,
    CrlLetter,
    normalize_crl_application,
)
from trialmap.regulatory.crl import CRL_DOWNLOAD_INDEX, CRL_URL, deficiency_areas
from trialmap.rwe import FdaCrlSource

LEBRIKIZUMAB = """\
U.S. FOOD & DRUG
ADMINISTRATION
BLA 761306
COMPLETE RESPONSE
Eli Lilly and Company
Please refer to your biologics license application (BLA) dated and received September
28, 2022, and your amendments, submitted under section 351(a) of the Public Health
Service Act for lebrikizumab injection.
We have completed our review of this application and have determined that we cannot
approve this application in its present form.
PRODUCT QUALITY
(1) As part of the facility evaluation of (b) (4) drug substance manufacturing facility...
SAFETY UPDATE
When you resubmit, include a safety update.
PRESCRIBING INFORMATION
"""

DONANEMAB = """\
BLA 761248
COMPLETE RESPONSE
Eli Lilly and Company
Please refer to your biologics license application (BLA) submitted under section 351(a)
of the Public Health Service Act for Kisunla (LY3002813) injection.
PRODUCT QUALITY/FACILITY INSPECTIONS
...
CLINICAL/CLINICAL PHARMACOLOGY
The number of patients with at least 12 months of exposure is too small...
"""

SOTAGLIFLOZIN = """\
NDA 210934
COMPLETE RESPONSE
Lexicon Pharmaceuticals, Inc.
Please refer to your new drug application (NDA) submitted under section 505(b) of the
Federal Food, Drug, and Cosmetic Act for Zynquista (sotagliflozin) tablets.
CLINICAL
The benefit does not outweigh the risk of diabetic ketoacidosis...
RISK EVALUATION AND MITIGATION STRATEGY REQUIREMENTS
"""

COMPARATOR = (
    "NDA 999001\nCOMPLETE RESPONSE\nExample Pharma Inc.\nPlease refer to your new drug "
    "application for examplinib tablets.\n" + "x" * 3000 + "\nCLINICAL\nUnlike dupilumab, "
    "the effect size was not established.\nNONCLINICAL\n"
)


def _rec(**kw: Any) -> dict[str, Any]:
    base = {
        "letter_date": "01/01/2024",
        "approver_title": "Director",
        "file_name": "x.pdf",
        "letter_year": "2024",
        "approval_status": "Unapproved",
        "approver_name": "A Reviewer",
        "approver_center": ["Office of New Drugs"],
        "company_rep": "A Person",
        "company_address": "Somewhere",
        "company_name": "Example",
        "text": "",
        "application_number": [],
        "letter_type": "COMPLETE RESPONSE",
    }
    return {**base, **kw}


RECORDS = [
    _rec(letter_date="09/28/2023", company_name="Eli Lilly and Company",
         application_number=["BLA 761306"], approval_status="Approved", text=LEBRIKIZUMAB,
         file_name="761306_2024_Orig1s000OtherActionLtrs.pdf"),
    _rec(letter_date="01/18/2023", company_name="Eli Lilly and Company",
         application_number=["BLA 761248/Original 1"], approval_status="Approved",
         text=DONANEMAB),
    _rec(letter_date="12/20/2024", company_name="Lexicon Pharmaceuticals, Inc.",
         application_number=["NDA 210934"], text=SOTAGLIFLOZIN),
    _rec(letter_date="05/02/2022", company_name="Example Pharma Inc.",
         application_number="['NDA 999001/S-012']", text=COMPARATOR),
    _rec(letter_date="06/01/2021", company_name="Old Biologics Ltd",
         application_number=["BL 125557"], text="BL 125557\nfor oldmab injection\n"),
]  # fmt: skip


@pytest.fixture
def crl() -> CompleteResponseLetters:
    return CompleteResponseLetters.from_records(RECORDS, data_date="2026-12-07")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("BLA 761306", "BLA761306"),
        ("BLA 761248/Original 1", "BLA761248"),
        ("BL 125557", "BLA125557"),
        ("NDA 213586/S-012", "NDA213586"),
        ("nda 21436", "NDA021436"),
        ("Original 1", None),
    ],
)
def test_normalize_crl_application(text: str, expected: str | None) -> None:
    assert normalize_crl_application(text) == expected


def test_deficiency_areas_from_headings() -> None:
    assert deficiency_areas(LEBRIKIZUMAB) == ("product quality",)  # safety update is boilerplate
    assert deficiency_areas(DONANEMAB) == (
        "product quality", "facility inspection", "clinical", "clinical pharmacology",
    )  # fmt: skip
    assert deficiency_areas(SOTAGLIFLOZIN) == ("clinical", "REMS")
    assert deficiency_areas(COMPARATOR) == ("clinical", "nonclinical")
    assert deficiency_areas("Labeling\nwhatever") == ()


def test_letters_parse(crl: CompleteResponseLetters) -> None:
    assert len(crl) == 5
    assert [x.letter_date for x in crl.letters] == sorted(x.letter_date or "" for x in crl.letters)
    leb = crl.for_application("BLA 761306")[0]
    assert leb.letter_date == "2023-09-28"
    assert leb.applications == ("BLA761306",)
    assert leb.approved_later
    assert leb.to_row()["deficiency_areas"] == "product quality"
    # application numbers sent as a Python list's repr are read too
    assert crl.for_application("NDA999001")[0].company == "Example Pharma Inc."
    assert crl.for_application("BLA125557")[0].applications == ("BLA125557",)
    assert crl.for_application("not a number") == []


def test_for_drug_by_name_application_and_brand(crl: CompleteResponseLetters) -> None:
    assert [x.applications for x in crl.for_drug("lebrikizumab")] == [("BLA761306",)]
    assert [x.applications for x in crl.for_drug("Lebrikizumab-lbkz")] == [("BLA761306",)]
    assert crl.for_drug("donanemab") == []  # the letter says "Kisunla (LY3002813)"
    assert len(crl.for_drug("donanemab", names=["LY3002813"])) == 1
    assert len(crl.for_drug("donanemab", names=["Kisunla"])) == 1
    assert len(crl.for_drug("donanemab", applications=["BLA761248"])) == 1
    assert len(crl.for_drug("sotagliflozin")) == 1


def test_for_drug_ignores_later_mentions_unless_asked(crl: CompleteResponseLetters) -> None:
    assert crl.for_drug("dupilumab") == []
    assert len(crl.for_drug("dupilumab", anywhere=True)) == 1


def test_biologic_suffix_in_letter_matches() -> None:
    text = "BLA 761279\nfor Omvoh (mirikizumab-mrkz) injection\nPRODUCT QUALITY\n"
    crl = CompleteResponseLetters.from_records([_rec(text=text, application_number=["BLA 761279"])])
    assert len(crl.for_drug("mirikizumab")) == 1
    assert crl.for_drug("mirikizumab-mrkzx") == []


def test_for_company(crl: CompleteResponseLetters) -> None:
    assert len(crl.for_company("Eli Lilly")) == 2
    assert len(crl.for_company("Lexicon Pharmaceuticals")) == 1
    assert crl.for_company("Lilly Research Labs") == []


def _zip(records: list[dict[str, Any]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        doc = {"meta": {"last_updated": "2026-12-07"}, "results": records}
        zf.writestr("transparency-crl-0001-of-0001.json", json.dumps(doc))
    return buf.getvalue()


def test_load_uses_download_index_and_caches(tmp_path: Path) -> None:
    body = _zip(RECORDS)
    url = "https://download.open.fda.gov/transparency/crl/new-name.json.zip"
    index = {"results": {"transparency": {"crl": {"partitions": [{"file": url}]}}}}

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == CRL_DOWNLOAD_INDEX:
            return httpx.Response(200, json=index)
        assert str(req.url) == url
        return httpx.Response(200, content=body)

    rec = Recorder(handler)
    target = tmp_path / "crl.json.zip"
    crl = CompleteResponseLetters.load(target, transport=rec.transport)
    assert len(crl) == 5
    assert crl.data_date == "2026-12-07"
    CompleteResponseLetters.load(target, transport=rec.transport)
    assert len(rec.requests) == 2  # index + file, then the fresh copy is reused


def test_load_falls_back_to_fixed_url(tmp_path: Path) -> None:
    body = _zip(RECORDS[:1])

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == CRL_DOWNLOAD_INDEX:
            return httpx.Response(200, json={"results": {}})
        assert str(req.url) == CRL_URL
        return httpx.Response(200, content=body)

    crl = CompleteResponseLetters.load(tmp_path / "c.zip", transport=Recorder(handler).transport)
    assert len(crl) == 1


def test_load_rejects_html(tmp_path: Path) -> None:
    rec = Recorder(lambda req: httpx.Response(200, text="<html>apology</html>"))
    with pytest.raises(DownloadError, match="not a zip"):
        CompleteResponseLetters.load(tmp_path / "c.zip", transport=rec.transport)


def test_from_file_reads_plain_json(tmp_path: Path) -> None:
    path = tmp_path / "crl.json"
    path.write_text(json.dumps({"meta": {}, "results": RECORDS}))
    assert len(CompleteResponseLetters.from_file(path)) == 5


@dataclass
class _Protection:
    applications: tuple[str, ...] = ()
    trade_names: tuple[str, ...] = ()
    proprietary_names: tuple[str, ...] = ()


class _Book:
    def __init__(self, found: dict[str, _Protection]) -> None:
        self.found = found

    def protection(self, drug: str) -> _Protection:
        return self.found.get(drug, _Protection())


def test_source_uses_book_applications_and_brands(crl: CompleteResponseLetters) -> None:
    purple = _Book({"donanemab": _Protection(applications=("BLA761248",),
                                             proprietary_names=("KISUNLA",))})  # fmt: skip
    src = FdaCrlSource(letters=crl, orange_book=_Book({}), purple_book=purple,  # type: ignore[arg-type]
                       today=dt.date(2026, 12, 9))  # fmt: skip
    e = src.fetch("donanemab")
    assert e.metrics == {
        "n_letters": 1,
        "first_letter": "2023-01-18",
        "latest_letter": "2023-01-18",
        "approved_after_latest": True,
        "deficiency_areas": "product quality; facility inspection; clinical; clinical pharmacology",
        "applications": "BLA761248",
        "companies": "Eli Lilly and Company",
    }
    assert e.items[0]["kind"] == "complete_response_letter"
    assert e.data_updated == "2026-12-07"
    assert e.retrieved == "2026-12-09"
    none = src.fetch("dupilumab")
    assert none.metrics["n_letters"] == 0
    assert none.metrics["approved_after_latest"] is None


def test_source_without_books_uses_extra_names(crl: CompleteResponseLetters) -> None:
    src = FdaCrlSource(letters=crl, use_books=False, names={"Donanemab": ["LY3002813"]})
    assert src.fetch("donanemab").metrics["n_letters"] == 1
    assert src.fetch("sotagliflozin").metrics["deficiency_areas"] == "clinical; REMS"


def test_cli_crl(
    crl: CompleteResponseLetters,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(CompleteResponseLetters, "load", classmethod(lambda cls, **kw: crl))
    monkeypatch.setattr(FdaCrlSource, "_books", lambda self: (_Book({}), _Book({})))
    assert cli.main(["crl", "sotagliflozin", "donanemab:LY3002813", "examplinib",
                     "--company", "Eli Lilly"]) == 0  # fmt: skip
    out = capsys.readouterr().out
    assert "sotagliflozin: 1 letter(s)" in out
    assert "not approved since; areas: clinical; REMS" in out
    assert "donanemab: 1 letter(s)" in out
    assert "Eli Lilly: 2 letter(s)" in out
    assert "no letter found does not mean never rejected" in out
    assert cli.main(["crl", "sotagliflozin", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["drugs"][0]["metrics"]["n_letters"] == 1


def test_cli_crl_unclassified_letter(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    text = "NDA 999999\nfor Examplinib tablets\nWe cannot approve. (1) The dose is unclear.\n"
    crl = CompleteResponseLetters.from_records(
        [_rec(text=text, application_number=["NDA 999999"], company_name="Example Pharma, Inc.")]
    )
    monkeypatch.setattr(CompleteResponseLetters, "load", classmethod(lambda cls, **kw: crl))
    monkeypatch.setattr(FdaCrlSource, "_books", lambda self: (_Book({}), _Book({})))
    assert cli.main(["crl", "examplinib", "--company", "Example Pharma"]) == 0
    out = capsys.readouterr().out
    assert "not approved since; areas: not classified, read the letter" in out
    assert "Unapproved  not classified, read the letter" in out
    assert "areas: -" not in out


def test_letter_repr_hides_text(crl: CompleteResponseLetters) -> None:
    letter: CrlLetter = crl.letters[0]
    assert "text=" not in repr(letter)
