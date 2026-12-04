# SPDX-License-Identifier: Apache-2.0
"""trialmap demo — landing page and navigation hub."""

from __future__ import annotations

import streamlit as st
from utils.brand import BLUE, BORDER, FAVICON, LOGO, MARK, MIST, MUTED, NAV_ICONS, icon, logo_svg

st.set_page_config(
    page_title="trialmap",
    page_icon=FAVICON,
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={
        "Get Help": "https://github.com/robertkalapurackal/trialmap/issues",
        "Report a bug": "https://github.com/robertkalapurackal/trialmap/issues/new?template=bug_report.yml",
        "About": "trialmap — ClinicalTrials.gov. Without the boilerplate.",
    },
)
st.logo(LOGO, icon_image=MARK, size="large", link="https://github.com/robertkalapurackal/trialmap")


def home() -> None:
    # ── sidebar ───────────────────────────────────────────────────────────────
    with st.sidebar:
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
        <div style="display:flex; flex-direction:column; align-items:center; gap:.75rem;
                    padding:2rem 0 1rem; text-align:center;">
            <div style="width:min(420px, 90%);">{logo}</div>
            <p style="font-size:1.2rem; color:{muted}; margin:0;">
                ClinicalTrials.gov. Without the boilerplate.
            </p>
            <p style="font-size:.8rem; font-weight:600; letter-spacing:.14em;
                      color:{muted}; margin:0;">
                CLINICAL TRIALS · DRUG ASSETS · R&amp;D PIPELINES · REAL-WORLD EVIDENCE
            </p>
        </div>
        """.format(
            logo=logo_svg().replace('width="520" height="140"', 'width="100%" height="auto"'),
            muted=MUTED,
        ),
        unsafe_allow_html=True,
    )

    # ── feature cards ─────────────────────────────────────────────────────────
    c1, c2, c3, c4 = st.columns(4)

    _CARD = """
    <div style="background:{mist}; border:1px solid {border}; border-radius:10px;
                padding:1.1rem 1rem; min-height:172px;
                display:flex; flex-direction:column; gap:.6rem;">
        {icon}
        <strong style="color:{blue};">{title}</strong>
        <p style="font-size:.85rem; color:{muted}; margin:0;">{body}</p>
    </div>
    """

    with c1:
        st.markdown(
            _CARD.format(
                icon=icon("search"),
                mist=MIST,
                border=BORDER,
                blue=BLUE,
                muted=MUTED,
                title="Search Trials",
                body="Query ClinicalTrials.gov by condition, sponsor or keyword. Export to CSV.",
            ),
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            _CARD.format(
                icon=icon("drugs"),
                mist=MIST,
                border=BORDER,
                blue=BLUE,
                muted=MUTED,
                title="Resolve Drugs",
                body="Map study arm drug codes to canonical INNs via ChEMBL, PubChem and NCI EVS.",
            ),
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            _CARD.format(
                icon=icon("pipeline"),
                mist=MIST,
                border=BORDER,
                blue=BLUE,
                muted=MUTED,
                title="Company Pipeline",
                body="Enter sponsor names and get a company × asset pipeline table in seconds.",
            ),
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            _CARD.format(
                icon=icon("rwe"),
                mist=MIST,
                border=BORDER,
                blue=BLUE,
                muted=MUTED,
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
            "- Drug: `methotrexate` → Real-World Evidence\n"
            '- Disease: `"atopic dermatitis"` → Landscape (all of the above in one search)'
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


_ICON = NAV_ICONS
pg = st.navigation(
    [
        st.Page(home, title="Home", icon=_ICON["home"]),
        st.Page("pages/1_Search_Trials.py", title="Search Trials", icon=_ICON["search"]),
        st.Page("pages/2_Resolve_Drugs.py", title="Resolve Drugs", icon=_ICON["drugs"]),
        st.Page("pages/3_Company_Pipeline.py", title="Company Pipeline", icon=_ICON["pipeline"]),
        st.Page("pages/4_Real_World_Evidence.py", title="Real-World Evidence", icon=_ICON["rwe"]),
        st.Page("pages/5_Landscape.py", title="Landscape", icon=_ICON["landscape"]),
        st.Page("pages/6_Patents.py", title="Patents & Exclusivity", icon=_ICON["patents"]),
    ]
)
pg.run()
