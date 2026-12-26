"""Core CPI's year-over-year change is over twelve months, across a month FRED has no
value for.

October 2025's CPI was never published, and FRED leaves the month blank. The Macro page
dropped the blank and counted twelve rows back, so each change from November 2025 to
October 2026 was over thirteen months. On FRED's values of December 26, 2026 (below) it
printed January 2026 as 2.9% where the twelve-month change was 2.5%.

Pinned here: the change on those values, on both sides of the gap; the months that have
none; and the page, which prints the twelve-month figure in the panel, the table at the
top and the breakeven's comparison, and names the blank month in its sources list.
"""
from __future__ import annotations

import os
import shutil

import pandas as pd
import pytest

from src import macro

# FRED CPILFESL, seasonally adjusted, as served on December 26, 2026.
LEVELS = pd.Series({
    "2024-08-01": 319.750, "2024-09-01": 320.732, "2024-10-01": 321.731, "2024-11-01": 322.657,
    "2024-12-01": 323.259, "2025-01-01": 324.638, "2025-02-01": 325.465, "2025-03-01": 325.690,
    "2025-04-01": 326.467, "2025-05-01": 326.893, "2025-06-01": 327.658, "2025-07-01": 328.682,
    "2025-08-01": 329.700, "2025-09-01": 330.418, "2025-10-01": float("nan"),
    "2025-11-01": 331.043, "2025-12-01": 331.814, "2026-01-01": 332.793, "2026-02-01": 333.512,
    "2026-03-01": 334.165, "2026-04-01": 335.423, "2026-05-01": 336.121, "2026-06-01": 336.065,
    "2026-07-01": 336.789, "2026-08-01": 337.765, "2026-09-01": 338.896, "2026-10-01": 339.900,
    "2026-11-01": 340.732})
LEVELS.index = pd.to_datetime(LEVELS.index)


def _steady(last: str, missing=()) -> pd.Series:
    """Prices that rise by the same step each month, 2.4% a year, blank in ``missing``."""
    months = pd.date_range("1990-01-01", last, freq="MS")
    s = pd.Series([100 * 1.024 ** (i / 12) for i in range(len(months))], index=months)
    s[pd.to_datetime(list(missing))] = float("nan")
    return s


def test_a_change_is_from_the_same_month_a_year_before():
    s = _steady("2026-11-01", missing=["2025-10-01"])
    change = macro.twelve_month_change(s)
    assert change.round(6).eq(2.4).all(), change[change.round(6) != 2.4]
    by_rows = (s.dropna().pct_change(12) * 100).loc["2025-11-01":"2026-10-01"]
    assert len(by_rows) == 12 and by_rows.gt(2.55).all(), (
        "the contrast: twelve rows back across the gap is thirteen months")


def test_the_two_months_with_no_change_are_the_blank_one_and_its_anniversary():
    s = _steady("2026-11-01", missing=["2025-10-01"])
    change = macro.twelve_month_change(s)
    asked = pd.date_range("1991-01-01", "2026-11-01", freq="MS")
    assert [f"{m:%Y-%m}" for m in asked if m not in change.index] == ["2025-10", "2026-10"]
    assert macro.missing_months(s) == [pd.Timestamp("2025-10-01")]
    assert macro.missing_months(_steady("2026-11-01")) == []


def test_freds_own_values_across_the_gap():
    change = macro.twelve_month_change(LEVELS).round(2)
    by_rows = (LEVELS.dropna().pct_change(12) * 100).round(2)
    assert change["2025-09-01"] == by_rows["2025-09-01"] == 3.02     # before the gap
    assert (change["2026-01-01"], by_rows["2026-01-01"]) == (2.51, 2.95)
    assert "2026-10-01" not in change.index and by_rows["2026-10-01"] == 2.87
    assert change["2026-11-01"] == by_rows["2026-11-01"] == 2.93     # a year past it


def test_a_series_read_daily_is_matched_by_month_too():
    """No CPI is, but the match must not depend on it: February 29 has no day a year on."""
    days = pd.bdate_range("2023-12-01", "2025-06-30")
    s = pd.Series([100.0 if d < pd.Timestamp("2025-01-01") else 103.0 for d in days], index=days)
    change = macro.twelve_month_change(s)
    assert change.index[0] == pd.Timestamp("2024-12-02")
    assert change[:"2024-12-31"].eq(0).all() and change["2025-01-01":].round(6).eq(3).all()
    assert macro.missing_months(s) == []


def test_an_empty_series_has_no_change_and_no_gap():
    empty = pd.Series([float("nan")], index=pd.to_datetime(["2026-01-01"]))
    assert macro.twelve_month_change(empty).empty and macro.missing_months(empty) == []


# ── the page ─────────────────────────────────────────────────────────────────

def _page(tmp_path_factory, cpi: pd.Series):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import src.config as config
    import src.db as db
    import src.prices as prices
    from tests.render.test_macro_accuracy import ROOT, _series
    mp = pytest.MonkeyPatch()
    copy = tmp_path_factory.mktemp("macro_cpi_gap") / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    mp.setattr(db, "DB_PATH", copy)
    mp.setattr(db, "_migrated_paths", set())
    mp.setattr(db, "_RUNTIME_CACHE", None)
    mp.setattr(prices._SESSION, "get", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    mp.setattr(macro, "get_series",
               lambda sid, start: cpi if sid == "CPILFESL" else _series(sid, start))
    mp.setattr(config, "IS_DEMO", True)
    st.cache_data.clear()
    try:
        at = AppTest.from_file(str(ROOT / "pages" / "3_Macro.py"), default_timeout=600).run()
        assert not at.exception, [str(e.value) for e in at.exception]
        texts = [str(e.value) for e in list(at.caption) + list(at.markdown)]
        glance = next(d.value for d in at.dataframe if "Percentile" in d.value.columns)
        return {m.label: m.value for m in at.metric}, texts, glance
    finally:
        st.cache_data.clear()
        mp.undo()


def test_the_page_prints_the_twelve_month_figure_wherever_it_prints_core_cpi(tmp_path_factory):
    metrics, texts, glance = _page(tmp_path_factory, _steady("2026-08-01", ["2025-10-01"]))
    assert metrics["Core CPI YoY"] == "2.4%"
    row = glance[glance.eq("Core CPI, 12-month").any(axis=1)].iloc[0].tolist()
    assert "2.4%" in row, row
    page = " ".join(texts)
    assert "Compared to Core CPI at 2.4%, the market is " in page
    assert "2.6%" not in " ".join(t for t in texts if "Core CPI" in t)
    assert "· YoY change computed; FRED has no value for October 2025" in page


def test_a_month_a_year_after_the_gap_is_not_read_as_the_latest(tmp_path_factory):
    """In October 2026 the newest level had no year-ago level. The panel then holds
    September's change, and dates it September."""
    metrics, texts, glance = _page(tmp_path_factory, _steady("2026-10-01", ["2025-10-01"]))
    assert metrics["Core CPI YoY"] == "2.4%"
    assert any(t.startswith("As of Sep 2026 · ") for t in texts)
    row = " ".join(map(str, glance[glance.eq("Core CPI, 12-month").any(axis=1)].iloc[0]))
    assert "Sep" in row and "Oct" not in row, row


def test_with_no_gap_the_sources_list_names_none(tmp_path_factory):
    _, texts, _ = _page(tmp_path_factory, _steady("2026-08-01"))
    line = next(ln for t in texts for ln in t.split("  \n") if ln.startswith("**FRED CPILFESL"))
    assert line.endswith("· YoY change computed"), line


def test_a_history_too_short_for_a_change_leaves_the_rest_of_the_page_standing(tmp_path_factory):
    """It took the whole page down: the panel read the last change of a series with none."""
    short = _steady("2026-08-01").iloc[-6:]
    metrics, texts, glance = _page(tmp_path_factory, short)
    assert "Core CPI YoY" not in metrics and "10Y Breakeven Inflation" in metrics
    assert "**Core CPI YoY**: data temporarily unavailable" in texts
    assert "ValueError: no month has a level a year before it" in texts
    row = glance[glance.eq("Core CPI, 12-month").any(axis=1)].iloc[0].tolist()
    assert "Unavailable" in row
