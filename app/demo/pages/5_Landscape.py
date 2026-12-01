# SPDX-License-Identifier: Apache-2.0
"""Landscape: one search across trials, companies, drugs and evidence, as one pivotable table."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))  # make utils importable

import io
import os
import time

import pandas as pd
import plotly.express as px
import streamlit as st
from utils.brand import BLUE, BLUE_LIGHT, BLUE_MID, FAVICON, NAVY, TEAL
from utils.db import connect, record

from trialmap import CTGovClient
from trialmap.assets import AssetResolver, ChemblResolver, PubChemResolver
from trialmap.exceptions import TrialmapError
from trialmap.landscape import DIMENSIONS, MEASURES, Landscape, landscape

st.set_page_config(page_title="Landscape · trialmap", page_icon=FAVICON, layout="wide")

st.title("Landscape")
st.caption(
    "One search runs Search Trials, Resolve Drugs, Company Pipeline and, optionally, "
    "Real-World Evidence, and joins the results into one table you can pivot."
)

DIM_LABELS = {
    "company": "Company",
    "role": "Sponsor role",
    "sponsor_class": "Sponsor class",
    "drug": "Drug",
    "resolved": "Drug resolved",
    "molecule_type": "Molecule type",
    "phase": "Phase",
    "status": "Status",
    "study_type": "Study type",
    "start_year": "Start year",
    "condition": "Condition",
}
MEASURE_LABELS = {
    "trials": "Trials (distinct)",
    "enrollment": "Enrollment",
    "drugs": "Drugs (distinct)",
    "companies": "Companies (distinct)",
}
MODES = {
    "Disease": ("disease", '"atopic dermatitis"'),
    "Keyword": ("keyword", "CAR-T"),
    "Drug": ("drug", "dupilumab"),
    "Company": ("company", "Novartis | Novartis Pharmaceuticals"),
}

# ── inputs ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Search options")
    mode = st.radio("Search by", list(MODES), index=0, horizontal=True)
    max_studies = st.slider("Max trials", min_value=20, max_value=500, value=100, step=10)
    all_sponsors = st.checkbox(
        "Include academic and government sponsors",
        value=False,
        disabled=mode == "Company",
        help="By default only industry sponsors are kept for keyword, disease and drug searches.",
    )
    resolve = st.checkbox("Resolve drug names (ChEMBL → PubChem)", value=True)
    with_rwe = st.checkbox(
        "Add real-world evidence", value=False, disabled=not resolve, help="Needs drug names."
    )
    rwe_top = st.slider("Drugs to look up", 5, 50, 10, 5, disabled=not (with_rwe and resolve))
    use_cache = st.checkbox("Use disk cache", value=True)

by, placeholder = MODES[mode]
query = st.text_input(
    "Company name (aliases after |)" if by == "company" else f"{mode} search",
    placeholder=placeholder,
    help='Quote phrases for an exact match, e.g. "atopic dermatitis". OR works too.',
)
run = st.button("Explore", type="primary")

# ── run ───────────────────────────────────────────────────────────────────────
if run:
    if not query.strip():
        st.warning("Enter something to search for.")
        st.stop()

    db = connect()
    t0 = time.monotonic()
    with st.status("Building the landscape…", expanded=True) as status:
        resolver = (
            AssetResolver([ChemblResolver(), PubChemResolver()], cache=use_cache)
            if resolve
            else None
        )
        collector = None
        if with_rwe and resolve:
            from trialmap.rwe import (
                CtgovObservationalSource,
                FdaAdverseEventsSource,
                FdaApprovalsSource,
                PubMedSource,
                RweCollector,
            )

            fda_key = os.environ.get("OPENFDA_API_KEY") or None
            collector = RweCollector(
                [
                    FdaApprovalsSource(api_key=fda_key),
                    FdaAdverseEventsSource(api_key=fda_key),
                    PubMedSource(api_key=os.environ.get("NCBI_API_KEY") or None),
                    CtgovObservationalSource(),
                ],
                cache=use_cache,
            )
        st.write(f"Searching ClinicalTrials.gov ({mode.lower()}: {query})…")
        if resolve:
            st.write("Resolving drug names (the first run of a topic can take a minute)…")
        if collector is not None:
            st.write(f"Collecting evidence for the top {rwe_top} drugs…")
        try:
            with CTGovClient() as ct:
                result = landscape(
                    query,
                    by=by,
                    client=ct,
                    resolver=resolver,
                    collector=collector,
                    rwe_top=rwe_top,
                    max_studies=max_studies,
                    sponsor_classes=None if all_sponsors else ("INDUSTRY",),
                )
        except TrialmapError as exc:
            status.update(label="Search failed", state="error")
            st.error(f"Error: {exc}")
            st.stop()
        finally:
            if resolver is not None:
                resolver.close()
            if collector is not None:
                collector.close()
        elapsed = int((time.monotonic() - t0) * 1000)
        summary = result.summary()
        status.update(
            label=(
                f"{summary['trials']} trials, {summary['companies']} companies, "
                f"{summary['drugs']} drugs in {elapsed / 1000:.0f} s"
            ),
            state="complete",
            expanded=False,
        )

    record(
        db,
        "landscape",
        {"query": query, "by": by, "max_studies": max_studies, "rwe": bool(collector)},
        summary["trials"],
        elapsed,
    )
    st.session_state["landscape"] = result

# ── results ───────────────────────────────────────────────────────────────────
ls: Landscape | None = st.session_state.get("landscape")
if ls is None:
    st.info(
        'Try a disease such as `"atopic dermatitis"`, a drug such as `dupilumab`, or a '
        "company such as `Novartis | Novartis Pharmaceuticals`."
    )
    st.stop()

if not ls.rows:
    st.warning("No matching trials. Try a broader search, or include academic sponsors.")
    st.stop()

summary = ls.summary()
tiles = [
    ("Trials", summary["trials"]),
    ("Companies", summary["companies"]),
    ("Drugs", summary["drugs"]),
    ("Resolved drugs", summary["resolved_drugs"]),
    ("Conditions", summary["conditions"]),
]
if "fda_approved" in summary:
    tiles.append(("FDA-approved drugs", summary["fda_approved"]))
for col, (label, value) in zip(st.columns(len(tiles)), tiles, strict=True):
    col.metric(label, f"{value:,}")

tab_pivot, tab_tree, tab_drugs, tab_trials, tab_rows = st.tabs(
    ["Pivot", "Treemap", "Drugs", "Trials", "All rows"]
)

# ── pivot ─────────────────────────────────────────────────────────────────────
with tab_pivot:
    c1, c2, c3, c4 = st.columns([1, 1, 1, 1])
    index = c1.selectbox(
        "Rows", DIMENSIONS, index=DIMENSIONS.index("company"), format_func=DIM_LABELS.get
    )
    col_options = [None, *[d for d in DIMENSIONS if d != index]]
    columns = c2.selectbox(
        "Columns",
        col_options,
        index=col_options.index("phase") if "phase" in col_options else 0,
        format_func=lambda d: "(none)" if d is None else DIM_LABELS[d],
    )
    measure = c3.selectbox("Measure", MEASURES, format_func=MEASURE_LABELS.get)
    top = c4.number_input("Show top", min_value=5, max_value=500, value=25, step=5)

    table = pd.DataFrame(ls.pivot(index, columns, measure, top=int(top)))
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        column_config={index: st.column_config.TextColumn(DIM_LABELS[index], pinned=True)},
    )
    st.caption(
        "Totals count distinct trials, drugs or companies, so a total can be smaller than "
        "the sum of its row."
    )
    if columns is not None and len(table) > 1:
        cells = table.set_index(index).drop(columns="total")
        fig = px.imshow(
            cells,
            aspect="auto",
            color_continuous_scale=["#FFFFFF", BLUE_LIGHT, BLUE_MID, BLUE, NAVY],
            labels={"color": MEASURE_LABELS[measure], "x": DIM_LABELS[columns], "y": ""},
            text_auto=True,
        )
        fig.update_layout(
            margin={"l": 0, "r": 0, "t": 10, "b": 0}, height=max(300, 28 * len(cells) + 80)
        )
        st.plotly_chart(fig, width="stretch")

# ── treemap ───────────────────────────────────────────────────────────────────
with tab_tree:
    pairs: dict[tuple[str, str], set[str]] = {}
    for r in ls.rows:
        if r.drug:
            pairs.setdefault((r.company, r.drug), set()).add(r.nct_id)
    if not pairs:
        st.info("No drugs to show: the trials found have no drug or biologic interventions.")
    else:
        tree = pd.DataFrame(
            [{"company": c, "drug": d, "trials": len(ids)} for (c, d), ids in pairs.items()]
        )
        top_companies = (
            tree.groupby("company")["trials"].sum().sort_values(ascending=False).head(25).index
        )
        tree = tree[tree["company"].isin(top_companies)]
        fig = px.treemap(
            tree,
            path=[px.Constant("All companies"), "company", "drug"],
            values="trials",
            color_discrete_sequence=[BLUE, TEAL, BLUE_MID, NAVY],
        )
        fig.update_traces(root_color="#F3F7FB")
        fig.update_layout(margin={"l": 0, "r": 0, "t": 10, "b": 0}, height=560)
        st.plotly_chart(fig, width="stretch")
        st.caption("Company → drug, sized by number of trials. Top 25 companies by trials.")

# ── drugs ─────────────────────────────────────────────────────────────────────
with tab_drugs:
    drugs = pd.DataFrame(ls.drug_rows())
    st.dataframe(drugs, width="stretch", hide_index=True)
    if ls.evidence:
        st.caption(
            "Evidence columns come from openFDA, FAERS, PubMed and ClinicalTrials.gov. "
            "FAERS counts are reports, not patient rates."
        )

# ── trials ────────────────────────────────────────────────────────────────────
with tab_trials:
    trials = pd.DataFrame(ls.trial_rows())
    st.dataframe(
        trials,
        width="stretch",
        hide_index=True,
        column_config={"url": st.column_config.LinkColumn("Link", display_text="Open")},
    )

# ── all rows ──────────────────────────────────────────────────────────────────
with tab_rows:
    st.caption("One row per trial × company × drug: the table every view above is built from.")
    st.dataframe(ls.to_frame(), width="stretch", hide_index=True)

# ── downloads ─────────────────────────────────────────────────────────────────
st.divider()
d1, d2, d3 = st.columns(3)
for col, label, frame, name in (
    (d1, "Download full table (CSV)", ls.to_frame(), "landscape"),
    (d2, "Download drugs (CSV)", pd.DataFrame(ls.drug_rows()), "drugs"),
    (d3, "Download trials (CSV)", pd.DataFrame(ls.trial_rows()), "trials"),
):
    buf = io.StringIO()
    frame.to_csv(buf, index=False)
    col.download_button(
        label,
        data=buf.getvalue().encode(),
        file_name=f"trialmap_{name}.csv",
        mime="text/csv",
    )
