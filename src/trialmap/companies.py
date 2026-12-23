# SPDX-License-Identifier: Apache-2.0
"""Company-centred workflows: a company's trials, or the companies behind a topic.

``query.spons`` searches lead sponsors *and* collaborators, but it is a token match: a search
for ``"Acme"`` also returns trials whose other sponsors are unrelated. So every returned
trial is filtered again here, sponsor by sponsor, and each match records its role.

Legal forms are ignored: ``"Merus N.V."`` finds trials registered by ``"Merus B.V."``, because
the name is searched and matched without its ``N.V.``, ``Inc.``, ``GmbH``, ``A/S``... (see
:func:`strip_legal_suffix`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .client import CTGovClient
from .enums import AgencyClass
from .hints import drug_intervention_text, modality_hints, route_hints, study_text
from .models import SponsorRole, Study
from .query import StudyQuery

__all__ = [
    "PIPELINE_FIELDS",
    "Company",
    "TrialSponsor",
    "companies_for_keywords",
    "fallback_names",
    "strip_legal_suffix",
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
    "protocolSection.eligibilityModule.healthyVolunteers",
    "protocolSection.eligibilityModule.sex",
    "protocolSection.eligibilityModule.minimumAge",
    "protocolSection.eligibilityModule.maximumAge",
    "protocolSection.eligibilityModule.stdAges",
    "protocolSection.outcomesModule.primaryOutcomes.measure",
    "protocolSection.contactsLocationsModule.locations.country",
    "derivedSection.conditionBrowseModule",
    "derivedSection.interventionBrowseModule",
    "hasResults",
)
"""The parts of a record the company/pipeline workflows use. Requesting only these makes
pages ~5-10x smaller than full records (results sections are large). Of eligibility, outcomes
and sites only the short fields are asked for: not the criteria text or site addresses."""

KeywordField = Literal["term", "cond", "intr", "titles", "outc", "spons", "lead", "locn"]


def _norm(name: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", name.casefold()).split())


# Legal forms, as the words they normalise to ("N.V." → "n v"). Longer forms first, so
# "Pty Ltd" goes before "Ltd". Not "Company" or "Group" on their own: they are often part of
# the name people search for.
_LEGAL_FORMS: tuple[str, ...] = tuple(sorted({
    # US, UK, Ireland, Commonwealth
    "inc", "incorporated", "llc", "l l c", "corp", "corporation", "ltd", "limited", "plc",
    "lp", "l p", "llp", "pty ltd", "pty", "pte ltd", "pte", "ulc", "co", "co ltd",
    "co inc", "and co", "and company", "company limited", "company ltd",
    # Netherlands, Belgium
    "n v", "nv", "b v", "bv", "s a n v", "sa nv",
    # Germany, Austria, Switzerland
    "gmbh", "gmbh co kg", "ag", "ag co kg", "kg", "kgaa", "co kg", "se", "se co kgaa",
    # France, Spain, Italy, Portugal, Latin America
    "s a", "sa", "sas", "s a s", "sarl", "s a r l", "s l", "sl", "s l u", "slu",
    "s p a", "spa", "s r l", "srl", "lda", "s a de c v", "sa de cv", "ltda",
    # Nordics
    "a s", "as", "asa", "ab", "ab publ", "publ", "oy", "oyj", "aps", "hf",
    # Asia
    "k k", "kk", "pvt ltd", "private limited", "pvt", "bhd", "sdn bhd", "tbk",
    # Others
    "s r o", "sro", "sp z o o", "zrt", "d o o", "d d", "jsc", "pjsc",
}, key=lambda s: (-len(s.split()), s)))  # fmt: skip


def strip_legal_suffix(name: str) -> str:
    """The name without its legal form(s) or trailing punctuation.

    ``"Merus N.V."`` → ``"Merus"``, ``"Merck & Co., Inc."`` → ``"Merck"``,
    ``"Novo Nordisk A/S"`` → ``"Novo Nordisk"``, ``"miRecule. inc"`` → ``"miRecule"``,
    ``"Eli Lilly and Company"`` → ``"Eli Lilly"``. The rest of the name keeps its spelling. A
    name that is nothing but a legal form (``"AG"``) is returned unchanged.
    """
    words = re.findall(r"[^\W_]+", name)  # the words, as _norm splits them
    low = [w.casefold() for w in words]
    keep = len(words)
    changed = True
    while changed and keep > 1:
        changed = False
        for form in _LEGAL_FORMS:
            parts = form.split()
            n = len(parts)
            if keep - n >= 1 and low[keep - n : keep] == parts:
                keep -= n
                changed = True
                break
    if keep == len(words):
        return name.strip().rstrip(" ,.;:&-/")
    # Cut the original text just after the last kept word, so its spelling and inner
    # punctuation ("Acme-Bio", "Smith & Jones") survive.
    pos = 0
    for w in words[:keep]:
        pos = name.index(w, pos) + len(w)
    return name[:pos].strip().rstrip(" ,.;:&-/")


_GENERIC_WORDS = frozenset({
    "pharma", "pharmaceutical", "pharmaceuticals", "pharmaceutica", "biopharma",
    "biopharmaceutical", "biopharmaceuticals", "bio", "biotech", "biotechnology",
    "biotherapeutics", "bioscience", "biosciences", "biologics", "therapeutics",
    "therapeutic", "therapies", "medicines", "medical", "oncology", "immunology", "health",
    "healthcare", "life", "sciences", "science", "labs", "laboratories", "research",
    "group", "holdings", "holding", "international", "global", "usa", "us", "europe",
    "technologies", "technology", "innovations", "ventures", "advanced", "corporation",
    "company", "industries", "products", "development", "clinical", "r", "d", "and", "the",
    "of",
})  # fmt: skip


_COMPANY_WORDS = _GENERIC_WORDS - {"and", "the", "of", "r", "d", "us", "usa", "life", "group"}


_INSTITUTION_WORDS = frozenset({
    "foundation", "fund", "university", "universitet", "universite", "universidad", "hospital",
    "hospitals", "institute", "institut", "instituto", "center", "centre", "college", "school",
    "clinic", "faculty", "department", "ministry", "council", "association", "society", "trust",
})  # fmt: skip


def _looks_like_company(sponsor_name: str, alias: str) -> bool:
    """Whether a sponsor that contains ``alias`` is the company, when the searched name had a
    legal form: ``"Merus B.V."`` for ``"Merus N.V."``, but not ``"Adela Drozdova"`` (a person)
    for ``"Adela, Inc."``. Yes when the sponsor is just the name, has a legal form itself, or
    has a company word (Pharma, Bio, Therapeutics...), and is not a foundation, university,
    hospital or similar."""
    bare = _norm(strip_legal_suffix(sponsor_name))
    if bare == alias:
        return True
    words = set(bare.split()) - set(alias.split())
    if words & _INSTITUTION_WORDS:
        return False  # "Novo Nordisk Foundation Center..." is not Novo Nordisk A/S
    return bare != _norm(sponsor_name) or bool(words & _COMPANY_WORDS)


def fallback_names(name: str) -> list[str]:
    """Shorter names to try when a company's own name finds no trials, most specific first.

    Generic words are dropped from the end one at a time (``"HOOKIPA Pharma Inc."`` →
    ``"HOOKIPA"``), then the longest word that is not generic is tried on its own
    (``"Alumis Bio Pharma Group"`` → ``"Alumis"``). Words shorter than four letters are never
    tried alone. A short or common word can match unrelated sponsors, so check the
    ``sponsor_name`` of what these find.
    """
    base = strip_legal_suffix(name)
    words = re.findall(r"[^\W_]+", base)
    out: list[str] = []
    keep = len(words)
    while keep > 1 and words[keep - 1].casefold() in _GENERIC_WORDS:
        keep -= 1
        if keep == 1 and len(words[0]) < 4:
            break  # "Sun" alone matches too much
        if len(words[keep - 1]) == 1:
            continue  # "Galderma R" (of "R&D") is not a name
        pos = 0
        for w in words[:keep]:
            pos = base.index(w, pos) + len(w)
        out.append(base[:pos].strip().rstrip(" ,.;:&-/"))
    distinctive = [w for w in words if w.casefold() not in _GENERIC_WORDS and len(w) >= 4]
    if distinctive:
        out.append(max(distinctive, key=len))
    seen = {_norm(base)}
    unique = []
    for n in out:
        if _norm(n) not in seen:
            seen.add(_norm(n))
            unique.append(n)
    return unique


@dataclass(frozen=True, slots=True)
class Company:
    """A company and the other names it registers trials under.

    Matching is by whole words, ignoring case, punctuation and the legal form:
    ``Company("Acme")`` matches ``"Acme-Bio"`` and ``"Acme Research & Development, LLC"`` but
    not ``"Acmes Clinic"``, and ``Company("Merus N.V.")`` matches ``"Merus B.V."``. Use
    ``exact=True`` to require the whole sponsor name, legal form included, to equal the name
    or an alias.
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

    @property
    def search_names(self) -> tuple[str, ...]:
        """The names as searched: without legal forms (unless ``exact``), duplicates dropped."""
        names = self.names if self.exact else tuple(strip_legal_suffix(n) for n in self.names)
        seen: set[str] = set()
        out = []
        for n in names:
            key = _norm(n)
            if key and key not in seen:
                seen.add(key)
                out.append(n)
        return tuple(out)

    def matches(self, sponsor_name: str) -> bool:
        sponsor = _norm(sponsor_name)
        if not sponsor:
            return False
        if self.exact:
            return any(sponsor == _norm(n) for n in self.names if _norm(n))
        for n in self.names:
            alias = _norm(strip_legal_suffix(n))
            if not alias or f" {alias} " not in f" {sponsor} ":
                continue
            if alias == _norm(n) or _looks_like_company(sponsor_name, alias):
                return True
        return False

    def spons_query(self) -> str:
        """Essie expression for ``query.spons``: every name quoted, OR-ed together, legal forms
        dropped (unless ``exact``)."""
        names = self.names if self.exact else self.search_names
        return " OR ".join(f'"{n.replace(chr(34), "")}"' for n in names)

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
            "official_title": s.official_title,
            "acronym": s.acronym,
            "overall_status": s.overall_status,
            "phases": sep.join(s.phases),
            "study_type": s.study_type,
            "intervention_model": s.intervention_model,
            "masking": s.masking,
            "start_date": s.start_date.date if s.start_date else None,
            "primary_completion_date": (
                s.primary_completion_date.date if s.primary_completion_date else None
            ),
            "enrollment": s.enrollment,
            "conditions": sep.join(s.conditions),
            "healthy_volunteers": s.healthy_volunteers,
            "sex": s.sex,
            "minimum_age": s.minimum_age,
            "maximum_age": s.maximum_age,
            "age_groups": sep.join(s.std_ages),
            "interventions": sep.join(f"{i.type}: {i.name}" for i in s.interventions),
            "intervention_arm_roles": sep.join(s.arm_role(i) or "" for i in s.interventions),
            "intervention_descriptions": sep.join(
                _one_line(i.description, sep) for i in s.interventions
            ),
            "routes": sep.join(route_hints(*drug_intervention_text(s))),
            "modality_hints": sep.join(modality_hints(*study_text(s))),
            "primary_outcomes": sep.join(_one_line(o, sep) for o in s.primary_outcomes),
            "countries": sep.join(s.countries),
            "site_count": s.site_count,
            "lead_sponsor": s.lead_sponsor.name if s.lead_sponsor else None,
            "collaborators": sep.join(c.name for c in s.collaborators),
            "url": s.url,
        }


def _one_line(text: str | None, sep: str) -> str:
    """Free text on one line, without ``sep``, so a joined column splits back into one entry
    per intervention."""
    return " ".join((text or "").replace(sep, " ").split())


def _dedupe(rows: Iterable[TrialSponsor]) -> list[TrialSponsor]:
    seen: set[tuple[str | None, str, str]] = set()
    out = []
    for r in rows:
        key = (r.nct_id, r.company.casefold(), r.role)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def _company_rows(
    ct: CTGovClient,
    company: Company,
    searched: Company,
    *,
    query: StudyQuery | None,
    fields: Sequence[str] | None,
    max_studies: int | None,
) -> list[TrialSponsor]:
    """Trials found by searching ``searched``'s names, credited to ``company``."""
    q = (query or StudyQuery()).replace(query_spons=searched.spons_query())
    if fields is not None:
        q = q.replace(fields=list(fields))
    label = " | ".join(searched.search_names)
    n_studies = 0
    rows: list[TrialSponsor] = []
    for study in ct.iter_studies(q, max_studies=max_studies):
        n_studies += 1
        rows.extend(
            TrialSponsor(
                company=company.name,
                sponsor_name=sponsor.name,
                role=role,
                sponsor_class=sponsor.agency_class,
                study=study,
                query=label,
            )
            for sponsor, role in study.sponsors
            if searched.matches(sponsor.name)
        )
    rows = _dedupe(rows)
    log.info("%s (searched as %s): %d studies returned, %d sponsor matches",
             company.name, label, n_studies, len(rows))  # fmt: skip
    return rows


def trials_for_companies(
    companies: Iterable[Company | str],
    *,
    client: CTGovClient | None = None,
    query: StudyQuery | None = None,
    max_studies: int | None = None,
    fields: Sequence[str] | None = PIPELINE_FIELDS,
    fallback: bool = False,
) -> list[TrialSponsor]:
    """Every trial where a company is the lead sponsor or a collaborator.

    Args:
        companies: names or :class:`Company` objects (with aliases). Legal forms are ignored
            (``"Merus N.V."`` finds ``"Merus B.V."``).
        client: reuse a client (default: a new one with default settings).
        query: extra search parameters to combine, e.g.
            ``StudyQuery(filter_advanced="AREA[Phase](PHASE2 OR PHASE3)")``.
        max_studies: cap per company.
        fields: record parts to fetch; ``None`` for full records.
        fallback: when a company's names find nothing, try shorter forms of its main name
            (:func:`fallback_names`: ``"HOOKIPA Pharma Inc."`` → ``"HOOKIPA"``) and keep the
            first that finds trials. Off by default, because a short name can match unrelated
            sponsors; each row's ``query`` says which name found it.

    Returns:
        One :class:`TrialSponsor` per (trial, company, role). ``query`` is the name that was
        searched, as sent (legal form dropped).
    """
    own_client = client is None
    ct = client or CTGovClient()
    try:
        rows: list[TrialSponsor] = []
        for item in companies:
            company = item if isinstance(item, Company) else Company(item)

            def search(searched: Company, company: Company = company) -> list[TrialSponsor]:
                return _company_rows(ct, company, searched, query=query, fields=fields,
                                     max_studies=max_studies)  # fmt: skip

            found = search(company)
            if not found and fallback and not company.exact:
                for alt in fallback_names(company.name):
                    found = search(Company(alt))
                    if found:
                        log.warning("%s: no trials under that name; found %d rows as %r",
                                    company.name, len(found), alt)  # fmt: skip
                        break
            rows.extend(found)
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
