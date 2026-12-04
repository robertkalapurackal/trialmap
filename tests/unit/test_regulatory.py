"""Orange Book, Purple Book and the patents/exclusivity evidence source.

The fixtures are rows copied from FDA's own files (Orange Book November 2026, Purple Book
January and October 2026), cut down to a few drugs. Both Purple Book layouts are covered:
FDA renamed ``BLA Type`` to ``License Type`` and changed the date format during 2026.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import os
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from tests.conftest import Recorder
from trialmap import cli
from trialmap.exceptions import DownloadError, EvidenceError
from trialmap.regulatory import (
    OrangeBook,
    PurpleBook,
    biologic_key,
    ingredient_key,
    normalize_application,
    orange_book_url,
)
from trialmap.regulatory._files import parse_date, parse_long_date, parse_short_date
from trialmap.regulatory.purplebook import latest_csv_url
from trialmap.rwe import FdaExclusivitySource, RweCollector

TODAY = dt.date(2026, 12, 4)

PRODUCTS = """\
Ingredient~DF;Route~Trade_Name~Applicant~Strength~Appl_Type~Appl_No~Product_No~TE_Code~Approval_Date~RLD~RS~Type~Applicant_Full_Name
UPADACITINIB~SOLUTION;ORAL~RINVOQ LQ~ABBVIE~1MG/ML~N~218347~001~~Apr 26, 2024~Yes~Yes~RX~ABBVIE INC
UPADACITINIB~TABLET, EXTENDED RELEASE;ORAL~RINVOQ~ABBVIE~15MG~N~211675~001~~Aug 16, 2019~Yes~No~RX~ABBVIE INC
UPADACITINIB~TABLET, EXTENDED RELEASE;ORAL~UPADACITINIB~AUROBINDO PHARMA LTD~15MG~A~218866~001~~Oct 16, 2026~No~No~DISCN~AUROBINDO PHARMA LTD
CRISABOROLE~OINTMENT;TOPICAL~CRISABOROLE~MACLEODS PHARMS~2%~A~216242~001~AB~Sep 24, 2026~No~No~RX~MACLEODS PHARMACEUTICALS LTD
CRISABOROLE~OINTMENT;TOPICAL~EUCRISA~ANACOR PHARMS INC~2%~N~207695~001~AB~Dec 14, 2016~Yes~Yes~RX~ANACOR PHARMACEUTICALS INC
METHOTREXATE SODIUM~TABLET;ORAL~METHOTREXATE SODIUM~DAVA PHARMS INC~EQ 2.5MG BASE~N~008085~001~AB~Approved Prior to Jan 1, 1982~Yes~No~RX~DAVA PHARMACEUTICALS INC
METHOTREXATE SODIUM~TABLET;ORAL~METHOTREXATE SODIUM~SUN PHARM INDS INC~EQ 2.5MG BASE~A~081099~001~AB~Apr 8, 1983~No~No~RX~SUN PHARMACEUTICAL INDUSTRIES INC
ABACAVIR SULFATE; LAMIVUDINE~TABLET;ORAL~EPZICOM~VIIV HLTHCARE~EQ 600MG BASE;300MG~N~021652~001~AB~Aug 2, 2004~Yes~Yes~RX~VIIV HEALTHCARE CO
ABACAVIR SULFATE~TABLET;ORAL~ZIAGEN~VIIV HLTHCARE~EQ 300MG BASE~N~020977~001~AB~Dec 17, 1998~Yes~Yes~RX~VIIV HEALTHCARE CO
ABACAVIR SULFATE~TABLET;ORAL~ABACAVIR SULFATE~AUROBINDO PHARMA LTD~EQ 300MG BASE~A~077844~001~AB~Jun 18, 2012~No~No~RX~AUROBINDO PHARMA LTD
"""

PATENTS = """\
Appl_Type~Appl_No~Product_No~Patent_No~Patent_Expire_Date_Text~Drug_Substance_Flag~Drug_Product_Flag~Patent_Use_Code~Delist_Flag~Submission_Date
N~211675~001~8962629~Jan 15, 2031~Y~~U-3371~~Sep 13, 2019
N~211675~001~8962629~Jan 15, 2031~Y~~U-3624~~Sep 13, 2019
N~211675~001~11607411~Mar 9, 2038~~~U-4302~~Apr 18, 2023
N~218347~001~9951080~Oct 17, 2036~Y~~~~May 23, 2024
N~218347~001~10000001~Dec 31, 2045~~Y~~Y~May 23, 2024
N~207695~001~8039451~Jun 29, 2029~Y~Y~~~Jan 12, 2017
N~207695~001~8039451*PED~Dec 29, 2029~~~~~
N~207695~001~8168614~Jan 20, 2030~~~U-1932~~Jan 12, 2017
N~207695~001~8168614*PED~Jul 20, 2030~~~~~
N~021652~001~9999999~Jan 1, 2040~~Y~~~
"""

EXCLUSIVITY = """\
Appl_Type~Appl_No~Product_No~Exclusivity_Code~Exclusivity_Date
N~211675~001~I-919~May 18, 2026
N~211675~001~I-946~Apr 26, 2027
N~211675~001~ODE-538~Apr 28, 2032
N~218347~001~NP~Apr 26, 2027
N~207695~001~D-191~Apr 3, 2026
A~216242~001~PC~Mar 23, 2027
"""

PB_HEADER_OLD = (
    "N/R/U,Applicant,BLA Number,Proprietary Name,Proper Name,BLA Type,Strength,Dosage Form,"
    "Route of Administration,Product Presentation,Marketing Status,Licensure,Approval Date,"
    "Ref. Product Proper Name,Ref. Product Proprietary Name,Supplement Number,Submission Type,"
    "License Number,Product Number,Center,Date of First Licensure,Exclusivity Expiration Date,"
    "First Interchangeable Exclusivity Exp. Date,Ref. Product Exclusivity Exp. Date,"
    "Orphan Exclusivity Exp. Date"
)
PB_OLD = f"""﻿Purple Book Monthly Historical Data Changes Report - January 2026,,,,
,,,,
Newly Approved Products (N)  / Products Added in Current Release (R) / Updated Products (U),,,
{PB_HEADER_OLD}
U,Sandoz Inc.,761362,Jubbonti,denosumab-bbdz,351(k) Interchangeable,60MG/ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,5-Mar-24,denosumab,Prolia,,Original,2003,1,CDER,,,29-Oct-25,,
,,,,
All Products,,,,
{PB_HEADER_OLD}
,AbbVie Inc.,125057,Humira,adalimumab,351(a),40MG/0.8ML,Injection ,Subcutaneous,Autoinjector,Rx,Licensed,31-Dec-02,N/A,N/A,,Original,1889,1,CDER,,,,,24-Feb-28
,Amgen Inc,761024,Amjevita,adalimumab-atto,351(k) Interchangeable,40MG/0.8ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,23-Sep-16,adalimumab,Humira,,Original,1080,1,CDER,,,,,
,Boehringer Ingelheim,761058,Cyltezo,adalimumab-adbm,351(k) Biosimilar,40MG/0.8ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,25-Aug-17,adalimumab,Humira,,Original,2006,1,CDER,,,,,
,Revoked Co,761999,Gone,adalimumab-gone,351(k) Biosimilar,40MG/0.8ML,Injection ,Subcutaneous,Pre-Filled Syringe,Disc,Revoked,1-Jan-20,adalimumab,Humira,,Original,9999,1,CDER,,,,,
,"USWM CT, LLC",125789,tecelra,afamitresgene autoleucel,351(a),2.68 x 10^9 CELL/ML,Suspension,Intravenous,Bag,Rx,Licensed,1-Aug-24,N/A,N/A,0,Original,2416,1,CBER,1-Aug-24,,,1-Aug-36,1-Aug-31
,Old Labs,100001,Antitoxin,old antitoxin,351(a),1 VIAL,Injection ,Intravenous,Vial,Rx,Licensed,1-Jan-44,N/A,N/A,,Original,1,1,CBER,,,,,
,Sandoz Inc.,761362,Jubbonti,denosumab-bbdz,351(k) Interchangeable,60MG/ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,5-Mar-24,denosumab,Prolia,,Original,2003,1,CDER,,,29-Oct-25,,
,Amgen Inc,125320,Prolia,denosumab,351(a),60MG/ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,1-Jun-10,N/A,N/A,,Original,1080,1,CDER,,,,,
"""

PB_HEADER_NEW = (
    "N/R/U,Applicant,BLA Number,Proprietary Name,Proper Name,License Type,Strength,Dosage Form,"
    "Route of Administration,Product Presentation,Marketing Status,Licensure,Approval Date,"
    "Inter. Approval Date,Ref. Product Proper Name,Ref. Product Proprietary Name,"
    "Supplement Number,Submission Type,Inter. Supplement Number,License Number,Product Number,"
    "Center,Date of First Licensure,Exclusivity Expiration Date,"
    "First Interchangeable Exclusivity Exp. Date,Ref. Product Exclusivity Exp. Date,"
    "Orphan Exclusivity Exp. Date,Patent List Provided"
)
PB_NEW = f"""Purple Book Monthly Historical Data Changes Report - October 2026,,,,
{PB_HEADER_NEW}
,"Regeneron Pharmaceuticals, Inc.",761055,Dupixent,dupilumab,351(a),300MG/2ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,"March 28, 2017",,N/A,N/A,,Original,,1760,001,CDER,,,,,"January 25, 2031",
,"CELLTRION, Inc.",761219,Yuflyma,adalimumab-aaty,351(k) Interchangeable,40MG/0.4ML,Injection ,Subcutaneous,Pre-Filled Syringe,Rx,Licensed,"May 23, 2023","October 28, 2025",adalimumab,Humira,,Original,19,1996,006,CDER,,,,,,YES
"""


@pytest.fixture
def ob() -> OrangeBook:
    return OrangeBook.from_texts(PRODUCTS, PATENTS, EXCLUSIVITY, data_date="2026-11-13")


@pytest.fixture
def pb() -> PurpleBook:
    return PurpleBook.from_text(PB_OLD)


# ---------------------------------------------------------------- helpers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Jan 15, 2031", "2031-01-15"),
        ("January 25, 2031", "2031-01-25"),
        ("Approved Prior to Jan 1, 1982", None),
        ("", None),
        ("Feb 30, 2030", None),
    ],
)
def test_parse_long_date(text: str, expected: str | None) -> None:
    assert parse_long_date(text) == expected


def test_parse_short_date_century() -> None:
    assert parse_short_date("31-Dec-02") == "2002-12-31"
    assert parse_short_date("1-Aug-36") == "2036-08-01"  # an expiry: always 20xx
    assert parse_short_date("1-Jan-44", past=True) == "1944-01-01"  # an approval: not future
    assert parse_short_date("1-Jan-44") == "2044-01-01"
    assert parse_short_date("bad") is None
    assert parse_date("October 28, 2025") == "2025-10-28"
    assert parse_date("28-Oct-25") == "2025-10-28"


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("METHOTREXATE SODIUM", "methotrexate"),
        ("Imatinib Mesylate", "imatinib"),
        ("abacavir sulfate", "abacavir"),
        ("SODIUM", "sodium"),  # never empties a name
        ("insulin glargine", "insulin glargine"),
        ("valproic acid", "valproic acid"),
    ],
)
def test_ingredient_key(name: str, key: str) -> None:
    assert ingredient_key(name) == key


def test_application_numbers() -> None:
    assert normalize_application("NDA211675") == "NDA211675"
    assert normalize_application("21436") == "NDA021436"
    assert normalize_application("A 077844") == "ANDA077844"
    with pytest.raises(ValueError, match="not an NDA"):
        normalize_application("BLA125057")
    assert orange_book_url("NDA211675").endswith("Appl_Type=N&Appl_No=211675")
    assert orange_book_url("ANDA077844").endswith("Appl_Type=A&Appl_No=077844")


def test_biologic_key() -> None:
    assert biologic_key("adalimumab-atto") == "adalimumab"
    assert biologic_key("fibrinogen, human–chmt") == "fibrinogen, human"
    assert biologic_key("Humira") == "humira"


# ---------------------------------------------------------------- Orange Book


def test_orange_book_protection(ob: OrangeBook) -> None:
    p = ob.protection("upadacitinib", today=TODAY)
    assert p.applications == ("NDA211675", "NDA218347")
    assert p.trade_names == ("RINVOQ", "RINVOQ LQ")
    assert p.n_patents == 3  # the delisted patent is left out; 8962629 counted once
    assert p.substance_patent_expiry == "2036-10-17"
    assert p.last_patent_expiry == "2038-03-09"
    assert p.last_exclusivity_expiry == "2032-04-28"
    assert p.active_exclusivities == (
        "I-946 (2027-04-26)",
        "NP (2027-04-26)",
        "ODE-538 (2032-04-28)",
    )  # fmt: skip  -- I-919 expired before TODAY
    assert p.protected_until == "2038-03-09"
    assert p.n_generic_applications == 1
    assert not p.generics_marketed  # the one ANDA is discontinued
    assert p.first_generic_approval == "2026-10-16"
    assert p.found


def test_orange_book_pediatric_extension_and_generic_exclusivity(ob: OrangeBook) -> None:
    p = ob.protection("crisaborole", today=TODAY)
    assert p.n_patents == 2  # each *PED row extends its patent, it is not another patent
    assert p.substance_patent_expiry == "2029-12-29"  # 2029-06-29 + 6 months
    assert p.protected_until == "2030-07-20"
    assert p.generic_exclusivity_until == "2027-03-23"  # the first generic's 180 days
    assert p.generics_marketed
    assert any(pa.pediatric_extension for pa in p.patents)
    assert [e.code for e in p.exclusivities] == ["D-191", "PC"]


def test_orange_book_salts_brands_and_combinations(ob: OrangeBook) -> None:
    mtx = ob.protection("Methotrexate", today=TODAY)
    assert mtx.applications == ("NDA008085",)
    assert mtx.protected_until is None
    assert mtx.first_generic_approval == "1983-04-08"
    assert ob.protection("rinvoq lq").applications == ("NDA211675", "NDA218347")
    assert ob.protection("abacavir").applications == ("NDA020977",)
    with_combos = ob.protection("abacavir", include_combinations=True)
    assert with_combos.applications == ("NDA020977", "NDA021652")
    assert with_combos.last_patent_expiry == "2040-01-01"
    assert not ob.protection("dupilumab").found


def test_orange_book_lookups(ob: OrangeBook) -> None:
    assert {p.patent_no for p in ob.patents("211675")} == {"8962629", "11607411"}
    assert [e.code for e in ob.exclusivities("ANDA216242")] == ["PC"]
    rinvoq = ob.products("upadacitinib")[0]
    assert rinvoq.reference_listed_drug
    assert rinvoq.marketed
    assert not rinvoq.is_generic
    assert ob.exclusivities("NDA211675")[0].description.startswith("new indication")
    assert repr(ob).startswith("OrangeBook(10 products, 10 patents, 6 exclusivities")


def _write_zip(path: Path, *, date: tuple[int, int, int] = (2026, 11, 13)) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in (("products.txt", PRODUCTS), ("patent.txt", PATENTS),
                           ("exclusivity.txt", EXCLUSIVITY)):  # fmt: skip
            zf.writestr(zipfile.ZipInfo(name, (*date, 8, 0, 0)), text)
    return path


def test_orange_book_from_zip_and_folder(tmp_path: Path) -> None:
    book = OrangeBook.from_file(_write_zip(tmp_path / "ob.zip"))
    assert book.data_date == "2026-11-13"
    assert book.protection("upadacitinib").n_patents == 3
    folder = tmp_path / "unzipped"
    folder.mkdir()
    for name, text in (("products.txt", PRODUCTS), ("patent.txt", PATENTS),
                       ("exclusivity.txt", EXCLUSIVITY)):  # fmt: skip
        (folder / name).write_text(text, encoding="cp1252")
    assert OrangeBook.from_file(folder).protection("crisaborole").n_patents == 2


def test_orange_book_bad_files(tmp_path: Path) -> None:
    (tmp_path / "x.zip").write_text("<html>Not found</html>")
    with pytest.raises(DownloadError, match="not a zip"):
        OrangeBook.from_file(tmp_path / "x.zip")
    with zipfile.ZipFile(tmp_path / "y.zip", "w") as zf:
        zf.writestr("products.txt", PRODUCTS)
    with pytest.raises(DownloadError, match=r"no patent\.txt"):
        OrangeBook.from_file(tmp_path / "y.zip")


# ---------------------------------------------------------------- downloads


def _zip_bytes(tmp_path: Path) -> bytes:
    return _write_zip(tmp_path / "src.zip").read_bytes()


def test_orange_book_load_downloads_once_and_reuses(tmp_path: Path) -> None:
    body = _zip_bytes(tmp_path)
    rec = Recorder(lambda req: httpx.Response(200, content=body))
    target = tmp_path / "cache" / "orangebook.zip"
    first = OrangeBook.load(target, transport=rec.transport, user_agent="trialmap-tests")
    assert first.protection("upadacitinib").n_patents == 3
    assert rec.requests[0].headers["User-Agent"] == "trialmap-tests"
    OrangeBook.load(target, transport=rec.transport)
    assert len(rec.requests) == 1  # the copy is fresh
    OrangeBook.load(target, transport=rec.transport, refresh=True)
    assert len(rec.requests) == 2
    assert not list(target.parent.glob("*.part"))


def test_orange_book_load_falls_back_to_old_copy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    target = _write_zip(tmp_path / "orangebook.zip")
    old = time.time() - 90 * 86400
    os.utime(target, (old, old))
    html = Recorder(lambda req: httpx.Response(200, text="<html>apology</html>"))
    book = OrangeBook.load(target, transport=html.transport)
    assert len(html.requests) == 1
    assert book.protection("crisaborole").found
    assert "could not refresh the Orange Book" in caplog.text


def test_orange_book_load_without_copy_raises(tmp_path: Path) -> None:
    html = Recorder(lambda req: httpx.Response(200, text="<html>apology</html>"))
    with pytest.raises(DownloadError, match=r"OrangeBook\.from_file"):
        OrangeBook.load(tmp_path / "ob.zip", transport=html.transport)
    down = Recorder(lambda req: httpx.Response(404, text="gone"))
    with pytest.raises(DownloadError, match=r"could not download the Orange Book"):
        OrangeBook.load(tmp_path / "ob.zip", transport=down.transport)


DOWNLOADS_PAGE = """
<a href="https://www.accessdata.fda.gov/drugsatfda_docs/PurpleBook/2025/purplebook-search-december-data-download.csv">Dec</a>
<a href="https://www.accessdata.fda.gov/drugsatfda_docs/PurpleBook/2026/purplebook-search-October-data-download.csv">Oct</a>
<a href="https://www.accessdata.fda.gov/drugsatfda_docs/PurpleBook/2026/purplebook-search-october-data-download.xlsx">x</a>
<a href="https://www.accessdata.fda.gov/drugsatfda_docs/PurpleBook/2026/purplebook-search-march-data-download.csv">Mar</a>
"""


def test_latest_csv_url() -> None:
    url = latest_csv_url(DOWNLOADS_PAGE)
    assert url.endswith("2026/purplebook-search-October-data-download.csv")
    with pytest.raises(DownloadError, match="no CSV link"):
        latest_csv_url("<html></html>")


def test_purple_book_load(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "purplebooksearch.fda.gov":
            return httpx.Response(200, text=DOWNLOADS_PAGE)
        assert req.url.path.endswith("October-data-download.csv")
        return httpx.Response(200, text=PB_NEW)

    rec = Recorder(handler)
    book = PurpleBook.load(tmp_path / "pb.csv", transport=rec.transport)
    assert book.data_date == "2026-10"
    assert len(rec.requests) == 2
    bad = Recorder(lambda req: httpx.Response(200, text=DOWNLOADS_PAGE if
                   req.url.host == "purplebooksearch.fda.gov" else "<html></html>"))  # fmt: skip
    with pytest.raises(DownloadError, match="did not send a Purple Book CSV"):
        PurpleBook.load(tmp_path / "other.csv", transport=bad.transport)


# ---------------------------------------------------------------- Purple Book


def test_purple_book_reference_and_biosimilars(pb: PurpleBook) -> None:
    assert pb.data_date == "2026-01"
    p = pb.protection("adalimumab")
    assert p.applications == ("BLA125057",)
    assert p.proprietary_names == ("Humira",)
    assert p.first_licensure == "2002-12-31"
    assert p.reference_exclusivity_expiry == "2014-12-31"  # estimated: + 12 years
    assert p.reference_exclusivity_estimated
    assert p.orphan_exclusivity_expiry == "2028-02-24"
    assert p.protected_until == "2028-02-24"
    assert p.n_biosimilars == 2  # the revoked licence is not counted
    assert p.n_interchangeable == 1
    assert p.first_biosimilar_approval == "2016-09-23"
    assert pb.protection("Humira") == dataclasses.replace(p, drug="Humira")


def test_purple_book_listed_exclusivity_and_old_dates(pb: PurpleBook) -> None:
    cell = pb.protection("afamitresgene autoleucel")
    assert cell.reference_exclusivity_expiry == "2036-08-01"
    assert not cell.reference_exclusivity_estimated
    assert cell.protected_until == "2036-08-01"
    assert pb.protection("old antitoxin").first_licensure == "1944-01-01"


def test_purple_book_deduplicates_changes_section(pb: PurpleBook) -> None:
    p = pb.protection("denosumab")
    assert p.n_biosimilars == 1
    assert len(p.biosimilars) == 1  # listed in both sections, kept once
    assert p.reference_exclusivity_expiry == "2022-06-01"


def test_purple_book_new_layout() -> None:
    book = PurpleBook.from_text(PB_NEW)
    assert book.data_date == "2026-10"
    dupi = book.protection("dupilumab")
    assert dupi.first_licensure == "2017-03-28"
    assert dupi.reference_exclusivity_expiry == "2029-03-28"
    assert dupi.orphan_exclusivity_expiry == "2031-01-25"
    yuflyma = book.products("adalimumab-aaty")[0]
    assert yuflyma.is_interchangeable
    assert yuflyma.licensed
    assert yuflyma.patent_list_provided == "YES"
    assert book.protection("adalimumab").n_interchangeable == 1


def test_purple_book_not_a_purple_book(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="BLA Number"):
        PurpleBook.from_text("a,b,c\n1,2,3\n")
    (tmp_path / "pb.csv").write_text(PB_NEW, encoding="utf-8")
    assert PurpleBook.from_file(tmp_path / "pb.csv").protection("dupilumab").found


# ---------------------------------------------------------------- evidence source


def test_exclusivity_source_small_molecule(ob: OrangeBook, pb: PurpleBook) -> None:
    src = FdaExclusivitySource(orange_book=ob, purple_book=pb, today=TODAY)
    e = src.fetch("upadacitinib")
    m = e.metrics
    assert m["listed_in"] == "orange_book"
    assert m["brand_names"] == "RINVOQ; RINVOQ LQ"
    assert m["protected_until"] == "2038-03-09"
    assert m["substance_patent_expiry"] == "2036-10-17"
    assert m["active_exclusivities"] == "I-946 (2027-04-26); NP (2027-04-26); ODE-538 (2032-04-28)"
    assert m["n_generics"] == 1
    assert m["n_biosimilars"] == 0
    assert e.url is not None
    assert e.url.endswith("Appl_No=211675")
    assert e.data_updated == "2026-11-13"
    assert e.retrieved == "2026-12-04"
    patents = [i for i in e.items if i["kind"] == "patent"]
    assert [p["id"] for p in patents] == ["8962629", "9951080", "11607411"]
    first = patents[0]
    assert first["use_codes"] == "U-3371; U-3624"  # two rows merged
    assert first["substance"] is True


def test_exclusivity_source_biologic_and_missing(ob: OrangeBook, pb: PurpleBook) -> None:
    src = FdaExclusivitySource(orange_book=ob, purple_book=pb, today=TODAY)
    m = src.fetch("adalimumab").metrics
    assert m["listed_in"] == "purple_book"
    assert m["exclusivity_estimated"] is True
    assert m["active_exclusivities"] == "orphan (2028-02-24)"  # the 12 years ran out in 2014
    assert m["n_biosimilars"] == 2
    assert m["protected_until"] == "2028-02-24"
    kinds = [i["kind"] for i in src.fetch("adalimumab").items]
    assert kinds == ["reference_exclusivity", "exclusivity", "biosimilar", "biosimilar"]
    cell = src.fetch("afamitresgene autoleucel").metrics["active_exclusivities"]
    assert cell == "12-year reference (2036-08-01); orphan (2031-08-01)"
    nothing = src.fetch("notadrug")
    assert nothing.metrics["listed_in"] == ""
    assert nothing.url is None


def test_exclusivity_source_in_collector(ob: OrangeBook, pb: PurpleBook) -> None:
    src = FdaExclusivitySource(orange_book=ob, purple_book=pb, today=TODAY)
    with RweCollector([src], cache=False) as rwe:
        row = rwe.collect("crisaborole").to_row()
    assert row["fda_exclusivity_protected_until"] == "2030-07-20"
    assert row["fda_exclusivity_generic_exclusivity_until"] == "2027-03-23"
    assert row["rwe_errors"] == ""


def test_exclusivity_source_download_failure_is_transient(tmp_path: Path) -> None:
    def fail(*args: object, **kw: object) -> OrangeBook:
        raise DownloadError("FDA is down")

    src = FdaExclusivitySource()
    src._orange = None
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(OrangeBook, "load", classmethod(fail))
        with pytest.raises(EvidenceError, match="FDA is down"):
            src.fetch("upadacitinib")
        with RweCollector([src], cache=False) as rwe:
            assert rwe.collect("upadacitinib").errors == ("fda_exclusivity",)


def test_exclusivity_source_loads_books_lazily(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ob: OrangeBook, pb: PurpleBook
) -> None:
    calls: list[dict[str, object]] = []

    def load_ob(cls: type, /, **kw: object) -> OrangeBook:
        calls.append(kw)
        return ob

    monkeypatch.setattr(OrangeBook, "load", classmethod(load_ob))
    monkeypatch.setattr(PurpleBook, "load", classmethod(lambda cls, **kw: pb))
    src = FdaExclusivitySource(user_agent="ua-test")
    assert not calls
    src.fetch("upadacitinib")
    src.fetch("crisaborole")
    assert len(calls) == 1
    assert calls[0]["user_agent"] == "ua-test"


# ---------------------------------------------------------------- CLI


@pytest.fixture
def books(monkeypatch: pytest.MonkeyPatch, ob: OrangeBook) -> None:
    pb_new = PurpleBook.from_text(PB_OLD + PB_NEW.split("\n", 1)[1])
    monkeypatch.setattr(OrangeBook, "load", classmethod(lambda cls, **kw: ob))
    monkeypatch.setattr(PurpleBook, "load", classmethod(lambda cls, **kw: pb_new))


@pytest.mark.usefixtures("books")
def test_cli_patents(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["patents", "upadacitinib", "adalimumab"]) == 0
    out = capsys.readouterr().out
    assert "Orange Book 2026-11-13, Purple Book 2026-01" in out
    assert "upadacitinib  [orange_book]  RINVOQ; RINVOQ LQ" in out
    assert "protected until    2038-03-09" in out
    assert "biosimilars        3 licensed, first 2016-09-23, 2 interchangeable" in out
    assert "Estimates, not forecasts." in out
    assert cli.main(["patents", "notadrug"]) == 2
    assert "not in the Orange or Purple Book" in capsys.readouterr().out


@pytest.mark.usefixtures("books")
def test_cli_patents_json(capsys: pytest.CaptureFixture[str]) -> None:
    import json

    assert cli.main(["patents", "crisaborole", "--json"]) == 0
    (payload,) = json.loads(capsys.readouterr().out)
    assert payload["source"] == "fda_exclusivity"
    assert payload["metrics"]["generics_marketed"] is True
    assert any(i["kind"] == "patent" and i["pediatric"] for i in payload["items"])


@pytest.mark.usefixtures("books")
def test_cli_rwe_with_patents_source(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["rwe", "crisaborole", "--rwe-sources", "patents", "--no-cache"]) == 0
    assert "fda_exclusivity: listed_in=orange_book" in capsys.readouterr().out


def test_cli_patents_not_in_default_sources() -> None:
    args = cli.build_parser().parse_args(["rwe", "x"])
    assert "patents" not in args.rwe_sources.split(",")


def test_cli_cache_lists_and_clears_fda_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "default_cache_path", lambda: tmp_path / "names.sqlite3")
    monkeypatch.setattr(cli, "default_rwe_cache_path", lambda: tmp_path / "rwe.sqlite3")
    fda = tmp_path / "fda"
    monkeypatch.setattr(cli, "default_data_dir", lambda: fda)
    cli.main(["cache", "info"])
    assert "no FDA data files yet" in capsys.readouterr().out
    fda.mkdir()
    _write_zip(fda / "orangebook.zip")
    (fda / "purplebook.csv").write_text(PB_NEW)
    cli.main(["cache", "info"])
    out = capsys.readouterr().out
    assert "orangebook.zip: downloaded" in out
    assert "purplebook.csv: downloaded" in out
    cli.main(["cache", "clear", "--source", "pubmed"])
    assert (fda / "orangebook.zip").exists()  # a filtered clear leaves the FDA files
    cli.main(["cache", "clear"])
    assert "removed 2 FDA data files" in capsys.readouterr().out
    assert not list(fda.iterdir())
