# SPDX-License-Identifier: Apache-2.0
"""Real-world evidence for drugs, from free public sources.

Example::

    from trialmap.rwe import RweCollector

    with RweCollector() as rwe:
        profile = rwe.collect("methotrexate")
    profile.get("fda_approvals").metrics["first_approval"]   # '1959-08-10'
    profile.to_row()                                         # one flat dict, for CSV

Sources: ClinicalTrials.gov observational studies, FDA approvals and labels (openFDA), FAERS
adverse-event reports (openFDA) and PubMed publication counts. Adverse-event reports are
signals, not rates: see :mod:`trialmap.rwe.sources`.

Opt-in: :class:`FdaExclusivitySource`, US patents and exclusivities from the FDA Orange and
Purple Books (see :mod:`trialmap.regulatory`), :class:`FdaCrlSource`, FDA Complete Response
Letters (rejections, and why), :class:`FdaLabelSource`, which body systems a US label's boxed
warning names, :class:`CtgovInterventionalSource`, interventional trials of a drug (in a
disease), and :class:`MechanismSource`, targets and mechanisms of action from Open Targets (see
:mod:`trialmap.targets`). :class:`PubMedSource` also takes a ``condition`` for drug-and-disease
paper counts. These feed :mod:`trialmap.repurposing`.
"""

from .base import Evidence, EvidenceSource, Scalar
from .cache import (
    EvidenceCache,
    MemoryEvidenceCache,
    SQLiteEvidenceCache,
    default_rwe_cache_path,
)
from .collector import PipelineRwe, RweCollector, RweProfile, pipeline_rwe
from .crl import FdaCrlSource
from .exclusivity import FdaExclusivitySource
from .label import BOXED_WARNING_ORGANS, FdaLabelSource, match_boxed_warning
from .mechanism import MechanismSource
from .sources import (
    RWE_FILTER,
    CtgovInterventionalSource,
    CtgovObservationalSource,
    FdaAdverseEventsSource,
    FdaApprovalsSource,
    PubMedSource,
)

__all__ = [
    "BOXED_WARNING_ORGANS",
    "RWE_FILTER",
    "CtgovInterventionalSource",
    "CtgovObservationalSource",
    "Evidence",
    "EvidenceCache",
    "EvidenceSource",
    "FdaAdverseEventsSource",
    "FdaApprovalsSource",
    "FdaCrlSource",
    "FdaExclusivitySource",
    "FdaLabelSource",
    "MechanismSource",
    "MemoryEvidenceCache",
    "PipelineRwe",
    "PubMedSource",
    "RweCollector",
    "RweProfile",
    "SQLiteEvidenceCache",
    "Scalar",
    "default_rwe_cache_path",
    "match_boxed_warning",
    "pipeline_rwe",
]
