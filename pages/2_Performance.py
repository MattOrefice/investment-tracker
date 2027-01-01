"""Performance & Attribution page."""
import logging
import math
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="Performance & Attribution", layout="wide")

from src.coverage import unpriced_held_marker, unresolved_marker
from src.asof import (
    as_of_banner,
    as_of_banner_with_inception,
    today_et,
    format_long_date,
    most_recent_reportable_quarter,
    quarter_staleness_note,
    reportable_quarter_phrase,
    NO_COMPLETED_QUARTER,
)
from src.config import get_demo_banner_text, IS_DEMO
from src.attribution import (
    benchmark_gap_notice,
    brinson_fachler_period,
    compute_two_stage_attribution,
    price_gap_notice,
    stage2_reconciliation,
)
from src.benchmarks import (
    blended_rule_note,
    get_custom_blended_series,
    naive_60_40_label,
    naive_60_40_legs,
    get_naive_series,
    get_sp500_series,
)
from src.db import get_connection
from src.drip import distribution_gaps_for_holdings, drip_distribution_gap_notice
from src.holdings import (
    current_market_value_with_coverage,
    get_external_cashflow_series,
    get_inception_date,
    dividend_income,
    portfolio_value_series_with_coverage,
    sleeve_weights_with_coverage,
    last_settled_price_date,
    spaxx_modeled_income,
)
from src import risk_free
from src.linked_attribution import attribution_pieces, linked_brinson, linked_design
from src.performance import (
    MIN_TRADING_DAYS,
    compute_risk_metrics,
    deepest_fall,
    one_year_overlap_note,
    trading_days_in_window,
    window_bounds,
)
from src.cache import RAW_CLOSE_RULE_FROM, LockCoverageError
from src.prose_helpers import escape_md, places_that_add, signed
from src.reports import generate_quarterly_report_bytes
from src.sleeve_config import international_sleeves
from src.tax_lots import open_lot_cost_basis
from src.returns import (annualize, calendar_years, clamped_period_bounds, period_bounds,
                         period_return, period_window_predates_inception, twr_index)
from src.positioning import get_effective_duration, live_duration_sources
from src.rebalance import compute_drift
from src.simulated_history import (POLICY_SET, disclosure, unavailable_note,
                                   years_or_reason)
from src.charts import DRIFT_KEY, drift_bars, growth_chart, growth_key, sleeve_bars
from src.ui_helpers import (demo_portfolio_phrase, figures_table, heading_anchor, key_figures,
                            page_head, panel_head, panels, render_footer, render_page_header,
                            require_portfolio_account, show_chart, show_legend)
render_page_header()

# The naive benchmark's labels derive from its weights (#406 item 10).
_6040 = naive_60_40_label()
_6040_full = f"{_6040} ({naive_60_40_legs()})"


# Single source of truth for scope + label, or the page's empty state when no
# portfolio account resolves (#510).
_PORTFOLIO_ACCT = require_portfolio_account("Performance")
_ACCT_ID        = _PORTFOLIO_ACCT["account_id"]
INCEPTION    = get_inception_date(account_id=_ACCT_ID)      # the ledger's first trade
TODAY        = today_et().isoformat()   # New York's date, as every rendered date is (#443)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_years(inception: str):
    return years_or_reason(inception)


# The public demo's history starts with its simulated years, and everything on this page is
# measured over it unless a line says otherwise (decided by the owner on December 25, 2026).
# The personal book's starts with its ledger.
_YEARS, _WHY_NO_YEARS = _load_years(INCEPTION)
START  = INCEPTION if _YEARS is None else _YEARS.base
PERIODS      = ["1M", "3M", "YTD", "1Y", *(["3Y"] if _YEARS else []), "SI"]
PERIOD_LABEL = {"1M": "1 Month", "3M": "3 Months", "YTD": "YTD", "1Y": "1 Year",
                "3Y": "3 Years",
                "SI": f"Since {_YEARS.since}" if _YEARS else "Since Inception"}
# The windows longer than a year, whose returns are given per year. The personal book has
# none yet, and its since-inception return is cumulative.
YEARLY       = {"3Y", "SI"} if _YEARS else set()
_A_YEAR      = " a year" if _YEARS else ""
# Row labels for the returns table only, where naming the inception date next to
# the SI figure saves the reader deriving it from the day count. Kept separate
# from PERIOD_LABEL, which also supplies the attribution window selector and the
# BF prose — a dated label reads as noise in a radio option and mid-sentence.
RETURNS_ROW_LABEL = {**PERIOD_LABEL, **(
    {p: f"{PERIOD_LABEL[p]} (annualized)" for p in YEARLY} or
    {"SI": f"Since Inception (from {format_long_date(INCEPTION)})"})}

# Increment when a bug fix changes what get_portfolio_value_series returns so
# that Streamlit's @st.cache_data (keyed on function args) invalidates the old
# cached result automatically rather than serving the pre-fix stale value.
# v4: cf is the real external-flow series, no longer hardcoded zeros.
# v5: the raw-close rule (#369): every share at its close, dividends as income.
_PORTFOLIO_CACHE_V = 5

_PALETTE = {
    "portfolio": "#1e3a5f",   # the site's navy
    "sp500":     "#b8742a",   # ochre
    "blended":   "#5b8fb9",   # the navy's lighter blue: the policy it is held to
    "alloc":     "#1e3a5f",
    "selection": "#7da2c3",
}


# ── Cached data loaders ───────────────────────────────────────────────────────

@st.cache_data(ttl=3600, show_spinner=False)
def _load_portfolio(_v: int = _PORTFOLIO_CACHE_V):
    pv, cov = portfolio_value_series_with_coverage(
        INCEPTION, TODAY, account_id=_ACCT_ID)
    cf = get_external_cashflow_series(INCEPTION, TODAY, account_id=_ACCT_ID).reindex(pv.index).fillna(0.0)
    # The coverage record travels as a value, not on .attrs: this return
    # round-trips through st.cache_data's pickling, and the record is pure
    # data so it survives intact.
    return pv, cf, cov


@st.cache_data(ttl=3600, show_spinner=False)
def _load_benchmarks(start_val: float, end: str):
    """Gaps are captured off .attrs BEFORE the *start_val multiply, and returned as
    plain values rather than relied upon to survive on the Series.

    The reason is NOT that those operations drop .attrs. Measured on pandas 2.2.3
    (#194): scalar arithmetic preserves it, and so does st.cache_data's pickling —
    21 of 23 operations taken from real lines in pages 1, 2 and 11 preserve it. The
    two that do drop it are merge, and concat when the inputs' attrs differ.

    The durable reason is that pandas documents `attrs` as "experimental and may
    change without warning", and requirements.txt admits an open range
    (pandas>=2.2.0), so no measurement on one version licenses the next. Carrying a
    disclosure channel on it would put the disclosure itself on an unstable
    footing — which is also why PriceCoverage travels as an explicit return value
    (see src/coverage.py)."""
    # Through ``end``, the settled frontier C, NOT today (#343): coverage is judged
    # at the requested end, and the page shows every series only through C, so
    # judging it at the calendar reported a gap in data the page never displays
    # (offline, or with a cache more than five days behind). #338's precedent.
    sp_raw = get_sp500_series(START, end)
    bl_raw = get_custom_blended_series(START, end)
    sp_gaps = sp_raw.attrs.get("benchmark_gaps", [])
    bl_gaps = bl_raw.attrs.get("benchmark_gaps", [])
    sp = sp_raw * start_val
    bl = bl_raw * start_val
    return sp, bl, sp_gaps, bl_gaps


@st.cache_data(ttl=3600, show_spinner=False)
def _load_naive_benchmark(start_val: float, end: str, kind: str = "60_40"):
    # Through the settled frontier, not today (#343): see _load_benchmarks.
    naive_raw  = get_naive_series(kind, START, end)
    naive_gaps = naive_raw.attrs.get("benchmark_gaps", [])
    naive = naive_raw * start_val
    return naive, naive_gaps


@st.cache_data(ttl=3600, show_spinner=False)
def _load_locked_quarter(label: str, start: str, end: str) -> dict:
    """The quarter's tile figures from its lock (reports.locked_quarter_figures)."""
    from src.reports import locked_quarter_figures
    return locked_quarter_figures(label, start, end)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_attribution(period_key: str, anchor_end: str, account_id: int):
    """Run BF attribution over a window anchored on ``anchor_end`` — the value
    series' last data date — NOT date.today(). This must match the anchor
    _benchmark_period_return uses (series.index[-1]); otherwise the BF window and
    the price-series window it reconciles against diverge whenever the price
    cache lags the calendar (today > last_date), skewing 1M/3M attribution by
    15-42 bps. Single source of truth: src.returns.period_bounds.

    ``account_id`` is a cache-key argument on purpose: brinson_fachler_period is now
    account-scoped, so the memoized result MUST be keyed by account — otherwise a
    cache warmed for one account would serve a silently wrong attribution to another.
    """
    # Clamped to inception (#334): a window starting before the portfolio existed
    # computed ZERO rows and the section rendered nothing, with no reason given.
    start, end, _clamped = clamped_period_bounds(period_key, anchor_end, INCEPTION)
    return brinson_fachler_period(start, end, account_id=account_id)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_pieces(start: str, end: str, account_id: int, flow_days: "tuple[str, ...]"):
    """The pieces a window longer than a year is attributed from (linked_attribution)."""
    return attribution_pieces(start, end, account_id=account_id, years=_YEARS,
                              flow_days=list(flow_days))


@st.cache_data(ttl=3600, show_spinner=False)
def _load_drift():
    sw, sw_cov = sleeve_weights_with_coverage(TODAY)
    with get_connection() as conn:
        bands = conn.execute(
            "SELECT name, tolerance_band FROM asset_classes WHERE parent_id IS NOT NULL"
        ).fetchall()
    band_map = {r["name"]: r["tolerance_band"] for r in bands}
    return sw, band_map, sw_cov


def _require_saa_weight(weights: dict, name: str, *, kind: str = "sleeve") -> float:
    """Target weight for a sleeve/parent, or raise. Deliberately NO default.

    Every lookup on these dicts previously carried a hardcoded fallback
    (0.78/0.98, 0.20/0.98, 0.09/0.98, …) that was EXACTLY the live DB target —
    bit-identical, not merely close. So a renamed, split, or removed row would
    have templated the stale weight into this page's prose with no error and
    nothing visibly different: the fallback was indistinguishable from a correct
    lookup by value alone, and only membership told them apart. An unresolvable
    name must raise rather than render a plausible wrong number.
    """
    if name not in weights:
        raise ValueError(
            f"SAA {kind} {name!r} is absent from asset_classes, but this page "
            f"templates its target weight into the performance prose. Present: "
            f"{sorted(weights)}. If it was split or renamed, sum or rename the new "
            f"{kind}s here — do not restore a default: the old one was bit-identical "
            f"to the live target and rendered a stale weight silently."
        )
    return float(weights[name])


@st.cache_data(ttl=3600, show_spinner=False)
def _load_sleeve_targets():
    """Return (parent_weights, sleeve_weights) dicts keyed by name."""
    with get_connection() as conn:
        parents = conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NULL"
        ).fetchall()
        sleeves = conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NOT NULL"
        ).fetchall()
    return (
        {r["name"]: r["target_weight"] for r in parents},
        {r["name"]: r["target_weight"] for r in sleeves},
    )


def _pct(v: float, decimals: int = 2) -> str:
    """NaN-safe — a missing benchmark return (a total gap sentinel) renders
    '—', never the literal string 'nan%'."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    return f"{v * 100:.{decimals}f}%"


def _bps(v: float) -> str:
    """NaN-safe — a missing benchmark return renders '—', never 'nan bps'."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    b = v * 10_000
    sign = "+" if b >= 0 else ""
    return f"{sign}{b:.0f} bps"


# ── Page ─────────────────────────────────────────────────────────────────────

# The page's slots, in reading order; the code below fills them as its figures arrive.
_status  = page_head("Performance & Attribution",
                     "Time-weighted return, benchmarking, and Brinson-Fachler decomposition.")
_notices = st.container()
_figures = st.container()
_notes   = st.container(key="fs-row-thirds-performance-notes")
_growth  = st.container(key="fs-panel-performance-growth")
_returns = st.container(key="fs-row-thirds-performance-returns")
_note_basis, _note_gap, _note_more = (
    _notes.container(key=f"fs-note-performance-{n}") for n in ("basis", "gap", "more"))

col = st.container()
with col:

    # Load data
    with st.spinner("Loading performance data…"):
        pv, cf, _pv_cov = _load_portfolio()

    # Display anchor C — the last SETTLED trading day. get_portfolio_value_series
    # forward-fills to today and a live mid-session fetch caches a PARTIAL intraday
    # bar; using that as a period-window endpoint swings displayed 1M/3M returns by
    # the half-day move (~1:1). Clip EVERY displayed period series (pv, cf, and the
    # benchmark series below) to C so all shown returns share one stable, settled
    # endpoint. current_mv (the live account value) intentionally stays on today.
    # On frozen committed data C is the series end, so CI render checks see no change;
    # the deterministic BF reconciliation test anchors on last_real (not C) and is
    # unaffected.
    _C    = last_settled_price_date(INCEPTION, TODAY)
    _C_ts = pd.Timestamp(_C)
    # The history's age, measured to C rather than today for the same reason the
    # returns are: the settled frontier is the last date the figures describe.
    si_days = (_C_ts - pd.Timestamp(START)).days
    # _sw_cov comes from _load_drift; page 2 asserts below that all three of its
    # producers name the same unresolved set, so any of them answers for the banner.
    _status.caption(
        (as_of_banner_with_inception(INCEPTION, si_days, coverage=_load_drift()[2])
         if _YEARS is None else as_of_banner(coverage=_load_drift()[2]))
        )
    if IS_DEMO:
        _note_basis.caption(" ".join(
            [get_demo_banner_text(),
             f"Scope: {demo_portfolio_phrase(_YEARS.since if _YEARS else None)}."]
            + ([disclosure(_YEARS)] if _YEARS else [])))
    if _WHY_NO_YEARS:
        _notices.warning(unavailable_note(INCEPTION, _WHY_NO_YEARS))
    pv = pv[pv.index <= _C_ts]
    cf = cf[cf.index <= _C_ts]
    # The ledger's own series, for the one row that covers it alone, and then the history
    # everything else reads: the simulated years in front of it.
    _ledger_pv, _ledger_cf = pv, cf
    if _YEARS is not None and not pv.empty and float(pv.max()) > 0:
        pv, cf = _YEARS.in_front_of(pv, cf)

    # ── Generate Report expander ──────────────────────────────────────────
    with _note_more.expander("Generate Quarterly Report", expanded=False):
        # Session-scoped re-download (audit #6): a report generated this session is
        # held in st.session_state and re-served from memory. Nothing is written to
        # the shared Cloud filesystem, so no visitor can glob a directory and reach
        # another visitor's report — the "Latest report" link only ever shows a PDF
        # this session produced.
        _prev_report = st.session_state.get("generated_report")
        if _prev_report is not None:
            st.download_button(
                f"⬇ Latest report (this session): {_prev_report['name']}",
                _prev_report["bytes"],
                file_name=_prev_report["name"],
                mime="application/pdf",
                key="latest_report_dl",
            )
            st.markdown("---")

        _rcol1, _rcol2 = st.columns([1, 1])
        with _rcol1:
            _period_choice = st.selectbox(
                "Period",
                ["Most recent completed quarter", "Custom date range"],
                key="report_period_choice",
            )
        with _rcol2:
            _recipient = st.text_input(
                "Recipient name", value="Matthew Orefice", key="report_recipient"
            )

        _can_generate = True
        if _period_choice == "Most recent completed quarter":
            _q_rep = most_recent_reportable_quarter(INCEPTION, date.fromisoformat(TODAY))
            if _q_rep is None:
                # Most-recent completed quarter entirely predates inception — no
                # quarter to report yet; suppress generation rather than emit a
                # zeros PDF for a span before the portfolio existed.
                st.info(NO_COMPLETED_QUARTER)
                _can_generate = False
            else:
                _r_start_d, _r_end_d, _r_qlabel = _q_rep
                _r_start, _r_end = _r_start_d.isoformat(), _r_end_d.isoformat()
                st.caption(f"Period: **{_r_qlabel}** &nbsp;({_r_start} to {_r_end})")
                # Same disclosure the PDF cover carries, shown before generation so
                # the step-back is visible at the point of choosing, not only after.
                _stale = quarter_staleness_note(INCEPTION, date.fromisoformat(TODAY))
                if _stale:
                    st.info(_stale)
                _report_filename = (
                    f"Orefice_Portfolio_{_r_qlabel.replace(' ', '')[2:]}"
                    f"{_r_qlabel.split()[0]}.pdf"
                )
        else:
            # Between the portfolio's first day and the last settled close. The start
            # date opened on January 1, 2025, before the portfolio existed: the report
            # then compared its whole life with a longer benchmark window, and had no
            # attribution to show.
            _first_d, _last_d = date.fromisoformat(INCEPTION), date.fromisoformat(_C)
            if _last_d <= _first_d:
                st.info("A report needs at least two priced days.")
                _can_generate = False
            else:
                _dc1, _dc2 = st.columns(2)
                _r_start_d = _dc1.date_input("Start date", value=_first_d, min_value=_first_d,
                                             max_value=_last_d, key="report_start")
                _r_end_d = _dc2.date_input("End date", value=_last_d, min_value=_first_d,
                                           max_value=_last_d, key="report_end")
                if _r_end_d <= _r_start_d:
                    st.info("Choose an end date after the start date.")
                    _can_generate = False
                _r_start, _r_end = _r_start_d.isoformat(), _r_end_d.isoformat()
                _report_filename = (
                    f"Orefice_Portfolio_{_r_start.replace('-', '')}_"
                    f"{_r_end.replace('-', '')}.pdf"
                )

        if _can_generate and st.button("Generate Report", type="primary", key="gen_report_btn"):
            with st.spinner("Generating the PDF; chart rendering takes about 30 seconds…"):
                try:
                    # In-memory generation — no file is written to the shared disk.
                    _pdf_bytes = generate_quarterly_report_bytes(
                        _r_start, _r_end, recipient_name=_recipient
                    )
                    # Stash in the per-session state so a rerun can re-offer the
                    # download without regenerating — session_state is not shared
                    # across visitors, so this stays session-scoped.
                    st.session_state["generated_report"] = {
                        "bytes": _pdf_bytes,
                        "name":  _report_filename,
                    }
                    st.success(f"Report generated ({len(_pdf_bytes):,} bytes)")
                    st.download_button(
                        "⬇ Download PDF",
                        _pdf_bytes,
                        file_name=_report_filename,
                        mime="application/pdf",
                        key="report_download",
                    )
                except LockCoverageError as _lock_refused:
                    # A REFUSAL, not a failure: the prices do not reach the quarter's
                    # end yet, have a gap inside a ticker's history (#491), leave a
                    # holding with no price on a date it was held in the quarter (#639),
                    # lack a ticker's earlier history because its fetch failed (#639),
                    # or lack a dividend an update sent and could not read (#642), and
                    # the message names which tickers and dates, or the fetch's cause
                    # (#368, #653). "Try again later" would hide the one fact that says
                    # when.
                    st.error(str(_lock_refused))
                except Exception:
                    logging.exception("Quarterly report generation failed")
                    st.error("Report generation failed. Please try again later.")

    # Empty-state guard — no trades yet
    if pv.empty or float(pv.max()) == 0.0:
        st.info(
            "No performance data yet. Log your first trade in the Trade Log "
            "to begin tracking returns and attribution."
        )
        st.stop()
    with st.spinner("Loading benchmark data…"):
        # The benchmarks are drawn at the portfolio's starting value. With no value on
        # that day (a holding unpriced on it, #643) they are drawn from 1.0: their
        # returns are ratios either way, and still show.
        start_val = float(pv.iloc[0]) if pd.notna(pv.iloc[0]) else 1.0
        sp, bl, _sp_gaps, _bl_gaps = _load_benchmarks(start_val, _C)
        sp = sp[sp.index <= _C_ts]   # anchor benchmark series on the settled frontier (C)
        bl = bl[bl.index <= _C_ts]

    if _sp_gaps:
        _notices.warning(benchmark_gap_notice(_sp_gaps))
    if _bl_gaps:
        _notices.warning(benchmark_gap_notice(_bl_gaps))

    _saa_parents, _saa_sleeves = _load_sleeve_targets()
    _non_eq_pct = 1.0 - _require_saa_weight(_saa_parents, "Equity", kind="parent")
    # The non-equity parents the SAA actually targets. "(Fixed Income + Real Assets +
    # Cash)" named a Cash parent whose target is 0.
    _non_eq_names = " + ".join(
        {"Income": "Fixed Income"}.get(n, n)
        for n, w in sorted(_saa_parents.items(), key=lambda kv: -kv[1])
        if n != "Equity" and w > 0)
    _non_us_eq  = (sum(_require_saa_weight(_saa_sleeves, _s)
                       for _s in international_sleeves())
                   + _require_saa_weight(_saa_sleeves, "Emerging Markets"))

    def _per_year(cumulative: float, period: str) -> float:
        """A window's return as the page gives it: per year for one longer than a year,
        over the days the history has of it."""
        if period not in YEARLY:
            return cumulative
        first, last, _short = clamped_period_bounds(period, _C, START)
        return annualize(cumulative, (date.fromisoformat(last) - date.fromisoformat(first)).days)

    # Key scalars (the whole history). Period to the settled frontier C, not today.
    port_si     = _per_year(period_return("daily", pv, cf, "SI"), "SI")
    sp500_si    = _per_year(float(sp.iloc[-1] / sp.iloc[0] - 1), "SI")
    blended_si  = _per_year(float(bl.iloc[-1] / bl.iloc[0] - 1), "SI")
    alpha_sp    = port_si - sp500_si
    alpha_bl    = port_si - blended_si
    ytd_return  = period_return("daily", pv, cf, "YTD")
    # The year that return covers: the year of the series' last day, which is where
    # period_return starts the window. Until a new year's first close is stored it is the
    # old year, so the label is read from the series and not from the calendar.
    ytd_year    = pv.index[-1].year
    # current_mv: true current account market value (ALL shares incl DRIP × raw
    # close) — the dollar figure to DISPLAY. Display-only; never feeds a return.
    current_mv, _mv_cov = current_market_value_with_coverage(TODAY)

    # Three producers, one account, ten holdings. If they disagree about which
    # holdings are missing, the page would MARK on one record and COMPUTE on
    # another — a quiet failure, so it is an assertion rather than an assumption.
    assert (_mv_cov.unresolved_tickers() == _pv_cov.unresolved_tickers()), (
        "coverage disagreement between the market-value and value-series "
        f"producers: {_mv_cov.unresolved_tickers()} vs {_pv_cov.unresolved_tickers()}"
    )
    # This page's marker says what this page does (#643): it withholds, so it does not
    # say the holdings counted as zero.
    _COV_GAP = unresolved_marker(_mv_cov, consequence=None)
    # Every figure computed from the value series is withheld when a holding is
    # unresolved, or has no price on dates it was held (#643, #639): the series is not a
    # sum on those dates. A held-but-unpriced stretch leaves the current value alone.
    _SERIES_GAP = " ".join(
        m for m in (_COV_GAP, unpriced_held_marker(_pv_cov)) if m) or None

    def _tile(value: str) -> str:
        """A figure that counts every holding at its current price, or the suppression
        marker: the current value, and the quarter's locked tiles.

        A return computed over a book missing holdings is not a degraded
        measurement of this portfolio — it is an accurate measurement of a
        different one, so there is no honest way to print it with a caveat.
        "-59.97%, but incomplete" has no referent; "—, not priced" does.
        Benchmark figures are NOT routed through this: they come from benchmark
        series and are unaffected by a portfolio holding that would not price.
        """
        return "—" if _COV_GAP else value

    def _series(value: str) -> str:
        """A figure computed from the portfolio's value series, or the suppression
        marker (#643). Benchmark figures are not routed through this either."""
        return "—" if _SERIES_GAP else value

    if _SERIES_GAP:
        _withheld = "Value, returns" if _COV_GAP else "Returns"
        _notices.warning(
            f"⚠ **This page cannot be computed in full.** {_SERIES_GAP} {_withheld} "
            "and portfolio risk metrics are withheld rather than shown "
            "against a partial book; benchmark figures are unaffected."
        )

    _drip_gaps = distribution_gaps_for_holdings(INCEPTION, TODAY, account_id=_ACCT_ID)
    if _drip_gaps:
        _notices.warning(drip_distribution_gap_notice(_drip_gaps))

    def _bench_return(series: pd.Series, period: str) -> float:
        """A benchmark's return over a period, on the portfolio's own dates."""
        start, _end = period_bounds(period, series.index[-1].date(), series.index[0].date())
        sliced = series[series.index >= pd.Timestamp(start)]
        return float(sliced.iloc[-1] / sliced.iloc[0] - 1) if len(sliced) > 1 else float("nan")

    # The most recent completed quarter, from its LOCK, built by the PDF's own executive
    # summary, so the page and the report cannot disagree (#383).
    _q_rep = most_recent_reportable_quarter(INCEPTION, date.fromisoformat(TODAY))
    _qf = None
    if _q_rep is not None:
        _q_start, _q_end, _q_label = _q_rep
        try:
            _qf = _load_locked_quarter(_q_label, _q_start.isoformat(), _q_end.isoformat())
        except LockCoverageError as _q_exc:
            _notices.info(str(_q_exc))
        _q_stale = quarter_staleness_note(INCEPTION, date.fromisoformat(TODAY))
        if _q_stale:
            _notices.caption(_q_stale)

    # The key figures: the history, the year, the quarter. No deltas: each benchmark's own
    # return stands under the figure that compares to it.
    _a_year = ", a year" if _YEARS else ""
    _places = 1 if _YEARS else 2
    with _figures:
        key_figures("performance", [
            ((f"Annualized since {_YEARS.since}", _series(_pct(port_si, 1)), "Time-weighted")
             if _YEARS else
             ("Return since inception", _series(_pct(port_si)),
              f"Account value {escape_md(_tile(f'${current_mv:,.0f}'))}")),
            (f"vs. Custom Blended{_a_year}", _series(_bps(alpha_bl)),
             f"Blended: {_pct(blended_si, _places)}{_A_YEAR}"),
            (f"vs. S&P 500{_a_year}", _series(_bps(alpha_sp)),
             f"S&P 500: {_pct(sp500_si, _places)}{_A_YEAR}"),
            (f"{ytd_year} to date", _series(_pct(ytd_return)),
             f"Blended: {_pct(_bench_return(bl, 'YTD'))}. S&P 500: {_pct(_bench_return(sp, 'YTD'))}"),
            *([("Latest quarter", "—",
                NO_COMPLETED_QUARTER if _q_rep is None else "Not locked")] if _qf is None else [
              (f"{_q_label} return, locked", _tile(_qf["portfolio_return_pct"]),
               f"Blended: {_qf['blended_return_pct']}. S&P 500: {_qf['sp500_return_pct']}"),
              (f"{_q_label} vs. Custom Blended", _tile(_qf["alpha_bl_str"]),
               f"vs. S&P 500: {_tile(_qf['alpha_sp_str'])}")]),
        ])

    if not IS_DEMO:
        _note_basis.caption(
            f"Scope: **{_PORTFOLIO_ACCT['display_name']}**, the self-directed taxable "
            "book (the traded ledger). Retirement and externally-managed accounts are "
            "not included; the Household View covers the whole household.")
    _note_gap.caption(
        f"The gap to the S&P 500 reflects intentional diversification: "
        f"{_non_eq_pct*100:.0f}% of the SAA is non-equity ({_non_eq_names}), and "
        f"{_non_us_eq*100:.0f}% is non-US equity. The Custom Blended benchmark, a "
        "target-weighted basket of cap-weighted indices in the same SAA, is the more meaningful "
        "benchmark for separating implementation alpha from SAA-design effects. "
        f"It is {blended_rule_note()}.")

    with _note_more:
        # ── Reconciliation note ────────────────────────────────────────────────
        # What the lots still held in this account cost, sales relieving the oldest lots
        # first: the Tax Lots page's method, not a second copy. The old query summed every
        # buy in every account and never subtracted a sale (#357); on the demo book that
        # kept the VEA shares sold in the Phase 39 restructure ($130.61) in the cost basis.
        _cost_basis    = open_lot_cost_basis(account_id=_ACCT_ID, as_of=TODAY)
        _series_start  = float(pv.iloc[0])
        if _cost_basis > 0 and _series_start > 0:
            # Current value = cost basis + unrealized G/L on the lots + the SPAXX income
            # the valuation models above its $1.00 NAV + the dividend income line (#369).
            # The unrealized figure is therefore the Tax Lots page's, and the two pages'
            # values differ by the SPAXX and dividend income lines alone.
            _spaxx_income = spaxx_modeled_income(TODAY)
            _div_income  = round(dividend_income(TODAY), 2) + 0.0
            _unrealized  = current_mv - _cost_basis - _spaxx_income - _div_income
            _raw_from_q  = f"Q{(RAW_CLOSE_RULE_FROM.month - 1) // 3 + 1} {RAW_CLOSE_RULE_FROM.year}"
            # The absolute return is the since-inception TWR, not current_val / pv[0] − 1.
            # Phase 11 set its denominator to pv.iloc[0] so that it would equal the TWR by
            # construction (docs/phase_11_diagnostic.md §2.1; README: "TWR equals absolute
            # return for the lump-sum case"). A value ratio keeps that identity only while
            # nothing is deposited: on the owner's book it read 107.6% beside a 3.2% TWR,
            # the new money counted as return (#349).
            # The account's own return, from its first trade: the simulated years are not in it.
            _account_si  = period_return("daily", _ledger_pv, _ledger_cf, "SI")
            _abs_ret_pct = _series(f"{_account_si * 100:.1f}%")
            _twr_pct     = _series(f"{_account_si * 100:.1f}%")
            def _signed(v: float) -> str:
                return f"{'-' if v < 0 else '+'}\\${abs(v):,.2f}"

            # A table, one line per term. It was one sentence of five amounts, each with its
            # definition in brackets, and a gain read "+ +".
            with st.expander("Reconciliation: cost basis to current value", expanded=False):
                st.markdown(
                    "| | Amount |\n|:--|--:|\n"
                    f"| Cost basis of the lots still held, reinvested dividends included | "
                    f"\\${_cost_basis:,.2f} |\n"
                    f"| Unrealized gain or loss on those lots | {_signed(_unrealized)} |\n"
                    f"| Money-market income on SPAXX | {_signed(_spaxx_income)} |\n"
                    f"| Dividend income no lot has been bought with | {_signed(_div_income)} |\n"
                    f"| **Current value** | **\\${current_mv:,.2f}** |"
                )
                st.caption(
                    "The first two lines are the Tax Lots page's, where a sale relieves the "
                    "oldest lots first. The ledger records SPAXX at its \\$1.00 NAV, so its income "
                    "is modeled at BIL's total return. A dividend counts from its ex-date, at its "
                    "amount until the lot it buys, or in SPAXX where none does. The current value "
                    "is every share at the latest close plus that income. "
                    + (f"The account's returns since {format_long_date(INCEPTION)}" if _YEARS else
                       "Returns")
                    + f", absolute ({_abs_ret_pct}) and cumulative TWR ({_twr_pct}), come from "
                    "the value series that ends at this current value. Quarters locked before "
                    f"{_raw_from_q} keep the adjusted-level figures they were locked with."
                )
    with _returns.container(key="fs-panel-performance-periods"):
        # ──────────────────────────────────────────────────────────────────────
        # Section 2 — TWR method toggle + period returns table
        # ──────────────────────────────────────────────────────────────────────
        with panel_head("Period Returns"):
            method = st.selectbox(
                "TWR method",
                ["Daily-linked", "Modified Dietz"],
                label_visibility="collapsed",
                width=210,
                help=(
                    "**Daily-linked TWR** chain-links daily sub-period returns with each "
                    "day's external cash flow netted out.  "
                    "**Modified Dietz** is an approximation that weights each external "
                    "flow by the fraction of the period it was invested. It is useful when "
                    "daily valuations aren't available and less precise when cash flows "
                    "are large or volatile.  With no mid-period flows the two methods "
                    "produce nearly identical results."
                ),
            )
        method_key = "daily" if method == "Daily-linked" else "modified_dietz"

        def _benchmark_period_return(series: pd.Series, period: str) -> float:
            """The return of a normalized benchmark series over the period: per year for a
            window longer than one, as the portfolio's is."""
            start, _end = period_bounds(period, series.index[-1].date(), series.index[0].date())
            sliced = series[series.index >= pd.Timestamp(start)]
            if len(sliced) < 2:
                return 0.0
            return _per_year(float(sliced.iloc[-1] / sliced.iloc[0] - 1), period)

        def _portfolio_period_return(period: str, method: str = "daily") -> float:
            return _per_year(period_return(method, pv, cf, period), period)

        # Build display dataframe. Suppress trailing-window rows (1M/3M/1Y) whose window
        # begins before inception: on a short-history portfolio they would otherwise clip
        # to the same handful of days as SI and render identical numbers, misrepresenting
        # (e.g.) a days-old portfolio as having a "1 Year" return. YTD ("this year so far")
        # and SI (the portfolio's actual life) are always legitimate and always shown.
        # Mirrors the #31 quarterly empty-state. Demo (full history) suppresses nothing —
        # every window start is after inception. Same period_bounds / settled-frontier (C)
        # logic and first day (START) the returns themselves use.
        _EM = "—"
        _any_suppressed = False
        display = {}
        for p in PERIODS:
            if period_window_predates_inception(p, _C, START):
                _any_suppressed = True
                display[RETURNS_ROW_LABEL[p]] = {
                    "Portfolio": _EM, "S&P 500": _EM, "Custom Blended": _EM,
                    "vs S&P 500": _EM, "vs Blended": _EM,
                }
                continue
            pr = _portfolio_period_return(p, method_key)
            sr = _benchmark_period_return(sp, p)
            br = _benchmark_period_return(bl, p)
            display[RETURNS_ROW_LABEL[p]] = {
                "Portfolio":       _series(_pct(pr)),
                "S&P 500":         _pct(sr),
                "Custom Blended":  _pct(br),
                "vs S&P 500":      _series(_bps(pr - sr)),
                "vs Blended":      _series(_bps(pr - br)),
            }

        if _YEARS:
            # The paper portfolio on its own, over the days the quarterly reports' since-
            # inception figures cover. The benchmarks read the same from any start (#383).
            _own_days = (_C_ts - pd.Timestamp(INCEPTION)).days
            _own_yearly = _own_days > 365

            def _own(cumulative: float) -> float:
                return annualize(cumulative, _own_days) if _own_yearly else cumulative

            pr = _own(period_return(method_key, _ledger_pv, _ledger_cf, "SI"))
            sr, br = (_own(float(x.iloc[-1] / x.loc[pd.Timestamp(INCEPTION)] - 1)) for x in (sp, bl))
            display["Paper trades only" + (" (annualized)" if _own_yearly else "")] = {
                "Portfolio":       _series(_pct(pr)),
                "S&P 500":         _pct(sr),
                "Custom Blended":  _pct(br),
                "vs S&P 500":      _series(_bps(pr - sr)),
                "vs Blended":      _series(_bps(pr - br)),
            }

        tbl_df = pd.DataFrame(display).T
        tbl_df.index.name = "Period"
        figures_table(tbl_df, "performance-periods", strong=("vs S&P 500", "vs Blended"))
        st.caption(
            ("The 1-month, 3-month, 1-year, and 3-year windows are the 30, 90, 365, and 1,095 "
             if _YEARS else "The 1-month, 3-month, and 1-year windows are the 30, 90, and 365 ")
            + "calendar days to the latest close, not calendar months. Deposits and withdrawals "
            "are netted out at the end of their day, so new money is never counted as return."
            + (" Returns over more than a year are annualized. **Paper trades only** leaves out the "
               "simulated years: it is the paper-trade portfolio from its first day, "
               f"{format_long_date(INCEPTION)}, the span the quarterly reports measure."
               if _YEARS else ""))
        if _any_suppressed:
            # Day count lives in the header banner, and the SI row names its own start
            # date — so this only has to explain the em-dashes.
            st.caption(
                "— indicates a period longer than the portfolio's history; only periods the "
                "portfolio fully spans are shown."
            )

    # ──────────────────────────────────────────────────────────────────────
    # Section 2a — Calendar years
    # ──────────────────────────────────────────────────────────────────────
    if _YEARS:
        with _returns.container(key="fs-panel-performance-years"):
            panel_head("Calendar Years")
            _sixty_forty, _sixty_forty_gaps = _load_naive_benchmark(start_val, _C, "60_40")
            _by_year = pd.DataFrame({
                "Portfolio": calendar_years(twr_index(pv, cf)),
                "Custom Blended": calendar_years(bl),
                _6040: calendar_years(_sixty_forty),
                "S&P 500": calendar_years(sp),
            })
            _first_day, _last_day = date.fromisoformat(_YEARS.first_day), date.fromisoformat(_C)

            def _year_label(y: int) -> str:
                if y == date.fromisoformat(START).year:
                    return f"{y} (from {_first_day.strftime('%B')})"
                if y == _last_day.year and (_last_day.month, _last_day.day) < (12, 31):
                    return f"{y} (to {_last_day.strftime('%B')} {_last_day.day})"
                return str(y)

            def _by_year_row(r: pd.Series) -> dict:
                return {"Portfolio": _series(_pct(r["Portfolio"], 1)),
                        **{c: _pct(r[c], 1) for c in ("Custom Blended", _6040, "S&P 500")},
                        "SAA design": _bps(r["Custom Blended"] - r[_6040]),
                        "Implementation": _series(_bps(r["Portfolio"] - r["Custom Blended"]))}

            _years_table = pd.DataFrame(
                {_year_label(int(y)): _by_year_row(r) for y, r in _by_year.iterrows()}).T
            _years_table.index.name = "Year"
            figures_table(_years_table, "performance-years", strong=("SAA design", "Implementation"),
                          widths=(20, 12, 15, 10, 11, 13, 19))
            st.caption(
                f"**SAA design** is the blended benchmark less {_6040}: what the policy's mix added. "
                "**Implementation** is the portfolio less the blended benchmark: what its funds, and "
                "their drift between rebalances, added to that. They are the two stages of the "
                "attribution below, a year at a time.")
            if _sixty_forty_gaps:
                st.warning(benchmark_gap_notice(_sixty_forty_gaps))

    with _returns.container(key="fs-panel-performance-risk"):
        # ──────────────────────────────────────────────────────────────────────
        # Section 2b — Risk-adjusted metrics
        # ──────────────────────────────────────────────────────────────────────
        _RISK_WINDOW_CODES = {PERIOD_LABEL[w]: w for w in PERIODS}
        with panel_head("Risk-Adjusted Metrics"):
            _window_label = st.selectbox(
                "Window", list(_RISK_WINDOW_CODES), index=len(_RISK_WINDOW_CODES) - 1,
                label_visibility="collapsed", width=210, key="risk_metrics_window")
        _window = _RISK_WINDOW_CODES[_window_label]

        # Every benchmark at once, each on its own series, normalized to 1.0.
        _naive_risk, _risk_bm_gaps = _load_naive_benchmark(start_val, _C, "60_40")
        _naive_risk = _naive_risk[_naive_risk.index <= _C_ts]
        _risk_benchmarks = {"Custom Blended": bl, _6040: _naive_risk, "S&P 500": sp}
        _risk_benchmarks = {n: x / float(x.iloc[0]) for n, x in _risk_benchmarks.items()}

        # The risk-free rate is the average 3-month Treasury bill rate over the window's own
        # dates, and Sortino's target is the same rate (audit item 15a). With no rate at all,
        # Sharpe and Sortino are not shown rather than shown on a guess.
        _rf_error, _rf_sel = None, None
        try:
            _rf_sel = risk_free.rate_over(*window_bounds(_window, pv.index), risk_free.bill_series())
        except risk_free.RiskFreeUnavailable as exc:
            _rf_error = str(exc)

        # With the value series withheld (#643) the portfolio's column is not shown, and each
        # benchmark is measured on its own series in the portfolio's place.
        def _metrics(benchmark: pd.Series) -> dict:
            _pv_m, _cf_m = (benchmark, None) if _SERIES_GAP else (pv, cf)
            return compute_risk_metrics(_pv_m, benchmark,
                                        rf_annual=_rf_sel.annual if _rf_sel else float("nan"),
                                        window=_window, cashflows=_cf_m)

        # A benchmark that could not be priced has no figures, and the portfolio's own come from
        # one that could be.
        _by_benchmark = {n: _metrics(x) for n, x in _risk_benchmarks.items()}
        _measured = next((n for n, m in _by_benchmark.items() if m), "Custom Blended")
        _own_risk = _by_benchmark[_measured]

        def _fmt_ratio(v) -> str:
            return f"{v:.2f}" if v == v else "—"

        def _fmt_pct(v) -> str:
            return f"{v:.1f}%" if v == v else "—"

        # This window's own count, from the function that applies the floor (#502, #512).
        _have = trading_days_in_window(
            *((_risk_benchmarks[_measured],) * 2 if _SERIES_GAP else
              (pv, _risk_benchmarks[_measured])),
            window=_window, cashflows=None if _SERIES_GAP else cf)
        if not _own_risk:
            st.caption(
                f"Insufficient data for the {_window_label} window: it needs at least "
                f"{MIN_TRADING_DAYS} trading days; it has {_have}.")
        else:
            _rows = {}
            for _name, _key, _fmt in (
                    ("Volatility, annualized", "annualized_vol_pct", _fmt_pct),
                    ("Sharpe ratio", "sharpe", _fmt_ratio),
                    ("Sortino ratio", "sortino", _fmt_ratio),
                    ("Maximum drawdown", "max_drawdown_pct", _fmt_pct),
                    ("One-day VaR, 95%", "var_95_pct", _fmt_pct),
                    ("One-day CVaR, 95%", "cvar_95_pct", _fmt_pct)):
                _rows[_name] = {"Portfolio": _series(_fmt(_own_risk[_key])),
                                **{n: _fmt(m.get(f"bench_{_key}", float("nan")))
                                   for n, m in _by_benchmark.items()}}
            for _name, _key, _fmt in (
                    ("Active return, annualized", "active_return_pct", _fmt_pct),
                    ("Tracking error", "tracking_error_pct", _fmt_pct),
                    ("Information ratio", "information_ratio", _fmt_ratio),
                    ("Beta", "beta", _fmt_ratio)):
                _rows[_name] = {"Portfolio": "",
                                **{n: _series(_fmt(m.get(_key, float("nan"))))
                                   for n, m in _by_benchmark.items()}}
            _risk_table = pd.DataFrame(_rows).T
            _risk_table.index.name = "Measure"
            figures_table(_risk_table, "performance-risk", strong=("Portfolio",),
                          rule_above=("Active return, annualized",))
            if _risk_bm_gaps:
                st.warning(benchmark_gap_notice(_risk_bm_gaps))
            _risk_notes = ["The last four rows measure the portfolio against each benchmark."]
            if _window in YEARLY and not _SERIES_GAP:
                _fall = deepest_fall(pv, _risk_benchmarks[_measured], _window, cf)
                if _fall:
                    _risk_notes.append(
                        f"The portfolio's deepest fall ran from its high on "
                        f"{format_long_date(_fall.high.date())} to {format_long_date(_fall.low.date())}"
                        + (f" and was recovered on {format_long_date(_fall.back.date())}."
                           if _fall.back is not None else " and is not yet recovered."))
            _risk_notes.append(
                f"Risk-free rate: {risk_free.describe(_rf_sel)}." if _rf_sel else
                "Sharpe and Sortino are not shown: "
                + (_rf_error or "the 3-month Treasury bill series does not reach this window") + ".")
            if _window in ("1M", "3M"):
                _risk_notes.append(f"The window holds {_have} trading days: read Sharpe and Sortino "
                                   "as directional rather than statistically stable.")
            if _window == "1Y" and (_overlap := one_year_overlap_note(si_days)):
                _risk_notes.append(_overlap)
            st.caption(" ".join(_risk_notes))
        st.expander("How these metrics are computed", expanded=False).caption(
            "Std Dev: annualized return volatility (trading days only, ddof=1). "
            "Sharpe and Sortino use the window's average 3-month Treasury bill rate "
            "(FRED DGS3MO) as the risk-free rate. Sortino divides by the downside "
            "deviation: the root mean square of returns below that rate, over every "
            "trading day. "
            "Benchmark metrics are computed from the same return series used in the "
            "comparisons, over the selected window. "
            "Max drawdown = peak-to-trough decline within the selected window. "
            "VaR(95%) = daily loss exceeded only 5% of trading days (historical simulation). "
            "CVaR(95%) = average daily loss on the worst 5% of trading days (Expected Shortfall). "
            "IR formula: (geometric annualized active return) / tracking error. "
            "Geometric annualization compounds as the chain-linked TWR does. "
            "Arithmetic annualization (mean daily active × 252) is the common alternative.")

    with _growth:
        # ──────────────────────────────────────────────────────────────────────
        # Section 3 — Cumulative return chart
        # ──────────────────────────────────────────────────────────────────────
        # The portfolio's line is its TWR growth of $1, not pv / pv[0]: the benchmarks carry
        # no flows, but pv steps up on every deposit, which that ratio would draw as a gain
        # (#349). Withheld with the value series it is computed from (#643).
        _lines = {**({} if _SERIES_GAP else {"Portfolio": twr_index(pv, cf)}),
                  "Custom Blended": bl, "S&P 500": sp}
        show_legend(growth_key(_lines), into=panel_head(f"Cumulative Return {PERIOD_LABEL['SI']}"))
        if _SERIES_GAP:
            st.caption("The portfolio's cumulative return is withheld, as the warning above "
                       "says; the benchmarks' are shown.")
        show_chart(growth_chart(_lines, _YEARS, POLICY_SET), "performance-growth")
        if _YEARS:
            st.caption(
                f"The shaded years are simulated. The first line marks {format_long_date(_YEARS.joins)}, "
                f"where the paper-trade portfolio takes over, and the second {format_long_date(POLICY_SET)}, "
                "when the policy took its present form: everything to its left was known when the policy "
                "was written.")

    # ──────────────────────────────────────────────────────────────────────
    # Section 4 — Two-Stage Attribution + Brinson-Fachler decomposition
    # ──────────────────────────────────────────────────────────────────────
    # Dynamic quarter label for the help text — sourced from the SAME
    # most_recent_reportable_quarter the quarterly report uses (single source of
    # truth), so it never goes stale and, in personal mode, never names a quarter
    # that predates inception.
    _rep_q_phrase = reportable_quarter_phrase(INCEPTION, date.fromisoformat(TODAY))
    _NAIVE_OPTIONS = {
        _6040_full: "60_40",
        "S&P 500 (SPY)": "spy",
    }
    with panel_head("Two-Stage Attribution"):
        with st.container(horizontal=True, horizontal_alignment="right", width="content"):
            bf_period = st.selectbox(
                "Attribution period",
                PERIODS,
                index=PERIODS.index("SI" if _YEARS else "3M"),
                format_func=lambda p: PERIOD_LABEL[p],
                label_visibility="collapsed",
                width=210,
                key="bf_period",
                help=f"PDF quarterly report uses the most recent completed quarter {_rep_q_phrase}."
                     + ("" if _YEARS else " Select SI to compare since-inception active return."),
            )
            _naive_sel = st.selectbox(
                "Naive benchmark",
                list(_NAIVE_OPTIONS.keys()),
                format_func=lambda n: f"against {n}",
                label_visibility="collapsed",
                width=330,
                key="naive_benchmark",
                help="Stage 1 measures the SAA design effect relative to this baseline.",
            )
    # A window longer than a year, or one reaching into the simulated years, is attributed
    # piece by piece and linked (src/linked_attribution.py); any other as the quarterly
    # report is, from the weights at its start.
    _linked = _YEARS is not None and (
        bf_period in YEARLY or period_bounds(bf_period, _C, START)[0] < INCEPTION)
    _bps_unit = "bps a year" if bf_period in YEARLY else "bps"

    naive_kind   = _NAIVE_OPTIONS[_naive_sel]
    naive, _naive_gaps = _load_naive_benchmark(start_val, _C, naive_kind)
    naive        = naive[naive.index <= _C_ts]   # settled frontier (C)
    _naive_label = (
        f"a {_6040} baseline ({naive_60_40_legs(', ')})"
        if naive_kind == "60_40"
        else "the S&P 500 (SPY total return)"
    )
    _naive_short = _6040 if naive_kind == "60_40" else "S&P 500"

    if _naive_gaps:
        st.warning(benchmark_gap_notice(_naive_gaps))
    if naive.isna().all():
        st.info(
            f"The {_naive_short} baseline could not be priced for any date in "
            "this window, so the Stage 1 and Total tiles below are unavailable "
            "until the benchmark data gap clears."
        )

    # Resolved up front rather than inline in the f-string: each of these carried a
    # hardcoded fallback bit-identical to its live target, so a missing sleeve
    # rendered stale prose silently. _require_saa_weight raises instead.
    _wt_uslv    = _require_saa_weight(_saa_sleeves, "US Large Value")
    _wt_ussc    = _require_saa_weight(_saa_sleeves, "US Small Cap")
    _wt_em      = _require_saa_weight(_saa_sleeves, "Emerging Markets")
    _wt_real    = _require_saa_weight(_saa_sleeves, "Real Assets")
    _wt_tips    = _require_saa_weight(_saa_sleeves, "TIPS")
    _wt_equity  = _require_saa_weight(_saa_parents, "Equity", kind="parent")

    _stage_1, _stage_2, _stages = panels(
        "thirds", "performance-attribution", "stage-1", "stage-2", "total")
    # Attribution anchors on the same settled frontier C as the rest of the page;
    # pv and naive are already clipped to C above, so the BF window (_load_attribution
    # via period_bounds) and the price-series side both end at C. They reconcile, and
    # the displayed active return matches the 1M/3M numbers shown elsewhere — no
    # forward-filled / partial-intraday tail in any window endpoint.
    with st.spinner("Computing attribution…"):
        if _linked:
            _pieces = _load_pieces(*clamped_period_bounds(bf_period, _C, START)[:2], _ACCT_ID,
                                   tuple(d.date().isoformat() for d, a in cf.items() if a))
            _over_years = None if bf_period in YEARLY else 1.0
            bf_df = (linked_brinson(_pieces, _over_years) if _pieces.pieces
                     else pd.DataFrame())
        else:
            bf_df = _load_attribution(bf_period, _C, _ACCT_ID)

    # State the window actually used when it is not the one selected (#334), the
    # shape of the percentile-window captions (#246): derived from the same clamp the
    # computation used, so the disclosure cannot disagree with the figures.
    _bf_from = START if _linked else INCEPTION
    _bf_start, _bf_end, _bf_clamped = clamped_period_bounds(bf_period, _C, _bf_from)
    if _bf_clamped:
        st.info(
            f"**Attribution from inception, {format_long_date(_bf_from)}**, because the "
            f"selected {PERIOD_LABEL[bf_period]} window would start "
            f"{format_long_date(period_bounds(bf_period, _C, _bf_from)[0])}, before the "
            "portfolio existed. The figures below cover inception to "
            f"{format_long_date(_bf_end)}."
        )

    if bf_df.attrs.get("price_gaps"):
        st.warning(price_gap_notice(bf_df.attrs["price_gaps"]))
    if bf_df.attrs.get("benchmark_gaps"):
        st.warning(benchmark_gap_notice(bf_df.attrs["benchmark_gaps"]))

    # ── Stage 1 + Stage 2 tiles ─────────────────────────────────────────────────────
    if not bf_df.empty:
        # BF-internal returns: weighted sums over the decomposition's sleeve rows. They
        # INCLUDE dividends, like every BF return: each sleeve is valued as the value
        # series values the book, every share at its close and each dividend as income
        # from its ex-date (#369).
        # _r_b_bf, the SAA blend, is Stage 1 and 2's benchmark side (_r_b_ps below).
        # A linked window's effects are measured against the blended series itself, so there
        # is no held basket to tell apart from it.
        _r_b_bf  = None if _linked else float((bf_df["w_b"] * bf_df["r_b"]).sum())
        # Price-series returns (total return incl. dividends; drives Stage 1/2 tiles).
        # The PORTFOLIO side is the book's own daily-linked TWR over the window, not
        # _benchmark_period_return: that is an end-over-start value ratio, right for a
        # benchmark (a normalised series with no flows) and wrong for pv, a dollar
        # series that steps up on every deposit. On a book with one deposit in the
        # window it reported the new money as return: Stage 2 read +10295 bps beside
        # a 3.16% SI TWR (#349). Same slicing as the returns table's period_return.
        _r_p_ps  = _portfolio_period_return(bf_period)
        # The SAA side is the ONE blended series, rebalanced each calendar quarter
        # (#383), like the naive side and the tiles above. _r_b_bf is Brinson-Fachler's
        # benchmark: one basket held from the window's start. The sleeve breakdown and
        # the BF check below state the difference between the two. Since #391 both
        # start from the last close on or before the window's first day, so it is the
        # blend's quarterly rebalancing; before, a window starting on a day with no
        # close bought the held basket at the next close and skipped that day.
        _r_b_ps  = _benchmark_period_return(bl, bf_period)
        _rebal   = 0.0 if _linked else _r_b_ps - _r_b_bf
        _naive_r = _benchmark_period_return(naive, bf_period)

        _ts = compute_two_stage_attribution(
            port_return              = _r_p_ps,
            saa_return               = _r_b_ps,
            naive_return             = _naive_r,
            sleeve_saa_weights       = dict(zip(bf_df["sleeve"], bf_df["w_b"])),
            sleeve_benchmark_returns = dict(zip(bf_df["sleeve"], bf_df["r_b"])),
        )
        if _linked and not math.isnan(_naive_r):
            _ts["per_sleeve"] = linked_design(_pieces, naive, _over_years)

        _ts1_bps = _ts["stage1"] * 10_000
        _ts2_bps = _ts["stage2"] * 10_000
        _tot_bps = _ts["total"]  * 10_000

        def _sign(v: float) -> str:
            return "+" if v >= 0 else ""

        # Each stage's figure stands over its own sleeves, and says what it measures. Stage 2
        # and the total are the portfolio's return over the window: withheld with the value
        # series (#643). Stage 1 is two benchmarks and still shows.
        _unit = " a year" if bf_period in YEARLY else ""
        for _panel, _label, _value, _says in (
                (_stage_1, "Stage 1: SAA design", _bps(_ts["stage1"]),
                 f"What the SAA's asset mix returned against {_naive_label}."),
                (_stage_2, "Stage 2: implementation", _series(_bps(_ts["stage2"])),
                 "What holding these funds at these weights added to that mix or cost it."),
                (_stages, f"Total: portfolio vs. {_naive_short}", _series(_bps(_ts["total"])),
                 "Stage 1 and Stage 2 together: the active return against that baseline.")):
            with _panel.container(key=f"fs-figure-{heading_anchor(_label)}"):
                st.metric(f"{_label}{_unit and ', a year'}", _value)
                st.caption(_says)

        # What a missing stage is missing: the blend is Stage 1's and Stage 2's, the baseline
        # Stage 1's and the total's.
        _unpriced = ("the custom blended benchmark" if math.isnan(_r_b_ps) else
                     f"the {_naive_short} baseline")

        # Stage1+Stage2=Total by construction (price-series throughout); residual is floating-point only
        _resid_bps = _ts["algebra_residual"] * 10_000
        if _SERIES_GAP:
            _reconciled = ("Reconciliation is withheld with Stage 2 and the total, which are "
                           "computed from the portfolio's value.")
        elif math.isnan(_resid_bps):
            # A benchmark could not be priced over this window, so a term is missing and the
            # equation below would print "nan bps".
            _reconciled = (
                f"Reconciliation is unavailable this period: {_unpriced} could "
                "not be priced, as the benchmark data gap notice above states."
            )
        else:
            # In whole basis points it could read "+100 + 109 = +208".
            _dp = places_that_add([_ts1_bps, _ts2_bps], _tot_bps)
            _one, _two, _all = (round(v, _dp) + 0.0 for v in (_ts1_bps, _ts2_bps, _tot_bps))
            _reconciled = (
                f"Reconciliation: {_one:+.{_dp}f} "
                f"{'-' if _two < 0 else '+'} {abs(_two):.{_dp}f} = "
                f"{_all:+.{_dp}f} {_bps_unit} "
                f"(price-series methodology; algebra residual: {_resid_bps:.2f} bps). "
                f"✓ reconciled"
            )

        with _stage_1:
            # ── Stage 1 sleeve bar chart ─────────────────────────────────────────────────────
            # Every per-sleeve contribution subtracts naive_return (see
            # compute_two_stage_attribution), so a NaN naive baseline poisons the
            # whole chart — skip it rather than plot/annotate an all-NaN bar set.
            if math.isnan(_naive_r):
                st.info(
                    f"The Stage 1 sleeve breakdown is unavailable: the {_naive_short} "
                    "baseline could not be priced this period."
                )
            else:
                _per_sleeve = _ts["per_sleeve"]
                # Largest to smallest, in one color: a negative bar was tan, the next chart's
                # color for selection.
                _sleeve_order = sorted(_per_sleeve, key=_per_sleeve.get, reverse=True)
                _sleeve_vals_bps = [_per_sleeve[s] * 10_000 for s in _sleeve_order]

                _fig_s1 = go.Figure()
                _fig_s1.add_trace(go.Bar(
                    name="SAA design contribution",
                    y=_sleeve_order,
                    x=_sleeve_vals_bps,
                    orientation="h",
                    marker_color=_PALETTE["alloc"],
                    hovertemplate="%{y}: %{x:.1f} bps<extra></extra>",
                ))
                for _slv, _val in zip(_sleeve_order, _sleeve_vals_bps):
                    _fig_s1.add_annotation(
                        x=_val, y=_slv, text=f"{_sign(_val)}{_val:.0f}", showarrow=False,
                        xanchor="left" if _val >= 0 else "right", xshift=5 if _val >= 0 else -5)
                sleeve_bars(_fig_s1)
                _fig_s1.update_yaxes(autorange="reversed")
                show_legend({f"Contribution by sleeve, {_bps_unit}": None})
                show_chart(_fig_s1, "performance-stage-1")

                _sleeve_sum_bps = sum(_sleeve_vals_bps)
                _rebal_bps = _rebal * 10_000
                if math.isnan(_ts1_bps):
                    _sum_line = (
                        f"Stage 1 sleeve contributions sum to {_sign(_sleeve_sum_bps)}{_sleeve_sum_bps:.0f} bps. "
                        f"Stage 1 itself is unavailable: {_unpriced} could not be priced. "
                    )
                elif abs(_rebal_bps) >= 0.5:
                    # The sleeve contributions hold one basket from the window's start;
                    # Stage 1 reads the blend rebalanced each quarter (#383).
                    _dp = places_that_add([_sleeve_sum_bps, _rebal_bps], _ts1_bps)
                    _sum_line = (
                        f"Stage 1 sleeve contributions sum to {_sleeve_sum_bps:+.{_dp}f} bps "
                        f"against one basket held from the window\u2019s start. Stage 1 reads the SAA blend "
                        f"rebalanced each calendar quarter, {_rebal_bps:+.{_dp}f} bps apart over "
                        f"this window (Stage 1 {_ts1_bps:+.{_dp}f} bps). "
                    )
                else:
                    _sum_line = (
                        f"Stage 1 sleeve contributions sum to {_sign(_sleeve_sum_bps)}{_sleeve_sum_bps:.0f} bps "
                        f"(= Stage 1 {_sign(_ts1_bps)}{_ts1_bps:.0f} bps). "
                    )
                st.caption(
                    _sum_line
                    + f"Each sleeve\u2019s contribution = SAA target weight \u00d7 (sleeve benchmark return \u2212 {_naive_short} return)"
                    + (", quarter by quarter, linked." if _linked else ".")
                )


    # ── Brinson-Fachler decomposition (Stage 2 detail) ──────────────────────────────────
    if bf_df.empty:
        st.info("Not enough data for the selected period.")
    else:
        sleeves_sorted = bf_df.sort_values("total_effect")["sleeve"].tolist()
        alloc_vals = [
            bf_df.loc[bf_df["sleeve"] == s, "allocation_effect"].iloc[0] * 10_000
            for s in sleeves_sorted
        ]
        sel_vals = [
            bf_df.loc[bf_df["sleeve"] == s, "selection_effect"].iloc[0] * 10_000
            for s in sleeves_sorted
        ]
        total_vals = [a + b for a, b in zip(alloc_vals, sel_vals)]

        fig2 = go.Figure()
        fig2.add_trace(go.Bar(
            name="Allocation",
            y=sleeves_sorted, x=alloc_vals,
            orientation="h",
            marker_color=_PALETTE["alloc"],
            hovertemplate="Allocation: %{x:.1f} bps<extra></extra>",
        ))
        fig2.add_trace(go.Bar(
            name="Selection",
            y=sleeves_sorted, x=sel_vals,
            orientation="h",
            marker_color=_PALETTE["selection"],
            hovertemplate="Selection: %{x:.1f} bps<extra></extra>",
        ))

        # Annotate total effect per sleeve
        for i, (sleeve, total) in enumerate(zip(sleeves_sorted, total_vals)):
            fig2.add_annotation(
                x=max(alloc_vals[i], 0) + max(sel_vals[i], 0), y=sleeve,
                text=f"{'+' if total >= 0 else ''}{total:.0f}", showarrow=False,
                xanchor="left", xshift=5)
        fig2.update_layout(barmode="relative")
        sleeve_bars(fig2)
        with _stage_2:
            show_legend({f"Effect by sleeve, {_bps_unit}": None,
                         "Allocation": _PALETTE["alloc"], "Selection": _PALETTE["selection"]})
            show_chart(fig2, "performance-stage-2")
            st.caption("The number beside each bar is the sleeve's allocation and selection "
                       "effects together.")

        # Sleeves with no real benchmark (w_b == 0, e.g. an unmapped
        # ticker's "Unknown" bucket): the r_b value is a placeholder that
        # cancels in the math — render the cell blank, not a fake 0.00%.
        _no_bm = set(bf_df.attrs.get("no_benchmark_sleeves", []))
        def _of_100(v: float, places: int) -> str:
            return "—" if v is None or math.isnan(v) else f"{v * 100:.{places}f}%"

        def _effect(v: float) -> str:
            return signed(v * 10_000, 1)

        _by_sleeve = pd.DataFrame({
            row["sleeve"]: {
                "Port. weight":  _of_100(row["w_p"], 1),
                "Bench. weight": _of_100(row["w_b"], 1),
                "Port. return":  _of_100(row["r_p"], 2),
                "Bench. return": "—" if row["sleeve"] in _no_bm else _of_100(row["r_b"], 2),
                "Alloc.":        _effect(row["allocation_effect"]),
                "Select.":       _effect(row["selection_effect"]),
                "Total":         _effect(row["total_effect"]),
            } for _, row in bf_df.sort_values("total_effect", ascending=False).iterrows()}).T
        _by_sleeve.index.name = "Sleeve"
        with _stages:
            show_legend({f"Stage 2 by sleeve, effects in {_bps_unit}": None})
            figures_table(_by_sleeve, "performance-brinson", strong=("Total",))
            st.caption(_reconciled)

        # — Algebra summary (Phase 38b-2: ex-cash strategic active + operational cash drag) —
        # BF weights are ex-cash (9 strategic sleeves sum to 1.0); the operational
        # SPAXX float is broken out as an explicit drag term, NOT erased. The total
        # active and reported TWR are unchanged — only the decomposition is new:
        #   strategic active (ex-cash) + cash drag = total active vs the SAA blend.
        if _linked:
            _effects = float(bf_df["total_effect"].sum())
            _cash    = float(bf_df.attrs["cash_drag"])
            _s2_gap  = (_effects + _cash - _ts["stage2"]) * 10_000
            _dp = places_that_add([_effects * 100, _cash * 100], (_effects + _cash) * 100, least=2)
            _stages.caption(
                f"**BF decomposition:**  "
                f"Strategic active (ex-cash): {_effects * 100:+.{_dp}f}%  &nbsp;·&nbsp;  "
                f"Operational cash drag: {_cash * 100:+.{_dp}f}%  &nbsp;·&nbsp;  "
                f"Total active vs SAA blend: {(_effects + _cash) * 100:+.{_dp}f}%"
                + (" a year" if bf_period in YEARLY else "") + "  &nbsp;·&nbsp;  "
                + ("vs. Stage 2: withheld" if _SERIES_GAP or math.isnan(_s2_gap) else
                   f"vs. Stage 2: {'✓' if abs(_s2_gap) < 0.5 else '⚠'} "
                   f"{round(_s2_gap, 2) + 0.0:+.2f} bps"))
            _stages.caption(
                f"Run on {bf_df.attrs['pieces']} stretches in which neither the portfolio nor the "
                "benchmark traded, and linked, so the effects sum to the active return. The "
                "table's weights are averages over the window"
                + (", and its returns are per year." if bf_period in YEARLY else "."))
        else:
            sum_effects    = bf_df["total_effect"].sum() * 10_000
            r_p_total      = (bf_df["w_p"] * bf_df["r_p"]).sum() * 100   # ex-cash strategic return
            r_b_total      = (bf_df["w_b"] * bf_df["r_b"]).sum() * 100   # SAA blend
            ex_cash_active = r_p_total - r_b_total                        # strategic active (ex-cash)
            cash_drag_pct  = float(bf_df.attrs.get("cash_drag", 0.0)) * 100
            total_active   = ex_cash_active + cash_drag_pct              # = actual active (incl cash)
            reconciled     = abs(sum_effects - ex_cash_active * 100) < 1.0

            # Bridge: strategic active (ex-cash) + cash drag must equal the actual
            # portfolio active (Stage 2 basis) within 0.5 bps — keeps the reconciliation ✓.
            # Only over a window with no external flow: BF holds the start-of-window
            # holdings fixed and never sees what a deposit bought, so over a window holding
            # one the gap is that limitation and is disclosed rather than warned (#349).
            # Against the basket BF itself holds (_r_b_bf): Stage 2's quarterly
            # rebalancing is stated separately below, not read as a gap (#383).
            # Both sides on the raw-close rule (#369's PR 3, decided by the owner on October 28
            # and 29, 2026): Brinson-Fachler values each sleeve as the value series values the
            # book, so it is checked against the Stage 2 tile's own return.
            _bf_s2_gap_bps = (total_active / 100 - (_r_p_ps - _r_b_bf)) * 10_000
            _bf_window_cf = cf[(cf.index > pd.Timestamp(_bf_start)) & (cf.index <= pd.Timestamp(_bf_end))]
            if _SERIES_GAP or math.isnan(_bf_s2_gap_bps):
                # The check compares with Stage 2, the portfolio's return: withheld (#643).
                _s2_check, _s2_disclosure = "vs. Stage 2: withheld", None
            else:
                _s2_check, _s2_disclosure = stage2_reconciliation(
                    _bf_s2_gap_bps, _bf_start,
                    {d.date().isoformat(): float(a) for d, a in _bf_window_cf.items()},
                )
            _dp = places_that_add([ex_cash_active, cash_drag_pct], total_active, least=2)
            _stages.caption(
                f"**BF decomposition:**  "
                f"Strategic active (ex-cash): {ex_cash_active:+.{_dp}f}%  &nbsp;·&nbsp;  "
                f"Operational cash drag: {cash_drag_pct:+.{_dp}f}%  &nbsp;·&nbsp;  "
                f"Total active vs SAA blend: {total_active:+.{_dp}f}%  &nbsp;·&nbsp;  "
                f"Sum of effects: {sum_effects:+.1f} bps  &nbsp;·&nbsp;  "
                f"Algebra check: {'✓' if reconciled else '⚠'}  &nbsp;·&nbsp;  "
                f"{_s2_check}"
            )
            if _s2_disclosure:
                _stages.caption(_s2_disclosure)
            if abs(_rebal * 10_000) >= 0.5:
                _stages.caption(
                    f"Stage 2 is measured against the SAA blend rebalanced each calendar "
                    f"quarter; Brinson-Fachler holds one basket from the window\u2019s start. "
                    f"Over this window the two benchmark returns differ by "
                    f"{_rebal * 10_000:+.1f} bps, and the check above compares net of it."
                )

        # A data gap excludes a sleeve from the BF decomposition above, but that
        # sleeve still contributes to the Stage 1/2 portfolio return (computed
        # from the full, un-purged price series) — so "vs. Stage 2" is expected
        # to drift by roughly the excluded sleeve's weight × return differential.
        # The ⚠ quantifies that exclusion; it is not a computation error.
        if bf_df.attrs.get("benchmark_gaps") or bf_df.attrs.get("price_gaps"):
            _stages.caption(
                "_A benchmark or price data gap excluded one or more sleeves "
                "from the BF decomposition above. Those sleeves still "
                "contribute to the Stage 1 + Stage 2 portfolio return, so the "
                "'vs. Stage 2' check above is expected to drift by roughly the "
                "excluded sleeve's weight × return differential. The ⚠ measures "
                "that exclusion; it does not flag a computation error._"
            )

    with _stage_2.expander("What the two stages measure", expanded=False):
        st.markdown(
            "- **Stage 1, SAA design:** the SAA blend's return less the baseline's. It is the "
            f"effect of the policy's tilts (VTV at {_wt_uslv*100:.0f}%, AVUV at "
            f"{_wt_ussc*100:.0f}%, emerging markets at {_wt_em*100:.0f}%, real assets at "
            f"{_wt_real*100:.0f}%, TIPS at {_wt_tips*100:.0f}%) and of holding "
            f"{_wt_equity*100:.0f}% in equity, before any execution. "
            + (f"Both blends are {blended_rule_note()}.\n" if naive_kind == "60_40"
               else f"The SAA blend is {blended_rule_note()}.\n")
            + "- **Stage 2, implementation:** the portfolio's return less the SAA blend's. "
            "Brinson-Fachler splits it in two. The **allocation effect** is being over or under a "
            "sleeve's target, mainly through drift"
            + (" between rebalances" if _YEARS else
               ", since the portfolio is not rebalanced within a quarter")
            + ". The **selection effect** is a sleeve's funds against its benchmark, and "
            "is not zero for an index fund whose index is not the benchmark's, as with VTV "
            "against IWD.\n"
            + (f"- **Precision:** over three years, and since {_YEARS.since}, Brinson-Fachler is "
               "run on each quarter and on each stretch between rebalances, and the effects are "
               "linked by Carino's method, so they sum to the active return. Over a year or less "
               "it holds the weights at the window's start, and is most precise over about a "
               "quarter.\n\n"
               if _YEARS else
               "- **Precision:** Brinson-Fachler holds the weights at the window's start for the "
               "whole window, so it is most precise over about a quarter and less so over YTD, "
               "1Y, and SI, as the actual weights drift.\n\n") +
            "The Factor Profile page reads the same tilts another way, as factor loadings."
        )

    # ──────────────────────────────────────────────────────────────────────
    # Section 5 — Drift analysis
    # ──────────────────────────────────────────────────────────────────────
    _drift, _duration = panels("span", "performance-drift", "drift", "duration")
    with _drift:
        show_legend(DRIFT_KEY, into=panel_head("Drift Analysis"))

    sw, band_map, _sw_cov = _load_drift()

    if sw.empty:
        _drift.info("No holdings found.")
    else:
        # compute_drift is the single authority on each sleeve's tolerance band and
        # RAISES on a missing one, so this drift table and the chart's band bars read
        # the SAME band and cannot disagree. (Previously the chart fell back to ±0.03
        # and compute_drift to ±0.02 for a sleeve with no band — a silent split.) It
        # is computed first, then wrapped so a missing band fails LOUD for THIS
        # section only: the methodology-validation and FI-duration sections below
        # still render rather than being blanked by an uncaught raise here.
        try:
            # The SAA's own targets, as the SAA page prints them. sleeve_weights' column is
            # rounded to four decimals, and rounded again to print 6.3% and 3.8% here for
            # sleeves the SAA page puts at 6.2% and 3.7%.
            drift_df = compute_drift(
                sw["Actual Weight"].to_dict(),
                {s: _saa_sleeves.get(s, 0.0) for s in sw.index},
                band_map,
            )
        except ValueError as _drift_err:
            drift_df = None
            _drift.error(f"Drift analysis unavailable: {_drift_err}")

        if drift_df is not None:
            with _drift:
                _drift_chart, _drift_figures = panels("even", "performance-drift", "chart", "table")
            with _drift_chart:
                _sleeves_ch = sw.index.tolist()
                show_chart(drift_bars(drift_df.loc[_sleeves_ch]), "performance-drift")

            with _drift_figures:
                outside_band_count = int((~drift_df["In Band"]).sum())

                # In the chart's order, so a sleeve's bar and its row are read together
                _order = _sleeves_ch
                _drift_table = pd.DataFrame({
                    sleeve: {
                        "Target": f"{row['Target Weight'] * 100:.1f}%",
                        "Actual": f"{row['Actual Weight'] * 100:.1f}%",
                        "Drift, bps": signed(row['Drift'] * 10_000),
                        "Band, bps": f"±{row['Band'] * 10_000:.0f}",
                        "Status": "Within" if row["In Band"] else "⚠ Outside",
                    } for sleeve, row in drift_df.loc[_order].iterrows()}).T
                _drift_table.index.name = "Sleeve"
                figures_table(_drift_table, "performance-drift", strong=("Drift, bps",))
                st.caption(
                    f"Rebalance candidates: **{outside_band_count}** sleeve"
                    f"{'s' if outside_band_count != 1 else ''} outside tolerance band."
                )

    # ── Fixed Income Effective Duration ───────────────────────────────────────
    with _duration:
        panel_head("Fixed Income Effective Duration")
    dur      = get_effective_duration(TODAY)
    fi_dur   = dur["fi_sleeve_duration"]
    agg_dur  = dur["agg_benchmark"]
    agg_name = dur["agg_name"]
    fi_wt    = dur["fi_weight_pct"]
    cash_wt  = dur["cash_weight_pct"]
    delta_yr  = round(fi_dur - agg_dur, 1)
    dur_diff  = abs(fi_dur - agg_dur)
    if dur_diff < 0.05:
        dur_vs_caption = f"in line with {agg_name}"
    else:
        vs_agg = "below" if delta_yr < 0 else "above"
        dur_vs_caption = f"{abs(delta_yr):.1f} yrs {vs_agg} {agg_name}"
    with _duration.container(key="fs-figure-duration"):
        st.metric(
            "Core Fixed Income and TIPS together",
            f"{fi_dur} years",
            help=(
                "Weighted average duration of Core Fixed Income (VGIT) and TIPS (SCHP) only. "
                "Cash/SPAXX is excluded: it carries zero duration and is not in the Bloomberg Agg."
            ),
        )
        st.caption(f"{dur['agg_short']}: {agg_dur} years, a difference of {delta_yr:+.1f}")
    _duration.caption(
        f"FI weight (Core FI + TIPS): {fi_wt}% of portfolio. "
        f"Cash/SPAXX: {cash_wt}% (excluded from duration calculation and from Bloomberg Agg). "
        f"FI sleeve duration is {dur_vs_caption}. "
        "Duration also flows through equity via discount-rate effects, so it is a "
        "whole-portfolio consideration. "
        f"Durations from each fund's issuer, and the benchmark's from AGG's: "
        f"{live_duration_sources()}."
    )
    # ──────────────────────────────────────────────────────────────────────
    # Task 5 — Methodology validation expander
    # ──────────────────────────────────────────────────────────────────────
    with _duration.expander("Methodology validation"):
        if si_days < 365:
            st.info(
                f"**1Y window note:** Portfolio has {si_days} days of history (inception "
                f"{INCEPTION}). The 1Y return period is capped at inception and equals the "
                "Since Inception return. 1Y and SI windows will diverge once the portfolio "
                "crosses one year."
            )
        pv2, cf2 = (pv, cf) if _YEARS else _load_portfolio()[:2]
        daily_si  = period_return("daily",          pv2, cf2, "SI")
        dietz_si  = period_return("modified_dietz", pv2, cf2, "SI")
        spread_bps = abs(daily_si - dietz_si) * 10_000
        # First-date flow is the starting NAV; only later flows make the methods diverge.
        _has_mid_flows = bool((cf2.iloc[1:] != 0).any())

        st.markdown(
            "**External flows:** returns net out recorded contributions and "
            "withdrawals with end-of-day flow timing (Modified Dietz weighting "
            "for the Dietz method)."
        )
        _span = f"since {_YEARS.since}, cumulative" if _YEARS else "SI"
        st.markdown(f"**Daily-linked TWR ({_span}):** {_series(_pct(daily_si))}")
        st.markdown(f"**Modified Dietz ({_span}):**   {_series(_pct(dietz_si))}")
        if _SERIES_GAP:
            # Both are computed from the value series: withheld with it (#643).
            _spread_note = None
        elif spread_bps < 5:
            _spread_note = (
                "negligible (mid-period flows are small relative to the portfolio)"
                if _has_mid_flows else "negligible (no mid-period external flows)"
            )
        else:
            _spread_note = (
                "expected divergence: Modified Dietz approximates the timing of "
                "mid-period flows, and daily linking prices them exactly"
                if _has_mid_flows else ("⚠ unexpectedly large with no recorded flows, "
                                        "which points to the cash-flow data")
            )
        if _spread_note is None:
            st.markdown("**Method spread:** —")
        else:
            st.markdown(f"**Method spread:** {spread_bps:.2f} bps: {_spread_note}")
        st.markdown("---")

        if not bf_df.empty:
            sum_eff  = bf_df["total_effect"].sum() * 10_000
            if _linked:
                sum_eff   += bf_df.attrs["cash_drag"] * 10_000
                active_chk = (bf_df.attrs["r_p"] - bf_df.attrs["r_b"]) * 10_000
            else:
                r_p_chk  = (bf_df["w_p"] * bf_df["r_p"]).sum() * 10_000
                r_b_chk  = (bf_df["w_b"] * bf_df["r_b"]).sum() * 10_000
                active_chk = r_p_chk - r_b_chk
            disc_chk   = abs(sum_eff - active_chk)
            st.markdown(
                f"**BF algebra check ({PERIOD_LABEL[bf_period]}):** "
                f"Σeffects{' + cash drag' if _linked else ''} = {sum_eff:+.2f} bps; "
                f"R_p − R_b = {active_chk:+.2f} bps; "
                f"discrepancy = {disc_chk:.3f} bps "
                + ("✓" if disc_chk < 1 else "⚠")
            )
            st.markdown("---")

    render_footer()
