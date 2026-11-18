# SPDX-License-Identifier: Apache-2.0
"""trialmap demo — landing page and navigation hub."""

from __future__ import annotations

import streamlit as st

st.set_page_config(
    page_title="trialmap",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={
        "Get Help": "https://github.com/robertkalapurackal/trialmap/issues",
        "Report a bug": "https://github.com/robertkalapurackal/trialmap/issues/new?template=bug_report.yml",
        "About": "trialmap — ClinicalTrials.gov. Without the boilerplate.",
    },
)


def home() -> None:
    # ── sidebar ───────────────────────────────────────────────────────────────
    with st.sidebar:
        st.markdown("## 🗺️ trialmap")
        st.caption("ClinicalTrials.gov. Without the boilerplate.")
        st.divider()
        st.markdown(
            "[![GitHub](https://img.shields.io/badge/GitHub-trialmap-181717?logo=github)](https://github.com/robertkalapurackal/trialmap)"
            "  "
            "[![PyPI](https://img.shields.io/pypi/v/trialmap?logo=pypi&logoColor=white&label=PyPI)](https://pypi.org/project/trialmap/)"
        )

    # ── hero ──────────────────────────────────────────────────────────────────
    st.markdown(
        """
        <div style="text-align:center; padding: 2rem 0 1rem;">
            <h1 style="font-size:2.8rem; font-weight:800; margin-bottom:.25rem;">🗺️ trialmap</h1>
            <p style="font-size:1.2rem; color:#4A6FA5; margin:0;">
                ClinicalTrials.gov. Without the boilerplate.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── feature cards ─────────────────────────────────────────────────────────
    c1, c2, c3, c4 = st.columns(4)

    _CARD = """
    <div style="background:#F0F6FB; border-radius:10px; padding:1.1rem 1rem;
                border-left:4px solid #1A6FA8; min-height:120px;">
        <div style="font-size:1.6rem; margin-bottom:.4rem;">{icon}</div>
        <strong>{title}</strong>
        <p style="font-size:.85rem; color:#4A5568; margin:.4rem 0 0;">{body}</p>
    </div>
    """

    with c1:
        st.markdown(
            _CARD.format(
                icon="🔍",
                title="Search Trials",
                body="Query ClinicalTrials.gov by condition, sponsor or keyword. Export to CSV.",
            ),
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            _CARD.format(
                icon="💊",
                title="Resolve Drugs",
                body="Map study arm drug codes to canonical INNs via ChEMBL, PubChem and NCI EVS.",
            ),
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            _CARD.format(
                icon="🏭",
                title="Company Pipeline",
                body="Enter sponsor names and get a company × asset pipeline table in seconds.",
            ),
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            _CARD.format(
                icon="📊",
                title="Real-World Evidence",
                body="FDA approvals, FAERS adverse-event counts and PubMed publication totals.",
            ),
            unsafe_allow_html=True,
        )

    st.divider()

    # ── quick start ───────────────────────────────────────────────────────────
    st.markdown("### Get started")
    st.info(
        "Pick a page from the **sidebar** to run a live query against the public "
        "ClinicalTrials.gov API."
    )

    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown("**Example searches to try**")
        st.markdown(
            "- Condition: `breast cancer`, sponsor: `Pfizer` → Search Trials\n"
            "- Drug names: `NSC 740`, `10-1074`, `triapine` → Resolve Drugs\n"
            "- Companies: `National Cancer Institute` → Company Pipeline\n"
            "- Drug: `methotrexate` → Real-World Evidence"
        )
    with col_r:
        st.markdown("**SDK quick start (Python)**")
        st.code(
            """\
pip install trialmap

from trialmap import CTGovClient, Status

with CTGovClient() as ct:
    for s in ct.iter_studies(
        query_cond="breast cancer",
        filter_overall_status=[Status.RECRUITING],
        max_studies=50,
    ):
        print(s.nct_id, s.brief_title)
""",
            language="python",
        )

    st.divider()
    st.caption(
        "Data: [ClinicalTrials.gov](https://clinicaltrials.gov) · "
        "[ChEMBL](https://www.ebi.ac.uk/chembl/) · "
        "[PubChem](https://pubchem.ncbi.nlm.nih.gov) · "
        "[openFDA](https://open.fda.gov) · "
        "[PubMed](https://pubmed.ncbi.nlm.nih.gov). "
        "FAERS adverse-event counts are signals, not patient rates. "
        "Not for clinical decision-making."
    )


pg = st.navigation(
    [
        st.Page(home, title="Home", icon="🗺️"),
        st.Page("pages/1_Search_Trials.py", title="Search Trials", icon="🔍"),
        st.Page("pages/2_Resolve_Drugs.py", title="Resolve Drugs", icon="💊"),
        st.Page("pages/3_Company_Pipeline.py", title="Company Pipeline", icon="🏭"),
        st.Page("pages/4_Real_World_Evidence.py", title="Real-World Evidence", icon="📊"),
    ]
)
pg.run()
