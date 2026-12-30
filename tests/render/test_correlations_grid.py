"""Correlations' heatmap view two to a row from 2,200px (December 2026).

The heatmap and its caption sit beside the notable pairs and all that follows them, and
the heatmap, the shorter side, grows to the row. The pair and average views keep the
full width.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, rendered, rendered_grids, stretched_charts

PAGE = ROOT / "pages" / "9_Correlations.py"
P = "endow-panel-correlations-"
G = "endow-grid-correlations-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


def _render(view: "str | None" = None):
    import streamlit as st
    st.cache_data.clear()
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    if view is not None:
        at.radio(key="corr_view").set_value(view).run()
    st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.fixture(scope="module")
def page(frozen_book_module):
    return _render()


def _opening(elements, panel):
    return [(e.type, str(e.value) if e.type in ("markdown", "caption") else "")
            for e, inside in elements if inside and inside[-1] == panel]


def test_the_heatmap_beside_the_notable_pairs_and_all_after_them(page):
    assert rendered_grids(page) == {f"{G}heatmap": [f"{P}heatmap", f"{P}pairs"]}
    elements = rendered(page)
    heatmap = _opening(elements, f"{P}heatmap")
    assert [t for t, _ in heatmap] == ["plotly_chart", "caption"]
    assert heatmap[1][1].startswith("Matrix computed on the trailing")
    pairs = _opening(elements, f"{P}pairs")
    assert pairs[0] == ("markdown", "**Notable pairs (trailing window)**")
    assert [t for t, _ in pairs].count("dataframe") == 2
    # What follows the tables depends on the book (the bond-equity paragraph needs the
    # years before 2020); the next test pins that all of it is in this panel.
    assert len(pairs) > 5, pairs


def test_the_divider_and_the_method_follow_the_grid(page):
    """A grid is a container in the page's flow: an element written outside its panels
    lands after it, across the full width."""
    elements = rendered(page)
    held = [i for i, (_e, inside) in enumerate(elements) if f"{G}heatmap" in inside]
    assert held == list(range(held[0], held[-1] + 1))
    after = [e for e, _inside in elements[held[-1] + 1:]]
    assert [after[0].type, after[1].type, after[1].label] == ["divider", "expander", "Methodology"]
    assert not any(inside for _e, inside in elements[held[-1] + 1:])


@pytest.mark.parametrize("view", ["Pair time-series", "Average over time"])
def test_the_other_views_keep_the_full_width(frozen_book_module, view):
    at = _render(view)
    assert rendered_grids(at) == {}
    assert not any(inside for _e, inside in rendered(at))
    assert any(e.type == "plotly_chart" for e, _inside in rendered(at)), "premise: the view drew"


def test_the_heatmap_grows_to_its_row():
    assert stretched_charts(PAGE) == [(f"{G}heatmap", f"{P}heatmap")]


def test_the_heatmap_labels_every_sleeve_and_has_room_for_its_title(page):
    """dtick=1: on a phone plotly's own steps labelled every other sleeve. The title, at
    the page's type size, takes a top margin of 44."""
    import json
    heatmaps = [json.loads(c.proto.spec) for c in page.get("plotly_chart")
                if any(t.get("type") == "heatmap" for t in json.loads(c.proto.spec)["data"])]
    assert len(heatmaps) == 1
    layout, sleeves = heatmaps[0]["layout"], heatmaps[0]["data"][0]["x"]
    assert layout["xaxis"]["dtick"] == 1 and len(sleeves) >= 10, "premise: a dozen sleeves"
    assert layout["margin"]["t"] == 44


@pytest.mark.parametrize("view", ["Pair time-series", "Average over time"])
def test_the_line_views_label_their_line_on_a_right_hand_axis(frozen_book_module, view):
    """A label at a plot's right edge sat in a margin of 80 pixels, which the page's type
    outgrew on a big monitor; it is a tick of a right-hand axis that makes its own room
    (charts.labels_beside)."""
    import json
    layouts = [json.loads(c.proto.spec)["layout"] for c in _render(view).get("plotly_chart")]
    beside = [lay for lay in layouts if lay.get("yaxis2", {}).get("ticktext")]
    assert len(beside) == 1, "premise: the view's line chart labels its reference line"
    for lay in layouts:
        assert lay["margin"]["r"] == 0
        assert not [a for a in lay.get("annotations", []) if a.get("xref") == "x domain"
                    and a.get("x") == 1 and a.get("xanchor") == "left"]
    axis = beside[0]["yaxis2"]
    assert (axis["overlaying"], axis["side"], axis["matches"], axis["automargin"]) == (
        "y", "right", "y", True)

