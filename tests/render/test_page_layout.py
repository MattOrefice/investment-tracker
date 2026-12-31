"""Every page is built from the same parts, in the same order (December 2026).

A head, six key figures, a row of notes, then sections, each opening on a rule with its name
and its controls. The parts are src/ui_helpers.py's (page_head, key_figures, page_notes,
panels, panel_head, show_chart, figures_table) and assets/site.css lays them out, so what is
held here is that every page uses them: a heading, a chart or a row written another way would
be the one thing on the page that lines up with nothing.

The public pages render on the frozen book, and the three private ones on the synthetic
personal book (tests/test_sell_plan.py): no personal figure.
"""
from __future__ import annotations

import json
import re

import pytest
from streamlit.testing.v1 import AppTest

from src import config
from tests.page_layout import (ROOT, block_key, figures, heading, rendered, rows, sections,
                               tables, within)
from tests.stylesheets import rules, stylesheet
from tests.test_rollover_pages import HOUSEHOLD, _render
from tests.test_sell_plan import (  # noqa: F401  (bootstrapped_book is a fixture)
    SYNTHETIC_RESIDENCE, _personal_page, bootstrapped_book)

DEMO = config.IS_DEMO        # the demo's history starts with its simulated years

# Each page's sections, in the order it writes them. Below 1,700px they stack in it.
SECTIONS = {
    "app": [f"Cumulative Return Since {'October 2021' if DEMO else 'May 1, 2025'}",
            "Policy and Positions", "Portfolio", "Markets & Macro", "Operations",
            *([] if DEMO else ["Household"])],
    "1_SAA": ["Sleeve Allocation", "Investment Thesis", "Rationale", "Endowment Context"],
    "2_Performance": [f"Cumulative Return Since {'October 2021' if DEMO else 'Inception'}",
                      "Period Returns", *(["Calendar Years"] if DEMO else []),
                      "Risk-Adjusted Metrics", "Two-Stage Attribution", "Drift Analysis",
                      "Fixed Income Effective Duration"],
    "3_Macro": ["At a Glance", "Regime", "Growth", "Inflation",
                "Interest Rates & Monetary Policy", "Credit", "Financial Conditions",
                "Cross-Asset Performance", "Valuation", "Sector Leadership", "Best and Worst",
                "Factor Regime"],
    "4_Factor_Profile": ["Loadings at a Glance", "The Factors", "US Equity Sleeve",
                         "International Core Sleeve", "Fixed Income Sleeve",
                         "International Tilt Sleeves: Fund vs Canada-Matched Control",
                         "International Quality: IDHQ", "International Large Value: AVIV",
                         "International Small Value: AVDV", "Emerging Markets",
                         "Reading a Residual", "Method"],
    "5_Asset_Evaluation": ["Candidate Correlation Screen", "Case Study: Bitcoin",
                           "1. Univariate Statistics", "2. Full-Sample Correlation vs SAA Sleeves",
                           "3. Rolling 60-Day Correlation: BTC vs SPY",
                           "4. Robustness: Daily vs Weekly Correlations",
                           "5. Mean-Variance: Unconstrained Tangency",
                           "6. Mean-Variance: Constrained Tangency (max 25%)",
                           "7. Marginal Sharpe Contribution", "8. Drawdown Sensitivity",
                           "9. Regime-Conditional Correlation", "10. Decision Framework Summary"],
    "6_Benchmark_Attribution": ["Regression", "Interpretation", "Factor Definitions"],
    "7_Risk": ["Factor Decomposition", "Scenario Stress Test", "Risk Contribution"],
    "8_Research": ["Featured Selections", "Funds and Benchmarks", "Why Each Fund"],
    "9_Correlations": ["Trailing 60-day Correlations", "Notable Pairs", "Average Over Time",
                       "Equity and Bond–Equity", "One Pair Over Time"],
    "10_Trade_Log": ["Trades", "Investment Theses", "Position Theses", "Themes"],
    "11_Capital_Deployment": ["Deploy New Cash", "Rebalancing Check", "Weights and Bands",
                              "Each Sleeve in Its Band"],
    "12_Tax_Lots": ["Lots", "Sleeve Summary", "Tax-Loss Harvest Candidates"],
    "13_Household_View": ["Actual vs. Target", "Drift Detail", "Off-SAA Exposure",
                          "Account Performance", "By-Account Breakdown", "Concentration",
                          "Strategic Comparison — SAA vs Advisor Book"],
    "14_Asset_Location": ["Act now", "Evaluate", "Blocked", "Accepted"],
    "15_Liquidity": ["Sell Plan: Raise Cash from Taxable Accounts",
                     "Every Holding, Cheapest to Convert First",
                     "Marginal Cost of the Next Dollar Raised", "What Each Tier Costs"],
    "16_Policy_Backtest": ["Growth", "Drawdowns", "Calendar Years", "Return and Risk",
                           "Against Each Comparison", "Rolling 5-Year Returns",
                           "Stress Episodes", "Sleeve Weights Over Time", "Rebalances",
                           "Sleeves on Their Own", "Sleeves, Funds, and Proxies", "The Data",
                           "Method", "Sources"],
}
PRIVATE = ("13_Household_View", "14_Asset_Location", "15_Liquidity")


@pytest.fixture(scope="module")
def public(frozen_book_module):
    """Each public page and Home, rendered when first asked for."""
    import streamlit as st
    seen = {}

    def page(name):
        if name not in seen:
            st.cache_data.clear()
            path = ROOT / ("app.py" if name == "app" else f"pages/{name}.py")
            seen[name] = AppTest.from_file(str(path), default_timeout=300).run()
            assert not seen[name].exception, [str(e.value)[:300] for e in seen[name].exception]
        return seen[name]

    return page


@pytest.fixture(scope="module")
def private(bootstrapped_book, tmp_path_factory):  # noqa: F811
    """Each private page on the synthetic personal book, with no returns file, whether or not
    the owner's own is there."""
    import src.household as household
    seen = {}
    for name in PRIVATE:
        with pytest.MonkeyPatch.context() as mp:
            here = tmp_path_factory.mktemp("layout")
            mp.setattr(household, "RETURNS_DIR", here / "none")
            if name == "15_Liquidity":
                seen[name], _ = _personal_page(mp, bootstrapped_book, here, SYNTHETIC_RESIDENCE)
                seen[name].run()
            else:
                seen[name] = _render(mp, here, bootstrapped_book, name, HOUSEHOLD)
            assert not seen[name].exception, [str(e.value)[:300] for e in seen[name].exception]
    return seen.__getitem__


@pytest.fixture(params=list(SECTIONS))
def page(request):
    """(A page's name, its render), for every page of the site."""
    name = request.param
    return name, request.getfixturevalue("private" if name in PRIVATE else "public")(name)


def test_every_page_of_the_site_is_here():
    assert set(SECTIONS) == {"app", *(p.stem for p in (ROOT / "pages").glob("*.py"))}


def test_it_opens_with_its_name_a_line_on_what_it_shows_and_how_current_it_is(page):
    name, at = page
    head = within(at, "fs-head")
    hypothetical = name == "16_Policy_Backtest"        # its months are fixed, and in its line
    assert [e.type for e in head] == ["title", "markdown", "empty" if hypothetical else "caption"]
    assert 'class="fs-lede"' in head[1].value
    before = [e.type for e, _ in rendered(at) if e.type != "empty"
              and not (e.type == "markdown" and str(e.value).startswith("<style>"))][:1]
    # A hypothetical record says so before its own name: the owner's rule for that page.
    assert before == (["info"] if hypothetical else ["title"]), (name, before)


def test_it_has_six_key_figures_or_none(page):
    """Two to each of the three columns, so they line up with the sections under them."""
    name, at = page
    shown = figures(at)
    assert len(shown) == (0 if name == "4_Factor_Profile" else 6), (name, list(shown))
    assert all(str(value).strip() for value in shown.values()), shown


def test_its_sections_and_their_order(page):
    name, at = page
    assert sections(at) == SECTIONS[name]


def test_every_heading_is_a_sections_or_a_readings(page):
    """One written another way would open on no rule, or on a rule that lines up with
    nothing. A small heading inside a section is a "####" line, and what an expander holds is
    its own."""
    from streamlit.testing.v1.element_tree import Block

    def outside_expanders(node):
        if isinstance(node, Block):
            if node.type != "expander":
                for child in node.children.values():
                    yield from outside_expanders(child)
        else:
            yield node

    name, at = page
    placed = {id(e) for e, inside in rendered(at)
              if inside and inside[-1].startswith(("fs-head", "fs-panel-head-", "fs-reading-"))}
    loose = [(e.type, heading(e)) for e in outside_expanders(at.main)
             if heading(e) and id(e) not in placed
             and not (e.type == "markdown" and str(e.value).startswith("#### "))]
    assert not loose, (name, loose)


def test_every_chart_fills_a_box_of_the_grids_height(page):
    """A chart with a height of its own ends short of its neighbour, and its height is in
    pixels, which do not grow with the page's type."""
    name, at = page
    for chart, inside in rendered(at):
        if chart.type in ("plotly_chart", "vega_lite_chart", "arrow_vega_lite_chart"):
            assert inside and inside[-1].startswith("fs-chart-"), (name, inside)
            assert json.loads(chart.proto.spec)["layout"].get("height") is None, (name, inside)


def test_a_row_holds_as_many_sections_as_its_kind_lays_out(page):
    name, at = page
    for row, held in rows(at).items():
        assert held and all(key.startswith(("fs-panel-", "fs-note-", "fs-row-even-"))
                            for key in held), (name, row, held)
        if not row.startswith("fs-row-thirds-"):
            assert len(held) == 2, (name, row, held)


def test_a_tables_shares_are_one_to_a_column_and_make_its_whole_width(page):
    """Nine shares of 100% for ten columns left the tenth none: the correlations of Policy
    Backtest's stand-ins were written to the page and shown nowhere on it (December 2026)."""
    name, at = page
    held = tables(at)
    for element, inside in rendered(at):
        if element.type == "markdown" and inside and inside[-1].startswith("fs-table-"):
            shares = [int(share) for share in re.findall(
                r"thead th:nth-child\(\d+\) \{ width: (\d+)% !important; \}", element.value)]
            table = held[inside[-1].removeprefix("fs-table-").removeprefix("words-")]
            assert not shares or (len(shares), sum(shares)) == (len(table.columns) + 1, 100), (
                name, inside[-1], shares, list(table.columns))


def test_every_rule_of_the_stylesheet_is_for_something_a_page_draws(public, private):
    """A rule for a key no page gives is what a layout leaves behind when it changes."""
    drawn = {key for name in SECTIONS
             for _, inside in rendered((private if name in PRIVATE else public)(name))
             for key in inside}
    asked = {key for _, selector in rules(stylesheet())
             for key in re.findall(r"st-key-(fs-[a-z0-9-]*)", selector)}
    # Drawn on the book's own terms: a decision with a row of positions to open, a list that
    # is long enough to scroll.
    assert len(asked) > 20, "premise: the scan found the keys"
    assert not {key for key in asked if not any(k.startswith(key) for k in drawn)}


def test_the_container_reader_reads_the_keys(public):
    """A Streamlit that stopped handing a test a container's key would empty every check
    above."""
    from streamlit.testing.v1.element_tree import Block
    assert [block_key(n) for n in public("7_Risk").main if isinstance(n, Block)
            and block_key(n) == "fs-head"] == ["fs-head"]
