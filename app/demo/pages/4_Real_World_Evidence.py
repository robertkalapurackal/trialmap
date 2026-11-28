# SPDX-License-Identifier: Apache-2.0
"""Real-world evidence: FDA approvals, FAERS adverse events, PubMed counts."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import io
import os
import time

import streamlit as st
from utils.brand import FAVICON, TEAL
from utils.db import connect, record

from trialmap.exceptions import TrialmapError
from trialmap.rwe import RweCollector

st.set_page_config(page_title="Real-World Evidence · trialmap", page_icon=FAVICON, layout="wide")

st.title("Real-World Evidence")
st.caption(
    "FDA approvals, FAERS adverse-event reports, PubMed publication counts and "
    "ClinicalTrials.gov observational studies — all from free public APIs."
)
st.warning(
    "FAERS adverse-event counts are **signals, not patient rates**. "
    "They count MedWatch reports submitted over the drug's entire history. "
    "Do not use this data for clinical decision-making.",
    icon=":material/warning:",
)

# ── inputs ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Options")
    sources_sel = st.multiselect(
        "Evidence sources",
        ["FDA Approvals", "FAERS Adverse Events", "PubMed", "CTGov Observational"],
        default=["FDA Approvals", "FAERS Adverse Events", "PubMed", "CTGov Observational"],
    )
    use_cache = st.checkbox("Use disk cache", value=True)
    openfda_key = st.text_input(
        "OpenFDA API key (optional)",
        type="password",
        placeholder="Raises rate limits from 240 → 1000 req/min",
    )
    ncbi_key = st.text_input(
        "NCBI API key (optional)", type="password", placeholder="Raises PubMed rate limits"
    )

drug_input = st.text_area(
    "Drug names (one per line — use INN where possible)",
    placeholder="methotrexate\nbevacizumab\nimatinib",
    height=120,
)

fetch_btn = st.button("Fetch Evidence", type="primary")

# ── run ───────────────────────────────────────────────────────────────────────
if fetch_btn:
    names = [n.strip() for n in drug_input.splitlines() if n.strip()]
    if not names:
        st.warning("Enter at least one drug name.")
        st.stop()
    if not sources_sel:
        st.warning("Select at least one source.")
        st.stop()

    # Map UI labels → source classes
    from trialmap.rwe import (
        CtgovObservationalSource,
        FdaAdverseEventsSource,
        FdaApprovalsSource,
        PubMedSource,
    )

    _src_map = {
        "FDA Approvals": lambda: FdaApprovalsSource(
            api_key=openfda_key or os.environ.get("OPENFDA_API_KEY") or None
        ),
        "FAERS Adverse Events": lambda: FdaAdverseEventsSource(
            api_key=openfda_key or os.environ.get("OPENFDA_API_KEY") or None
        ),
        "PubMed": lambda: PubMedSource(api_key=ncbi_key or os.environ.get("NCBI_API_KEY") or None),
        "CTGov Observational": CtgovObservationalSource,
    }
    sources = [_src_map[s]() for s in sources_sel]

    db = connect()
    t0 = time.monotonic()

    profiles = []
    with st.status(f"Fetching evidence for {len(names)} drug(s)…", expanded=True) as _status:
        try:
            with RweCollector(sources=sources, cache=use_cache) as collector:
                for name in names:
                    st.write(f"**{name}** — {', '.join(sources_sel)}…")
                    profiles.append(collector.collect(name))
            elapsed = int((time.monotonic() - t0) * 1000)
            _status.update(
                label=f"Evidence collected for {len(profiles)} drug(s) in {elapsed / 1000:.1f} s",
                state="complete",
                expanded=False,
            )
        except TrialmapError as exc:
            _status.update(label="Fetch failed", state="error")
            st.error(f"Evidence error: {exc}")
            st.stop()
    record(db, "rwe", {"names": names, "sources": sources_sel}, len(profiles), elapsed)
    st.session_state["rwe_profiles"] = profiles

# ── results ───────────────────────────────────────────────────────────────────
if "rwe_profiles" in st.session_state:
    import pandas as pd
    import plotly.express as px

    profiles = st.session_state["rwe_profiles"]

    for profile in profiles:
        st.subheader(profile.drug)

        if profile.errors:
            st.error(f"Sources with errors (try again later): {', '.join(profile.errors)}")

        if not profile.evidence:
            st.info("No evidence returned.")
            continue

        # ── metric tiles ──────────────────────────────────────────────────────
        fda_app = profile.get("fda_approvals")
        faers = profile.get("fda_adverse_events")
        pubmed = profile.get("pubmed")
        ctgov_obs = profile.get("ctgov_observational")

        metric_cols = st.columns(4)
        if fda_app:
            approved = fda_app.metrics.get("approved_us")
            first = fda_app.metrics.get("first_approval") or "—"
            metric_cols[0].metric(
                "FDA Approved (US)",
                "Yes" if approved else "No",
                delta=f"Since {first}" if approved and first != "—" else None,
            )
        if faers:
            metric_cols[1].metric(
                "FAERS Reports",
                f"{faers.metrics.get('n_reports', 0):,}",
                delta=f"{faers.metrics.get('n_serious', 0):,} serious",
                delta_color="off",
            )
        if pubmed:
            metric_cols[2].metric("PubMed Articles", f"{pubmed.metrics.get('n_articles', 0):,}")
        if ctgov_obs:
            metric_cols[3].metric(
                "Observational Studies",
                f"{ctgov_obs.metrics.get('n_studies', 0):,}",
                delta=f"{ctgov_obs.metrics.get('n_active', 0):,} active",
                delta_color="off",
            )

        # ── FAERS top reactions chart ─────────────────────────────────────────
        if faers and faers.items:
            with st.expander("Top FAERS reactions"):
                reactions_df = pd.DataFrame([dict(i) for i in faers.items[:15]])
                if not reactions_df.empty and "reaction" in reactions_df.columns:
                    fig = px.bar(
                        reactions_df,
                        x="count",
                        y="reaction",
                        orientation="h",
                        color_discrete_sequence=[TEAL],
                        labels={"count": "Reports", "reaction": ""},
                    )
                    fig.update_layout(margin={"l": 0, "r": 0, "t": 10, "b": 0}, height=350)
                    st.plotly_chart(fig, width="stretch")

        # ── raw metrics table ─────────────────────────────────────────────────
        with st.expander("All metrics"):
            for ev in profile.evidence:
                st.markdown(f"**{ev.source}**")
                st.json(dict(ev.metrics))
                if ev.url:
                    st.caption(f"Source: [{ev.url}]({ev.url})")

        st.divider()

    # ── combined download ─────────────────────────────────────────────────────
    all_rows = [p.to_row() for p in profiles]
    if all_rows:
        df_all = pd.DataFrame(all_rows)
        csv = io.StringIO()
        df_all.to_csv(csv, index=False)
        st.download_button(
            "Download all evidence CSV",
            data=csv.getvalue().encode(),
            file_name="trialmap_rwe.csv",
            mime="text/csv",
        )
