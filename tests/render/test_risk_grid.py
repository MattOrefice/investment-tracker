"""Risk's sections two to a row from 2,200px (December 2026).

The factor decomposition and the scenario stress test sit side by side, each ending in a
divider, the one between them and the one before Risk Contribution. In Risk
Contribution the chart and its caption sit beside the table and its two captions, and
the chart, the shorter side, grows to the row. The divider before Risk Contribution was
the section's own first element. Its callers draw it now, so on the full page it can end
the scenarios' panel, and every path still draws it once, in the same place.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, first_heading, heading, rendered, rendered_grids, stretched_charts

PAGE = ROOT / "pages" / "7_Risk.py"
P = "endow-panel-risk-"
G = "endow-grid-risk-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


def _render():
    import streamlit as st
    st.cache_data.clear()
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.fixture(scope="module")
def page(frozen_book_module):
    return _render()


def _in(elements, panel):
    return [(e.type, heading(e) or (str(e.value).split()[0:2] if e.type == "caption" else ""))
            for e, inside in elements if inside and inside[-1] == panel]


def test_two_grids_of_two(page):
    assert rendered_grids(page) == {
        f"{G}factors": [f"{P}decomposition", f"{P}scenarios"],
        f"{G}contribution": [f"{P}contribution-chart", f"{P}contribution-table"],
    }


def test_a_caption_does_not_place_what_sits_beside_it(page):
    """From 2,200px the table sits beside the chart's caption, and the decomposition beside
    the scenarios: the captions name them, without "below" and "above"."""
    elements = rendered(page)

    def captions(panel):
        return [str(e.value) for e, inside in elements
                if inside and inside[-1] == panel and e.type == "caption"]
    chart, scenarios = captions(f"{P}contribution-chart"), captions(f"{P}scenarios")
    assert chart[0].endswith("the sleeve diversifies. The table gives the exact figures.")
    assert scenarios[0] == ("Estimated instantaneous portfolio impact under five factor "
                            "shocks, applying the factor betas to duration-translated factor "
                            "moves.")
    assert not [c for c in chart + scenarios[:1] if "below" in c or "above" in c]


def test_how_to_read_the_scenarios_names_the_decomposition_without_placing_it(page):
    """From 2,200px the scenarios sit beside the factor decomposition, not under it: How to
    read this section names it, without "above"."""
    said = [str(e.value) for e, inside in rendered(page)
            if inside and inside[-1] == f"{P}scenarios" and e.type == "markdown"
            and "same factor betas" in str(e.value)]
    assert len(said) == 1, said
    assert said[0].startswith("Each scenario applies the **same factor betas** as the factor "
                              "decomposition to a set of factor shocks: "), said[0]
    assert "above" not in said[0] and "below" not in said[0]


def test_each_panel_holds_its_part_of_the_section(page):
    elements = rendered(page)
    assert first_heading(elements, f"{P}decomposition") == "Factor Decomposition"
    assert first_heading(elements, f"{P}scenarios") == "Scenario Stress Test"
    assert _in(elements, f"{P}contribution-chart") == [
        ("plotly_chart", ""), ("caption", ["Each", "sleeve's"])]
    assert _in(elements, f"{P}contribution-table") == [
        ("dataframe", ""), ("caption", ["Euler", "check:"]), ("caption", ["Sample", "covariance"])]
    for panel in (f"{P}decomposition", f"{P}scenarios"):
        types = [t for t, _ in _in(elements, panel)]
        assert types[-1] == "divider" and types.count("divider") == 1, (panel, types)
    assert "dataframe" in [t for t, _ in _in(elements, f"{P}decomposition")]
    assert "dataframe" in [t for t, _ in _in(elements, f"{P}scenarios")]


def test_what_comes_before_and_after_each_grid(page):
    """A grid is a container in the page's flow: an element written outside its panels
    lands after it, across the full width."""
    elements = rendered(page)

    def edges(grid):
        held = [i for i, (_e, inside) in enumerate(elements) if grid in inside]
        assert held == list(range(held[0], held[-1] + 1)), grid
        before, after = elements[held[0] - 1][0], elements[held[-1] + 1][0]
        return before.type, heading(after) or getattr(after, "label", after.type)

    assert edges(f"{G}factors") == ("divider", "Risk Contribution")
    assert edges(f"{G}contribution") == ("caption", "Risk-contribution methodology & disclosure")
    assert [heading(e) for e, inside in elements if e.type == "subheader" and not inside] == [
        "Risk Contribution"]


def test_the_risk_contribution_chart_grows_to_its_row():
    assert stretched_charts(PAGE) == [(f"{G}contribution", f"{P}contribution-chart")]


@pytest.mark.parametrize("rc_days", [70, 40])
def test_a_short_regression_keeps_one_divider_before_risk_contribution(monkeypatch, rc_days):
    """With the regression short the page stops before the scenarios' panel: the grid
    holds the decomposition's opening alone, and the divider before Risk Contribution
    is drawn once, by the caller."""
    import src.risk as risk
    from tests.render.test_risk_render import _synthetic_rc
    lagging = {"status": "insufficient_history", "n": 14, "min_obs": 30}
    monkeypatch.setattr(risk, "run_portfolio_factor_regression", lambda *a, **k: lagging)
    monkeypatch.setattr(risk, "run_risk_contribution", _synthetic_rc(rc_days))
    at = _render()
    elements = rendered(at)
    assert rendered_grids(at)[f"{G}factors"] == [f"{P}decomposition"]
    at_rc = next(i for i, (e, _inside) in enumerate(elements) if heading(e) == "Risk Contribution")
    assert elements[at_rc - 1][0].type == "divider"
    assert elements[at_rc - 2][0].type != "divider"
    assert (f"{G}contribution" in rendered_grids(at)) == (rc_days == 70)


def test_an_unpriced_holding_keeps_one_divider_before_risk_contribution(monkeypatch):
    import src.simulated_history as sh
    from src.coverage import UnpricedHolding
    from src.holdings import UnpricedHoldingError

    def unpriced(*a, **k):
        raise UnpricedHoldingError((UnpricedHolding("VOO", "2026-04-01", "2026-05-14", 30),))

    monkeypatch.setattr(sh, "portfolio_history", unpriced)
    at = _render()
    elements = rendered(at)
    assert rendered_grids(at)[f"{G}factors"] == [f"{P}decomposition"]
    at_rc = next(i for i, (e, _inside) in enumerate(elements) if heading(e) == "Risk Contribution")
    assert [e.type for e, _inside in elements[at_rc - 2:at_rc]] == ["info", "divider"]
