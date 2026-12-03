# SPDX-License-Identifier: Apache-2.0
"""Built-in resolvers: ChEMBL, PubChem, NCI Thesaurus (EVS) and a user-supplied mapping.

Data-source terms (see README): ChEMBL is CC BY-SA 3.0 (attribution + share-alike when you
redistribute derived data); PubChem follows the NCBI usage policy (≤ 5 requests/second);
NCI Thesaurus is CC BY 4.0. Each :class:`Resolution` carries ``source``/``source_id``/``url``
so results can be attributed.
"""

from __future__ import annotations

import csv
import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from .._http import HttpClient
from ..exceptions import APIError, ResolverError
from .base import Resolution
from .names import normalize_key

__all__ = ["ChemblResolver", "MappingResolver", "NciEvsResolver", "PubChemResolver"]

log = logging.getLogger("trialmap.assets")


class _HttpResolver:
    """Shared plumbing: owns an :class:`HttpClient` unless one is passed in."""

    name: str = ""
    base_url: str = ""
    default_rate_limit: float = 5.0

    def __init__(
        self,
        *,
        http: HttpClient | None = None,
        base_url: str | None = None,
        rate_limit: float | None = None,
        timeout: float = 30.0,
        user_agent: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._owns_http = http is None
        self.http = http or HttpClient(
            base_url=(base_url or self.base_url).rstrip("/") + "/",
            timeout=timeout,
            rate_limit=rate_limit if rate_limit is not None else self.default_rate_limit,
            user_agent=user_agent,
            transport=transport,
            max_retries=3,
        )

    def lookup(self, name: str) -> Resolution | None:  # pragma: no cover - abstract
        raise NotImplementedError

    def close(self) -> None:
        if self._owns_http:
            self.http.close()

    def _call(self, method: str, url: str, **kw: Any) -> httpx.Response:
        try:
            return self.http.request(method, url, **kw)
        except (httpx.HTTPError, APIError) as exc:
            raise ResolverError(f"{self.name}: {exc}") from exc

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


class ChemblResolver(_HttpResolver):
    """Exact (case-insensitive) synonym match in ChEMBL — reliable for antibodies and
    research codes (``10-1074`` → zinlirvimab), and provides ``molecule_type``/``max_phase``.

    Uses the ``molecule_synonyms__molecule_synonym__iexact`` filter, then ``pref_name__iexact``.
    ChEMBL's free-text search is deliberately *not* used: it returns loose matches.
    """

    name = "chembl"
    base_url = "https://www.ebi.ac.uk/chembl/api/data"
    max_concurrency = 3
    """ChEMBL returns errors and timeouts under heavier parallel load, so :class:`AssetResolver`
    sends it at most this many requests at once."""
    _ONLY = (
        "molecule_chembl_id,pref_name,max_phase,molecule_type,molecule_hierarchy,molecule_synonyms"
    )

    def lookup(self, name: str) -> Resolution | None:
        for field in ("molecule_synonyms__molecule_synonym__iexact", "pref_name__iexact"):
            response = self._call(
                "GET",
                "molecule.json",
                params={field: name, "limit": "5", "only": self._ONLY, "format": "json"},
            )
            molecules = [m for m in response.json().get("molecules", []) if m.get("pref_name")]
            if molecules:
                return self._to_resolution(_pick_parent(molecules))
        return None

    @staticmethod
    def _to_resolution(m: Mapping[str, Any]) -> Resolution:
        chembl_id = str(m["molecule_chembl_id"])
        try:
            max_phase = float(m["max_phase"]) if m.get("max_phase") is not None else None
        except (TypeError, ValueError):
            max_phase = None
        synonyms = sorted(
            {
                str(s["molecule_synonym"])
                for s in m.get("molecule_synonyms") or []
                if s.get("molecule_synonym")
            }
        )
        return Resolution(
            asset_name=str(m["pref_name"]).lower(),
            source="chembl",
            source_id=chembl_id,
            url=f"https://www.ebi.ac.uk/chembl/explore/compound/{chembl_id}",
            molecule_type=m.get("molecule_type"),
            max_phase=max_phase,
            synonyms=tuple(synonyms),
        )


def _pick_parent(molecules: list[Mapping[str, Any]]) -> Mapping[str, Any]:
    """Prefer the parent compound over salts/forms when a synonym matches several records."""
    for m in molecules:
        hierarchy = m.get("molecule_hierarchy") or {}
        if hierarchy.get("parent_chembl_id") in (None, m.get("molecule_chembl_id")):
            return m
    return molecules[0]


_INN_TAGS = ("INN", "INN-English", "USAN")
_TAGGED = re.compile(r"^(?P<name>.+?)\s*\[(?P<tag>[^\]]+)\]$")


class PubChemResolver(_HttpResolver):
    """PubChem PUG REST name → synonyms. Good for small molecules and peptides
    (``NSC 740`` → methotrexate); antibodies are usually absent (a miss, not an error).

    The name is sent as a POST form field, which PubChem recommends for names containing
    ``/`` or other special characters. Rate-limited to 5 requests/second by default.
    """

    name = "pubchem"
    base_url = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
    default_rate_limit = 5.0

    def lookup(self, name: str) -> Resolution | None:
        response = self._call(
            "POST",
            "compound/name/synonyms/JSON",
            data={"name": name},
            ok_statuses=frozenset({400, 404}),
        )
        if response.status_code in (400, 404):
            return None
        infos = response.json().get("InformationList", {}).get("Information", [])
        info = next((i for i in infos if i.get("Synonym")), None)
        if info is None:
            return None
        synonyms: list[str] = [str(s) for s in info["Synonym"]]
        cid = info.get("CID")
        return Resolution(
            asset_name=preferred_synonym(synonyms).lower(),
            source="pubchem",
            source_id=f"CID{cid}" if cid else None,
            url=f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}" if cid else None,
            synonyms=tuple(synonyms[:25]),
        )


def preferred_synonym(synonyms: list[str]) -> str:
    """An ``[INN]``-tagged synonym if present (then INN-English, USAN), else PubChem's first
    synonym, which is its preferred name."""
    tagged: dict[str, str] = {}
    for s in synonyms:
        m = _TAGGED.match(s)
        if m and m["tag"] in _INN_TAGS:
            tagged.setdefault(m["tag"], m["name"].strip())
    for tag in _INN_TAGS:
        if tag in tagged:
            return tagged[tag]
    return synonyms[0]


class NciEvsResolver(_HttpResolver):
    """NCI Thesaurus via the EVS REST API, exact match on concept names *and* synonyms
    (``Triapine`` → triapine, C2242). Optional: not in the default chain.

    Uses ``type=match``; the ``contains`` mode is too noisy for code resolution.
    """

    name = "nci_evs"
    base_url = "https://api-evsrest.nci.nih.gov/api/v1"

    def lookup(self, name: str) -> Resolution | None:
        response = self._call(
            "GET",
            "concept/ncit/search",
            params={"term": name, "type": "match", "include": "synonyms", "pageSize": "5"},
        )
        concepts = [c for c in response.json().get("concepts", []) if c.get("active", True)]
        if not concepts:
            return None
        c = concepts[0]
        code = str(c["code"])
        synonyms = sorted({str(s["name"]) for s in c.get("synonyms") or [] if s.get("name")})
        return Resolution(
            asset_name=str(c["name"]).lower(),
            source="nci_evs",
            source_id=code,
            url=f"https://evsexplore.semantics.cancer.gov/evsexplore/concept/ncit/{code}",
            synonyms=tuple(synonyms),
        )


class MappingResolver:
    """Resolve from your own table, e.g. an internal pipeline list.

    Keys are matched ignoring case and punctuation (``ABC 2113`` = ``abc-2113``).

    >>> r = MappingResolver({"ABC-2113": "fooximab"})
    >>> r.lookup("abc 2113").asset_name
    'fooximab'
    """

    def __init__(self, mapping: Mapping[str, str], *, name: str = "mapping") -> None:
        self.name = name
        self._map = {normalize_key(k): v for k, v in mapping.items() if k and v}

    @classmethod
    def from_csv(
        cls,
        path: str | Path,
        *,
        name_column: str = "name",
        asset_column: str = "asset",
        name: str = "mapping",
    ) -> MappingResolver:
        """Load a CSV with (at least) a code/name column and an asset column."""
        with Path(path).open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = {name_column, asset_column} - set(reader.fieldnames or ())
            if missing:
                raise ValueError(f"{path}: missing column(s) {', '.join(sorted(missing))}")
            rows = {
                (r.get(name_column) or "").strip(): (r.get(asset_column) or "").strip()
                for r in reader
            }
        return cls(rows, name=name)

    def lookup(self, name: str) -> Resolution | None:
        asset = self._map.get(normalize_key(name))
        return Resolution(asset_name=asset, source=self.name, source_id=None) if asset else None

    def __repr__(self) -> str:
        return f"MappingResolver({len(self._map)} entries, name={self.name!r})"
