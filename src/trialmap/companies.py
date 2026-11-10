# SPDX-License-Identifier: Apache-2.0
"""Company-centred workflows: a company's trials, or the companies behind a topic.

``query.spons`` searches lead sponsors *and* collaborators, but it is a token match: a search
for ``"Acme"`` also returns trials whose other sponsors are unrelated. So every returned
trial is filtered again here, sponsor by sponsor, and each match records its role.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .client import CTGovClient
from .enums import AgencyClass
from .models import SponsorRole, Study
from .query import StudyQuery

__all__ = [
    "PIPELINE_FIELDS",
    "Company",
    "TrialSponsor",
    "companies_for_keywords",
    "trials_for_companies",
]

log = logging.getLogger("trialmap.companies")

PIPELINE_FIELDS: tuple[str, ...] = (
    "protocolSection.identificationModule",
    "protocolSection.statusModule",
    "protocolSection.sponsorCollaboratorsModule",
    "protocolSection.conditionsModule",
    "protocolSection.designModule",
    "protocolSection.armsInterventionsModule",
    "derivedSection.conditionBrowseModule",
    "derivedSection.interventionBrowseModule",
    "hasResults",
)
"""The parts of a record the company/pipeline workflows use. Requesting only these makes
pages ~5-10x smaller than full records (results sections are large)."""

KeywordField = Literal["term", "cond", "intr", "titles", "outc", "spons", "lead", "locn"]


def _norm(name: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", name.casefold()).split())


@dataclass(frozen=True, slots=True)
class Company:
    """A company and the other names it registers trials under.

    Matching is by whole words, ignoring case and punctuation: ``Company("Acme")`` matches
    ``"Acme-Bio"`` and ``"Acme Research & Development, LLC"`` but not
    ``"Acmes Clinic"``. Use ``exact=True`` to require the whole sponsor name to equal the
    name or an alias.
    """

    name: str
    aliases: tuple[str, ...] = ()
    exact: bool = False

    def __post_init__(self) -> None:
        # Accept any sequence (lists from JSON/CLI) but store a tuple.
        object.__setattr__(self, "aliases", tuple(self.aliases))

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)

    def matches(self, sponsor_name: str) -> bool:
        sponsor = _norm(sponsor_name)
        if not sponsor:
            return False
        for n in self.names:
            alias = _norm(n)
            if not alias:
                continue
            if self.exact:
                if sponsor == alias:
                    return True
            elif f" {alias} " in f" {sponsor} ":
                return True
        return False

    def spons_query(self) -> str:
        """Essie expression for ``query.spons``: every name quoted, OR-ed together."""
        return " OR ".join(f'"{n.replace(chr(34), "")}"' for n in self.names)

    @classmethod
    def parse(cls, line: str) -> Company:
        """``"Acme | Acme-Bio | Acme Pharma K.K."`` → name + aliases."""
        parts = [p.strip() for p in line.split("|") if p.strip()]
        if not parts:
            raise ValueError("empty company line")
        return cls(parts[0], tuple(parts[1:]))


@dataclass(frozen=True, slots=True)
class TrialSponsor:
    """One (trial, company, role) row.

    ``company`` is the canonical company name (``Company.name`` in company mode; the sponsor
    name as registered in keyword mode); ``sponsor_name`` is what the record says.
    """

    company: str
    sponsor_name: str
    role: SponsorRole
    sponsor_class: str | None
    study: Study = field(repr=False)
    query: str | None = None

    @property
    def nct_id(self) -> str | None:
        return self.study.nct_id

    def to_row(self, sep: str = "|") -> dict[str, Any]:
        s = self.study
        return {
            "query": self.query,
            "company": self.company,
            "sponsor_name": self.sponsor_name,
            "role": self.role,
            "sponsor_class": self.sponsor_class,
            "nct_id": s.nct_id,
            "brief_title": s.brief_title,
            "overall_status": s.overall_status,
            "phases": sep.join(s.phases),
            "study_type": s.study_type,
            "start_date": s.start_date.date if s.start_date else None,
            "primary_completion_date": (
                s.primary_completion_date.date if s.primary_completion_date else None
            ),
            "enrollment": s.enrollment,
            "conditions": sep.join(s.conditions),
            "interventions": sep.join(f"{i.type}: {i.name}" for i in s.interventions),
            "lead_sponsor": s.lead_sponsor.name if s.lead_sponsor else None,
            "collaborators": sep.join(c.name for c in s.collaborators),
            "url": s.url,
        }


def _dedupe(rows: Iterable[TrialSponsor]) -> list[TrialSponsor]:
    seen: set[tuple[str | None, str, str]] = set()
    out = []
    for r in rows:
        key = (r.nct_id, r.company.casefold(), r.role)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def trials_for_companies(
    companies: Iterable[Company | str],
    *,
    client: CTGovClient | None = None,
    query: StudyQuery | None = None,
    max_studies: int | None = None,
    fields: Sequence[str] | None = PIPELINE_FIELDS,
) -> list[TrialSponsor]:
    """Every trial where a company is the lead sponsor or a collaborator.

    Args:
        companies: names or :class:`Company` objects (with aliases).
        client: reuse a client (default: a new one with default settings).
        query: extra search parameters to combine, e.g.
            ``StudyQuery(filter_advanced="AREA[Phase](PHASE2 OR PHASE3)")``.
        max_studies: cap per company.
        fields: record parts to fetch; ``None`` for full records.

    Returns:
        One :class:`TrialSponsor` per (trial, company, role).
    """
    own_client = client is None
    ct = client or CTGovClient()
    try:
        rows: list[TrialSponsor] = []
        for item in companies:
            company = item if isinstance(item, Company) else Company(item)
            q = (query or StudyQuery()).replace(query_spons=company.spons_query())
            if fields is not None:
                q = q.replace(fields=list(fields))
            n_studies = 0
            company_rows: list[TrialSponsor] = []
            for study in ct.iter_studies(q, max_studies=max_studies):
                n_studies += 1
                company_rows.extend(
                    TrialSponsor(
                        company=company.name,
                        sponsor_name=sponsor.name,
                        role=role,
                        sponsor_class=sponsor.agency_class,
                        study=study,
                        query=company.name,
                    )
                    for sponsor, role in study.sponsors
                    if company.matches(sponsor.name)
                )
            company_rows = _dedupe(company_rows)
            log.info(
                "%s: %d studies returned, %d sponsor matches",
                company.name,
                n_studies,
                len(company_rows),
            )
            rows.extend(company_rows)
        return rows
    finally:
        if own_client:
            ct.close()


def companies_for_keywords(
    keywords: str,
    *,
    field: KeywordField = "term",
    client: CTGovClient | None = None,
    query: StudyQuery | None = None,
    max_studies: int | None = None,
    sponsor_classes: Iterable[str] | None = (AgencyClass.INDUSTRY,),
    fields: Sequence[str] | None = PIPELINE_FIELDS,
) -> list[TrialSponsor]:
    """Companies running trials on a topic: one row per (trial, sponsor, role).

    Args:
        keywords: Essie expression, e.g. ``'"atopic dermatitis" OR eczema'``.
        field: which ``query.*`` parameter to use — ``term`` (all text), ``cond``
            (conditions), ``intr`` (interventions)... Default ``term``.
        sponsor_classes: keep only sponsors of these agency classes (default industry);
            ``None`` keeps all.
    """
    own_client = client is None
    ct = client or CTGovClient()
    classes = {str(c) for c in sponsor_classes} if sponsor_classes is not None else None
    try:
        q = (query or StudyQuery()).replace(**{f"query_{field}": keywords})
        if fields is not None:
            q = q.replace(fields=list(fields))
        rows = [
            TrialSponsor(
                company=sponsor.name,
                sponsor_name=sponsor.name,
                role=role,
                sponsor_class=sponsor.agency_class,
                study=study,
                query=keywords,
            )
            for study in ct.iter_studies(q, max_studies=max_studies)
            for sponsor, role in study.sponsors
            if sponsor.name and (classes is None or (sponsor.agency_class or "") in classes)
        ]
        return _dedupe(rows)
    finally:
        if own_client:
            ct.close()
