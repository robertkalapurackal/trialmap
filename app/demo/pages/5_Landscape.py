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
from utils.brand import BLUE, BLUE_LIGHT, BLUE_MID, FAVICON, MUTED, NAVY, TEAL
from utils.db import connect, record
from utils.fda import load_books

from trialmap import CTGovClient
from trialmap.assets import AssetResolver, ChemblResolver, PubChemResolver
from trialmap.exceptions import TrialmapError
from trialmap.landscape import DIMENSIONS, MEASURES, Landscape, landscape
from trialmap.loe import GROUP_LABELS
from trialmap.rwe import FdaExclusivitySource, MechanismSource, RweCollector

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
    "route": "Route (hint)",
    "modality_hint": "Modality (hint)",
    "arm_role": "Arm role",
    "masking": "Masking",
    "healthy_volunteers": "Healthy volunteers",
    "condition": "Condition",
    "country": "Site country",
    "target": "Drug target",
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
    "Target": ("target", "IL13"),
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
    with_patents = st.checkbox(
        "Add US patents & exclusivity",
        value=True,
        disabled=not resolve,
        help="FDA Orange and Purple Books, for every resolved drug. Local lookups after a "
        "one-off ~2 MB download. Enables the Loss of exclusivity tab.",
    )
    with_targets = st.checkbox(
        "Add drug targets (Open Targets)",
        value=True,
        help="Mechanism of action and target genes for every drug: enables the Drug target "
        "pivot and same-target matches in Loss of exclusivity. A few fast requests.",
    )
    use_cache = st.checkbox("Use disk cache", value=True)

by, placeholder = MODES[mode]
LABELS = {
    "company": "Company name (aliases after |)",
    "target": "Target: gene symbol or name (IL13, IL-13, JAK1, PD-1…)",
}
q1, q2 = st.columns([3, 2]) if by != "disease" else (st.container(), None)
query = q1.text_input(
    LABELS.get(by, f"{mode} search"),
    placeholder=placeholder,
    help='Quote phrases for an exact match, e.g. "atopic dermatitis". OR works too.',
)
condition = (
    q2.text_input(
        "Only trials for condition (optional)",
        placeholder='"atopic dermatitis"',
        help="Narrows any search to one disease, e.g. IL13 drugs in atopic dermatitis.",
    )
    if q2 is not None
    else ""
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
                    condition=condition.strip() or None,
                )
        except (TrialmapError, ValueError) as exc:
            status.update(label="Search failed", state="error")
            st.error(f"Error: {exc}")
            st.stop()
        finally:
            if resolver is not None:
                resolver.close()
            if collector is not None:
                collector.close()
        if with_targets:
            st.write("Looking up drug targets (Open Targets)…")
            try:
                with RweCollector([MechanismSource()], cache=use_cache) as target_collector:
                    result = result.add_evidence(target_collector, include_unresolved=True)
            except TrialmapError as exc:
                st.warning(f"Target data unavailable: {exc}")
        if with_patents and resolve:
            st.write("Looking up US patents and exclusivity (FDA Orange and Purple Books)…")
            try:
                ob, pb = load_books()
                source = FdaExclusivitySource(orange_book=ob, purple_book=pb)
                with RweCollector([source], cache=False) as patent_collector:
                    result = result.add_evidence(patent_collector, include_unresolved=True)
            except TrialmapError as exc:
                st.warning(f"Patent data unavailable: {exc}")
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
        {
            "query": query,
            "by": by,
            "max_studies": max_studies,
            "rwe": bool(collector),
            "patents": with_patents and resolve,
        },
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

if ls.target is not None:
    known = ", ".join(f"{d.name.title()} ({d.max_stage.replace('_', ' ').lower()})"
                      for d in ls.target_drugs[:12])  # fmt: skip
    st.markdown(
        f"**Target {ls.target.symbol}** ({ls.target.name}) · [Open Targets]({ls.target.url}) · "
        f"{len(ls.target_drugs)} drugs known: {known}" + ("…" if len(ls.target_drugs) > 12 else "")
    )
    st.caption(
        "Trials are found by these drugs' names and codes; they also list the other drugs "
        "given in them (comparators, background therapy). Pivot by Drug target to separate them."
    )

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

tab_pivot, tab_tree, tab_loe, tab_drugs, tab_trials, tab_rows = st.tabs(
    ["Pivot", "Treemap", "Loss of exclusivity", "Drugs", "Trials", "All rows"]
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

# ── loss of exclusivity ───────────────────────────────────────────────────────
with tab_loe:
    if not any(p.get("fda_exclusivity") for p in ls.evidence.values()):
        st.info(
            "Tick **Add US patents & exclusivity** in the sidebar (it needs drug names "
            "resolved) and run the search again."
        )
    else:
        c1, c2 = st.columns([2, 3])
        years = c1.slider("Losing protection within (years)", 1, 10, 3)
        basis = c2.radio(
            "Date used",
            ["core", "protected_until"],
            horizontal=True,
            format_func={
                "core": "Core: substance patent / 12-year exclusivity",
                "protected_until": "Latest listed protection of any kind",
            }.get,
            help="Core is when generics or biosimilars are usually expected. The latest date "
            "adds formulation, method-of-use and orphan protection, which can often be "
            "worked around.",
        )
        has_targets = any(p.get("mechanism") for p in ls.evidence.values())
        same_only = st.checkbox(
            "Only challengers that share a target with a drug losing protection",
            value=False,
            disabled=not has_targets,
            help="Needs drug targets (sidebar).",
        )
        report = ls.loe_report(years, basis=basis, same_target_only=same_only)  # type: ignore[arg-type]
        s = report.summary()
        t = st.columns(4)
        t[0].metric(f"Lose protection by {report.cutoff[:4]}", s["expiring"])
        t[1].metric("Phase 3 challengers", s["challengers"])
        t[2].metric("Already facing generics", s["already_open"])
        t[3].metric("Protected longer", s["protected"])

        dated = [d for d in report.drugs if d.date and d.group != "already_open"]
        if dated:
            chart = pd.DataFrame(
                [{"drug": d.drug, "date": d.date, "group": GROUP_LABELS[d.group],
                  "brands": d.brand_names, "trials": d.n_trials} for d in dated]
            )  # fmt: skip
            chart["date"] = pd.to_datetime(chart["date"])
            fig = px.scatter(
                chart,
                x="date",
                y="drug",
                color="group",
                size="trials",
                size_max=22,
                hover_data={"brands": True, "trials": True, "group": False, "drug": False},
                color_discrete_map={
                    GROUP_LABELS["expiring"]: TEAL,
                    GROUP_LABELS["protected"]: BLUE_MID,
                },
                labels={"date": "", "drug": "", "group": ""},
            )
            for when, label in ((report.today, "today"), (report.cutoff, "window ends")):
                fig.add_vline(x=pd.Timestamp(when), line_dash="dot", line_color=MUTED)
                fig.add_annotation(x=pd.Timestamp(when), y=1.04, yref="paper", text=label,
                                   showarrow=False, font={"color": MUTED})  # fmt: skip
            fig.update_layout(
                height=140 + 32 * len(chart),
                margin={"l": 0, "r": 0, "t": 30, "b": 0},
                legend={"orientation": "h", "y": -0.15},
                plot_bgcolor="white",
            )
            fig.update_xaxes(gridcolor=BLUE_LIGHT)
            st.plotly_chart(fig, width="stretch")
            st.caption("Approved drugs in this landscape, by protection date; size = trials.")

        drugs_df, challengers_df = report.to_frames()
        st.markdown(f"**Approved drugs ({len(drugs_df)})**")
        drugs_df["group"] = drugs_df["group"].map(GROUP_LABELS)
        st.dataframe(drugs_df, hide_index=True, width="stretch")
        st.markdown(f"**Phase 3 challengers, not approved in the US ({len(challengers_df)})**")
        st.dataframe(challengers_df, hide_index=True, width="stretch")
        if report.not_checked:
            st.caption(
                f"Not checked against FDA data: {', '.join(report.not_checked)}. They are in "
                "neither table."
            )
        st.caption(
            "A challenger is in phase 3 (active or completed) for this search; the same "
            "disease is not the same mechanism. Dates come from listed patents and "
            "exclusivities, without litigation or settlements: estimates, not forecasts."
        )
        d1, d2 = st.columns(2)
        for col, label, frame, name in (
            (d1, "Download approved drugs (CSV)", drugs_df, "loe_drugs"),
            (d2, "Download challengers (CSV)", challengers_df, "loe_challengers"),
        ):
            buf = io.StringIO()
            frame.to_csv(buf, index=False)
            col.download_button(label, buf.getvalue().encode(),
                                file_name=f"trialmap_{name}.csv", mime="text/csv")  # fmt: skip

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
