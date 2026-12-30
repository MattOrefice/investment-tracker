"""Policy Backtest's sections two to a row from 2,200px (December 2026).

On a big monitor each section took the width of the frame. Three grids now: the two
tables of figures side by side; the four charts of the history two by two, growth beside
the rolling returns and the drawdowns beside the calendar years; and the sleeve weights
beside the sleeves on their own. The page writes the history growth, drawdowns, rolling
returns, calendar years, and keeps that order below 2,200px: the stylesheet's "order"
lays the grid out from there. The drawdowns, the shorter of their row, grow to its height.
Everything else keeps the full width.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, first_heading, heading, rendered, rendered_grids, stretched_charts
from tests.stylesheets import rules, stylesheet

PAGE = ROOT / "pages" / "16_Policy_Backtest.py"
P = "endow-panel-backtest-"
G = "endow-grid-backtest-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def page(frozen_book_module):
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def test_three_grids_and_the_order_the_page_writes_them_in(page):
    assert rendered_grids(page) == {
        f"{G}summary": [f"{P}return-and-risk", f"{P}comparisons"],
        f"{G}history": [f"{P}growth", f"{P}drawdowns", f"{P}rolling", f"{P}calendar"],
        f"{G}sleeves": [f"{P}weights", f"{P}sleeves"],
    }


def test_each_section_is_in_its_panel_and_the_rest_keep_the_full_width(page):
    elements = rendered(page)
    assert {p: first_heading(elements, p) for g in rendered_grids(page).values() for p in g} == {
        f"{P}return-and-risk": "Return and Risk", f"{P}comparisons": "Against Each Comparison",
        f"{P}growth": "Growth", f"{P}drawdowns": "Drawdowns",
        f"{P}rolling": "Rolling 5-Year Returns", f"{P}calendar": "Calendar Years",
        f"{P}weights": "Sleeve Weights Over Time", f"{P}sleeves": "Sleeves on Their Own"}
    assert [heading(e) for e, inside in elements if heading(e) and not inside] == [
        "Sleeves, Funds, and Proxies", "The Data"]
    assert [e.label for e, inside in elements if e.type == "expander" and inside] == []
    assert [inside for e, inside in elements if e.type == "title"] == [()]
    assert "metric" not in [e.type for e, inside in elements if inside], "the tiles keep the width"


def test_every_element_from_the_tables_to_the_proxies_is_in_its_sections_panel(page):
    """Each section's tables, charts, captions and read stay with its heading: an element
    written between two panels would take the full width between two rows."""
    elements = rendered(page)
    first = next(i for i, (_e, inside) in enumerate(elements) if inside)
    last = next(i for i, (e, _inside) in enumerate(elements)
                if heading(e) == "Sleeves, Funds, and Proxies")
    span = elements[first:last]
    assert [e.type for e, inside in span if len(inside) != 2] == []
    panel, sections = None, []
    for e, inside in span:
        if inside[1] != panel:
            panel = inside[1]
            sections.append((panel, heading(e)))
    assert [section for _panel, section in sections] == [
        "Return and Risk", "Against Each Comparison", "Growth", "Drawdowns",
        "Rolling 5-Year Returns", "Calendar Years", "Sleeve Weights Over Time",
        "Sleeves on Their Own"]
    assert len(span) > 3 * len(sections), "premise: the panels hold more than headings"


def test_from_2200px_the_history_is_growth_and_rolling_then_drawdowns_and_calendar(page):
    """Each panel is in a wrapper the grid lays out, by its "order" and then as written.
    The rule moves the drawdowns and the calendar years after the other two."""
    big = "@media (min-width: 2200px)"
    every = rules(stylesheet("_inject_global_styles"))
    history = f".st-key-{G}history > :has(> .st-key-{P}"
    ordered = {key[1]: decl for key, decl in every.items() if history in key[1]}
    assert ordered == {f"{history}drawdowns), {history}calendar)": {"order": "1"}}
    assert all(key[0] == big for key in every if history in key[1])
    selector = next(iter(ordered))
    written = rendered_grids(page)[f"{G}history"]
    laid_out = sorted(written, key=lambda panel: int(f"{panel})" in selector))
    assert laid_out == [f"{P}growth", f"{P}rolling", f"{P}drawdowns", f"{P}calendar"]


def test_the_drawdowns_grow_to_their_row():
    """Beside the calendar years' chart and table the drawdowns are the shorter side. On
    the taller side a chart that stretched would have no height to fill, and collapse."""
    assert stretched_charts(PAGE) == [(f"{G}history", f"{P}drawdowns")]
