# SPDX-License-Identifier: Apache-2.0
"""Build a company × asset pipeline from ClinicalTrials.gov trial data."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import io
import time

import streamlit as st
from utils.brand import BLUE, FAVICON
from utils.db import connect, record

from trialmap import CTGovClient
from trialmap.assets import AssetResolver, ChemblResolver, PubChemResolver
from trialmap.companies import Company, trials_for_companies
from trialmap.exceptions import TrialmapError
from trialmap.pipeline import build_pipeline

st.set_page_config(page_title="Company Pipeline · trialmap", page_icon=FAVICON, layout="wide")

st.title("Company Pipeline")
st.caption(
    "Enter sponsor names to build a company × drug asset pipeline from live "
    "ClinicalTrials.gov data."
)

# ── inputs ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Options")
    resolve_drugs = st.checkbox("Resolve drug names (ChEMBL → PubChem)", value=True)
    max_studies = st.slider("Max studies per company", 10, 500, 200, 10)
    st.caption(
        "One company per line. Add aliases after `|`, e.g.\n`NIAID | National Institute of Allergy`"
    )

companies_input = st.text_area(
    "Company names (one per line)",
    placeholder="National Cancer Institute\nPfizer\nNovartis Pharmaceuticals | Novartis AG",
    height=180,
)

uploaded = st.file_uploader("Or upload a .txt file (one company per line)", type=["txt"])

run_btn = st.button("Build Pipeline", type="primary")

# ── run ───────────────────────────────────────────────────────────────────────
if run_btn:
    lines: list[str] = []
    if companies_input.strip():
        lines += [
            ln for ln in companies_input.splitlines() if ln.strip() and not ln.startswith("#")
        ]
    if uploaded is not None:
        lines += [
            ln
            for ln in uploaded.read().decode("utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")
        ]

    if not lines:
        st.warning("Enter at least one company name.")
        st.stop()

    companies = [Company.parse(ln) for ln in lines]
    db = connect()
    t0 = time.monotonic()

    with st.status("Building pipeline…", expanded=True) as _status:
        try:
            with CTGovClient() as ct:
                st.write(f"Fetching trials for {len(companies)} company/companies…")
                rows = trials_for_companies(companies, client=ct, max_studies=max_studies)
            st.write(f"Found {len(rows)} trial row(s).")

            if not rows:
                _status.update(label="No trials found", state="error")
                st.warning("No trials found for the given companies.")
                st.stop()

            if resolve_drugs:
                st.write("Resolving drug codes via ChEMBL → PubChem (may take 20–60 s)…")
                chain = [ChemblResolver(), PubChemResolver()]
                with AssetResolver(chain) as resolver:
                    pipeline = build_pipeline(rows, resolver)
            else:
                st.write("Building pipeline (no drug resolution)…")
                pipeline = build_pipeline(rows)

            elapsed = int((time.monotonic() - t0) * 1000)
            _status.update(
                label=(
                    f"Pipeline ready — {len(pipeline.assets)} assets, {len(rows)} trials "
                    f"({elapsed / 1000:.0f} s)"
                ),
                state="complete",
                expanded=False,
            )
        except TrialmapError as exc:
            _status.update(label="Pipeline build failed", state="error")
            st.error(f"Error: {exc}")
            st.stop()
    record(
        db,
        "pipeline",
        {"companies": [c.name for c in companies], "resolve": resolve_drugs},
        len(pipeline.assets),
        elapsed,
    )
    st.session_state["pipeline"] = pipeline
    st.session_state["pipeline_rows"] = rows

# ── results ───────────────────────────────────────────────────────────────────
if "pipeline" in st.session_state:
    import pandas as pd

    pipeline = st.session_state["pipeline"]
    trial_rows = st.session_state["pipeline_rows"]

    n_trials = len({r.nct_id for r in trial_rows})
    n_assets = len(pipeline.assets)
    n_resolved = sum(a.resolved for a in pipeline.assets)

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Trials", n_trials)
    col2.metric("Drug assets", n_assets)
    col3.metric("Resolved", n_resolved)
    col4.metric("Need review", n_assets - n_resolved)

    tab_assets, tab_drugs, tab_trials = st.tabs(["Assets", "Drugs", "Trials"])

    # ── assets tab ────────────────────────────────────────────────────────────
    with tab_assets:
        asset_df = pd.DataFrame(pipeline.asset_rows())
        if not asset_df.empty:
            st.dataframe(asset_df, width="stretch", hide_index=True)
            csv = io.StringIO()
            asset_df.to_csv(csv, index=False)
            st.download_button(
                "Download assets CSV",
                data=csv.getvalue().encode(),
                file_name="trialmap_assets.csv",
                mime="text/csv",
            )

    # ── drugs tab ─────────────────────────────────────────────────────────────
    with tab_drugs:
        drug_df = pd.DataFrame(pipeline.drug_rows())
        if not drug_df.empty:
            st.dataframe(drug_df, width="stretch", hide_index=True)
            csv = io.StringIO()
            drug_df.to_csv(csv, index=False)
            st.download_button(
                "Download drugs CSV",
                data=csv.getvalue().encode(),
                file_name="trialmap_drugs.csv",
                mime="text/csv",
            )

    # ── trials tab ────────────────────────────────────────────────────────────
    with tab_trials:
        trial_data = [r.to_row() for r in trial_rows]
        trial_df = pd.DataFrame(trial_data)
        st.dataframe(trial_df, width="stretch", hide_index=True)
        csv = io.StringIO()
        trial_df.to_csv(csv, index=False)
        st.download_button(
            "Download trials CSV",
            data=csv.getvalue().encode(),
            file_name="trialmap_trials.csv",
            mime="text/csv",
        )

    # ── company breakdown ─────────────────────────────────────────────────────
    if pipeline.assets:
        st.divider()
        st.markdown("#### Assets by company")
        import plotly.express as px

        company_counts = (
            pd.DataFrame(pipeline.asset_rows())
            .groupby("company")["asset"]
            .count()
            .reset_index()
            .rename(columns={"asset": "assets"})
            .sort_values("assets", ascending=True)
        )
        fig = px.bar(
            company_counts,
            x="assets",
            y="company",
            orientation="h",
            labels={"assets": "Drug assets", "company": ""},
            color_discrete_sequence=[BLUE],
        )
        fig.update_layout(
            margin={"l": 0, "r": 0, "t": 20, "b": 0}, height=max(250, len(company_counts) * 32)
        )
        st.plotly_chart(fig, width="stretch")
