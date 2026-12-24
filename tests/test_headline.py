"""The landing page's four figures (December 2026).

It named the site's method and showed nothing it had measured. The figures are computed by
the functions Performance computes its own with, so the two pages must print the same
numbers, and a book or a feed that cannot give one of them must leave the page standing.
"""
from __future__ import annotations

import re

import pytest
from streamlit.testing.v1 import AppTest

from src import headline
from tests.conftest import FROZEN_TODAY

pytestmark = pytest.mark.usefixtures("frozen_book_module")
TODAY = FROZEN_TODAY.isoformat()


def test_the_figures_are_the_performance_pages(frozen_book_module):
    h = headline.since_inception(TODAY)
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=180).run()
    assert not at.exception, at.exception
    tiles = {m.label: m.value for m in at.metric}
    assert f"{h.vs_sp500 * 10_000:+.0f} bps" == tiles["vs. S&P 500 (since inception)"]
    assert f"{h.vs_blended * 10_000:+.0f} bps" == tiles["vs. Custom Blended (since inception)"]
    summary = next(m.value for m in at.markdown if "cumulative TWR" in m.value)
    assert f"**{h.total_return * 100:.1f}%** cumulative TWR" in summary
    drift = next(d.value for d in at.dataframe if "Drift (bps)" in d.value.columns)
    assert (h.sleeves, h.in_band) == (len(drift), int((drift["Status"] == "✓ Within").sum()))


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


def test_the_landing_page_prints_them(landing):
    at = landing(lambda _t: headline.Headline("2025-05-01", "2026-07-20", 0.3094, 0.0124,
                                              -0.0218, 12, 11))
    assert {m.label: m.value for m in at.metric} == {
        "Return since May 1, 2025": "+30.9%", "vs. blended benchmark": "+124 bps",
        "vs. S&P 500": "-218 bps", "Sleeves within band": "11 of 12"}
    assert any("through July 20, 2026" in c.value for c in at.caption)


@pytest.mark.parametrize("figures", [lambda _t: None, lambda _t: 1 / 0], ids=["none", "error"])
def test_the_landing_page_stands_without_them(landing, figures):
    at = landing(figures)
    assert not at.metric and not at.error
    assert not any(re.search("Pricing the portfolio", c.value) for c in at.caption)
    assert len(at.get("page_link")) >= 13, "the cards are there"
