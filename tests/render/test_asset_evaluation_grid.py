"""Asset Evaluation's sections two to a row from 2,200px (December 2026).

In the candidate screen the per-sleeve bars, which grow to the row, sit beside the
average, its reading, the rolling chart and its caption. In the case study, 1 sits beside
2, 3 beside 4, 5 beside 6, and 7 beside 8 with 9 under it: 8 and 9 share a panel. 3 and 7
grow to their rows. Each section kept its container, which is now a panel, and its
divider. Section 10's arguments, considerations and conclusion run in two columns under
its heading.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import (COLUMNS, ROOT, first_heading, heading, rendered, rendered_grids,
                                 stretched_charts)

PAGE = ROOT / "pages" / "5_Asset_Evaluation.py"
P = "endow-panel-evaluation-"
G = "endow-grid-evaluation-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def page(frozen_book_module):
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _types(elements, panel):
    return [e.type for e, inside in elements if inside and inside[-1] == panel]


def test_the_screen_and_four_grids_of_the_case_study(page):
    assert rendered_grids(page) == {
        f"{G}screen": [f"{P}screen-bars", f"{P}screen-average"],
        f"{G}statistics": [f"{P}univariate", f"{P}correlation"],
        f"{G}correlation": [f"{P}rolling", f"{P}weekly"],
        f"{G}mean-variance": [f"{P}unconstrained", f"{P}constrained"],
        f"{G}portfolio": [f"{P}marginal", f"{P}drawdowns"],
    }


def test_the_screens_bars_beside_the_average_and_the_rolling_chart(page):
    elements = rendered(page)
    assert _types(elements, f"{P}screen-bars") == ["plotly_chart"]
    assert _types(elements, f"{P}screen-average") == ["metric", "markdown", "plotly_chart", "caption"]
    held = [i for i, (_e, inside) in enumerate(elements) if f"{G}screen" in inside]
    assert held == list(range(held[0], held[-1] + 1))
    # After the grid, across the full width: the correlation by regime, which needs FRED,
    # and the screen's closing caption.
    end = next(i for i, (e, _inside) in enumerate(elements) if i > held[-1] and e.type == "divider")
    after = elements[held[-1] + 1:end]
    assert not any(inside for _e, inside in after)
    assert str(after[-1][0].value).startswith("Correlations look back")


def test_each_section_is_its_panel_and_ends_in_its_divider(page):
    elements = rendered(page)
    opened = {p: first_heading(elements, f"{P}{p}") for p in (
        "univariate", "correlation", "rolling", "weekly", "unconstrained", "constrained",
        "marginal", "drawdowns")}
    assert [h.split(". ")[0] for h in opened.values()] == [str(n) for n in range(1, 9)]
    for panel in opened:
        types = _types(elements, f"{P}{panel}")
        assert types[-1] == "divider", (panel, types)
        assert types.count("divider") == (2 if panel == "drawdowns" else 1), (panel, types)
    under_eight = [heading(e) for e, inside in elements if inside and inside[-1] == f"{P}drawdowns"
                   and e.type == "subheader"]
    assert [h.split(". ")[0] for h in under_eight] == ["8", "9"]


def test_section_ten_runs_in_columns_under_its_heading(page):
    elements = rendered(page)
    held = [i for i, (_e, inside) in enumerate(elements)
            if any(k.startswith(COLUMNS) for k in inside)]
    assert held == list(range(held[0], held[-1] + 1))
    assert [e.type for e, _inside in elements[held[0]:held[-1] + 1]] == ["markdown"] * 4
    assert heading(elements[held[0] - 1][0]).startswith("10. ")
    assert elements[held[-1] + 1][0].type == "divider"
    assert [str(e.value).split(":")[0] for e, _inside in elements[held[0]:held[-1] + 1]] == [
        "**Arguments for inclusion", "**Arguments against inclusion",
        "**Allocator-side considerations", "**Conclusion"]


def test_the_rest_keeps_the_full_width(page):
    elements = rendered(page)
    assert [heading(e) for e, inside in elements if e.type == "header" and not inside] == [
        "Candidate Correlation Screen", "Case Study: Bitcoin"]
    assert [e.label for e, inside in elements if e.type == "expander" and inside] == []
    outside = [e.label for e, inside in elements if e.type == "expander" and not inside]
    assert outside[0] == "How to read this page" and outside[-1] == "Methodology", outside


def test_the_bars_the_rolling_correlation_and_the_curve_grow_to_their_rows():
    assert stretched_charts(PAGE) == [(f"{G}screen", f"{P}screen-bars"),
                                      (f"{G}correlation", f"{P}rolling"),
                                      (f"{G}portfolio", f"{P}marginal")]
