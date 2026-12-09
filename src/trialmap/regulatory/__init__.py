# SPDX-License-Identifier: Apache-2.0
"""US market protection from FDA's own data: patents and exclusivities of small-molecule drugs
(the Orange Book), exclusivities and biosimilars of biologics (the Purple Book), and the
Complete Response Letters FDA sent when it would not approve an application.

All three are bulk files. They are downloaded on first use, kept in the cache directory for
30 days and searched locally, so lookups are instant and make no API calls.

Example::

    from trialmap.regulatory import CompleteResponseLetters, OrangeBook, PurpleBook

    OrangeBook.load().protection("upadacitinib").protected_until
    PurpleBook.load().protection("adalimumab").n_biosimilars
    CompleteResponseLetters.load().for_drug("lebrikizumab")

To use the same data as evidence columns next to trials, pipelines and landscapes, add
:class:`trialmap.rwe.FdaExclusivitySource` to an :class:`~trialmap.rwe.RweCollector`.

The data is US only and public domain (U.S. FDA). Listed patents are those a company chose to
list; litigation and settlements are not in it. Treat dates as estimates.
"""

from ._files import DEFAULT_MAX_AGE, default_data_dir
from .crl import (
    CRL_PAGE,
    DEFICIENCY_AREAS,
    CompleteResponseLetters,
    CrlLetter,
    normalize_crl_application,
)
from .orangebook import (
    EXCLUSIVITY_KINDS,
    ORANGE_BOOK_PAGE,
    ORANGE_BOOK_URL,
    DrugProtection,
    ObExclusivity,
    ObPatent,
    ObProduct,
    OrangeBook,
    ingredient_key,
    normalize_application,
)
from .purplebook import (
    PURPLE_BOOK_DOWNLOADS,
    REFERENCE_EXCLUSIVITY_YEARS,
    BiologicProtection,
    PbProduct,
    PurpleBook,
    biologic_key,
)

PURPLE_BOOK_SITE = "https://purplebooksearch.fda.gov/"


def orange_book_url(application: str) -> str:
    """The Orange Book page of one application (``"NDA211675"``), listing its patents and
    exclusivities."""
    app = normalize_application(application)
    kind = "A" if app.startswith("ANDA") else "N"
    number = app.removeprefix("ANDA").removeprefix("NDA")
    return (
        "https://www.accessdata.fda.gov/scripts/cder/ob/results_product.cfm"
        f"?Appl_Type={kind}&Appl_No={number}"
    )


__all__ = [
    "CRL_PAGE",
    "DEFAULT_MAX_AGE",
    "DEFICIENCY_AREAS",
    "EXCLUSIVITY_KINDS",
    "ORANGE_BOOK_PAGE",
    "ORANGE_BOOK_URL",
    "PURPLE_BOOK_DOWNLOADS",
    "PURPLE_BOOK_SITE",
    "REFERENCE_EXCLUSIVITY_YEARS",
    "BiologicProtection",
    "CompleteResponseLetters",
    "CrlLetter",
    "DrugProtection",
    "ObExclusivity",
    "ObPatent",
    "ObProduct",
    "OrangeBook",
    "PbProduct",
    "PurpleBook",
    "biologic_key",
    "default_data_dir",
    "ingredient_key",
    "normalize_application",
    "normalize_crl_application",
    "orange_book_url",
]
