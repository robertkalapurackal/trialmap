# SPDX-License-Identifier: Apache-2.0
"""Drug-code → asset resolution.

>>> from trialmap.assets import AssetResolver                       # doctest: +SKIP
>>> AssetResolver().resolve("NSC 740").asset_name
'methotrexate'
"""

from .base import Resolution, Resolver
from .cache import MemoryCache, ResolutionCache, SQLiteCache, default_cache_path
from .names import (
    DRUG_INTERVENTION_TYPES,
    candidate_names,
    clean_name,
    is_drug_intervention,
    is_non_asset,
    normalize_key,
    split_combination,
)
from .resolver import DEFAULT_WORKERS, AssetResolver, DrugMatch
from .sources import ChemblResolver, MappingResolver, NciEvsResolver, PubChemResolver

__all__ = [
    "DEFAULT_WORKERS",
    "DRUG_INTERVENTION_TYPES",
    "AssetResolver",
    "ChemblResolver",
    "DrugMatch",
    "MappingResolver",
    "MemoryCache",
    "NciEvsResolver",
    "PubChemResolver",
    "Resolution",
    "ResolutionCache",
    "Resolver",
    "SQLiteCache",
    "candidate_names",
    "clean_name",
    "default_cache_path",
    "is_drug_intervention",
    "is_non_asset",
    "normalize_key",
    "split_combination",
]
