# SPDX-License-Identifier: Apache-2.0
"""Drug targets and mechanisms of action (Open Targets Platform).

Two directions:

- drug → targets: :meth:`OpenTargetsClient.drug` (``"dupilumab"`` → IL4R antagonist), or
  :class:`trialmap.rwe.MechanismSource` for target columns on landscapes and pipelines;
- target → drugs: :meth:`OpenTargetsClient.target_drugs` (IL13 → lebrikizumab, tralokinumab…),
  or ``landscape("IL13", by="target")`` for their trials.

Open Targets data is CC0; its mechanisms come from ChEMBL.
"""

from .opentargets import (
    OPEN_TARGETS_URL,
    STAGE_ORDER,
    DrugInfo,
    Mechanism,
    OpenTargetsClient,
    OpenTargetsError,
    Target,
)

__all__ = [
    "OPEN_TARGETS_URL",
    "STAGE_ORDER",
    "DrugInfo",
    "Mechanism",
    "OpenTargetsClient",
    "OpenTargetsError",
    "Target",
]
