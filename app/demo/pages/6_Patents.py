# SPDX-License-Identifier: Apache-2.0
"""Patents & exclusivity: FDA Orange Book (small molecules) and Purple Book (biologics)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))  # make utils importable

import datetime as dt
import io
import time

import pandas as pd
import plotly.express as px
import streamlit as st
from utils.brand import BLUE, BLUE_LIGHT, BLUE_MID, FAVICON, MUTED, NAVY, TEAL
from utils.db import connect, record
from utils.fda import load_books

from trialmap.exceptions import TrialmapError
from trialmap.rwe import Evidence, FdaExclusivitySource

st.set_page_config(page_title="Patents & Exclusivity · trialmap", page_icon=FAVICON, layout="wide")

st.title("Patents & Exclusivity")
st.caption(
    "When does a drug lose US protection, and who is already competing with it? From the FDA "
    "Orange Book (small molecules) and Purple Book (biologics), downloaded monthly."
)
st.info(
    "**Protected until** is the latest date any *listed* patent or exclusivity expires: an "
    "estimate, not a forecast. Litigation and settlements are not in FDA's files, and generics "
    "can launch earlier (a method-of-use patent can be carved out of the label). US only.",
    icon=":material/info:",
)


# ── inputs ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Options")
    combos = st.checkbox(
        "Include combination products",
        value=False,
        help="e.g. count EPZICOM (abacavir; lamivudine) for abacavir",
    )
    if st.button("Download FDA files again", help="They are refreshed every 30 days anyway"):
        st.session_state["pat_refresh"] = st.session_state.get("pat_refresh", 0) + 1

drug_input = st.text_area(
    "Drug names (one per line: INN, salt or brand)",
    placeholder="upadacitinib\ndupilumab\ncrisaborole\nadalimumab",
    height=120,
)
go = st.button("Look up", type="primary")

# ── run ───────────────────────────────────────────────────────────────────────
if go:
    names = list(dict.fromkeys(n.strip() for n in drug_input.splitlines() if n.strip()))
    if not names:
        st.warning("Enter at least one drug name.")
        st.stop()
    t0 = time.monotonic()
    with st.spinner("Loading the Orange and Purple Books (first time: ~2 MB download)…"):
        try:
            ob, pb = load_books(st.session_state.get("pat_refresh", 0))
        except TrialmapError as exc:
            st.error(f"Could not load the FDA files: {exc}")
            st.stop()
    source = FdaExclusivitySource(orange_book=ob, purple_book=pb, include_combinations=combos)
    results = [source.fetch(n) for n in names]
    elapsed = int((time.monotonic() - t0) * 1000)
    record(connect(), "patents", {"names": names}, len(results), elapsed)
    st.session_state["pat_results"] = results
    st.session_state["pat_dates"] = (ob.data_date, pb.data_date)


# ── helpers ───────────────────────────────────────────────────────────────────
def _year(date: object) -> str:
    return str(date)[:4] if date else "—"


def _years_left(date: object, today: str) -> str | None:
    if not date:
        return None
    days = (dt.date.fromisoformat(str(date)) - dt.date.fromisoformat(today)).days
    return f"{days / 365.25:+.1f} years" if days else "today"


def _timeline_rows(e: Evidence) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for i in e.items:
        if not i.get("expires") or i["kind"] == "biosimilar":
            continue
        if i["kind"] == "patent":
            kind = "Substance patent" if i.get("substance") else "Other patent"
            label = f"Patent {i['id']}" + (" (+PED)" if i.get("pediatric") else "")
        elif i["kind"] == "reference_exclusivity":
            kind, label = "12-year exclusivity", f"12-year ({i['description']})"
        elif i["kind"] == "generic_exclusivity":
            kind, label = "Generic 180-day", f"{i['id']}: {i['description']}"
        else:
            kind = "Orphan exclusivity" if str(i["id"]).startswith("ODE") else "Exclusivity"
            label = f"{i['id']}: {i['description']}"
        rows.append({"drug": e.query, "expires": i["expires"], "kind": kind, "what": label})
    return rows


_COLORS = {
    "Substance patent": NAVY,
    "Other patent": BLUE_MID,
    "Exclusivity": TEAL,
    "Orphan exclusivity": "#7A5AF8",
    "12-year exclusivity": BLUE,
    "Generic 180-day": "#D97706",
}

# ── results ───────────────────────────────────────────────────────────────────
if "pat_results" in st.session_state:
    results: list[Evidence] = st.session_state["pat_results"]
    ob_date, pb_date = st.session_state["pat_dates"]
    today = dt.date.today().isoformat()
    st.caption(f"Orange Book {ob_date or '?'} · Purple Book {pb_date or '?'} · U.S. FDA")

    # ── comparison table ──────────────────────────────────────────────────────
    summary = pd.DataFrame(
        [
            {
                "drug": e.query,
                "book": {"orange_book": "Orange", "purple_book": "Purple", "both": "Both"}.get(
                    str(e.metrics["listed_in"]), "not found"
                ),
                "brands": e.metrics["brand_names"],
                "protected until": e.metrics["protected_until"],
                "substance patent": e.metrics["substance_patent_expiry"],
                "patents": e.metrics["n_patents"],
                "generics": e.metrics["n_generics"],
                "generics marketed": e.metrics["generics_marketed"],
                "biosimilars": e.metrics["n_biosimilars"],
            }
            for e in results
        ]
    ).sort_values("protected until", na_position="last")
    st.subheader("Overview")
    st.dataframe(summary, hide_index=True, width="stretch")

    # ── timeline ──────────────────────────────────────────────────────────────
    timeline = pd.DataFrame([r for e in results for r in _timeline_rows(e)])
    if not timeline.empty:
        timeline["expires"] = pd.to_datetime(timeline["expires"])
        st.subheader("When protection runs out")
        fig = px.scatter(
            timeline,
            x="expires",
            y="drug",
            color="kind",
            hover_name="what",
            hover_data={"expires": "|%Y-%m-%d", "drug": False, "kind": False},
            color_discrete_map=_COLORS,
            labels={"expires": "", "drug": "", "kind": ""},
        )
        fig.update_traces(marker={"size": 12, "line": {"width": 1, "color": "white"}})
        fig.add_vline(x=pd.Timestamp(today), line_dash="dot", line_color=MUTED)
        fig.add_annotation(x=pd.Timestamp(today), y=1.06, yref="paper", text="today",
                           showarrow=False, font={"color": MUTED})  # fmt: skip
        fig.update_layout(
            height=120 + 70 * timeline["drug"].nunique(),
            margin={"l": 0, "r": 0, "t": 30, "b": 0},
            legend={"orientation": "h", "y": -0.2},
            plot_bgcolor="white",
        )
        fig.update_xaxes(gridcolor=BLUE_LIGHT)
        st.plotly_chart(fig, width="stretch")

    # ── per drug ──────────────────────────────────────────────────────────────
    for e in results:
        m = e.metrics
        st.divider()
        st.subheader(e.query)
        if not m["listed_in"]:
            st.warning(
                "Not in the Orange or Purple Book. It may not be approved in the US yet, or the "
                "name differs: try the INN or brand name."
            )
            continue
        st.caption(f"{m['brand_names']} · {m['applications']}")
        if m["generics_marketed"] or m["n_biosimilars"]:
            st.caption(
                ":material/warning: Generics or biosimilars are already approved: later dates "
                "usually protect a newer form or one indication, not the molecule."
            )

        c = st.columns(4)
        c[0].metric("Protected until", _year(m["protected_until"]),
                    delta=_years_left(m["protected_until"], today), delta_color="off")  # fmt: skip
        if m["listed_in"] != "purple_book":
            c[1].metric("Substance patent", _year(m["substance_patent_expiry"]),
                        delta=f"{m['n_patents']} patents listed", delta_color="off")  # fmt: skip
            c[2].metric(
                "Generics approved",
                m["n_generics"],
                delta=f"first {m['first_generic_approval']}" if m["n_generics"] else None,
                delta_color="off",
            )
        else:
            est = " (estimated)" if m["exclusivity_estimated"] else ""
            ref = next((i for i in e.items if i["kind"] == "reference_exclusivity"), None)
            c[1].metric("12-year exclusivity", _year(ref["expires"] if ref else None),
                        delta=f"from first licensure{est}", delta_color="off")  # fmt: skip
            c[2].metric(
                "Biosimilars",
                m["n_biosimilars"],
                delta=f"{m['n_interchangeable']} interchangeable",
                delta_color="off",
            )
        c[3].metric("Last exclusivity", _year(m["last_exclusivity_expiry"]))
        if m["active_exclusivities"]:
            st.markdown(f"**Active exclusivities:** {m['active_exclusivities']}")

        patents = [dict(i) for i in e.items if i["kind"] == "patent"]
        excl = [dict(i) for i in e.items if "exclusivity" in str(i["kind"])]
        sims = [dict(i) for i in e.items if i["kind"] == "biosimilar"]
        tabs = st.tabs([f"Patents ({len(patents)})", f"Exclusivities ({len(excl)})",
                        f"Biosimilars ({len(sims)})"])  # fmt: skip
        with tabs[0]:
            if patents:
                df = pd.DataFrame(patents).drop(columns=["kind"])
                st.dataframe(df.rename(columns={"id": "patent"}), hide_index=True,
                             width="stretch")  # fmt: skip
            else:
                st.caption("No listed patents (biologic patents are not in FDA's files).")
        with tabs[1]:
            if excl:
                st.dataframe(pd.DataFrame(excl), hide_index=True, width="stretch")
            else:
                st.caption("No exclusivities.")
        with tabs[2]:
            if sims:
                st.dataframe(pd.DataFrame(sims).drop(columns=["kind"]), hide_index=True,
                             width="stretch")  # fmt: skip
            else:
                st.caption("None licensed.")
        if e.url:
            st.caption(f"Source: [{e.url}]({e.url})")

    # ── downloads ─────────────────────────────────────────────────────────────
    st.divider()
    d1, d2 = st.columns(2)
    buf = io.StringIO()
    pd.DataFrame([{"drug": e.query, **e.metrics} for e in results]).to_csv(buf, index=False)
    d1.download_button("Download summary CSV", buf.getvalue().encode(),
                       file_name="trialmap_patents.csv", mime="text/csv")  # fmt: skip
    buf = io.StringIO()
    pd.DataFrame([{"drug": e.query, **i} for e in results for i in e.items]).to_csv(
        buf, index=False
    )
    d2.download_button("Download every patent and exclusivity", buf.getvalue().encode(),
                       file_name="trialmap_patents_detail.csv", mime="text/csv")  # fmt: skip
