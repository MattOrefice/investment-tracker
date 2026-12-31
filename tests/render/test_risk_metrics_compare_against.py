"""The Performance page's risk metrics are measured against each benchmark (#417).

A selector chose one of the three, and choosing the 60/40 raised `TypeError: '<=' not
supported between instances of 'builtin_function_or_method' and 'Timestamp'`: a loader had
returned a (series, gaps) pair since 710e9d3 (2026-07-08) and the page took the pair as the
series. No test chose that option. The table has a column for each now, and a benchmark that
could not be priced says so in its own.

Rendered against the frozen test book, offline.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import tables

pytestmark = pytest.mark.usefixtures("frozen_book_module")

PAGE = "pages/2_Performance.py"
GAP_NOTICE = "benchmark cannot be priced"
OWN = ["Volatility, annualized", "Sharpe ratio", "Sortino ratio", "Maximum drawdown",
       "One-day VaR, 95%", "One-day CVaR, 95%"]
AGAINST = ["Active return, annualized", "Tracking error", "Information ratio", "Beta"]


def _render() -> AppTest:
    import streamlit as st
    st.cache_data.clear()
    at = AppTest.from_file(PAGE, default_timeout=180).run()
    st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def test_every_benchmark_has_its_own_figures_and_the_portfolios_against_it():
    table = tables(_render())["performance-risk"]
    assert list(table.columns) == ["Portfolio", "Custom Blended", "60/40", "S&P 500"]
    assert list(table.index) == OWN + AGAINST
    assert not (table.drop(columns="Portfolio") == "—").any(axis=None), table
    assert (table.loc[OWN, "Portfolio"] != "—").all()
    assert (table.loc[AGAINST, "Portfolio"] == "").all(), "the portfolio is not its own benchmark"


def test_a_gap_in_the_60_40_series_carries_the_notice_the_chart_carries(monkeypatch):
    """The risk table prints the shared notice; the Stage 1 chart, which reads the same
    series, prints its own."""
    import src.benchmarks as bm_mod
    real = bm_mod.get_naive_series

    def gapped(kind, start, end=None):
        out = real(kind, start, end)
        if kind == "60_40":
            out.attrs["benchmark_gaps"] = [("60/40 Naive", "AGG", str(out.index[-1].date()))]
        return out

    clean = sum(GAP_NOTICE in w.value for w in _render().warning)
    monkeypatch.setattr(bm_mod, "get_naive_series", gapped)
    from tests.page_layout import within
    at = _render()
    assert sum(GAP_NOTICE in w.value for w in at.warning) >= clean + 2
    assert [e.type for e in within(at, "fs-panel-performance-risk")].count("warning") == 1


def test_a_clean_series_prints_no_gap_notice():
    """The contrast, on the frozen book's own series."""
    assert not [w.value for w in _render().warning if GAP_NOTICE in w.value]


def test_a_benchmark_that_cannot_be_priced_leaves_the_others_and_the_portfolio(monkeypatch):
    """Every close of the blend's missing: its column is dashes, and the portfolio's own
    figures come from a benchmark that has one."""
    import pandas as pd

    import src.benchmarks as bm_mod

    def none(start, end=None):
        days = pd.date_range(start, end or start, freq="D")
        out = pd.Series(float("nan"), index=days)
        out.attrs["benchmark_gaps"] = [("US Large Core", "SPY", str(days[-1].date()))]
        return out

    monkeypatch.setattr(bm_mod, "get_custom_blended_series", none)
    table = tables(_render())["performance-risk"]
    assert (table["Custom Blended"] == "—").all()
    assert (table.loc[OWN, "Portfolio"] != "—").all()
    assert not (table[["60/40", "S&P 500"]] == "—").any(axis=None), table
