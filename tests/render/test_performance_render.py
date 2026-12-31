"""Render-aware tests for the Performance & Attribution page.

These tests assert on rendered widget content using streamlit.testing.v1.AppTest.
They confirm the page renders without NaN metrics, which was the observable
symptom of the Phase 8p duplicate-price-index bug ($30 current value, 0% TWR).
"""
from __future__ import annotations

import re

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from tests.page_layout import figures, tables


# Rendered against the FROZEN TEST BOOK (#302 test half, #187): a copy of
# tests/fixtures/frozen_book.db, offline, in every mode. These tests anchor authored
# content and page branches; against the owner's real book they failed in personal
# mode (#187) because that book takes different branches, and they skipped nothing
# in CI only because demo.db happened to be the configured book there.
pytestmark = pytest.mark.usefixtures("frozen_book_module")


def _whole_history() -> str:
    """The label of the page's longest window: the demo's starts with its simulated years,
    the personal book's with its first trade."""
    from src.simulated_history import start_month
    month = start_month()
    return f"Since {month}" if month else "Since Inception"


@pytest.fixture(scope="module")
def performance_app(frozen_book_module) -> AppTest:
    """Run the Performance page once and return the rendered AppTest object."""
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=120)
    at.run()
    return at


def test_performance_runs_without_exception(performance_app: AppTest) -> None:
    """Page must complete render without raising an unhandled exception."""
    assert not performance_app.exception, (
        f"Performance page raised: {performance_app.exception}"
    )


def test_performance_metrics_are_finite(performance_app: AppTest) -> None:
    """No metric on the Performance page may render 'nan'.

    Regression pin: Phase 8p. Root cause — duplicate price-date index in
    get_prices() caused reindex() to raise 'cannot reindex on an axis with
    duplicate labels'. The exception was silently caught, leaving every ETF
    with a NaN price series. SPAXX's $1 fallback produced a flat $30 series,
    giving 0% TWR and nan bps vs. benchmarks. The dedup guard in get_prices
    prevents this. If this test fails, check src/prices.py get_prices dedup.
    """
    metric_values = [m.value for m in performance_app.metric]
    nan_metrics = [v for v in metric_values if "nan" in str(v).lower()]
    assert not nan_metrics, (
        f"Performance page rendered NaN metrics: {nan_metrics}. "
        f"Phase 8p regression — paper-trade portfolio loader produced degenerate output."
    )


def test_performance_has_headline_metrics(performance_app: AppTest) -> None:
    """Performance page renders at least 4 metric widgets (the headline row). Pinned: Phase 4.

    Skipped when running against an empty portfolio (tracker.db with no trades) because
    the page hits the empty-state guard (st.stop()) before rendering metrics. Runs on
    Cloud against demo.db which has a full paper-trade portfolio.
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    assert len(performance_app.metric) >= 4, (
        f"Expected at least 4 metric widgets, got {len(performance_app.metric)}"
    )


def test_period_returns_table_renders(performance_app: AppTest) -> None:
    """Period Returns prints its table. Pinned: Phase 4."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    assert "performance-periods" in tables(performance_app), "Period Returns table missing"


def test_generate_report_expander_present(performance_app: AppTest) -> None:
    """Generate Quarterly Report expander must render (appears before empty-state guard). Pinned: Phase 6."""
    expander_labels = [e.label for e in performance_app.expander]
    assert any("report" in lbl.lower() for lbl in expander_labels), (
        f"Quarterly Report expander not found in: {expander_labels}"
    )


def test_the_locked_quarter_shows_when_one_is_reportable(performance_app: AppTest) -> None:
    """The latest completed quarter's two figures stand among the key figures.

    Guards the inception-aware suppression (personal-mode pre-inception fix): demo.db's
    inception predates the most-recent completed quarter, so the quarter MUST still
    report and MUST NOT show the 'No completed quarter yet.' empty state. The empty
    state only fires when a portfolio's entire most-recent completed quarter predates
    its inception (covered by the pure-function tests in test_asof_reportable_quarter).
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    shown = figures(performance_app)
    assert [k for k in shown if re.fullmatch(r"Q[1-4] \d{4} return, locked", k)], shown
    assert [k for k in shown if re.fullmatch(r"Q[1-4] \d{4} vs\. Custom Blended", k)], shown
    assert not any("No completed quarter yet." in str(c.value) for c in performance_app.caption), (
        "Pre-inception empty state fired in demo mode — suppression mis-triggered."
    )


def test_period_returns_no_suppression_on_full_history(performance_app: AppTest) -> None:
    """Demo (full history): NO Period-Returns row is suppressed — every window start
    is after inception, so the insufficient-history caption must be absent. Guards
    that the short-history row suppression cannot over-fire on a portfolio with
    adequate history (the demo-stays-unchanged invariant)."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    captions = [c.value for c in performance_app.caption]
    assert not any("longer than the portfolio's history" in c for c in captions), (
        "Insufficient-history suppression fired on the full-history demo portfolio — "
        "over-firing; only short-history portfolios should suppress trailing-period rows."
    )


def test_methodology_expander_present(performance_app: AppTest) -> None:
    """Methodology validation expander must render. Pinned: Phase 4."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    expander_labels = [e.label for e in performance_app.expander]
    assert any("methodology" in lbl.lower() or "validation" in lbl.lower()
               for lbl in expander_labels), (
        f"Methodology expander not found in: {expander_labels}"
    )


def test_build_caption_suppressed_without_env(performance_app: AppTest) -> None:
    """Build caption must be absent when SHOW_BUILD_HASH env var is not set (Phase 15.1)."""
    import os
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    if os.environ.get("SHOW_BUILD_HASH"):
        pytest.skip("SHOW_BUILD_HASH is set — caption gating not active in this environment")
    captions = [c.value for c in performance_app.caption]
    assert not any("Build" in c for c in captions), (
        f"Build caption should be suppressed but found: {[c for c in captions if 'Build' in c]}"
    )


def test_the_window_selectors_offer_the_pages_windows(performance_app: AppTest) -> None:
    """Risk-Adjusted Metrics' window selector must offer the page's windows in order, and open
    on the longest. Pinned: Phase 8u. The demo's history is long enough for 3 Years.
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    window = performance_app.selectbox(key="risk_metrics_window")
    opts = list(window.options)
    longest = _whole_history()
    three = [] if longest == "Since Inception" else ["3 Years"]
    assert opts == ["1 Month", "3 Months", "YTD", "1 Year", *three, longest], (
        f"Window options order or labels incorrect: {opts}"
    )
    assert window.value == longest
    assert list(performance_app.selectbox(key="bf_period").options) == opts, (
        "the two window selectors offer the same windows")


def _risk_over(window: str):
    """The risk table with ``window`` chosen, on a page of its own: the module's fixture keeps
    its widgets as they were."""
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=120)
    at.run()
    if not at.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    at.selectbox(key="risk_metrics_window").set_value(window).run()
    assert not at.exception, f"Page raised after choosing {window}: {at.exception}"
    return tables(at)["performance-risk"]


def test_risk_metrics_1m_window_no_nan() -> None:
    """Choosing the 1 Month window must produce no NaN. Pinned: Phase 8u."""
    table = _risk_over("1 Month")
    assert not table.map(lambda v: "nan" in str(v).lower()).any(axis=None), table


def test_risk_metrics_1m_sharpe_differs_from_si(performance_app: AppTest) -> None:
    """Sharpe at 1M window must differ from Sharpe at SI by ≥ 0.01. Pinned: Phase 8u.1.

    Window-distinguishing integration pin. If window filtering collapses (the
    view/copy bug recurs), all windows return SI values and Sharpe values are
    identical. The 1M portfolio Sharpe is substantially higher than SI Sharpe
    for the current demo portfolio (recent month outperformed the full inception
    period), so any identity in displayed values is a clear signal of collapse.

    Fix if failing: restore .copy() after each cutoff slice in compute_risk_metrics.
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    si = tables(performance_app)["performance-risk"].loc["Sharpe ratio", "Portfolio"]
    month = _risk_over("1 Month").loc["Sharpe ratio", "Portfolio"]
    if "—" in (si, month):
        pytest.skip("Sharpe unavailable in one of the windows")
    assert abs(float(si) - float(month)) >= 0.01, (
        f"SI Sharpe ({si}) and 1M Sharpe ({month}) are indistinguishable. "
        f"Window filter likely collapsed — all windows returning SI-length series. "
        f"Fix: restore .copy() after cutoff slice in src/performance.py."
    )


def test_reconciliation_no_latex_artifacts(performance_app: AppTest) -> None:
    """Reconciliation paragraph must escape dollar signs to prevent LaTeX rendering.

    Regression pin: Phase 8t. Phase 8s introduced **$...**  bold syntax in the
    reconciliation st.caption. Unescaped $ chars triggered Streamlit's LaTeX
    extension, rendering bold dollar amounts as math-mode gibberish (spaced-out
    characters, ∗∗ instead of bold, → rendered as math arrow). Fix: escape every
    $ in the f-string template as \\$. The raw caption value passed to st.caption
    must contain \\$ — if it contains a bare $N pattern (dollar + digit inside a
    bold span), LaTeX will corrupt the output on next render.
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    recon = next((e for e in performance_app.expander if e.label.startswith("Reconciliation")),
                 None)
    assert recon is not None, "the reconciliation expander is not on the page"
    texts = [e.value for e in list(recon.markdown) + list(recon.caption)]
    assert any("\\$" in t for t in texts), texts
    bare = [t for t in texts if re.search(r"(?<!\\)\$", t)]
    assert not bare, f"an unescaped $ would start Streamlit's LaTeX mode: {bare}"


def test_the_naive_benchmark_selector_has_two_options(performance_app: AppTest) -> None:
    """It must offer exactly two baselines, 60/40 first. Pinned: Phase 10 Section 0."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    assert list(performance_app.selectbox(key="naive_benchmark").options) == [
        "against 60/40 (60% SPY / 40% AGG)", "against S&P 500 (SPY)"]


def test_two_stage_reconciliation_uses_price_series(performance_app: AppTest) -> None:
    """Stage 1/2 reconciliation caption must use price-series methodology with 0.00 bps residual.

    Phase 10.1 regression pin. Pre-fix code called compute_two_stage_attribution()
    with _r_p_bf (the BF-internal return, dividend-inclusive like every BF return)
    instead of the portfolio price-series TWR, creating a ~316 bps Stage 2 residual
    vs. the price series.
    The reconciliation caption showed '⚠ residual: N bps'. Fixed code uses
    price-series returns throughout (the portfolio's daily-linked TWR since #349,
    _benchmark_period_return for the benchmarks); algebra residual is 0.00 bps.
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    captions = [c.value for c in performance_app.caption]
    # The stage-level reconciliation caption contains "price-series methodology"
    # (old code had "computed independently ... by portfolio price series")
    stage_recon = next((c for c in captions if "price-series methodology" in c), None)
    assert stage_recon is not None, (
        "Stage 1/2 reconciliation caption not found or still using old 'computed independently' "
        "format. Phase 10.1 fix not applied — check compute_two_stage_attribution() call site."
    )
    assert "⚠" not in stage_recon, (
        f"Stage 1/2 reconciliation caption shows a residual warning (⚠). "
        f"Price-series methodology should give exact algebra (0.00 bps residual). "
        f"Caption: {stage_recon}"
    )
    assert "0.00 bps" in stage_recon, (
        f"Stage 1/2 reconciliation must show '0.00 bps' algebra residual. "
        f"Caption: {stage_recon}"
    )


def test_two_stage_attribution_section_renders(performance_app: AppTest) -> None:
    """Two-Stage Attribution section must render with three metric tiles. Pinned: Phase 9.

    Verifies that the Stage 1 / Stage 2 / Total figures are present and that choosing
    another window updates them.
    Skipped when no portfolio data exists (local empty-DB mode).
    """
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")

    labels = [m.label.removesuffix(", a year") for m in performance_app.metric]
    for stage in ("Stage 1: SAA design", "Stage 2: implementation", "Total: portfolio vs. 60/40"):
        assert labels.count(stage) == 1, (stage, labels)

    # Choosing another window must change Stage 1's value (window-sensitivity check)
    at = AppTest.from_file("pages/2_Performance.py", default_timeout=120)
    at.run()
    if not at.metric:
        pytest.skip("No portfolio data in fresh AppTest instance")

    def _get_stage1(app) -> "str | None":
        return next((m.value for m in app.metric if m.label.startswith("Stage 1: SAA design")), None)

    at.selectbox(key="bf_period").set_value("3M").run()
    stage1_3m = _get_stage1(at)

    at.selectbox(key="bf_period").set_value("SI").run()
    assert not at.exception, f"Page raised after bf_period switch to SI: {at.exception}"
    stage1_si = _get_stage1(at)

    assert stage1_3m is not None and stage1_si is not None, (
        "Stage 1 missing after choosing another window"
    )
    # Which contract applies is DERIVED from the page's own anchor (#334). While the
    # book is under three months old at that anchor, 3M is clamped to inception, so
    # it IS the since-inception window: the tiles must agree and the page must say
    # why. Otherwise the windows differ and so must the tiles. Asserting "differ"
    # unconditionally made this test pass or fail by the calendar (#303).
    from datetime import date

    import src.holdings as holdings
    from src.returns import clamped_period_bounds
    acct = holdings.get_portfolio_account()["account_id"]
    inception = holdings.get_inception_date(account_id=acct)
    anchor = holdings.last_settled_price_date(inception, date.today().isoformat())
    clamped = clamped_period_bounds("3M", anchor, inception)[2]
    at.selectbox(key="bf_period").set_value("3M").run()
    disclosed = any("Attribution from inception" in str(i.value) for i in at.info)
    assert disclosed is clamped, (
        f"3M clamped={clamped} at anchor {anchor}, but the inception disclosure "
        f"{'is' if disclosed else 'is not'} shown")
    if clamped:
        assert stage1_3m == stage1_si, (
            f"3M is clamped to inception at anchor {anchor}, so it is the SI window, "
            f"yet Stage 1 differs: 3M={stage1_3m!r}, SI={stage1_si!r}")
    else:
        assert stage1_3m != stage1_si, (
            f"Stage 1 value unchanged after switching 3M → SI: both = {stage1_3m!r}. "
            "Window filtering may have collapsed — check _load_attribution or "
            "_benchmark_period_return.")


# ── Phase 39 — polish regression pins ────────────────────────────────────────

def test_the_first_figures_are_the_return_and_its_gap_to_the_blend(performance_app: AppTest) -> None:
    """The blended comparison comes before the S&P 500's, and each says over what span: a
    year's worth since October 2021 on the demo, the whole history on the personal book.
    Pinned: Phase 39."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    longest = _whole_history()
    whole = ("Return since inception" if longest == "Since Inception" else
             f"Annualized {longest[0].lower()}{longest[1:]}")
    per = "" if longest == "Since Inception" else ", a year"
    assert list(figures(performance_app))[:3] == [
        whole, f"vs. Custom Blended{per}", f"vs. S&P 500{per}"]


def test_reconciliation_no_yahoo_finance(performance_app: AppTest) -> None:
    """Reconciliation caption must not mention Yahoo Finance. Pinned: Phase 39."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    recon = " ".join(e.value for box in performance_app.expander
                     if box.label.startswith("Reconciliation")
                     for e in list(box.markdown) + list(box.caption))
    assert recon, "premise: the reconciliation renders"
    assert "Yahoo Finance" not in recon, (
        f"Reconciliation caption still mentions Yahoo Finance — Phase 39 regression (Item 3). "
        f"Caption starts: {recon[:120]}"
    )


def test_implementation_alpha_wording(performance_app: AppTest) -> None:
    """Since-inception caption must name implementation alpha against SAA-design effects.
    Pinned: Phase 39 (pin corrected Phase 48.1 — page always had 'to isolate', test was
    pinned against commit message wording 'isolates' which was never in the page code).
    Migrated deliberately by the writing sweep (audit item 14b): "is the more meaningful to
    isolate" became "is the more meaningful benchmark for separating"."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    captions = [c.value for c in performance_app.caption]
    assert any("is the more meaningful benchmark for separating implementation alpha from "
               "SAA-design effects" in c for c in captions), (
        "Since-inception caption missing 'separating implementation alpha from SAA-design "
        "effects' — Phase 39 Item 8, reworded by the sweep (item 14b)."
    )
    assert not any("more meaningful to isolate" in c for c in captions)


def test_cache_rows_not_in_validation_expander(performance_app: AppTest) -> None:
    """Operational cache metadata must be absent from the page. Pinned: Phase 39."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    all_markdown = [m.value for m in performance_app.markdown]
    assert not any("Price cache rows" in m for m in all_markdown), (
        "Operational 'Price cache rows' metadata still visible — Phase 39 regression (Item 10)"
    )


# ── Attribution-sink hardening: Stage-1/2 gap-exclusion caption (#4b) ────────

def test_stage_reconciliation_gap_caption_absent_on_clean_demo(performance_app: AppTest) -> None:
    """The gap-exclusion caption explaining 'vs. Stage 2' drift must NOT
    render on the clean demo — no benchmark_gaps/price_gaps exist over the
    demo's full history, so the caption is inert on this invariant path."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    captions = [c.value for c in performance_app.caption]
    assert not any("measures that exclusion" in c for c in captions), (
        "Gap-exclusion caption rendered on the clean (no-gap) demo — should only "
        f"appear under a benchmark/price gap. Captions: {captions}"
    )


def test_stage_reconciliation_gap_caption_appears_under_gap(monkeypatch) -> None:
    """When brinson_fachler_period reports a benchmark or price gap, the
    page-local caption explaining the expected 'vs. Stage 2' drift must
    render — confirming the conditional actually fires, not just that it's
    absent on the gap-free path above.
    """
    import streamlit as st
    import src.attribution as attr_mod

    st.cache_data.clear()
    real_bf_period = attr_mod.brinson_fachler_period

    def _inject_gap(start, end, *, account_id):
        bf_df = real_bf_period(start, end, account_id=account_id)
        if bf_df.empty:
            return bf_df
        bf_df = bf_df.copy()
        bf_df.attrs["benchmark_gaps"] = [("Real Assets", "VNQ", "2025-06-01")]
        return bf_df

    # The window up to a year reads the one, and the longer ones, linked, the other.
    monkeypatch.setattr(attr_mod, "brinson_fachler_period", _inject_gap)
    monkeypatch.setattr("src.linked_attribution.brinson_fachler_period", _inject_gap)

    at = AppTest.from_file("pages/2_Performance.py", default_timeout=120)
    at.run()
    if not at.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    assert not at.exception, f"Page raised with an injected benchmark gap: {at.exception}"

    captions = [c.value for c in at.caption]
    assert any("measures that exclusion" in c for c in captions), (
        f"Expected gap-exclusion caption not found under an injected gap. Captions: {captions}"
    )


# ── PR A: naive/blended reference-benchmark gap exclude-and-flag ────────────
# get_sp500_series / get_custom_blended_series / get_naive_60_40_series
# (src/benchmarks.py) shared an unguarded price path that could silently
# fabricate a return on a benchmark price gap. These tests confirm the fix is
# invisible on the clean demo and that an injected gap surfaces the notice and
# NaN-safe "—" tiles rather than "nan bps"/"nan%" anywhere.

def test_naive_gap_notice_absent_on_clean_demo(performance_app: AppTest) -> None:
    """No naive-baseline gap notice or unavailable note on the clean (no-gap)
    demo — the fix is inert on this invariant path."""
    if not performance_app.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    warnings = [w.value for w in performance_app.warning]
    infos = [i.value for i in performance_app.info]
    assert not any("benchmark cannot be priced" in w for w in warnings), (
        f"Naive-baseline gap notice rendered on the clean demo. Warnings: {warnings}"
    )
    assert not any("could not be priced" in i for i in infos), (
        f"Baseline-unavailable note rendered on the clean demo. Infos: {infos}"
    )
    all_metrics = " ".join(str(m.value) for m in performance_app.metric).lower()
    assert "nan" not in all_metrics, f"A metric leaked 'nan': {all_metrics}"


def test_naive_gap_notice_and_unavailable_tiles_under_total_gap(monkeypatch) -> None:
    """A total naive-baseline gap (get_naive_series NaN-sentineled) must
    surface the shared benchmark_gap_notice, an explicit baseline-unavailable
    note, and the Stage 1 sleeve breakdown replaced by an unavailable note —
    with no metric anywhere rendering the literal string 'nan'.

    PRE-FIX: get_naive_60_40_series fabricated a flat 0% return on a gap (or
    get_sp500_series fabricated a flat-1.0 line) with no flag anywhere — the
    tiles below would have shown a plausible-looking, wrong number instead of
    this explicit unavailable state.
    """
    import streamlit as st
    import src.benchmarks as bm_mod

    st.cache_data.clear()

    def _nan_naive(kind, start, end):
        idx = pd.date_range(start, end or start, freq="D")
        out = pd.Series(float("nan"), index=idx)
        out.attrs["benchmark_gaps"] = [("60/40 Naive", "SPY", str(idx[-1].date()))]
        return out

    monkeypatch.setattr(bm_mod, "get_naive_series", _nan_naive)

    at = AppTest.from_file("pages/2_Performance.py", default_timeout=120)
    at.run()
    if not at.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    assert not at.exception, f"Page raised with an injected naive-baseline gap: {at.exception}"

    warnings = [w.value for w in at.warning]
    assert any("benchmark cannot be priced" in w for w in warnings), (
        f"Expected the shared benchmark_gap_notice under a total naive gap. Warnings: {warnings}"
    )

    assert (tables(at)["performance-risk"]["60/40"] == "—").all(), "its column is dashes"

    infos = [i.value for i in at.info]
    assert any("could not be priced" in i and "Stage 1 and Total" in i for i in infos), (
        f"Expected the baseline-unavailable note for the Stage 1/Total tiles. Infos: {infos}"
    )
    assert any("Stage 1 sleeve breakdown is unavailable" in i for i in infos), (
        f"Expected the Stage 1 sleeve breakdown to be replaced by an unavailable note. Infos: {infos}"
    )

    all_metrics = " ".join(str(m.value) for m in at.metric).lower()
    assert "nan" not in all_metrics, f"A metric leaked 'nan' under the injected gap: {all_metrics}"

    captions = [c.value for c in at.caption]
    assert any("Reconciliation is unavailable" in c for c in captions), (
        f"Expected the reconciliation caption to degrade explicitly, got: {captions}"
    )


def test_blended_gap_notice_and_figures_unavailable_under_total_gap(monkeypatch) -> None:
    """A total custom-blended-benchmark gap must surface the shared
    benchmark_gap_notice at the top-of-page load site, and the gap to the
    blend must render '—', never 'nan bps' — proving
    the .attrs capture (before the *start_val multiply and the st.cache_data
    round-trip in _load_benchmarks) actually reaches the page.

    PRE-FIX: get_custom_blended_series fabricated a flat return with no flag
    on a total component-fetch failure — no warning would have rendered here
    and the banner would have shown a plausible, wrong bps figure.
    """
    import streamlit as st
    import src.benchmarks as bm_mod

    st.cache_data.clear()

    def _nan_blended(start, end):
        idx = pd.date_range(start, end or start, freq="D")
        out = pd.Series(float("nan"), index=idx)
        out.attrs["benchmark_gaps"] = [("US Large Core", "SPY", str(idx[-1].date()))]
        return out

    monkeypatch.setattr(bm_mod, "get_custom_blended_series", _nan_blended)

    at = AppTest.from_file("pages/2_Performance.py", default_timeout=120)
    at.run()
    if not at.metric:
        pytest.skip("No portfolio data — skipped in local/empty-DB mode")
    assert not at.exception, f"Page raised with an injected blended gap: {at.exception}"

    warnings = [w.value for w in at.warning]
    assert any("benchmark cannot be priced" in w for w in warnings), (
        f"Expected the shared benchmark_gap_notice for the blended gap. Warnings: {warnings}"
    )

    shown = figures(at)
    assert next(v for k, v in shown.items() if k.startswith("vs. Custom Blended")) == "—", shown
    said = " ".join([*shown.values(), *(str(e.value) for e in [*at.markdown, *at.caption])]).lower()
    assert not re.search(r"\bnan\b", said), "a figure leaked 'nan'"
    assert (tables(at)["performance-risk"]["Custom Blended"] == "—").all()
    assert (tables(at)["performance-periods"]["Custom Blended"] == "—").all()
