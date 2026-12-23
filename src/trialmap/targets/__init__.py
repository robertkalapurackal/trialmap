# SPDX-License-Identifier: Apache-2.0
"""Drug targets and mechanisms of action (Open Targets Platform).

Two directions:

- drug → targets: :meth:`OpenTargetsClient.drug` (``"dupilumab"`` → IL4R antagonist), or
  :class:`trialmap.rwe.MechanismSource` for target columns on landscapes and pipelines;
- target → drugs: :meth:`OpenTargetsClient.target_drugs` (IL13 → lebrikizumab, tralokinumab…),
  or ``landscape("IL13", by="target")`` for their trials.

- disease → targets and drugs: :meth:`OpenTargetsClient.disease_targets` and
  :meth:`~OpenTargetsClient.disease_drugs`, the input of :mod:`trialmap.repurposing`.

Open Targets data is CC0; its mechanisms come from ChEMBL.
"""

from .opentargets import (
    CLINICAL_DATATYPES,
    INHIBITING_ACTIONS,
    OPEN_TARGETS_URL,
    STAGE_ORDER,
    AmbiguousDiseaseError,
    Disease,
    DiseaseNotFoundError,
    DiseaseResolutionError,
    DrugInfo,
    Indication,
    Mechanism,
    OpenTargetsClient,
    OpenTargetsError,
    Target,
    TargetAssociation,
    action_matcher,
    stage_rank,
)

__all__ = [
    "CLINICAL_DATATYPES",
    "INHIBITING_ACTIONS",
    "OPEN_TARGETS_URL",
    "STAGE_ORDER",
    "AmbiguousDiseaseError",
    "Disease",
    "DiseaseNotFoundError",
    "DiseaseResolutionError",
    "DrugInfo",
    "Indication",
    "Mechanism",
    "OpenTargetsClient",
    "OpenTargetsError",
    "Target",
    "TargetAssociation",
    "action_matcher",
    "stage_rank",
]
