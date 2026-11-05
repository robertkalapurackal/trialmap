# SPDX-License-Identifier: Apache-2.0
"""Typed, read-only views over the parts of a study record that most people use.

Every model keeps the JSON it was built from in ``.raw`` so nothing is lost: reach for
``study.raw["resultsSection"]`` (typed as :class:`~trialmap.models.StudyDict`) for anything else.

Enum-valued fields are plain ``str`` holding the API value. The :mod:`trialmap.enums` members
are ``str`` subclasses, so ``study.phases[0] == Phase.PHASE3`` works, and a value the API
adds later never breaks parsing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from ._raw import (
    InterventionDict,
    SponsorDict,
    StudyDict,
)

__all__ = [
    "DateInfo",
    "Intervention",
    "Organization",
    "Sponsor",
    "SponsorRole",
    "StudiesPage",
    "Study",
]

SponsorRole = Literal["lead", "collaborator"]


def _get(d: Mapping[str, Any] | None, *path: str) -> Any:
    cur: Any = d
    for key in path:
        if not isinstance(cur, Mapping):
            return None
        cur = cur.get(key)
    return cur


def _strs(value: Any) -> tuple[str, ...]:
    return tuple(str(v) for v in value) if isinstance(value, list) else ()


@dataclass(frozen=True, slots=True)
class DateInfo:
    """A date as the registry stores it: ``yyyy``, ``yyyy-MM`` or ``yyyy-MM-dd``, plus whether
    it is ``ACTUAL`` or ``ESTIMATED``."""

    date: str
    type: str | None = None

    @classmethod
    def from_raw(cls, d: Any) -> DateInfo | None:
        if not isinstance(d, Mapping) or not d.get("date"):
            return None
        return cls(date=str(d["date"]), type=d.get("type"))

    def __str__(self) -> str:
        return self.date


@dataclass(frozen=True, slots=True)
class Sponsor:
    """A lead sponsor or collaborator. ``agency_class`` is e.g. ``INDUSTRY``, ``NIH``, ``OTHER``."""

    name: str
    agency_class: str | None = None

    @classmethod
    def from_raw(cls, d: SponsorDict | Mapping[str, Any]) -> Sponsor:
        return cls(name=str(d.get("name") or ""), agency_class=d.get("class"))


@dataclass(frozen=True, slots=True)
class Organization:
    """The organisation that registered the study (``identificationModule.organization``)."""

    full_name: str | None
    agency_class: str | None = None


@dataclass(frozen=True, slots=True)
class Intervention:
    """One entry of ``armsInterventionsModule.interventions``.

    ``other_names`` holds synonyms/codes the registrant supplied, e.g.
    ``("VRC-HIVMAB060-00-AB",)`` for VRC01 — the main input to drug-asset resolution.
    """

    type: str | None
    name: str
    description: str | None = None
    other_names: tuple[str, ...] = ()
    arm_group_labels: tuple[str, ...] = ()

    @classmethod
    def from_raw(cls, d: InterventionDict | Mapping[str, Any]) -> Intervention:
        return cls(
            type=d.get("type"),
            name=str(d.get("name") or ""),
            description=d.get("description"),
            other_names=_strs(d.get("otherNames")),
            arm_group_labels=_strs(d.get("armGroupLabels")),
        )


@dataclass(frozen=True, slots=True)
class Study:
    """A ClinicalTrials.gov study record.

    Fields are ``None``/empty when the record lacks them, or when they were excluded with the
    ``fields`` search parameter.
    """

    # identification
    nct_id: str | None
    brief_title: str | None = None
    official_title: str | None = None
    acronym: str | None = None
    org_study_id: str | None = None
    secondary_ids: tuple[str, ...] = ()
    organization: Organization | None = None
    # status
    overall_status: str | None = None
    why_stopped: str | None = None
    start_date: DateInfo | None = None
    primary_completion_date: DateInfo | None = None
    completion_date: DateInfo | None = None
    first_post_date: DateInfo | None = None
    last_update_post_date: DateInfo | None = None
    # sponsors
    lead_sponsor: Sponsor | None = None
    collaborators: tuple[Sponsor, ...] = ()
    # conditions
    conditions: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    # design
    study_type: str | None = None
    phases: tuple[str, ...] = ()
    allocation: str | None = None
    primary_purpose: str | None = None
    enrollment: int | None = None
    enrollment_type: str | None = None
    # interventions
    interventions: tuple[Intervention, ...] = ()
    # derived (MeSH terms assigned by NLM)
    condition_mesh_terms: tuple[str, ...] = ()
    intervention_mesh_terms: tuple[str, ...] = ()
    has_results: bool = False
    raw: StudyDict = field(default_factory=lambda: cast("StudyDict", {}), repr=False, compare=False)

    @classmethod
    def from_raw(cls, raw: StudyDict | Mapping[str, Any]) -> Study:
        p = raw.get("protocolSection") or {}
        ident = _get(p, "identificationModule") or {}
        status = _get(p, "statusModule") or {}
        spons = _get(p, "sponsorCollaboratorsModule") or {}
        design = _get(p, "designModule") or {}
        derived = raw.get("derivedSection") or {}

        org = ident.get("organization")
        lead = spons.get("leadSponsor")
        enrollment = _get(design, "enrollmentInfo", "count")

        return cls(
            nct_id=ident.get("nctId"),
            brief_title=ident.get("briefTitle"),
            official_title=ident.get("officialTitle"),
            acronym=ident.get("acronym"),
            org_study_id=_get(ident, "orgStudyIdInfo", "id"),
            secondary_ids=tuple(
                str(s["id"]) for s in ident.get("secondaryIdInfos") or [] if s.get("id")
            ),
            organization=Organization(org.get("fullName"), org.get("class"))
            if isinstance(org, Mapping)
            else None,
            overall_status=status.get("overallStatus"),
            why_stopped=status.get("whyStopped"),
            start_date=DateInfo.from_raw(status.get("startDateStruct")),
            primary_completion_date=DateInfo.from_raw(status.get("primaryCompletionDateStruct")),
            completion_date=DateInfo.from_raw(status.get("completionDateStruct")),
            first_post_date=DateInfo.from_raw(status.get("studyFirstPostDateStruct")),
            last_update_post_date=DateInfo.from_raw(status.get("lastUpdatePostDateStruct")),
            lead_sponsor=Sponsor.from_raw(lead) if isinstance(lead, Mapping) else None,
            collaborators=tuple(Sponsor.from_raw(c) for c in spons.get("collaborators") or []),
            conditions=_strs(_get(p, "conditionsModule", "conditions")),
            keywords=_strs(_get(p, "conditionsModule", "keywords")),
            study_type=design.get("studyType"),
            phases=_strs(design.get("phases")),
            allocation=_get(design, "designInfo", "allocation"),
            primary_purpose=_get(design, "designInfo", "primaryPurpose"),
            enrollment=int(enrollment) if isinstance(enrollment, (int, float)) else None,
            enrollment_type=_get(design, "enrollmentInfo", "type"),
            interventions=tuple(
                Intervention.from_raw(i)
                for i in _get(p, "armsInterventionsModule", "interventions") or []
            ),
            condition_mesh_terms=tuple(
                str(m["term"])
                for m in _get(derived, "conditionBrowseModule", "meshes") or []
                if m.get("term")
            ),
            intervention_mesh_terms=tuple(
                str(m["term"])
                for m in _get(derived, "interventionBrowseModule", "meshes") or []
                if m.get("term")
            ),
            has_results=bool(raw.get("hasResults", False)),
            raw=cast("StudyDict", raw),
        )

    @property
    def sponsors(self) -> tuple[tuple[Sponsor, SponsorRole], ...]:
        """Lead sponsor and collaborators, each with its role."""
        lead: tuple[tuple[Sponsor, SponsorRole], ...] = (
            ((self.lead_sponsor, "lead"),) if self.lead_sponsor else ()
        )
        return lead + tuple((c, "collaborator") for c in self.collaborators)

    @property
    def url(self) -> str | None:
        return f"https://clinicaltrials.gov/study/{self.nct_id}" if self.nct_id else None


@dataclass(frozen=True, slots=True)
class StudiesPage:
    """One page of ``GET /studies`` results."""

    studies: tuple[Study, ...]
    next_page_token: str | None = None
    total_count: int | None = None
    """Set only on the first page, and only when ``count_total=True`` was requested."""
