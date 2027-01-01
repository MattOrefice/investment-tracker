"""The Macro page shows PCE inflation, headline and core: the measure the Fed's 2% goal is
set for.

The FOMC states its goal for the annual change in the whole PCE price index (Statement on
Longer-Run Goals and Monetary Policy Strategy). The page measured core CPI and the
breakeven against 2% and said in the label that the target is set for PCE inflation, which
it did not show.

Pinned here, on FRED stubbed: the reading's wording on both sides of each comparison; the
panel, its two rows in the table at the top, and its two lines in the sources list; that
both series are read at one month; and that the panel says so when either is unavailable.
"""
from __future__ import annotations

import json
import os
import shutil

import pandas as pd
import pytest

from src import macro
from tests.page_layout import tables


# ── the reading ──────────────────────────────────────────────────────────────

def test_the_reading_on_freds_november_2026_figures():
    assert macro.interpret_pce(3.7502, 3.4131, core_before=3.0558, core_cpi=2.9330) == (
        "Headline PCE inflation is 3.8%, 1.8 points above the Fed's 2% goal, which is set for "
        "this measure. Core PCE, which leaves out food and energy, is 3.4%, up from 3.1% three "
        "months earlier and 0.5 points above core CPI's 2.9% for the same month.")


@pytest.mark.parametrize("headline, said", [
    (1.4, "is 1.4%, 0.6 points below the Fed's 2% goal"),
    (1.96, "is 2.0%, level with the Fed's 2% goal"),     # as printed, not as computed
    (2.04, "is 2.0%, level with the Fed's 2% goal"),
    (2.95, "is 3.0%, 1.0 point above the Fed's 2% goal"),
])
def test_headline_is_read_against_the_goal_as_both_are_printed(headline, said):
    assert said in macro.interpret_pce(headline, 2.0)


@pytest.mark.parametrize("before, cpi, said", [
    (2.6, 2.4, "is 2.4%, down from 2.6% three months earlier and level with core CPI's 2.4% "
               "for the same month."),
    (2.44, 2.9, "is 2.4%, the same as three months earlier and 0.5 points below core CPI's "
                "2.9% for the same month."),
    (2.1, None, "is 2.4%, up from 2.1% three months earlier."),
    (None, 2.0, "is 2.4%, 0.4 points above core CPI's 2.0% for the same month."),
    (None, None, "is 2.4%."),
])
def test_core_is_read_beside_three_months_ago_and_core_cpi(before, cpi, said):
    assert macro.interpret_pce(2.0, 2.4, core_before=before, core_cpi=cpi).endswith(said)


# ── the page ─────────────────────────────────────────────────────────────────

def _steady(rate: float, last: str = "2026-08-01") -> pd.Series:
    """Prices that rise ``rate`` percent a year, by the same step each month."""
    months = pd.date_range("1959-01-01", last, freq="MS")
    return pd.Series([10 * (1 + rate / 100) ** (i / 12) for i in range(len(months))],
                     index=months)


def _page(tmp_path_factory, stub: dict):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import src.config as config
    import src.db as db
    import src.prices as prices
    from tests.render.test_macro_accuracy import ROOT, _series

    def series(sid, start):
        got = stub.get(sid)
        if isinstance(got, Exception):
            raise got
        return got if got is not None else _series(sid, start)

    mp = pytest.MonkeyPatch()
    copy = tmp_path_factory.mktemp("macro_pce") / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    mp.setattr(db, "DB_PATH", copy)
    mp.setattr(db, "_migrated_paths", set())
    mp.setattr(db, "_RUNTIME_CACHE", None)
    mp.setattr(prices._SESSION, "get", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    mp.setattr(macro, "get_series", series)
    mp.setattr(config, "IS_DEMO", True)
    st.cache_data.clear()
    try:
        at = AppTest.from_file(str(ROOT / "pages" / "3_Macro.py"), default_timeout=600).run()
        assert not at.exception, [str(e.value) for e in at.exception]
        texts = [str(e.value) for e in list(at.caption) + list(at.markdown)]
        glance = tables(at)["macro-glance"]
        rows = dict(zip(glance.index, glance.values.tolist()))
        charts = [json.loads(c.proto.spec) for c in at.get("plotly_chart")]
        return {m.label: m.value for m in at.metric}, texts, rows, charts
    finally:
        st.cache_data.clear()
        mp.undo()


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    return _page(tmp_path_factory, {"PCEPI": _steady(3.6), "PCEPILFE": _steady(3.1),
                                    "CPILFESL": _steady(2.7)})


def test_the_panel_prints_both_and_reads_them(page):
    metrics, texts, _, _ = page
    # The headline is core, and says so: a bare "3.1%" sat over a chart of two lines.
    assert metrics["Core PCE YoY"] == "Core 3.1%"
    assert any("</i>Core 3.1%<" in t and "</i>Headline 3.6%<" in t for t in texts), (
        "the chart's key prints both")
    assert "#### PCE Inflation, Headline and Core: Year-over-Year" in texts
    reading = next(t for t in texts if t.startswith("Headline PCE inflation is "))
    assert reading.startswith(
        "Headline PCE inflation is 3.6%, 1.6 points above the Fed's 2% goal, which is set for "
        "this measure. Core PCE, which leaves out food and energy, is 3.1%, the same as three "
        "months earlier and 0.4 points above core CPI's 2.7% for the same month. FRED PCEPI and "
        "PCEPILFE: ")
    assert any(t.startswith("As of Aug 2026 · headline: ") and "percentile of the 10Y window"
               in t for t in texts)


def test_it_comes_before_core_cpi_in_its_section(page):
    heads = [t for t in page[1] if t.startswith("#### ")]
    at = heads.index("#### PCE Inflation, Headline and Core: Year-over-Year")
    assert heads[at + 1].startswith("#### Core CPI (ex Food & Energy)"), heads[at:at + 2]


def test_the_chart_draws_both_and_the_caption_names_the_goal(page):
    [chart] = [c for c in page[3] if [t.get("name") for t in c["data"]]
               == ["Headline PCE", "Core PCE"]]
    assert 2.0 in [s["y0"] for s in chart["layout"]["shapes"] if s["type"] == "line"]
    assert any(t.startswith("As of Aug 2026 · ")
               and t.endswith(" Dashed: 2%, the Fed's goal for headline PCE.") for t in page[1])


def test_the_table_at_the_top_and_the_sources_list_carry_both(page):
    _, texts, rows, _ = page
    assert "3.6%" in rows["Headline PCE, 12-month"] and "3.1%" in rows["Core PCE, 12-month"]
    assert "Aug 2026" in rows["Headline PCE, 12-month"]
    listed = [ln for t in texts for ln in t.split("  \n") if ln.startswith("**FRED PCEPI")]
    assert len(listed) == 2 and all("last observation **August 1, 2026**" in ln
                                    and ln.endswith("· YoY change computed") for ln in listed)


def test_both_are_read_at_the_last_month_both_have(tmp_path_factory):
    """FRED takes the two in one after the other. Between them, a headline figure for one
    month beside a core figure for the month before would read as a comparison."""
    ahead = _steady(3.6, last="2026-09-01")
    ahead["2026-09-01"] *= 1.05
    _, texts, rows, _ = _page(tmp_path_factory, {
        "PCEPI": ahead, "PCEPILFE": _steady(3.1), "CPILFESL": _steady(2.7)})
    assert rows["Headline PCE, 12-month"][0] == "3.6%"
    assert "Aug 2026" in rows["Headline PCE, 12-month"]
    assert any(t.startswith("As of Aug 2026 · headline: ") for t in texts)


@pytest.mark.parametrize("down", ["PCEPI", "PCEPILFE"])
def test_with_either_unavailable_the_panel_says_so(tmp_path_factory, down):
    stub = {"PCEPI": _steady(3.6), "PCEPILFE": _steady(3.1), "CPILFESL": _steady(2.7)}
    metrics, texts, rows, _ = _page(tmp_path_factory, stub | {down: OSError("no answer")})
    assert "Core PCE YoY" not in metrics
    assert metrics["Core PCE, 12-month"] == ("—" if down == "PCEPILFE" else "3.1%")
    assert "**PCE Inflation**: data temporarily unavailable" in texts
    assert "Unavailable" in rows["Core PCE, 12-month"]
    assert metrics["Core CPI YoY"] == "2.7%", "core CPI does not wait on it"


def test_a_history_too_short_for_a_change_leaves_the_rest_of_the_page_standing(tmp_path_factory):
    metrics, texts, _, _ = _page(tmp_path_factory, {
        "PCEPI": _steady(3.6), "PCEPILFE": _steady(3.1).iloc[-6:], "CPILFESL": _steady(2.7)})
    assert "Core PCE YoY" not in metrics and metrics["Core CPI YoY"] == "2.7%"
    assert "ValueError: no month has a level a year before it" in texts


def test_without_core_cpi_it_makes_no_comparison(tmp_path_factory):
    _, texts, _, _ = _page(tmp_path_factory, {
        "PCEPI": _steady(3.6), "PCEPILFE": _steady(3.1), "CPILFESL": OSError("no answer")})
    reading = next(t for t in texts if t.startswith("Headline PCE inflation is "))
    assert "is 3.1%, the same as three months earlier. FRED PCEPI" in reading
