"""The landing page's figures, its chart and its policy (December 2026).

It named the site's method and showed nothing it had measured. The figures are computed by
the functions Performance computes its own with, so the two pages must print the same
numbers, and a book or a feed that cannot give one of them must leave the page standing.
"""
from __future__ import annotations

import re

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src import headline
from tests.conftest import FROZEN_TODAY
from tests.page_layout import figures as key_figures, tables

pytestmark = pytest.mark.usefixtures("frozen_book_module")
TODAY = FROZEN_TODAY.isoformat()


def _is_the_pages(h, at, per: str, whole: str) -> None:
    """``h`` is what the rendered Performance page prints: its return under the label
    ``whole``, its two gaps under labels ending in ``per``, the year so far, the deepest fall,
    and each sleeve's weights."""
    shown = key_figures(at)
    assert f"{h.vs_sp500 * 10_000:+.0f} bps" == shown[f"vs. S&P 500{per}"]
    assert f"{h.vs_blended * 10_000:+.0f} bps" == shown[f"vs. Custom Blended{per}"]
    assert f"{h.total_return * 100:.1f}" == f"{float(shown[whole].rstrip('%')):.1f}"
    assert f"{h.ytd * 100:.2f}%" == shown[f"{h.through[:4]} to date"]
    page = tables(at)
    fall = page["performance-risk"].loc["Maximum drawdown", "Portfolio"]
    assert f"{h.drawdown * 100:.1f}%" == fall
    drift = page["performance-drift"]
    assert (h.sleeves, h.in_band) == (len(drift), int((drift["Status"] == "Within").sum()))
    ours = h.policy.map(lambda v: f"{v * 100:.1f}%")
    assert ours["Target"].to_dict() == drift["Target"].to_dict()
    assert ours["Actual"].to_dict() == drift["Actual"].to_dict()


def test_the_figures_are_the_performance_pages(frozen_book_module):
    """On the demo, a year's worth since its simulated years begin."""
    from src.simulated_history import start_month
    h = headline.since_inception(TODAY)
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=180).run()
    assert not at.exception, at.exception
    if start_month() is None:
        assert h.joins is None
        return _is_the_pages(h, at, "", "Return since inception")
    assert (h.since, h.joins) == ("2021-10-01", "2025-05-01")
    _is_the_pages(h, at, ", a year", f"Annualized since {start_month()}")


def test_on_a_ledger_alone_they_are_cumulative(frozen_book_module):
    """As the personal book's are."""
    from tests.conftest import ledger_alone
    with ledger_alone():
        h = headline.since_inception(TODAY)
        at = AppTest.from_file("pages/2_Performance.py", default_timeout=180).run()
        assert not at.exception, at.exception
        assert (h.since, h.joins) == ("2025-05-01", None)
        _is_the_pages(h, at, "", "Return since inception")


def test_a_benchmark_with_no_price_leaves_no_headline(frozen_book_module, monkeypatch):
    import src.benchmarks as benchmarks
    real = benchmarks.get_sp500_series
    monkeypatch.setattr(benchmarks, "get_sp500_series",
                        lambda *a, **k: real(*a, **k) * float("nan"))
    assert headline.since_inception(TODAY) is None


def test_a_book_with_no_portfolio_leaves_no_headline(monkeypatch):
    import src.holdings as holdings

    def none(*_a, **_k):
        raise holdings.PortfolioAccountUnresolved(holdings.NO_TRADE_LEDGER, "no ledger")

    monkeypatch.setattr(holdings, "get_portfolio_account_id", none)
    assert headline.since_inception(TODAY) is None


@pytest.fixture
def landing(monkeypatch):
    import streamlit as st

    def render(figures):
        monkeypatch.setattr(headline, "since_inception", figures)
        st.cache_data.clear()
        at = AppTest.from_file("app.py", default_timeout=300).run()
        assert not at.exception, at.exception
        return at

    yield render
    st.cache_data.clear()


def _headline(since: str, total: float, blended: float, sp500: float, in_band: int, joins=None):
    days = pd.date_range(since, "2026-07-20", freq="MS")
    return headline.Headline(
        since, "2026-07-20", total, blended, sp500, 12, in_band, joins=joins, ytd=0.0412,
        drawdown=-0.219,
        growth={name: pd.Series([1 + n / 100 for n in range(len(days))], index=days)
                for name in ("Portfolio", "Custom Blended", "S&P 500")},
        policy=pd.DataFrame({"Target": [0.6, 0.4], "Actual": [0.62, 0.38],
                             "Drift": [0.02, -0.02]}, index=["US Large Core", "TIPS"]))


def test_the_landing_page_prints_a_years_worth_over_the_simulated_years(landing):
    at = landing(lambda _t: _headline("2021-10-01", 0.1052, 0.0120, -0.0317, 12, "2025-05-01"))
    assert key_figures(at) == {
        "Annualized since October 2021": "+10.5%",
        "vs. blended benchmark, a year": "+120 bps", "vs. S&P 500, a year": "-317 bps",
        "2026 to date": "+4.1%", "Maximum drawdown": "-21.9%", "Sleeves within band": "12 of 12"}
    assert tables(at)["home-policy"].to_dict("index") == {
        "US Large Core": {"Target": "60.0%", "Actual": "62.0%", "Drift": "+200 bps"},
        "TIPS": {"Target": "40.0%", "Actual": "38.0%", "Drift": "-200 bps"}}
    assert len(at.get("plotly_chart")) == 1
    note = next(c.value for c in at.caption if c.value.startswith("The return of today's policy"))
    for said in ("simulated to May 1, 2025", "through July 20, 2026", "July 2026", "hindsight"):
        assert said in note


def test_the_landing_page_prints_them(landing):
    at = landing(lambda _t: _headline("2025-05-01", 0.3094, 0.0124, -0.0218, 11))
    assert key_figures(at) == {
        "Return since May 1, 2025": "+30.9%", "vs. blended benchmark": "+124 bps",
        "vs. S&P 500": "-218 bps", "2026 to date": "+4.1%", "Maximum drawdown": "-21.9%",
        "Sleeves within band": "11 of 12"}
    assert any("through July 20, 2026" in c.value for c in at.caption)


@pytest.mark.parametrize("figures", [lambda _t: None, lambda _t: 1 / 0], ids=["none", "error"])
def test_the_landing_page_stands_without_them(landing, figures):
    at = landing(figures)
    assert not at.metric and not at.error and not at.get("plotly_chart")
    assert not any(re.search("Pricing the portfolio", c.value) for c in at.caption)
    assert len(at.get("page_link")) >= 13, "the cards are there"
