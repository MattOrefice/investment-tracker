"""The demo's pages over five years: what a visitor sees without looking for it.

The landing page, Performance, Benchmark Attribution, Factor Profile and Risk open on the
history that starts in October 2021 (src/simulated_history.py). These render them on the
frozen book and hold what they print to the series behind it, to each other, and to the two
things a reader has to be told: which years are simulated, and that the policy was written
after most of them.
"""
from __future__ import annotations

import base64
import json
import re
import sqlite3

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from tests import first_principles as fp
from tests.page_layout import figures, rendered, sections, tables, within

JOINS, BASE, END = "2025-05-01", "2021-09-30", "2026-07-20"
WHOLE = "Since October 2021"
DEPOSIT = ("2026-06-01", "VOO", 300.0)


def _demo() -> bool:
    from src import config
    return config.IS_DEMO


pytestmark = [pytest.mark.usefixtures("frozen_book_module"),
              pytest.mark.skipif(not _demo(), reason="the simulated years are the public demo's")]


def _page(name: str, **choices) -> AppTest:
    at = AppTest.from_file(f"pages/{name}", default_timeout=300).run()
    for key, value in choices.items():
        at.selectbox(key=key).set_value(value).run()
    assert not at.exception, [e.message for e in at.exception]
    return at


def _captions(at: AppTest) -> "list[str]":
    return [str(c.value) for c in at.caption]


def _table(at: AppTest, column: str) -> pd.DataFrame:
    return next(t for t in tables(at).values() if column in t.columns)


def _number(text: str) -> float:
    return float(re.match(r"([+-]?\d+(?:\.\d+)?)", str(text)).group(1))


@pytest.fixture(scope="module")
def performance(frozen_book_module) -> AppTest:
    return _page("2_Performance.py")


# ── Performance ──────────────────────────────────────────────────────────────

def test_it_opens_on_the_whole_history(performance) -> None:
    assert performance.selectbox(key="risk_metrics_window").value == WHOLE
    assert performance.selectbox(key="bf_period").value == "SI"
    assert list(figures(performance))[0] == "Annualized since October 2021", (
        "the five years come before the quarter")
    assert sections(performance)[0] == f"Cumulative Return {WHOLE}"
    assert "Calendar Years" in sections(performance)


def test_the_returns_table_keeps_the_paper_portfolio_on_its_own(performance) -> None:
    rows = _table(performance, "vs Blended")
    assert list(rows.index) == [
        "1 Month", "3 Months", "YTD", "1 Year", "3 Years (annualized)", f"{WHOLE} (annualized)",
        "Paper trades only (annualized)"]
    assert any("from its first day, May 1, 2025" in c for c in _captions(performance))
    book = fp.Book(account_id=1)
    days = (pd.Timestamp(END) - pd.Timestamp(JOINS)).days
    alone = (1 + book.twr(JOINS, END)) ** (365 / days) - 1
    assert _number(rows.iloc[-1]["Portfolio"]) == pytest.approx(alone * 100, abs=0.006)
    for _name, row in rows.iterrows():
        gap = (_number(row["Portfolio"]) - _number(row["Custom Blended"])) * 100
        assert _number(row["vs Blended"]) == pytest.approx(gap, abs=1.1)


def test_the_figures_are_the_two_records_compounded(performance) -> None:
    """The simulated years' growth, and the ledger's own return from first principles."""
    from src.simulated_history import simulated_years
    grown = float(simulated_years(JOINS).growth.iloc[-1]) * (1 + fp.Book(account_id=1).twr(JOINS, END))
    days = (pd.Timestamp(END) - pd.Timestamp(BASE)).days
    yearly = grown ** (365 / days) - 1
    rows = _table(performance, "vs Blended")
    assert _number(rows.loc[f"{WHOLE} (annualized)", "Portfolio"]) == pytest.approx(yearly * 100, abs=0.006)


def test_each_year_splits_into_design_and_implementation(performance) -> None:
    years = _table(performance, "Implementation")
    assert list(years.index) == ["2021 (from October)", "2022", "2023", "2024", "2025",
                                 "2026 (to July 20)"]
    for _name, y in years.iterrows():
        total = (_number(y["Portfolio"]) - _number(y["60/40"])) * 100
        assert _number(y["SAA design"]) + _number(y["Implementation"]) == pytest.approx(total, abs=11), y
    assert _number(years.loc["2022", "Portfolio"]) < 0 < _number(years.loc["2023", "Portfolio"])


def test_the_attribution_sums_to_the_gap_in_the_table(performance) -> None:
    tiles = {m.label: m.value for m in performance.metric}
    stage1, stage2, total = (_number(tiles[f"{k}, a year"]) for k in (
        "Stage 1: SAA design", "Stage 2: implementation", "Total: portfolio vs. 60/40"))
    assert stage1 + stage2 == pytest.approx(total, abs=1.1)
    rows = _table(performance, "vs Blended")
    assert stage2 == pytest.approx(_number(rows.loc[f"{WHOLE} (annualized)", "vs Blended"]), abs=1.1)
    said = _captions(performance)
    line = next(c for c in said if c.startswith("**BF decomposition:**"))
    assert "a year" in line and "vs. Stage 2: ✓ +0.00 bps" in line
    effects = tables(performance)["performance-brinson"]
    drag = float(re.search(r"cash drag: ([+-]\d+\.\d+)%", line).group(1)) * 100
    assert effects["Total"].astype(float).sum() + drag == pytest.approx(stage2, abs=1.1)
    units = [str(m.value) for m in performance.markdown if "by sleeve, " in str(m.value)]
    assert len(units) == 3 and all("bps a year" in u for u in units), units


def _chart(at: AppTest) -> dict:
    chart, = within(at, "fs-chart-performance-growth")
    return json.loads(chart.proto.spec)


def test_the_chart_marks_what_is_simulated_and_when_the_policy_was_set(performance) -> None:
    from src.simulated_history import POLICY_SET
    layout = _chart(performance)["layout"]
    shaded = [s for s in layout["shapes"] if s["type"] == "rect"]
    assert [(s["x0"][:10], s["x1"][:10]) for s in shaded] == [(BASE, JOINS)]
    assert {s["x0"] for s in layout["shapes"] if s["type"] == "line"} == {JOINS, POLICY_SET.isoformat()}
    assert {a["text"] for a in layout["annotations"]} == {"Simulated", "Paper trades", "Policy set"}
    assert any("The shaded years are simulated." in c and "July 19, 2026" in c
               for c in _captions(performance))


def test_the_disclosure_opens_the_pages_notes(performance) -> None:
    """Under the figures it is about, and above every chart and table."""
    note = "**Simulated from October 1, 2021 to May 1, 2025:**"
    said = [(i, str(e.value)) for i, (e, _) in enumerate(rendered(performance))
            if e.type == "caption" and note in str(e.value)]
    assert len(said) == 1 and "hindsight" in said[0][1]
    first = next(i for i, (e, _) in enumerate(rendered(performance)) if e.type == "subheader")
    assert said[0][0] < first
    fall = next(c for c in _captions(performance) if "deepest fall" in c)
    assert "January 4, 2022 to September 30, 2022" in fall and "December 19, 2023" in fall


@pytest.mark.parametrize("window", ["1M", "3M", "YTD", "1Y"])
def test_the_shorter_windows_are_the_ledgers_as_before(performance, window) -> None:
    """The simulated years change no window that starts after them."""
    from tests.conftest import ledger_alone
    label = {"1M": "1 Month", "3M": "3 Months", "YTD": "YTD", "1Y": "1 Year"}[window]
    here = _page("2_Performance.py", bf_period=window)
    with ledger_alone():
        before = _page("2_Performance.py", bf_period=window)
    assert _table(here, "vs Blended").loc[label].to_dict() == _table(before, "vs Blended").loc[label].to_dict()
    for tile in ("Stage 1: SAA design", "Stage 2: implementation"):
        assert ({m.label: m.value for m in here.metric}[tile]
                == {m.label: m.value for m in before.metric}[tile])
    pd.testing.assert_frame_equal(tables(here)["performance-brinson"],
                                  tables(before)["performance-brinson"])


# ── a deposit, and a fund with no price ──────────────────────────────────────

@pytest.fixture
def changed_book(frozen_book_module, tmp_path, monkeypatch):
    """A copy of the module's book, for a test that changes it."""
    import shutil

    import src.db
    import streamlit as st
    copy = tmp_path / "book.db"
    shutil.copyfile(frozen_book_module, copy)
    monkeypatch.setattr(src.db, "DB_PATH", copy)
    monkeypatch.setattr(src.db, "_migrated_paths", set())
    st.cache_data.clear()
    yield copy
    st.cache_data.clear()


def test_a_deposit_is_not_counted_as_return(changed_book) -> None:
    """The window is cut on the day the money arrives, so the effects still sum, and there is
    nothing to disclose."""
    from src.simulated_history import simulated_years
    fp.plant_deposit(changed_book, *DEPOSIT)
    reference = fp.Book(account_id=1)
    assert reference.value_ratio(JOINS, END) - reference.twr(JOINS, END) > 0.10, "premise"
    at = _page("2_Performance.py")
    test_the_figures_are_the_two_records_compounded(at)
    test_the_attribution_sums_to_the_gap_in_the_table(at)
    assert not any(c.startswith("**Attribution cannot see") for c in _captions(at))
    y = next(t for t in _chart(at)["data"] if t["name"] == "Portfolio")["y"]
    y = np.frombuffer(base64.b64decode(y["bdata"]), dtype=y["dtype"]) if isinstance(y, dict) else y
    grown = float(simulated_years(JOINS).growth.iloc[-1]) * (1 + reference.twr(JOINS, END))
    assert float(y[-1]) == pytest.approx((grown - 1) * 100, abs=1e-6)


@pytest.mark.parametrize("name", ["2_Performance.py", "4_Factor_Profile.py",
                                  "6_Benchmark_Attribution.py", "7_Risk.py"])
def test_a_fund_priced_only_later_leaves_the_ledger_and_says_so(changed_book, name) -> None:
    """The page stands on the ledger's own history and names the fund."""
    con = sqlite3.connect(changed_book)
    with con:
        con.execute("DELETE FROM prices WHERE ticker = 'IQLT' AND price_date < '2025-05-01'")
    con.close()
    at = _page(name)
    note = ("The simulated years before May 1, 2025 are not shown: IQLT has no close before "
            "May 1, 2025.")
    assert any(note in str(w.value) for w in at.warning), [w.value for w in at.warning]
    text = " ".join(_captions(at) + [str(m.value) for m in at.markdown]
                    + [m.label for m in at.metric])
    assert "Simulated from" not in text and "since inception" in text.lower()


# ── the other pages ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, counted", [
    ("4_Factor_Profile.py", r"T = ([\d,]+) obs\. Sample window"),
    ("6_Benchmark_Attribution.py", None),
    ("7_Risk.py", r"Sample window: .*, ([\d,]+) trading days\.")])
def test_the_regressions_open_on_five_years(frozen_book_module, name, counted) -> None:
    at = _page(name)
    said = _captions(at)
    windows = [c for c in said if "Sample window: " in c]
    assert windows and all("Sample window: October 1, 2021 to " in c for c in windows)
    assert any("since October 2021" in c for c in said)
    assert any("hindsight" in c or "chosen with most of this period in view" in c for c in said)
    n = (re.search(counted, windows[0]).group(1) if counted else figures(at)["Observations"])
    assert int(n.replace(",", "")) > 1_100


def test_the_attribution_page_says_what_separates_its_intercept_from_stage_2(frozen_book_module) -> None:
    """Both pages open on one window with the simulated years, and on two without them.
    test_benchmark_attribution_render.py reads the same note on the live book, where a
    machine that cannot fetch prices skips it."""
    from tests.conftest import ledger_alone
    same, two = "so the two differ over the same window", "this regression covers the since-inception window"

    def note() -> str:
        return " ".join(str(m.value) for m in _page("6_Benchmark_Attribution.py").markdown)

    assert same in note() and two not in note()
    with ledger_alone():
        assert two in note() and same not in note()


def test_the_backtest_page_says_how_it_differs(frozen_book_module) -> None:
    at = _page("16_Policy_Backtest.py")
    assert any("The other pages' history starts in October 2021" in c for c in _captions(at))


def test_every_demo_page_says_how_far_back_the_policy_is_simulated() -> None:
    from src.config import get_demo_banner_text
    assert get_demo_banner_text() == (
        "**Demo mode**: a paper-trade portfolio from May 2025, with its policy simulated back to "
        "October 2021. Methodology and inference are real; positions are illustrative.")
