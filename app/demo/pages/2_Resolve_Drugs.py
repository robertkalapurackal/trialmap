# SPDX-License-Identifier: Apache-2.0
"""Resolve drug names and codes to canonical INNs."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import io
import time

import streamlit as st
from utils.brand import FAVICON, MISS_TINT, OK_TINT
from utils.db import connect, record

from trialmap.assets import AssetResolver, ChemblResolver, NciEvsResolver, PubChemResolver
from trialmap.exceptions import TrialmapError

st.set_page_config(page_title="Resolve Drugs · trialmap", page_icon=FAVICON, layout="wide")

st.title("Resolve Drugs")
st.caption("Map drug codes and study arm names to canonical INNs via ChEMBL → PubChem → NCI EVS.")

# ── inputs ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Options")
    resolver_opts = st.multiselect(
        "Resolver chain (tried in order)",
        options=["ChEMBL", "PubChem", "NCI EVS"],
        default=["ChEMBL", "PubChem"],
    )
    use_cache = st.checkbox("Use disk cache", value=True)
    st.caption("Cache stores hits 180 days, misses 30 days.")

drug_input = st.text_area(
    "Drug names / codes (one per line)",
    placeholder="NSC 740\n10-1074\ntriapine\nbevacizumab",
    height=150,
)

resolve_btn = st.button("Resolve", type="primary")

# ── run resolution ─────────────────────────────────────────────────────────────
if resolve_btn:
    names = [n.strip() for n in drug_input.splitlines() if n.strip()]
    if not names:
        st.warning("Enter at least one drug name or code.")
        st.stop()

    if not resolver_opts:
        st.warning("Select at least one resolver.")
        st.stop()

    _MAP = {"ChEMBL": ChemblResolver, "PubChem": PubChemResolver, "NCI EVS": NciEvsResolver}
    chain = [_MAP[r]() for r in resolver_opts]

    db = connect()
    t0 = time.monotonic()

    matches: list = []
    with st.status(f"Resolving {len(names)} drug(s)…", expanded=True) as _status:
        try:
            with AssetResolver(chain, cache=use_cache) as resolver:
                st.write(f"Looking up {', '.join(f'**{n}**' for n in names)}…")
                matches = resolver.resolve_many((name, ()) for name in names)
            elapsed = int((time.monotonic() - t0) * 1000)
            n_ok = sum(m.resolved for m in matches)
            _status.update(
                label=f"{n_ok}/{len(matches)} resolved in {elapsed / 1000:.1f} s",
                state="complete",
                expanded=False,
            )
        except TrialmapError as exc:
            _status.update(label="Resolution failed", state="error")
            st.error(f"Resolver error: {exc}")
            st.stop()

    record(db, "resolve", {"names": names, "resolvers": resolver_opts}, len(matches), elapsed)
    st.session_state["resolve_matches"] = matches

# ── results ───────────────────────────────────────────────────────────────────
if "resolve_matches" in st.session_state:
    matches = st.session_state["resolve_matches"]

    n_resolved = sum(m.resolved for m in matches)
    n_total = len(matches)

    col1, col2, col3 = st.columns(3)
    col1.metric("Total", n_total)
    col2.metric("Resolved", n_resolved, delta=None)
    col3.metric("Unresolved", n_total - n_resolved)

    rows = []
    for m in matches:
        r = m.resolution
        rows.append(
            {
                "input": m.intervention,
                "resolved": m.resolved,
                "asset_name": r.asset_name if r else "",
                "source": r.source if r else "—",
                "source_id": r.source_id if r else "",
                "molecule_type": r.molecule_type if r else "",
                "max_phase": r.max_phase if r else None,
                "matched_on": r.matched_on if r else "",
                "errors": ", ".join(m.errors) if m.errors else "",
            }
        )

    import pandas as pd

    df = pd.DataFrame(rows)

    # Colour-code resolved vs not
    def _highlight(row: pd.Series) -> list[str]:  # type: ignore[type-arg]
        if row["resolved"]:
            return [f"background-color: {OK_TINT}"] * len(row)
        return [f"background-color: {MISS_TINT}"] * len(row)

    st.dataframe(
        df.style.apply(_highlight, axis=1),
        width="stretch",
        hide_index=True,
    )

    csv_buf = io.StringIO()
    df.to_csv(csv_buf, index=False)
    st.download_button(
        "Download CSV",
        data=csv_buf.getvalue().encode(),
        file_name="trialmap_resolved.csv",
        mime="text/csv",
    )

    # ── detail expander ──────────────────────────────────────────────────────
    st.divider()
    with st.expander("Resolution detail"):
        for m in matches:
            r = m.resolution
            if r:
                st.markdown(
                    f"**{m.intervention}** → `{r.asset_name}` "
                    f"([{r.source} {r.source_id or ''}]({r.url or '#'}))  \n"
                    f"Type: {r.molecule_type or '—'}  |  Max phase: {r.max_phase or '—'}  \n"
                    f"Matched on: `{r.matched_on}`  \n"
                    f"Synonyms: {', '.join(r.synonyms[:8]) or '—'}"
                )
            else:
                note = f" _(errors: {', '.join(m.errors)})_" if m.errors else ""
                st.markdown(f"**{m.intervention}** → :material/warning: UNRESOLVED{note}")
            st.divider()
