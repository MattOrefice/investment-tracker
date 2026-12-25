"""A sleeve whose benchmark has no price is named on the pages that leave it out.

asset_evaluation.get_sleeve_returns drops such a sleeve, and the Risk page and Asset
Evaluation then scale the other sleeves' weights to 100%, so eleven sleeves' figures read
as the whole policy's. Correlations drew a smaller matrix the same way. The pages run on a
copy of the frozen book with the benchmark's closes removed, offline.
"""
from __future__ import annotations

import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from tests.conftest import pin_today, point_at_frozen_book, unpin_leftovers

WEIGHTED = (", so it is left out below, and the other sleeves' weights are scaled to add to "
            "100%.")
PAGES = {"pages/7_Risk.py": WEIGHTED, "pages/5_Asset_Evaluation.py": WEIGHTED,
         "pages/9_Correlations.py": ", so it is left out below."}


def _warnings(tmp_path_factory, page: str, drop: "str | None") -> "tuple[list[str], str]":
    """(the page's warnings, the name it gives the sleeve ``drop`` is the benchmark of)."""
    import streamlit as st
    from src import asset_evaluation as ae
    with pytest.MonkeyPatch.context() as mp:
        book = point_at_frozen_book(mp, tmp_path_factory.mktemp("no_price"))
        if drop:
            with sqlite3.connect(book) as con:
                assert con.execute("DELETE FROM prices WHERE ticker = ?", (drop,)).rowcount
            con.close()
        pin_today(mp)
        st.cache_data.clear()
        try:
            sleeve = next((s for s, legs in ae.sleeve_benchmarks().items()
                           if [t for t, _w in legs] == [drop]), "")
            at = AppTest.from_file(page, default_timeout=180)
            at.run()
            assert not at.exception, [str(e.value) for e in at.exception]
            return [str(w.value) for w in at.warning], sleeve
        finally:
            st.cache_data.clear()
            unpin_leftovers()


@pytest.mark.parametrize("page", PAGES)
def test_the_page_names_the_sleeve_it_leaves_out(tmp_path_factory, page):
    warnings, sleeve = _warnings(tmp_path_factory, page, "SCZ")
    assert sleeve
    assert f"No price could be read for the benchmark of {sleeve}{PAGES[page]}" in warnings


@pytest.mark.parametrize("page", PAGES)
def test_it_says_nothing_when_every_sleeve_has_one(tmp_path_factory, page):
    warnings, _ = _warnings(tmp_path_factory, page, None)
    assert not [w for w in warnings if "No price could be read" in w]


def test_two_sleeves_are_named_together():
    from src import asset_evaluation as ae
    names = ae.sleeve_names()
    assert ae.sleeves_left_out(names) is None
    assert ae.sleeves_left_out(names[2:], weighted=False) == (
        f"No price could be read for the benchmarks of {names[0]} and {names[1]}, so they are "
        "left out below.")
