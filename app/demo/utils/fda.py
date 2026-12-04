# SPDX-License-Identifier: Apache-2.0
"""The FDA Orange and Purple Books, loaded once per server and shared by every page."""

from __future__ import annotations

import streamlit as st

from trialmap.regulatory import OrangeBook, PurpleBook


@st.cache_resource(show_spinner=False)
def load_books(refresh_token: int = 0) -> tuple[OrangeBook, PurpleBook]:
    """Both books (downloaded on first use, then kept 30 days on disk). A new
    ``refresh_token`` forces a fresh download."""
    refresh = refresh_token > 0
    return OrangeBook.load(refresh=refresh), PurpleBook.load(refresh=refresh)
