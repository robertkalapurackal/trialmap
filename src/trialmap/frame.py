# SPDX-License-Identifier: Apache-2.0
"""Flatten studies into rows (plain dicts) or a pandas DataFrame.

The default is one row per study, with list fields joined by ``sep``. Use ``explode`` to get
one row per intervention / sponsor / condition instead, which keeps nested pairs together
(an intervention with *its* other names; a collaborator with *its* agency class) — the
information a flat CSV export loses.

pandas is optional: ``pip install "trialmap[pandas]"``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Literal

from .hints import (
    drug_intervention_text,
    intervention_text,
    modality_hints,
    route_hints,
    study_text,
)
from .models import Study

if TYPE_CHECKING:
    import pandas as pd

__all__ = ["Explode", "study_rows", "to_frame"]

Explode = Literal["interventions", "sponsors", "conditions"]


def _as_study(s: Study | Mapping[str, Any]) -> Study:
    return s if isinstance(s, Study) else Study.from_raw(s)


def _base_row(s: Study, sep: str) -> dict[str, Any]:
    return {
        "nct_id": s.nct_id,
        "brief_title": s.brief_title,
        "official_title": s.official_title,
        "acronym": s.acronym,
        "org_study_id": s.org_study_id,
        "organization": s.organization.full_name if s.organization else None,
        "overall_status": s.overall_status,
        "study_type": s.study_type,
        "phases": sep.join(s.phases),
        "allocation": s.allocation,
        "primary_purpose": s.primary_purpose,
        "intervention_model": s.intervention_model,
        "masking": s.masking,
        "enrollment": s.enrollment,
        "enrollment_type": s.enrollment_type,
        "start_date": s.start_date.date if s.start_date else None,
        "primary_completion_date": (
            s.primary_completion_date.date if s.primary_completion_date else None
        ),
        "completion_date": s.completion_date.date if s.completion_date else None,
        "first_post_date": s.first_post_date.date if s.first_post_date else None,
        "last_update_post_date": s.last_update_post_date.date if s.last_update_post_date else None,
        "lead_sponsor": s.lead_sponsor.name if s.lead_sponsor else None,
        "lead_sponsor_class": s.lead_sponsor.agency_class if s.lead_sponsor else None,
        "collaborators": sep.join(c.name for c in s.collaborators),
        "conditions": sep.join(s.conditions),
        "keywords": sep.join(s.keywords),
        "healthy_volunteers": s.healthy_volunteers,
        "sex": s.sex,
        "minimum_age": s.minimum_age,
        "maximum_age": s.maximum_age,
        "age_groups": sep.join(s.std_ages),
        "arm_types": sep.join(dict.fromkeys(a.type for a in s.arm_groups if a.type)),
        "interventions": sep.join(i.name for i in s.interventions),
        "intervention_types": sep.join(i.type or "" for i in s.interventions),
        "intervention_arm_roles": sep.join(s.arm_role(i) or "" for i in s.interventions),
        "routes": sep.join(route_hints(*drug_intervention_text(s))),
        "modality_hints": sep.join(modality_hints(*study_text(s))),
        "condition_mesh_terms": sep.join(s.condition_mesh_terms),
        "intervention_mesh_terms": sep.join(s.intervention_mesh_terms),
        "primary_outcomes": sep.join(
            " ".join(o.replace(sep, " ").split()) for o in s.primary_outcomes
        ),
        "countries": sep.join(s.countries),
        "site_count": s.site_count,
        "has_results": s.has_results,
        "url": s.url,
    }


def study_rows(
    studies: Iterable[Study | Mapping[str, Any]],
    *,
    explode: Explode | None = None,
    sep: str = "|",
) -> list[dict[str, Any]]:
    """Flatten studies (typed or raw dicts) into a list of row dicts. No pandas needed."""
    rows: list[dict[str, Any]] = []
    for item in studies:
        s = _as_study(item)
        base = _base_row(s, sep)
        if explode is None:
            rows.append(base)
        elif explode == "interventions":
            for i in s.interventions or (None,):
                rows.append(
                    {
                        **base,
                        "intervention_type": i.type if i else None,
                        "intervention_name": i.name if i else None,
                        "intervention_other_names": sep.join(i.other_names) if i else None,
                        "intervention_description": i.description if i else None,
                        "intervention_routes": sep.join(route_hints(*intervention_text(i)))
                        if i
                        else None,
                        "intervention_arm_role": s.arm_role(i) if i else None,
                        "intervention_arm_types": sep.join(s.arm_types(i)) if i else None,
                    }
                )
        elif explode == "sponsors":
            for sponsor, role in s.sponsors or ((None, None),):
                rows.append(
                    {
                        **base,
                        "sponsor_name": sponsor.name if sponsor else None,
                        "sponsor_class": sponsor.agency_class if sponsor else None,
                        "sponsor_role": role,
                    }
                )
        elif explode == "conditions":
            for cond in s.conditions or (None,):
                rows.append({**base, "condition": cond})
        else:
            raise ValueError(
                f"explode must be one of interventions/sponsors/conditions: {explode!r}"
            )
    return rows


def require_pandas() -> Any:
    try:
        import pandas
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise ImportError(
            'pandas is required for DataFrame output: pip install "trialmap[pandas]"'
        ) from exc
    return pandas


def to_frame(
    studies: Iterable[Study | Mapping[str, Any]],
    *,
    explode: Explode | None = None,
    sep: str = "|",
) -> pd.DataFrame:
    """Flatten studies into a :class:`pandas.DataFrame` (see :func:`study_rows`)."""
    pandas = require_pandas()
    frame: pd.DataFrame = pandas.DataFrame(study_rows(studies, explode=explode, sep=sep))
    return frame
