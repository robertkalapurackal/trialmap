# SPDX-License-Identifier: Apache-2.0
"""Search ClinicalTrials.gov by condition, sponsor or keyword."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))  # make utils importable

import io
import time

import streamlit as st
from utils.brand import FAVICON
from utils.db import connect, record

from trialmap import CTGovClient, Status, to_frame
from trialmap.enums import Phase
from trialmap.exceptions import TrialmapError

st.set_page_config(page_title="Search Trials · trialmap", page_icon=FAVICON, layout="wide")

st.title("Search Trials")
st.caption("Live query against the ClinicalTrials.gov v2 API.")


# ── inputs ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Search options")

    search_mode = st.radio("Search by", ["Condition / keyword", "Sponsor name"], index=0)

    if search_mode == "Condition / keyword":
        query_term = st.text_input("Condition or keyword", placeholder="breast cancer")
        query_spons = st.text_input("Sponsor (optional)", placeholder="Pfizer")
    else:
        query_spons = st.text_input("Sponsor name", placeholder="National Cancer Institute")
        query_term = ""

    phases = st.multiselect(
        "Phase",
        options=[p.value for p in Phase if p != Phase.NA],
        default=[],
        placeholder="All phases",
    )

    statuses = st.multiselect(
        "Status",
        options=[s.value for s in Status],
        default=[Status.RECRUITING.value],
        placeholder="All statuses",
    )

    max_studies = st.slider("Max studies", min_value=10, max_value=500, value=100, step=10)

    search_btn = st.button("Search", type="primary", width="stretch")

# ── run query ─────────────────────────────────────────────────────────────────
if search_btn:
    if not query_term and not query_spons:
        st.warning("Enter a condition, keyword or sponsor name.")
        st.stop()

    db = connect()
    t0 = time.monotonic()

    # Phase filtering uses filter_advanced with Essie syntax — there is no filter_phase param.
    phase_filter = f"AREA[Phase]({' OR '.join(phases)})" if phases else None

    with st.status("Querying ClinicalTrials.gov…", expanded=True) as _status:
        st.write("Connecting to API…")
        try:
            with CTGovClient() as ct:
                st.write(f"Fetching up to {max_studies} studies…")
                studies = list(
                    ct.iter_studies(
                        query_term=query_term or None,
                        query_spons=f'"{query_spons}"' if query_spons else None,
                        filter_overall_status=[Status(s) for s in statuses] if statuses else None,
                        filter_advanced=phase_filter,
                        max_studies=max_studies,
                    )
                )
            elapsed = int((time.monotonic() - t0) * 1000)
            _status.update(
                label=f"Retrieved {len(studies)} studies in {elapsed / 1000:.1f} s",
                state="complete",
                expanded=False,
            )
        except TrialmapError as exc:
            _status.update(label="Query failed", state="error")
            st.error(f"ClinicalTrials.gov error: {exc}")
            st.stop()

    if not studies:
        st.warning("No matching trials found. Try broadening your search.")
        st.stop()

    df = to_frame(studies)

    record(
        db,
        "trials",
        {
            "query_term": query_term,
            "query_spons": query_spons,
            "phases": phases,
            "statuses": statuses,
            "max_studies": max_studies,
        },
        len(studies),
        elapsed,
    )

    st.session_state["trials_df"] = df
    st.session_state["trials_studies"] = studies

# ── results ───────────────────────────────────────────────────────────────────
if "trials_df" in st.session_state:
    df = st.session_state["trials_df"]
    studies = st.session_state["trials_studies"]

    n = len(df)
    st.success(f"Found **{n}** studies.")

    # Clickable NCT links
    if "nct_id" in df.columns:
        df = df.copy()
        df["nct_link"] = df["nct_id"].apply(
            lambda x: f"https://clinicaltrials.gov/study/{x}" if x else ""
        )

    # Key columns to show first
    priority = [
        "nct_id",
        "overall_status",
        "phases",
        "brief_title",
        "conditions",
        "interventions",
        "sponsor",
        "start_date",
        "primary_completion_date",
    ]
    cols = [c for c in priority if c in df.columns] + [
        c for c in df.columns if c not in priority and c != "nct_link"
    ]
    display_df = df[cols]

    st.dataframe(
        display_df,
        width="stretch",
        hide_index=True,
        column_config={
            "nct_id": st.column_config.LinkColumn(
                "NCT ID",
                display_text=r"(NCT\d+)",
            ),
        }
        if "nct_id" in display_df.columns
        else {},
    )

    # ── download ──────────────────────────────────────────────────────────────
    csv_buf = io.StringIO()
    display_df.to_csv(csv_buf, index=False)
    st.download_button(
        "Download CSV",
        data=csv_buf.getvalue().encode(),
        file_name="trialmap_trials.csv",
        mime="text/csv",
    )

    # ── summary stats ─────────────────────────────────────────────────────────
    st.divider()
    st.markdown("#### Summary")
    col1, col2, col3 = st.columns(3)

    if "overall_status" in df.columns:
        status_counts = df["overall_status"].value_counts()
        with col1:
            st.markdown("**By status**")
            st.dataframe(status_counts.rename("count").reset_index(), hide_index=True)

    if "phases" in df.columns:
        phase_counts = (
            df["phases"].explode().value_counts()
            if df["phases"].apply(isinstance, args=(list,)).any()
            else df["phases"].value_counts()
        )
        with col2:
            st.markdown("**By phase**")
            st.dataframe(phase_counts.rename("count").reset_index(), hide_index=True)

    if "sponsor" in df.columns:
        with col3:
            st.markdown("**Top sponsors**")
            st.dataframe(
                df["sponsor"].value_counts().head(10).rename("count").reset_index(), hide_index=True
            )
