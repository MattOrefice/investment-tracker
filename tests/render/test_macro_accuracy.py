"""Macro accuracy (2026-09-25 audit, item 5), rendered on synthetic FRED data.

The page said "Late-cycle — the yield curve is inverted or labor markets are
historically tight" beside a +0.31% curve and 4.1% unemployment its own panel called
mid-cycle; "the 6% TIPS sleeve" with TIPS at 4.1%; "As of Apr 2026" for Q2 GDP; rate
volatility "0.79%" for 79 bp; "~2.5% (CBO estimate)"; an ETF-proxy percentile of "full
history" ranked against a few months; "outperformed ... by 0.0%"; credit percentiles "of
full history" on a series that starts in September 2023; two different real 10Y
yields; and "NBER Recession: None". Each is checked here as a visitor reads it.

FRED is stubbed at src.macro.get_series with deterministic series built around the
audit's own values, so the render is offline and repeatable.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import src.config as config
import src.db as db
import src.prices as prices
from tests.page_layout import figures, legend, rendered, tables

ROOT = Path(__file__).resolve().parent.parent.parent
END = pd.Timestamp("2026-09-24")


def _series(series_id: str, start: str) -> pd.Series:
    rng = np.random.default_rng(zlib.crc32(series_id.encode()))   # hash() differs by run
    monthly = pd.date_range("1948-01-01", "2026-08-01", freq="MS")
    daily = pd.bdate_range("1976-06-01", END)
    if series_id == "USREC":
        s = pd.Series(0.0, index=monthly)
    elif series_id == "UNRATE":
        s = pd.Series(np.clip(5.7 + np.cumsum(rng.normal(0, 0.15, len(monthly))), 3.4, 10.5),
                      index=monthly)
        s.iloc[-1] = 4.1
    elif series_id == "A191RL1Q225SBEA":
        q = pd.date_range("1947-01-01", "2026-04-01", freq="QS")
        s = pd.Series(rng.normal(2.8, 3.0, len(q)), index=q)
        s.iloc[-1] = 3.0
    elif series_id in ("BAMLH0A0HYM2", "BAMLC0A0CM", "BAMLH0A3HYC"):
        idx = pd.bdate_range("2023-09-01", END)
        base = {"BAMLH0A0HYM2": 3.2, "BAMLC0A0CM": 0.95, "BAMLH0A3HYC": 7.5}[series_id]
        s = pd.Series(base + rng.normal(0, 0.1, len(idx)).cumsum() * 0.05, index=idx)
    elif series_id in ("CPILFESL", "PCEPI", "PCEPILFE"):
        s = pd.Series(np.linspace(20, 330, len(monthly)), index=monthly)
    elif series_id in ("CFNAIDIFF",):
        s = pd.Series(rng.normal(0, 0.2, len(monthly)), index=monthly)
    elif series_id == "NFCI":
        w = pd.date_range("1971-01-08", END, freq="W-FRI")
        s = pd.Series(rng.normal(-0.4, 0.3, len(w)), index=w)
    else:
        level = {"T10Y2Y": 0.9, "DFF": 3.88, "DGS10": 4.2, "DGS3MO": 4.24, "DGS2": 3.9,
                 "DGS1": 4.0, "DGS5": 4.0, "DGS7": 4.1, "DGS20": 4.6, "DGS30": 4.7,
                 "T10YIE": 2.3, "DFII10": 2.85, "DTWEXBGS": 120.0}.get(series_id, 1.0)
        s = pd.Series(level + rng.normal(0, 0.05, len(daily)).cumsum() * 0.2, index=daily)
        if series_id == "T10Y2Y":
            s.iloc[-1] = 0.31
        if series_id == "DFII10":
            s.iloc[-1] = 2.85
    return s[s.index >= pd.Timestamp(start)]


def _render(mp, tmp, series):
    """Macro rendered offline on a copy of demo.db, FRED answered by ``series``."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import src.macro as macro
    copy = tmp / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    # One sector up and one down on the book's last day, so the sectors' chart holds a gain
    # and a loss whatever the market did in the year the page reads.
    con = sqlite3.connect(copy)
    with con:
        for sector, move in (("XLK", 1.5), ("XLU", 0.5)):
            assert con.execute(
                "UPDATE prices SET close = close * ? WHERE ticker = ? AND price_date = "
                "(SELECT MAX(price_date) FROM prices WHERE ticker = ?)",
                (move, sector, sector)).rowcount == 1
    con.close()
    mp.setattr(db, "DB_PATH", copy)
    mp.setattr(db, "_migrated_paths", set())
    mp.setattr(db, "_RUNTIME_CACHE", None)
    mp.setattr(prices._SESSION, "get", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    mp.setattr(macro, "get_series", series)
    mp.setattr(config, "IS_DEMO", True)
    # Closes an earlier test fetched are held for the process, and would be served here past
    # the book's last one: the sectors then had gains only, as a full run found.
    prices._reset_trailing_memo()
    st.cache_data.clear()
    at = AppTest.from_file(str(ROOT / "pages" / "3_Macro.py"), default_timeout=600).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at, [str(e.value) for e in list(at.caption) + list(at.markdown) + list(at.info)]


@pytest.fixture(scope="module")
def macro_page(tmp_path_factory):
    import streamlit as st
    mp = pytest.MonkeyPatch()
    yield _render(mp, tmp_path_factory.mktemp("macro"), _series)
    st.cache_data.clear()
    mp.undo()


def _any(texts, needle):
    return any(needle in t for t in texts)


def test_the_regime_verdict_cites_what_fired(macro_page):
    at, texts = macro_page
    assert _any(texts, "**Current regime: Late-cycle.** Unemployment at 4.1% is below the 4.2% "
                       "tight-labor threshold. Not triggered: the 2/10 curve at +31\u00a0bps is "
                       "above the -25\u00a0bps inversion trigger.")
    assert not _any(texts, "The yield curve is inverted or labor markets are historically tight")


def test_the_unemployment_panel_speaks_on_the_classifiers_basis(macro_page):
    _, texts = macro_page
    assert _any(texts, "below the regime classifier's 4.2% tight-labor threshold, a late-cycle signal")
    assert not _any(texts, "mid-cycle labor market")


def test_no_recession_reads_as_no(macro_page):
    """Not "None", which beside a label on a page of data reads as a value that is missing."""
    at, _ = macro_page
    assert figures(at)["NBER Recession (USREC)"] == "No"


def test_the_tips_sleeve_weight_is_the_saas(macro_page):
    _, texts = macro_page
    from src.sleeve_config import strategic_sleeve_weights
    tips = f"{strategic_sleeve_weights()['TIPS'] * 100:.1f}%"
    assert tips == "4.1%", "premise: the demo's TIPS target"
    assert _any(texts, f"directly relevant to the {tips} TIPS sleeve")
    assert not _any(texts, "the 6% TIPS sleeve")


def test_gdp_is_labelled_by_its_quarter(macro_page):
    _, texts = macro_page
    assert _any(texts, "As of Q2 2026 (quarterly release")
    assert not _any(texts, "As of Apr 2026")


def test_rate_volatility_is_in_basis_points(macro_page):
    at, texts = macro_page
    rv = next(m for m in at.metric if m.label == "Rate Volatility (10Y Realized)")
    assert str(rv.value).endswith(" bps") and "%" not in str(rv.value)
    assert _any(texts, "Rate volatility at ") and not _any(texts, "% (annualized) is")


def test_the_gdp_trend_cites_its_source_not_cbo(macro_page):
    """MIGRATED at #424: from the trend to 3.5% the growth rate stands alone, so the
    caption cites the trend only outside that band. The demo book's latest quarter
    decides which; either way the trend is never the CBO's."""
    from src import macro
    _, texts = macro_page
    caption = next(t for t in texts if ". FRED A191RL1Q225SBEA" in t)
    rate = float(re.search(r"(-?\d+\.\d)%", caption).group(1))
    if macro.GDP_TREND <= rate < macro.GDP_ABOVE_TREND:
        assert caption.startswith(f"Real GDP growth is {rate:.1f}%. FRED"), caption
        assert "near the long-run trend" not in caption
    else:
        assert "the FOMC's longer-run median projection, September 2026" in caption
    assert not _any(texts, "CBO estimate")     # not "CBO": the rate-vol caption names CBOE


def test_the_header_states_credits_base(macro_page):
    _, texts = macro_page
    assert _any(texts, "Credit percentiles use the history FRED provides, which begins "
                       "September 2023.")
    head = next(t for t in texts if t.startswith("Last updated:"))
    assert "(CAPE/ECY full leg), credit," not in head


def test_one_real_10y_across_the_page(macro_page):
    _, texts = macro_page
    assert _any(texts, "(DFII10, the 10-year TIPS yield, as on the Real 10-Year panel)")
    assert _any(texts, "vs real rate 2.85%")


def test_cross_asset_says_allocations(macro_page):
    _, texts = macro_page
    assert _any(texts, "emerging-markets allocations") and not _any(texts, "overweights")


def test_each_factor_percentile_names_its_own_base(macro_page):
    _, texts = macro_page
    named = [re.search(r"(.+?) \(12M\): \d+(?:st|nd|rd|th) percentile of its history \((.+?)\)",
                       line) for t in texts for line in t.split(". ")]
    assert [m.group(1) for m in named if m] == [
        "Fama-French SMB", "IWM \u2212 IWB proxy", "Fama-French HML", "IWD \u2212 IWF proxy"]
    assert _any(texts, "Each percentile is measured against its own series' full available history")
    # The old standalone metric caption, "Nth percentile of full history". The value-
    # spread panel says "percentile of full history" of its own long series, correctly.
    assert not [t for t in texts if re.fullmatch(r"\d+(st|nd|rd|th) percentile of full history", t)]


# ── the functions, at their edges ────────────────────────────────────────────

@pytest.mark.parametrize("spread, mean, must, must_not", [
    (0.0, 4.6, "returned about the same (a spread of 0.0 points). That is 4.6 points below",
     "by 0.0"),
    (0.01, 0.0, "returned about the same", "outperformed"),
    (-0.3, -0.3, "underperformed international developed (EFA) by 0.3 percentage points. "
                 "That is near its 5-year rolling average of -0.3 points", "4.6%"),
    (12.0, 1.0, "outperformed international developed (EFA) by 12.0 percentage points. "
                "That is 11.0 points above", "%."),
])
def test_the_cross_asset_sentence_reads_at_zero_ties_and_sign_changes(spread, mean, must, must_not):
    from src.macro import interpret_us_vs_intl_spread
    text = interpret_us_vs_intl_spread(spread, mean)
    assert must in text and must_not not in text, text


def test_the_classifier_and_its_explanation_share_thresholds(monkeypatch):
    """Move a threshold: the label and the explanation move together."""
    from src import macro
    assert macro.classify_regime(0.0, 0.31, 4.1).label == "Late-cycle"
    monkeypatch.setattr(macro, "REGIME_UNRATE_TIGHT", 4.0)
    assert macro.classify_regime(0.0, 0.31, 4.1).label == "Mid-cycle"
    assert "between 4.0% and 5.5%" in macro.regime_explanation("Mid-cycle", 0.31, 4.1)


def test_a_shallow_inversion_says_the_regime_does_not_count_it():
    from src.macro import interpret_curve_spread
    assert "does not count it as inverted" in interpret_curve_spread(-10)
    assert "does not count it as inverted" not in interpret_curve_spread(-40)


def test_ecy_from_the_real_yield():
    from src.macro import compute_ecy_real
    assert compute_ecy_real(40.0, 2.85) == pytest.approx(2.5 - 2.85)


def test_the_demo_prices_the_proxy_legs_over_the_same_history():
    """The data half of the factor-regime bug: IWB and IWF began in April 2025."""
    import sqlite3
    con = sqlite3.connect(f"file:{(ROOT / 'data' / 'demo.db').as_posix()}?mode=ro", uri=True)
    first = dict(con.execute("SELECT ticker, MIN(price_date) FROM prices WHERE ticker IN "
                             "('IWM', 'IWB', 'IWD', 'IWF') GROUP BY ticker").fetchall())
    con.close()
    assert first["IWB"] == first["IWM"] and first["IWF"] == first["IWD"], first


# ── the table of readings at the top (December 2026) ──────────────────────────

def _glance(at) -> pd.DataFrame:
    return tables(at)["macro-glance"]


def test_each_reading_in_the_table_is_the_one_its_panel_prints(macro_page):
    """The rows come from the panels, so a row and its panel cannot disagree."""
    at, _ = macro_page
    table = _glance(at)
    assert len(table) == 23 and not (table == "…").any().any(), table
    loaded = table[table["Latest"] != "Unavailable"]
    assert len(loaded) >= 17, f"premise: most panels read on the stubbed series\n{table}"
    # Each panel prints its latest reading over its chart; headline PCE's is in the key of
    # the chart it shares with core.
    printed = {m.value for m, inside in rendered(at) if m.type == "metric"
               and any(key.startswith("fs-reading-") for key in inside)}
    keys = {name for m in at.markdown if 'class="fs-legend"' in m.value for name in legend(m)}
    printed |= {name.removeprefix("Headline ") for name in keys if name.startswith("Headline ")}
    assert set(loaded["Latest"]) <= printed, set(loaded["Latest"]) - printed
    captions = [c.value for c in at.caption]
    for name, row in loaded.iterrows():
        if row["Percentile"] != "—":
            assert any(f"{row['Percentile']} percentile" in c for c in captions), name
    assert table.loc["Real GDP growth", "As of"] == "Q2 2026"
    assert table.loc["High-yield spread", "Ranked within"] == "since Sep 2023"


def test_a_panels_window_changes_its_own_row_and_no_other(macro_page):
    at, _ = macro_page
    before = _glance(at)
    at.radio(key="ur_window").set_value("5Y").run()
    after = _glance(at)
    at.radio(key="ur_window").set_value("10Y").run()
    assert before.loc["Unemployment rate", "Ranked within"] == "10Y window"
    assert after.loc["Unemployment rate", "Ranked within"] == "5Y window"
    others = before.index != "Unemployment rate"
    pd.testing.assert_frame_equal(before[others], after[others])


def test_the_anchor_is_the_one_streamlit_gives():
    """Read off the rendered page in a browser."""
    from src.ui_helpers import heading_anchor
    assert heading_anchor("Inflation & Real Rates") == "inflation-and-real-rates"
    assert heading_anchor("Cross-Asset Performance") == "cross-asset-performance"
    assert heading_anchor("6. Mean-Variance: Constrained Tangency (max 25%)") == (
        "6-mean-variance-constrained-tangency-max-25")


# ── the 2/10 curve in one unit (December 2026) ────────────────────────────────

def test_the_curve_is_in_basis_points_wherever_the_page_prints_it(macro_page):
    """The key figure, its help and the regime's sentence printed the spread in percent
    ("+0.31%", "< -0.25% triggers Late-cycle") above a table and a panel that print it in
    basis points. The methodology keeps the series' own units (T10Y2Y < -0.25)."""
    at, texts = macro_page
    key = next(m for m in at.metric if m.label == "Yield Curve (10Y–2Y)")
    panel = next(m for m in at.metric if m.label == "10Y − 2Y Spread")
    row = _glance(at).loc["10-year less 2-year yield", "Latest"]
    assert figures(at)["Yield Curve (10Y–2Y)"] == key.value == panel.value == row == "+31 bps"
    assert key.help == "Negative = inverted; under -25 bps triggers Late-cycle", key.help
    assert _any(texts, "the 2/10 curve at +31\u00a0bps is above the -25\u00a0bps inversion trigger")
    assert _any(texts, "Late-cycle when T10Y2Y < -0.25 or UNRATE")


def test_a_curve_that_rounds_to_nothing_reads_plus_zero(tmp_path, monkeypatch):
    """-0.4 bps printed "-0 bps" in the panel and the table, beside a sentence calling the
    curve flat at 0 bps."""
    import streamlit as st

    def flat(series_id, start):
        s = _series(series_id, start)
        if series_id == "T10Y2Y":
            s.iloc[-1] = -0.004
        return s

    try:
        at, texts = _render(monkeypatch, tmp_path, flat)
    finally:
        st.cache_data.clear()
    panel = next(m for m in at.metric if m.label == "10Y − 2Y Spread")
    row = _glance(at).loc["10-year less 2-year yield", "Latest"]
    assert figures(at)["Yield Curve (10Y–2Y)"] == panel.value == row == "+0 bps", (
        figures(at)["Yield Curve (10Y–2Y)"], panel.value, row)
    assert _any(texts, "Not triggered: the 2/10 curve at +0\u00a0bps is above the -25\u00a0bps")
    printed = texts + [m.value for m in at.metric] + list(_glance(at)["Latest"])
    assert not [t for t in printed if re.search(r"(?<![\d.])-0(\.0+)?\sbps", t)]


@pytest.mark.parametrize("label, curve, unrate, says", [
    ("Late-cycle", -0.40, 4.5, "Late-cycle: the 2/10 curve at -40\u00a0bps is below the "
                               "-25\u00a0bps inversion trigger."),
    ("Early-cycle", 0.004, 6.0, "and the 2/10 curve at +0\u00a0bps is above the -25\u00a0bps "
                                "inversion trigger."),
    ("Mid-cycle", -0.004, 4.5, "neither late-cycle trigger fired. The 2/10 curve at +0\u00a0bps "
                               "is above the -25\u00a0bps inversion trigger"),
], ids=["fired", "early", "mid"])
def test_each_regime_sentence_reads_the_curve_in_basis_points(label, curve, unrate, says):
    from src import macro
    text = macro.regime_explanation(label, curve, unrate)
    assert says in text and not re.search(r"curve at \S*%|-0\.25%", text), text
    # A phone broke the line between "-25" and "bps" (December 2026): each figure keeps its
    # unit on its line.
    spaces = re.findall(r"(\s)bps", text)
    assert spaces and set(spaces) == {"\u00a0"}, text


# ── headlines that say what they read (December 2026) ─────────────────────────

def test_the_curve_and_pce_headlines_name_their_reading(macro_page):
    """The Treasury Yield Curve's headline is its 10-year yield and the PCE panel's is core:
    each printed a bare figure over a chart of several. The other headlines are one reading
    each and print the figure alone."""
    at, _ = macro_page
    heads = {element.label: element.value for element, inside in rendered(at)
             if element.type == "metric" and inside and inside[-1].startswith("fs-reading-")}
    assert heads["10Y Yield"] == f"10Y {_series('DGS10', '1976-06-01').iloc[-1]:.2f}%"
    assert re.fullmatch(r"Core \d+\.\d%", heads["Core PCE YoY"]), heads["Core PCE YoY"]
    worded = sorted(label for label, value in heads.items() if re.match(r"\S+ [+-]?\d", value))
    assert worded == ["10Y Yield", "Core PCE YoY"], heads
