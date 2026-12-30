"""Performance's sections two to a row from 2,200px (December 2026).

On a big monitor each section took the width of the frame, and the page ran to many
screens. Five pairs sit side by side now: the whole history beside the quarter, the
period returns beside the calendar years, the risk metrics beside the cumulative return,
in Two-Stage Attribution Stage 1's chart beside Stage 2's, and in Drift Analysis the chart
beside its table. Where a divider stood between two sections, each of their panels ends in
one. The cumulative return and the drift chart, the shorter of their rows, grow to its
height. Everything else keeps the full width, and below 2,200px the page stacks in the
order it had.

The public demo's history starts with its simulated years, and only there does the page
draw Calendar Years. In the personal book Period Returns sits alone in its grid and takes
both columns, and the whole history is "Since Inception". The mode is the book's
(src.config), not read off the render.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from src import config
from tests.section_grids import (GRID, ROOT, first_heading, heading, rendered, rendered_grids,
                                 stretched_charts)

PAGE = ROOT / "pages" / "2_Performance.py"
P = "endow-panel-performance-"
G = "endow-grid-performance-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")

YEARS = config.IS_DEMO     # the demo's simulated years: Calendar Years beside Period Returns


@pytest.fixture(scope="module")
def page(frozen_book_module):
    at = AppTest.from_file(str(PAGE), default_timeout=120).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def test_five_pairs_sit_in_grids_in_the_pages_order(page):
    assert rendered_grids(page) == {
        f"{G}top": [f"{P}since", f"{P}quarter"],
        f"{G}returns": [f"{P}periods", *([f"{P}years"] if YEARS else [])],
        f"{G}risk": [f"{P}metrics", f"{P}cumulative"],
        f"{G}stages": [f"{P}stage-1", f"{P}stage-2"],
        f"{G}drift": [f"{P}drift-chart", f"{P}drift-table"],
    }


def test_each_section_is_in_its_panel_and_the_page_keeps_its_order(page):
    elements = rendered(page)
    starts = {f"{P}since": "Since ", f"{P}quarter": "Quarterly Report",
              f"{P}periods": "Period Returns",
              **({f"{P}years": "Calendar Years"} if YEARS else {}),
              f"{P}metrics": "Risk-Adjusted Metrics", f"{P}cumulative": "Cumulative Return"}
    for panel, start in starts.items():
        assert (first_heading(elements, panel) or "").startswith(start), panel
    order = [heading(e) for e, _ in elements if heading(e)]
    assert [h.split(":")[0].split(" Since")[0] for h in order] == [
        "Since October 2021" if YEARS else "Since Inception", "Quarterly Report",
        "Period Returns", *(["Calendar Years"] if YEARS else []), "Risk-Adjusted Metrics",
        "Cumulative Return", "Two-Stage Attribution", "Drift Analysis",
        "Fixed Income Effective Duration"]


def _kinds(elements, panel) -> "list[str]":
    """What a panel holds, in order: each element's type, a caption by its first two words."""
    return [e.type if e.type != "caption" else "caption: " + " ".join(str(e.value).split()[:2])
            for e, inside in elements if panel in inside]


def test_stage_1s_chart_and_caption_beside_stage_2s_caption_and_chart(page):
    elements = rendered(page)
    assert _kinds(elements, f"{P}stage-1") == ["plotly_chart", "caption: Stage 1"]
    assert _kinds(elements, f"{P}stage-2") == ["caption: Stage 2", "plotly_chart"]


def test_in_drift_analysis_the_chart_beside_the_table_and_its_caption(page):
    elements = rendered(page)
    assert _kinds(elements, f"{P}drift-chart") == ["plotly_chart"]
    assert _kinds(elements, f"{P}drift-table") == ["dataframe", "caption: Rebalance candidates:"]


def test_where_a_divider_stood_between_two_sections_each_panel_ends_in_one(page):
    """The three pairs of sections had a divider between them; the pairs inside a section
    had none, and have none in their panels. In the personal book Period Returns is alone
    in its grid, and ends in its divider."""
    elements = rendered(page)
    grids = rendered_grids(page)
    assert len(grids[f"{G}returns"]) == (2 if YEARS else 1)
    for grid, panels in grids.items():
        kinds = [[e.type for e, inside in elements if p in inside] for p in panels]
        if grid in (f"{G}top", f"{G}returns", f"{G}risk"):
            assert [k[-1] for k in kinds] == ["divider"] * len(panels), grid
            assert [k.count("divider") for k in kinds] == [1] * len(panels), grid
        else:
            assert "divider" not in kinds[0] + kinds[1], grid


def test_everything_else_keeps_the_full_width(page):
    elements = rendered(page)
    outside = [heading(e) for e, inside in elements if heading(e) and not inside]
    assert outside == ["Two-Stage Attribution", "Drift Analysis",
                       "Fixed Income Effective Duration"]
    expanders = [e.label for e, inside in elements if e.type == "expander" and not inside]
    assert {"Generate Quarterly Report", "What the two stages measure",
            "Methodology validation"} <= set(expanders)
    tables = [inside for e, inside in elements if e.type == "dataframe"]
    assert () in tables, "the Brinson-Fachler table keeps the width"


def test_the_cumulative_return_and_the_drift_chart_grow_to_their_rows():
    """Each is the shorter side of its row. On the taller side a chart that stretched
    would have no height to fill, and collapse."""
    assert stretched_charts(PAGE) == [(f"{G}risk", f"{P}cumulative"),
                                      (f"{G}drift", f"{P}drift-chart")]
    assert all(k.startswith(GRID) for k, _ in stretched_charts(PAGE))
