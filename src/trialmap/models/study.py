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
    "COMPARATOR_ARM_TYPES",
    "ArmGroup",
    "DateInfo",
    "Intervention",
    "Organization",
    "Sponsor",
    "SponsorRole",
    "StudiesPage",
    "Study",
]

SponsorRole = Literal["lead", "collaborator"]

COMPARATOR_ARM_TYPES: frozenset[str] = frozenset(
    {"ACTIVE_COMPARATOR", "PLACEBO_COMPARATOR", "SHAM_COMPARATOR"}
)
"""Arm types that hold what a drug is measured against, not the drug under test."""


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
class ArmGroup:
    """One entry of ``armsInterventionsModule.armGroups``.

    ``type`` is e.g. ``EXPERIMENTAL``, ``ACTIVE_COMPARATOR``, ``PLACEBO_COMPARATOR``,
    ``NO_INTERVENTION`` or ``OTHER``. ``intervention_names`` are as the record gives them,
    ``"Drug: Ruxolitinib"``.
    """

    label: str
    type: str | None = None
    description: str | None = None
    intervention_names: tuple[str, ...] = ()

    @classmethod
    def from_raw(cls, d: Mapping[str, Any]) -> ArmGroup:
        return cls(
            label=str(d.get("label") or ""),
            type=d.get("type"),
            description=d.get("description"),
            intervention_names=_strs(d.get("interventionNames")),
        )


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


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
    intervention_model: str | None = None
    masking: str | None = None
    enrollment: int | None = None
    enrollment_type: str | None = None
    # arms and interventions
    arm_groups: tuple[ArmGroup, ...] = ()
    interventions: tuple[Intervention, ...] = ()
    # eligibility
    healthy_volunteers: bool | None = None
    sex: str | None = None
    minimum_age: str | None = None
    maximum_age: str | None = None
    std_ages: tuple[str, ...] = ()
    # outcomes and sites
    primary_outcomes: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    """Distinct countries of the trial's sites, in the order the record first lists them."""
    site_count: int | None = None
    """Number of sites listed; ``None`` when the record lists none (or locations were not
    requested), not ``0``."""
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
        elig = _get(p, "eligibilityModule") or {}
        healthy = elig.get("healthyVolunteers")
        locations = _get(p, "contactsLocationsModule", "locations") or []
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
            intervention_model=_get(design, "designInfo", "interventionModel"),
            masking=_get(design, "designInfo", "maskingInfo", "masking"),
            enrollment=int(enrollment) if isinstance(enrollment, (int, float)) else None,
            enrollment_type=_get(design, "enrollmentInfo", "type"),
            arm_groups=tuple(
                ArmGroup.from_raw(a)
                for a in _get(p, "armsInterventionsModule", "armGroups") or []
                if isinstance(a, Mapping)
            ),
            interventions=tuple(
                Intervention.from_raw(i)
                for i in _get(p, "armsInterventionsModule", "interventions") or []
            ),
            healthy_volunteers=healthy if isinstance(healthy, bool) else None,
            sex=elig.get("sex"),
            minimum_age=elig.get("minimumAge"),
            maximum_age=elig.get("maximumAge"),
            std_ages=_strs(elig.get("stdAges")),
            primary_outcomes=tuple(
                str(o["measure"])
                for o in _get(p, "outcomesModule", "primaryOutcomes") or []
                if isinstance(o, Mapping) and o.get("measure")
            ),
            countries=tuple(
                dict.fromkeys(
                    str(loc["country"])
                    for loc in locations
                    if isinstance(loc, Mapping) and loc.get("country")
                )
            ),
            site_count=len(locations) if locations else None,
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

    def arm_types(self, intervention: Intervention) -> tuple[str, ...]:
        """Types of the arms an intervention is given in, e.g. ``("EXPERIMENTAL",)``.

        Matched on the intervention's arm labels, else on the arms' intervention names
        (``"Drug: X"``). Empty when the record does not link them.
        """
        labels = {_fold(x) for x in intervention.arm_group_labels}
        name = _fold(f"{intervention.type or ''}: {intervention.name}")
        bare = _fold(intervention.name)
        types: dict[str, None] = {}
        for arm in self.arm_groups:
            if not arm.type:
                continue
            names = {_fold(n) for n in arm.intervention_names}
            if (
                _fold(arm.label) in labels
                or name in names
                or (not labels and any(n.split(": ", 1)[-1] == bare for n in names))
            ):
                types[arm.type] = None
        return tuple(types)

    def arm_role(self, intervention: Intervention) -> str | None:
        """``experimental`` if any arm giving the intervention tests it, ``comparator`` if it
        is only in comparator arms, the lower-cased arm type otherwise (``other``), ``None``
        when the record does not say. A drug added to the tested drug in the experimental
        arm (a combination or backbone) is ``experimental`` too."""
        types = self.arm_types(intervention)
        if not types:
            return None
        if "EXPERIMENTAL" in types:
            return "experimental"
        if all(t in COMPARATOR_ARM_TYPES for t in types):
            return "comparator"
        return next(t for t in types if t not in COMPARATOR_ARM_TYPES).lower()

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
