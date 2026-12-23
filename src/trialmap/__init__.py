# SPDX-License-Identifier: Apache-2.0
"""trialmap — ClinicalTrials.gov v2 API client, drug-code → asset resolution, company pipelines,
real-world evidence.

Quick start::

    from trialmap import CTGovClient, Status

    with CTGovClient() as ct:
        for study in ct.iter_studies(query_spons='"National Cancer Institute"',
                                     filter_overall_status=[Status.RECRUITING],
                                     max_studies=100):
            print(study.nct_id, study.phases, study.brief_title)

See :mod:`trialmap.assets`, :mod:`trialmap.companies` and :mod:`trialmap.pipeline` for the
asset-mapping workflows, :mod:`trialmap.rwe` for real-world evidence,
:mod:`trialmap.landscape` for all of them from one search, and :mod:`trialmap.repurposing` for
drug repurposing hypotheses from a disease.
"""

from __future__ import annotations

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - running from a source tree without a build
    from importlib.metadata import PackageNotFoundError, version

    try:
        __version__ = version("trialmap")
    except PackageNotFoundError:
        __version__ = "0.0.0"

from .client import BASE_URL, MAX_PAGE_SIZE, CTGovClient
from .companies import Company, TrialSponsor, companies_for_keywords, trials_for_companies
from .enums import (
    AgencyClass,
    InterventionType,
    Phase,
    Status,
    StudyType,
)
from .exceptions import APIError, NotFoundError, RateLimitedError, ResolverError, TrialmapError
from .frame import study_rows, to_frame
from .landscape import Landscape, LandscapeRow, landscape
from .models import ArmGroup, DateInfo, Intervention, Organization, Sponsor, StudiesPage, Study
from .pipeline import Pipeline, PipelineAsset, build_pipeline
from .query import GeoDistance, StudyQuery, StudyQueryParams

__all__ = [
    "BASE_URL",
    "MAX_PAGE_SIZE",
    "APIError",
    "AgencyClass",
    "ArmGroup",
    "CTGovClient",
    "Company",
    "DateInfo",
    "GeoDistance",
    "Intervention",
    "InterventionType",
    "Landscape",
    "LandscapeRow",
    "NotFoundError",
    "Organization",
    "Phase",
    "Pipeline",
    "PipelineAsset",
    "RateLimitedError",
    "ResolverError",
    "Sponsor",
    "Status",
    "StudiesPage",
    "Study",
    "StudyQuery",
    "StudyQueryParams",
    "StudyType",
    "TrialSponsor",
    "TrialmapError",
    "__version__",
    "build_pipeline",
    "companies_for_keywords",
    "landscape",
    "study_rows",
    "to_frame",
    "trials_for_companies",
]
