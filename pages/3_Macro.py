"""Macro Dashboard — regime indicator panels."""
import logging
import time
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="Macro Dashboard", layout="wide")

from src import factor_regime, factor_valuation, fomc, macro, shiller
from src.asof import _when, as_of_banner, format_long_date, today_et
from src.charts import labels_beside
from src.config import IS_DEMO
from src.macro import (
    format_ur_delta,
    interpret_curve_spread,
    interpret_excess_cape,
    interpret_gdp_growth,
    interpret_hy_spread,
    interpret_nfci,
    interpret_us_vs_intl_spread,
    window_start,
)
from src.market_snapshot import (
    SECTOR_ETFS, WINDOWS, missing_sectors_note, rank_sectors, trailing_returns,
)
from src.prices import get_prices
from src.prose_helpers import and_list, cape_forty_sentence, cape_record_span, percentile_label
from src.prose_helpers import percentile_ordinal as _ordinal
from src.ui_helpers import figures_right, jump_links, render_footer, render_page_header
render_page_header()


TODAY      = today_et().isoformat()   # New York's date, as every rendered date is (#443)
ONE_YR_AGO = (date.fromisoformat(TODAY) - timedelta(days=365)).isoformat()

_C = {
    "primary":   "#2E4057",
    "second":    "#5B8DB8",
    "ref":       "#9E9E9E",
    "recession": "#9E9E9E",
    "current":   "#C0392B",
}

_CHART_H      = 280
_CHART_H_CAPE = 320
# Behind a label drawn on the plot, so the data under it does not run through the words.
_LABEL_BG     = "rgba(250, 250, 250, 0.85)"


# ── helpers ───────────────────────────────────────────────────────────────────

def _window_start(window: str) -> str:
    return window_start(window, date.fromisoformat(TODAY))


def _non_us_equity_pct() -> str:
    """Whole-percent non-US equity target (international sleeves + EM), DB-derived.

    The USD prose used to hardcode a 27% figure and the old two-ticker
    parenthetical — both frozen from the pre-restructure book (the current
    target is ~30% in both books, and the demo book holds five non-US tickers).
    Falls back to a numberless phrase if the DB is unavailable rather than
    resurrecting a stale figure.
    """
    try:
        from src.sleeve_config import strategic_sleeve_weights
        w = strategic_sleeve_weights()
        pct = sum(
            v for k, v in w.items()
            if k.startswith("International") or k == "Emerging Markets"
        )
        return f"{round(pct * 100):.0f}%"
    except Exception:
        return "sizable"


_NON_US_PCT = _non_us_equity_pct()


def _sized(name: str, noun: str) -> str:
    """A sleeve's noun with its SAA target before it, to one decimal, from the DB
    (audit item 5): the page said "the 6% TIPS sleeve" and "7% small-cap and 8% value"
    beside targets of 4.1%, 8.2% and 9.2%. The noun alone if the DB cannot answer: the
    fallback was "its", which read "the its TIPS sleeve" (#424)."""
    try:
        from src.sleeve_config import strategic_sleeve_weights
        w = strategic_sleeve_weights().get(name)
    except Exception:
        w = None
    return f"{w * 100:.1f}% {noun}" if w is not None else noun


def _window_pctile(series: pd.Series, current_val: float, w_start: str):
    """Returns macro.WindowedPctile — .value plus the window it actually used."""
    return macro.window_pctile(series, current_val, w_start)


def _pctile_scope_note(pct, window_label: str, series: pd.Series) -> None:
    """Disclose, at the render boundary, when a percentile's window is not what it says.

    Renders NOTHING unless the requested window held no observations, per staleness_note's
    rule and this page's own practice: a disclosure that always warns teaches the reader to
    skip it.

    The 'Max' sentinel is handled inside macro.window_pctile, not here — asking for the
    whole series and getting it is not a fallback. So this is applied at every site whose
    window is USER-SELECTABLE, and a panel currently showing Max simply never fires it.
    The three credit-spread panels (IG/HY/CCC) hardcode w_start to the sentinel and have no
    window control at all, so they cannot fall back and are deliberately not wired here.
    """
    if pct is None or not pct.fell_back:
        return
    clean = series.dropna()
    span = ""
    if not clean.empty:
        span = (f", spanning {clean.index[0].strftime('%b %Y')}–"
                f"{clean.index[-1].strftime('%b %Y')}")
    st.warning(
        f"**Percentile scope:** the {window_label} window holds no observations, so the "
        f"percentile above is computed over the **full series** ({pct.n} "
        f"observations{span}) rather than {window_label}. The data ends before the window "
        "begins."
    )


def _apply_style(fig: go.Figure, height: int = _CHART_H) -> go.Figure:
    # A label beside the plot needs room to sit in, or it is drawn past the figure's edge,
    # as every median, ±1σ and target label on this page once was. It becomes a tick of a
    # right-hand axis, which makes its own (labels_beside, once the range is set).
    fig.update_layout(
        height=height,
        margin=dict(l=0, r=0, t=8, b=0),
        paper_bgcolor="white",
        plot_bgcolor="#FAFAFA",
        font=dict(color="#333333"),
        showlegend=False,
        hovermode="x unified",
    )
    fig.update_xaxes(gridcolor="#EBEBEB", showgrid=True, zeroline=False, automargin=True)
    fig.update_yaxes(gridcolor="#EBEBEB", showgrid=True, zeroline=False, automargin=True)
    return fig


def _tight_yrange(series: pd.Series, extra_ys: list | None = None, pad: float = 0.10) -> list | None:
    clean = series.dropna()
    if clean.empty:
        return None
    lo = float(clean.min())
    hi = float(clean.max())
    if extra_ys:
        for v in extra_ys:
            if v is not None:
                lo = min(lo, float(v))
                hi = max(hi, float(v))
    rng = hi - lo
    if rng == 0:
        rng = abs(hi) or 1.0
    buf = rng * pad
    return [lo - buf, hi + buf]


def _add_recession_shading(fig: go.Figure, periods: list, start_filter: str) -> None:
    t_start = pd.Timestamp(start_filter)
    t_end   = pd.Timestamp(TODAY)
    for s, e in periods:
        s_ts, e_ts = pd.Timestamp(s), pd.Timestamp(e)
        if e_ts < t_start or s_ts > t_end:
            continue
        fig.add_vrect(
            x0=max(s_ts, t_start).isoformat()[:10],
            x1=min(e_ts, t_end).isoformat()[:10],
            fillcolor=_C["recession"],
            opacity=0.12,
            layer="below",
            line_width=0,
        )


def _add_current_annotation(fig: go.Figure, val: float, label: str, *,
                            clear_of: "float | None" = None) -> None:
    """The red line at the current reading, with its label at the line's left end: above
    the line, or below it when the reading is under ``clear_of``, a reference line that
    carries its own label there (_add_reference_line's ``away_from``). Each label is then
    on the outer side of its line, however close the two lines are."""
    fig.add_hline(
        y=val,
        line_dash="solid",
        line_color=_C["current"],
        line_width=1.5,
        annotation_text=label,
        annotation_position="bottom left" if clear_of is not None and val < clear_of
        else "top left",
        annotation_font_color=_C["current"],
        annotation_bgcolor=_LABEL_BG,
    )


def _add_reference_line(fig: go.Figure, y: float, label: str, *, dash: str = "dash",
                        away_from: "float | None" = None, side: str = "right") -> None:
    """A grey line at ``y`` with its label.

    By default the label sits right of the plot, as a tick of a right-hand axis
    (labels_beside).
    A label too long for a margin goes at the line's left end: with ``away_from`` (the
    current reading, labeled there too), on the far side of the line from it. The reading's
    own label takes the far side from this one (_add_current_annotation's ``clear_of``), so
    the two never share a row. It stayed above its line until December 2026, and an excess
    CAPE yield of -0.25% was printed over "0 = bonds match equities".
    """
    position = "right"
    if away_from is not None or side == "left":
        below = away_from is not None and away_from >= y
        position = "bottom left" if below else "top left"
    fig.add_hline(
        y=y, line_dash=dash, line_color=_C["ref"], line_width=1,
        annotation_text=label, annotation_position=position,
        annotation_font_color="#6B6B6B",
        annotation_bgcolor=None if position == "right" else _LABEL_BG,
    )


def _yield_curve_state(series: pd.Series) -> str:
    clean = series.dropna()
    if clean.empty:
        return "Data unavailable"
    current = float(clean.iloc[-1])
    is_inv  = current < 0
    changes = (clean < 0).astype(int).diff().dropna()
    changes = changes[changes != 0]
    if changes.empty:
        return "Inverted" if is_inv else "Normal yield curve"
    last_lbl = changes.index[-1].strftime("%b %Y")
    return f"Inverted since {last_lbl}" if is_inv else f"Normalized since {last_lbl}"


def _ff_interpretation(current: float, change_bps: float) -> str:
    if current >= 5.0:
        stance = "firmly restrictive territory"
    elif current >= 4.0:
        stance = "moderately restrictive territory"
    elif current >= 2.5:
        stance = "near-neutral territory"
    else:
        stance = "accommodative territory"

    if change_bps <= -100:
        traj = (f"down {abs(change_bps):.0f} bps over the past year "
                "in an active easing cycle")
    elif change_bps <= -25:
        traj = f"easing gradually, down {abs(change_bps):.0f} bps over 12 months"
    elif change_bps >= 100:
        traj = f"up {change_bps:.0f} bps over the past year in an active tightening cycle"
    elif change_bps >= 25:
        traj = f"tightening modestly, up {change_bps:.0f} bps over 12 months"
    else:
        traj = f"broadly stable over the past 12 months ({change_bps:+.0f} bps)"

    return (
        f"Fed Funds at {current:.2f}% places monetary policy in {stance}, "
        f"with rates {traj}. "
        "Duration in the Core Fixed Income and TIPS sleeves is most sensitive "
        "to the direction and pace of rate changes from here."
    )


# ── data loaders ──────────────────────────────────────────────────────────────

@st.cache_data(ttl=86400, show_spinner=False)
def _load_cape_series() -> pd.Series:
    return shiller.get_cape_series()


@st.cache_data(ttl=86400, show_spinner=False)
def _load_cape_reading() -> "shiller.CapeReading":
    """The latest reading's month, date and source (#478 I06), cached as long as the
    series it belongs to."""
    return shiller.latest_reading()


@st.cache_data(ttl=86400, show_spinner=False)
def _load_trailing_pe() -> pd.DataFrame:
    from src.trailing_pe import get_trailing_pe
    return get_trailing_pe()


@st.cache_data(ttl=3600, show_spinner=False)
def _load_fred(series_id: str, start_date: str, _deadline: float) -> pd.Series:
    # _deadline is left out of the cache key (the leading underscore). Only today's rows
    # are cached: a stored copy served at the deadline arrives as an exception.
    return macro.get_series_for_page(series_id, start_date, _deadline)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_price_series(ticker: str, start_date: str) -> pd.Series:
    df = get_prices(ticker, start_date, TODAY)
    return df["adj_close"].ffill()


@st.cache_data(ttl=3600, show_spinner=False)
def _load_sector_prices(start_date: str) -> dict:
    """Adjusted-close series for the 11 SPDR Select Sector ETFs, keyed by ticker."""
    out = {}
    for ticker in SECTOR_ETFS:
        try:
            df = get_prices(ticker, start_date, TODAY)
        except Exception:
            continue
        if df is None or df.empty:
            continue
        s = df["adj_close"].ffill()
        s.index = pd.to_datetime(s.index)   # get_prices yields a date-object index
        out[ticker] = s.sort_index()
    return out


@st.cache_data(ttl=86400, show_spinner=False)
def _load_size_factor_frame() -> pd.DataFrame:
    return factor_regime.build_size_factor_frame(end=TODAY)


@st.cache_data(ttl=86400, show_spinner=False)
def _load_style_factor_frame() -> pd.DataFrame:
    return factor_regime.build_style_factor_frame(end=TODAY)


@st.cache_data(ttl=86400, show_spinner=False)
def _load_value_spread_series() -> pd.Series:
    return factor_valuation.build_value_spread_series()


# The panels the table at the top lists, by the section each sits in.
_GLANCE = {
    "Growth": ("Real GDP growth", "Unemployment rate", "CFNAI diffusion index"),
    "Inflation & Real Rates": ("Headline PCE, 12-month", "Core PCE, 12-month",
                               "Core CPI, 12-month", "10-year breakeven inflation",
                               "10-year real yield (TIPS)"),
    "Monetary Policy & Rate Volatility": ("10-year less 2-year yield", "Fed funds rate",
                                          "10-year rate volatility"),
    "Credit": ("Investment-grade spread", "High-yield spread", "CCC spread"),
    "Financial Conditions": ("Chicago Fed NFCI",),
    "Valuation": ("Shiller CAPE", "Trailing P/E", "Excess CAPE yield"),
    "Cross-Asset Performance": ("US less international, 12-month", "Broad dollar index"),
    "Factor Regime": ("Small less large, 12-month (SMB)", "Value less growth, 12-month (HML)",
                      "Value spread (book-to-market)"),
}


# ── page ──────────────────────────────────────────────────────────────────────

col = st.container()
with col:

    st.title("Macro Dashboard")
    st.caption(
        "Macro indicators across growth, inflation, monetary policy, credit, valuation, "
        "and cross-asset performance. They are reference data; positions follow the SAA."
    )
    st.caption(as_of_banner())

    # The refresh button is the personal book's: the demo gives its column to the text.
    hdr_l, hdr_r = (st.container(), None) if IS_DEMO else st.columns([3, 1])
    def _header_note(credit_since: "str | None") -> str:
        credit = (f"Credit percentiles use the history FRED provides, which begins "
                  f"{credit_since}." if credit_since else
                  "Credit percentiles use the history FRED provides, stated on each credit panel.")
        return (
            f"Last updated: {_when(datetime.now().astimezone())}. "
            f"Data: FRED; CAPE and trailing P/E are from {shiller.CREDIT}. "
            "Percentile basis varies by panel and is labeled on each. The "
            "macro-indicator percentiles (growth, inflation, rates, the dollar) are measured "
            "against the window its selector picks, and the valuation, factor-regime, value-spread "
            f"and financial-conditions percentiles against full history. {credit}"
        )

    with hdr_l:
        # A slot: credit's start is known only once the series load below (audit item 5).
        _hdr_note = st.empty()
        _hdr_note.caption(_header_note(None))
    if not IS_DEMO and hdr_r.button(
            "Force refresh", type="secondary",
            help="Bypass the cache and re-fetch macro data from FRED. "
                 "CAPE and trailing P/E are committed inputs that only "
                 "tools/refresh_market_data.py refreshes."):
        macro.clear_macro_cache()
        st.cache_data.clear()
        st.rerun()

    jump_links("At a Glance", "Growth", "Inflation & Real Rates",
               "Monetary Policy & Rate Volatility", "Credit", "Financial Conditions",
               "Valuation", "Cross-Asset Performance", "Sector Leadership", "Factor Regime")

    st.divider()

    # ── helpers defined inside col ────────────────────────────────────────────

    # Series shown from a stored copy because today's row did not arrive within the
    # page's wait, with the date each copy was fetched (audit item 15f).
    _stored_on: "dict[str, str]" = {}

    def _try_fred(series_id: str, start_date: str):
        try:
            return _load_fred(series_id, start_date, _fred_deadline), None
        except macro.FREDStillFetching as exc:
            if exc.stored is not None:
                _stored_on[series_id] = exc.stored_on
                return exc.stored, None
            return None, exc
        except Exception as exc:
            return None, exc

    def _try_rec(usrec, usrec_err):
        # From the USREC series loaded above, within the page's wait. Fetching it a
        # second time here would not be.
        if usrec is None:
            return None, usrec_err
        try:
            return macro.recession_periods(usrec, "1945-01-01", TODAY), None
        except Exception as exc:
            return None, exc

    def _long_date(iso: str) -> str:
        d = date.fromisoformat(iso)
        return f"{d:%B} {d.day}, {d.year}"

    def _panel_error(panel_title: str, exc: Exception, retry_key: str) -> None:
        with st.container(border=True):
            st.markdown(f"**{panel_title}**: data temporarily unavailable")
            st.caption(f"{type(exc).__name__}: {exc}")
            # On the demo's fetch timer the caption says when FRED is retried, and
            # nothing on a page fetches before then, so a Retry button would do nothing.
            if not isinstance(exc, macro.FREDRetryWait) and st.button("Retry", key=retry_key):
                _load_fred.clear()
                st.rerun()

    # ── Load all FRED data upfront ────────────────────────────────────────────

    with st.spinner("Loading FRED data…"):
        # One wait for the whole page: past it, what has not arrived renders from the
        # stored copies and the background fetch carries on.
        _fred_deadline = time.monotonic() + macro.PAGE_WAIT_SECONDS
        usrec,       _usrec_err  = _try_fred("USREC",             "1945-01-01")
        rec_periods, _rec_err    = _try_rec(usrec, _usrec_err)
        t10y2y,      _t10y2y_err = _try_fred("T10Y2Y",           "1976-06-01")
        dff,         _dff_err    = _try_fred("DFF",               "1954-07-01")
        hy_oas,      _hy_oas_err = _try_fred("BAMLH0A0HYM2",     "1996-12-31")
        ig_oas,      _ig_oas_err = _try_fred("BAMLC0A0CM",       "1996-01-01")
        ccc_oas,     _ccc_oas_err = _try_fred("BAMLH0A3HYC",     "1996-01-01")
        dgs10,       _dgs10_err  = _try_fred("DGS10",             "1990-01-01")
        dgs3mo,      _dgs3mo_err = _try_fred("DGS3MO",            "1990-01-01")
        dgs2,        _dgs2_err   = _try_fred("DGS2",              "1990-01-01")
        dgs1,        _dgs1_err   = _try_fred("DGS1",              "1990-01-01")
        dgs5,        _dgs5_err   = _try_fred("DGS5",              "1990-01-01")
        dgs7,        _dgs7_err   = _try_fred("DGS7",              "1990-01-01")
        dgs20,       _dgs20_err  = _try_fred("DGS20",             "1990-01-01")
        dgs30,       _dgs30_err  = _try_fred("DGS30",             "1990-01-01")
        t10yie,      _t10yie_err = _try_fred("T10YIE",            "2003-01-01")
        dfii10,      _dfii10_err = _try_fred("DFII10",            "2003-01-01")
        unrate,      _unrate_err = _try_fred("UNRATE",            "1948-01-01")
        gdp_gr,      _gdp_err    = _try_fred("A191RL1Q225SBEA",   "1947-01-01")
        pce,         _pce_err    = _try_fred("PCEPI",             "1959-01-01")
        core_pce,    _cpce_err   = _try_fred("PCEPILFE",          "1959-01-01")
        core_cpi,    _cpi_err    = _try_fred("CPILFESL",          "1957-01-01")
        cfnai_diff,  _cfnai_err  = _try_fred("CFNAIDIFF",         "1967-01-01")
        dtwexbgs,    _dtwex_err  = _try_fred("DTWEXBGS",          "2006-01-01")
        nfci,        _nfci_err   = _try_fred("NFCI",              "1971-01-01")

    if _stored_on:
        st.info(
            f"Today's FRED data did not arrive within {macro.PAGE_WAIT_SECONDS:.0f} seconds, "
            f"so {len(_stored_on)} of {len(macro.MACRO_PAGE_SERIES)} series are shown as "
            "stored, with the date each was fetched: "
            + ", ".join(f"{sid} ({_long_date(on)})" for sid, on in _stored_on.items())
            + ". The fetch continues in the background; reload the page to read it."
        )

    # Credit covers only what FRED publishes for the ICE BofA series (from Sep 2023 when
    # this was written), not the full history the header used to claim.
    _credit_starts = [s.dropna().index[0] for s in (hy_oas, ig_oas, ccc_oas)
                      if s is not None and not s.dropna().empty]
    if _credit_starts:
        _hdr_note.caption(_header_note(min(_credit_starts).strftime("%B %Y")))

    # ── Compute rate volatility from DGS10 (VXTLT not in the price cache) ──
    rate_vol_21 = None
    if dgs10 is not None:
        _dgs10_ch  = dgs10.dropna().diff().dropna()
        rate_vol_21 = (_dgs10_ch.rolling(21).std() * (252 ** 0.5)).dropna()

    # ── Pre-compute cross-panel reference values ──────────────────────────────
    cpi_yoy = (macro.twelve_month_change(core_cpi) if core_cpi is not None
               else pd.Series(dtype=float))
    _shared_cpi_pct = float(cpi_yoy.iloc[-1]) if not cpi_yoy.empty else None

    _shared_t10yie_pct = None
    if t10yie is not None and not t10yie.dropna().empty:
        _shared_t10yie_pct = float(t10yie.dropna().iloc[-1])

    _shared_hy_bps = None
    if hy_oas is not None and not hy_oas.dropna().empty:
        _shared_hy_bps = float(hy_oas.dropna().iloc[-1]) * 100

    # ═══════════════════════════════════════════════════════════════════════════
    # 1. REGIME CLASSIFIER
    # ═══════════════════════════════════════════════════════════════════════════

    _REGIME_COLORS = {
        "Recession":   ("#7B2D2D", "#FDE8E8"),
        "Early-cycle": ("#1A5C2E", "#E8F5EC"),
        "Mid-cycle":   ("#1A3A5C", "#E8EFF7"),
        "Late-cycle":  ("#7B5C00", "#FDF5E0"),
    }
    # What each regime has meant historically. The verdict's REASONS come first, from
    # macro.regime_explanation: the signals that fired, with their values against the
    # classifier's thresholds. These used to restate the rule as a fact ("the yield curve
    # is inverted or labor markets are historically tight") beside a +0.31% curve.
    _REGIME_PROSE = {
        "Recession":   (
            "Quality equities and intermediate duration have historically held up best. "
            "Avoid adding cyclical risk; focus on rebalancing into weakness."
        ),
        "Early-cycle": (
            "Historically the strongest phase for small-cap and value factor returns. "
            f"The SAA's {_sized('US Small Cap', 'small-cap')} and "
            f"{_sized('US Large Value', 'value')} sleeves are positioned for this environment."
        ),
        "Mid-cycle":   (
            "The regime indicators on this page are context; positions follow the SAA, which is "
            "not adjusted in response to regime classification."
        ),
        "Late-cycle":  (
            "Quality and inflation-linked assets (TIPS, Real Assets) have historically held up "
            "better in this phase. Duration should be watched carefully."
        ),
    }

    _cur_usrec  = float(usrec.dropna().iloc[-1])  if usrec  is not None and not usrec.empty  else None
    _cur_t10y2y = float(t10y2y.dropna().iloc[-1]) if t10y2y is not None and not t10y2y.empty else None
    _cur_unrate = float(unrate.dropna().iloc[-1]) if unrate is not None and not unrate.empty else None

    _verdict = macro.classify_regime(_cur_usrec, _cur_t10y2y, _cur_unrate)

    # SIGNAL NAMES as the reader knows them, for the coverage line below.
    _SIG_DISPLAY = {"usrec": "USREC", "t10y2y": "T10Y2Y", "unrate": "UNRATE"}

    def _coverage_line(v) -> str:
        n = len(v.present)
        if not v.missing:
            return f"Classified from all {n} signals."
        miss = ", ".join(_SIG_DISPLAY[m] for m in v.missing)
        return f"Classified from {n} of 3 signals ({miss} unavailable)."

    with st.container(border=True):
        if _verdict.label is None:
            # NO VERDICT. Before this change the classifier's Mid-cycle default meant an
            # empty argument list produced a confident badge; with the macro cache empty
            # and no network the page rendered "Current Regime: Mid-cycle" in full colour.
            _miss = ", ".join(_SIG_DISPLAY[m] for m in _verdict.missing)
            st.markdown(
                "<div style='background:#F2F2F2;border-left:5px solid #6B6B6B;"
                "padding:12px 16px;border-radius:4px;margin-bottom:8px'>"
                "<span style='font-size:1.4rem;font-weight:700;color:#6B6B6B'>"
                "Current Regime: no verdict</span></div>",
                unsafe_allow_html=True,
            )
            st.caption(
                f"Signals available: only {len(_verdict.present)} of 3 ({_miss} "
                "unavailable). The classifier declines rather than defaulting: Mid-cycle is "
                "its default branch, so a verdict here would rest on the absence of data "
                "rather than on data. The individual signals below show what is known."
            )
        else:
            _r_fg, _r_bg = _REGIME_COLORS[_verdict.label]
            st.markdown(
                f"<div style='background:{_r_bg};border-left:5px solid {_r_fg};"
                f"padding:12px 16px;border-radius:4px;margin-bottom:8px'>"
                f"<span style='font-size:1.4rem;font-weight:700;color:{_r_fg}'>"
                f"Current Regime: {_verdict.label}</span></div>",
                unsafe_allow_html=True,
            )
            st.caption(macro.regime_explanation(_verdict.label, _cur_t10y2y, _cur_unrate)
                       + " " + _REGIME_PROSE[_verdict.label])
            st.caption(_coverage_line(_verdict))

        # WHY HERE. _rec_err and _usrec_err were captured at the load site and never
        # referenced again — the only two of the fifteen FRED error variables with no
        # consumer. So a USREC outage removed the recession shading from 16 charts and
        # blanked the metric below with no stated reason anywhere on the page. The other
        # thirteen series route their exception through _panel_error; these now do too.
        if _usrec_err is not None:
            _panel_error("NBER Recession Indicator (USREC)", _usrec_err, "retry_usrec")
        if _rec_err is not None:
            _panel_error("Recession shading (USREC periods)", _rec_err, "retry_rec")

        sig_l, sig_m, sig_r = st.columns(3)
        with sig_l:
            # THREE states, not two. `(_cur_usrec or 0) >= 0.5` mapped an ABSENT
            # indicator to 0 and rendered "None" — a definitive negative claim (no
            # recession) manufactured from missing data. Its two neighbours in this same
            # st.columns(3) already rendered "—" for absence; USREC was the odd one out.
            st.metric("NBER Recession (USREC)",
                      "—" if _cur_usrec is None
                      else ("Active" if _cur_usrec >= 0.5 else "No recession"),
                      help="1 = NBER-declared recession; 0 = expansion; — = unavailable")
        with sig_m:
            st.metric("Yield Curve (10Y–2Y)",
                      f"{_cur_t10y2y:+.2f}%" if _cur_t10y2y is not None else "—",
                      help=f"Negative = inverted; < {macro.REGIME_CURVE_TRIGGER:+.2f}% "
                           "triggers Late-cycle")
        with sig_r:
            st.metric("Unemployment Rate",
                      f"{_cur_unrate:.1f}%" if _cur_unrate is not None else "—",
                      help=f"> {macro.REGIME_UNRATE_EARLY:.1f}% = Early-cycle; "
                           f"< {macro.REGIME_UNRATE_TIGHT:.1f}% = Late-cycle trigger")

        with st.expander("How regimes transition", expanded=False):
            st.caption(
                # The classifier's three inputs, named (#606): credit spreads moved through
                # each transition here, and the classifier reads none.
                "Cycle regimes shift gradually as the classifier's three inputs evolve: the NBER "
                "recession indicator (USREC), the 10Y−2Y Treasury spread (T10Y2Y) and the "
                "unemployment rate (UNRATE). Mid-cycle becomes late-cycle as the yield curve "
                "flattens or inverts (Fed tightening to slow growth) and unemployment troughs and "
                "begins rising from cycle lows. Late-cycle becomes recession when NBER officially "
                "declares it (with a 6–18 month lag) and unemployment rises sharply. Recession "
                "becomes early-cycle as the curve re-steepens (Fed easing) and unemployment peaks "
                "and begins falling. The classifier itself "
                "reads levels: each month's label comes from where the three variables stand "
                "against fixed thresholds, so it changes only once a threshold is crossed and "
                "does not predict turning points."
            )

        try:
            if usrec is not None and t10y2y is not None and unrate is not None:
                _bt_usrec  = usrec.resample("MS").last().ffill()
                _bt_curve  = t10y2y.resample("MS").last().ffill()
                _bt_ur     = unrate.resample("MS").last().ffill()
                _bt_common = _bt_usrec.index \
                    .intersection(_bt_curve.index) \
                    .intersection(_bt_ur.index)
                _bt_common = _bt_common[_bt_common >= "1976-06-01"]

                _regime_map = {"Recession": 0, "Early-cycle": 1, "Mid-cycle": 2, "Late-cycle": 3}
                _regime_num = [
                    # All three signals present by construction (intersected index,
                    # ffilled), so the sufficiency floor never fires here and .label is
                    # never None. A None would KeyError loudly rather than plot a wrong
                    # regime, which is the right failure for a backtest.
                    _regime_map[macro.classify_regime(
                        float(_bt_usrec.loc[d]),
                        float(_bt_curve.loc[d]),
                        float(_bt_ur.loc[d]),
                    ).label]
                    for d in _bt_common
                ]
                _bt_series = pd.Series(_regime_num, index=_bt_common)

                # The backtest's first month, read from the series it runs on (#535).
                _bt_since = f" (since {_bt_common[0].year})" if len(_bt_common) else ""
                with st.expander(f"Historical regime backtest{_bt_since}", expanded=False):
                    fig_bt = go.Figure()
                    for _num, _lbl in [(0, "Recession"), (1, "Early-cycle"),
                                       (2, "Mid-cycle"), (3, "Late-cycle")]:
                        _mask = _bt_series == _num
                        if not _mask.any():
                            continue
                        _dates = _bt_series[_mask].index
                        fig_bt.add_trace(go.Scatter(
                            x=_dates, y=[_num] * len(_dates),
                            mode="markers",
                            marker=dict(color=_REGIME_COLORS[_lbl][0], size=5, symbol="square"),
                            name=_lbl,
                        ))
                    fig_bt.update_layout(
                        height=200,
                        margin=dict(l=0, r=0, t=16, b=0),
                        paper_bgcolor="white",
                        plot_bgcolor="#FAFAFA",
                        yaxis=dict(
                            tickvals=[0, 1, 2, 3],
                            ticktext=["Recession", "Early-cycle", "Mid-cycle", "Late-cycle"],
                            showgrid=True, gridcolor="#EBEBEB",
                        ),
                        xaxis=dict(showgrid=True, gridcolor="#EBEBEB"),
                        showlegend=False,
                    )
                    st.plotly_chart(fig_bt, width="stretch")
                    st.caption(
                        "Regime labels are applied retroactively using USREC, T10Y2Y, and UNRATE. "
                        "USREC is declared by NBER and can lag real recession starts by 6–18 months. "
                        "This backtest uses hindsight-available data, so it is not a real-time signal."
                    )
        except Exception:
            logging.exception("the historical regime backtest failed")
            st.caption("The historical regime backtest could not be computed.")

        with st.expander("Methodology", expanded=False):
            # The cuts as the classifier's rules, read from its constants (#606). Each
            # carried a grade: "(labor still healing, curve not inverted)", false of a
            # curve between the trigger and zero, and "(inverted curve or historically
            # tight labor)", graded on no window.
            st.caption(
                "The regime classifier maps three FRED variables to one of four labels (Recession, "
                "Late-cycle, Mid-cycle, or Early-cycle): USREC (NBER recession indicator), T10Y2Y "
                "(10Y minus 2Y Treasury spread), and UNRATE (unemployment rate). Rules are applied in "
                f"priority order: (1) Recession when USREC = 1; (2) Early-cycle when UNRATE > "
                f"{macro.REGIME_UNRATE_EARLY:.1f}% and T10Y2Y > {macro.REGIME_CURVE_TRIGGER:.2f}; "
                f"(3) Late-cycle when T10Y2Y < {macro.REGIME_CURVE_TRIGGER:.2f} or UNRATE < "
                f"{macro.REGIME_UNRATE_TIGHT:.1f}%; "
                "(4) Mid-cycle as the default. The full rules and threshold rationale are in "
                "[docs/regime_classifier.md](https://github.com/MattOrefice/investment-tracker/"
                "blob/main/docs/regime_classifier.md). This is a rules-based heuristic, not a forecast or "
                "trading signal. USREC is declared retroactively by the NBER and may lag actual "
                "recession onset by 6–18 months."
            )

    # ── At a glance: every panel's reading in one table ───────────────────────
    # Drawn here with its rows waiting, so nothing below moves when they fill, and
    # filled at the end of the page from what the panels printed.
    st.markdown("### At a Glance")
    _glance = {name: {"Indicator": name, "Latest": "…", "Percentile": "…",
                      "Ranked within": "…", "As of": "…", "Section": section}
               for section, names in _GLANCE.items() for name in names}
    _glance_slot = st.empty()

    def _draw_glance() -> None:
        _table = pd.DataFrame(list(_glance.values()))
        _glance_slot.dataframe(_table, hide_index=True, width="stretch", height="content",
                               column_config=figures_right(_table))

    def _reading(name: str, latest: str, pct: "float | None", within: str, on,
                 daily: bool = False) -> None:
        """A panel's row: what it printed, the percentile it printed and that
        percentile's basis, and the date of the observation."""
        _glance[name].update({
            "Latest": latest,
            "Percentile": _ordinal(pct) if pct is not None else "—",
            "Ranked within": within.removeprefix("the ") if pct is not None else "—",
            "As of": (f"{on:%b} {on.day}, {on.year}" if daily else
                      f"Q{(on.month - 1) // 3 + 1} {on.year}" if name == "Real GDP growth"
                      else f"{on:%b %Y}"),
        })

    _draw_glance()
    st.caption(
        "The latest reading on each panel below. The higher its percentile, the higher it "
        "stands among the readings of the span beside it; a panel's window selector changes "
        "its row. On the charts, gray shading marks NBER-dated recessions."
    )

    st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 2. GROWTH
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Growth")

    with st.container(key="endow-grid-macro-growth"):
        # ── Real GDP ─────────────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-gdp"):
            st.markdown("#### Real GDP Growth (QoQ Annualized)")
            if gdp_gr is not None:

                gdp_clean   = gdp_gr.dropna()
                current_gdp = float(gdp_clean.iloc[-1])
                # FRED dates a quarterly observation by the quarter's first day: 2026-04-01 is
                # Q2 2026, not "Apr 2026" (audit item 5).
                _gdp_q      = gdp_clean.index[-1]
                gdp_as_of   = f"Q{(_gdp_q.month - 1) // 3 + 1} {_gdp_q.year}"

                _left, _right = st.columns(2)
                gdp_window = _left.radio(
                    "Window", ["10Y", "20Y", "Max"],
                    index=1, key="gdp_window", horizontal=True,
                )
                gdp_yaxis = _right.radio(
                    "Y-axis", ["Full series", "Excl. 2020 outliers"],
                    index=1, key="gdp_yaxis", horizontal=True,
                )
                gdp_start    = _window_start(gdp_window)
                _gdp_pct = _window_pctile(gdp_clean, current_gdp, gdp_start)
                gdp_pctile_w = _gdp_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                gdp_scope = (f"the {gdp_window} window" if not _gdp_pct.fell_back
                              else "the full series")
                _pctile_scope_note(_gdp_pct, gdp_window, gdp_clean)
                gdp_data     = gdp_clean.loc[gdp_start:]
                _gdp_base = gdp_data[gdp_data.index.year != 2020] if gdp_yaxis == "Excl. 2020 outliers" else gdp_data
                fig_gdp = go.Figure()
                _add_recession_shading(fig_gdp, rec_periods or [], gdp_start)
                fig_gdp.add_trace(go.Bar(
                    x=gdp_data.index, y=gdp_data.values,
                    name="Real GDP QoQ ann. (%)",
                    marker_color=[_C["primary"] if v >= 0 else "#C0392B" for v in gdp_data.values],
                ))
                fig_gdp.add_hline(
                    y=0, line_color=_C["ref"], line_width=1, line_dash="dash",
                )
                _apply_style(fig_gdp)
                fig_gdp.update_yaxes(title_text="Growth (%)")
                _yr = _tight_yrange(_gdp_base, [current_gdp, 0.0])
                if _yr:
                    fig_gdp.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_gdp), width='stretch')
                st.metric("Real GDP Growth (QoQ ann.)", f"{current_gdp:.1f}%")
                _reading("Real GDP growth", f"{current_gdp:.1f}%", gdp_pctile_w, gdp_scope,
                         gdp_clean.index[-1])
                st.caption(
                    f"As of {gdp_as_of} (quarterly release, 1-2 quarter lag) · "
                    f"{_ordinal(gdp_pctile_w)} percentile of {gdp_scope}"
                )

                st.caption(
                    interpret_gdp_growth(current_gdp) + " "
                    "FRED A191RL1Q225SBEA: real GDP percent change from preceding period, "
                    "seasonally adjusted annual rate."
                )
                st.divider()
            else:
                _panel_error("Real GDP Growth", _gdp_err, "retry_gdp")
                st.divider()

        # ── Unemployment Rate (moved from Labor section) ──────────────────────────

        with st.container(key="endow-panel-macro-unemployment"):
            st.markdown("#### Unemployment Rate (UNRATE)")
            if unrate is not None:

                ur_clean      = unrate.dropna()
                current_ur    = float(ur_clean.iloc[-1])
                ur_1y_data    = ur_clean[ur_clean.index <= ONE_YR_AGO]
                ur_1y_ago     = float(ur_1y_data.iloc[-1]) if not ur_1y_data.empty else current_ur
                ur_chg        = (current_ur - ur_1y_ago) * 100

                _left, _right = st.columns(2)
                ur_window = _left.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="ur_window", horizontal=True,
                )
                ur_yaxis = _right.radio(
                    "Y-axis", ["Full series", "Excl. 2020 spike"],
                    index=0, key="ur_yaxis", horizontal=True,
                )
                ur_start    = _window_start(ur_window)
                _ur_pct = _window_pctile(ur_clean, current_ur, ur_start)
                ur_pctile_w = _ur_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                ur_scope = (f"the {ur_window} window" if not _ur_pct.fell_back
                              else "the full series")
                ur_scope_short = (ur_window if not _ur_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_ur_pct, ur_window, ur_clean)
                ur_data     = ur_clean.loc[ur_start:]
                fig_ur = go.Figure()
                _add_recession_shading(fig_ur, rec_periods or [], ur_start)
                fig_ur.add_trace(go.Scatter(
                    x=ur_data.index, y=ur_data.values,
                    mode="lines", name="Unemployment (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_current_annotation(
                    fig_ur, current_ur,
                    f"Current {current_ur:.1f}% ({_ordinal(ur_pctile_w)} pct, {ur_scope_short})",
                )
                _apply_style(fig_ur)
                fig_ur.update_yaxes(title_text="Rate (%)")
                _ur_base = ur_data[ur_data.index.year != 2020] if ur_yaxis == "Excl. 2020 spike" else ur_data
                _yr = _tight_yrange(_ur_base, [current_ur])
                if _yr:
                    _yr[0] = max(0.0, _yr[0])
                    fig_ur.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_ur), width='stretch')
                st.metric("Unemployment Rate", f"{current_ur:.1f}%")
                _reading("Unemployment rate", f"{current_ur:.1f}%", ur_pctile_w, ur_scope,
                         ur_clean.index[-1])
                st.caption(
                    f"{format_ur_delta(ur_chg)} · "
                    f"{_ordinal(ur_pctile_w)} percentile of {ur_scope}"
                )

                # Cycle language on the REGIME CLASSIFIER's thresholds, so this panel and the
                # verdict above cannot disagree (audit item 5): it called 4.1% "mid-cycle" by its
                # window percentile while the classifier read the same 4.1% as tight. The
                # percentile stays, as where the reading sits in its window, not as a phase.
                if current_ur < macro.REGIME_UNRATE_TIGHT:
                    _ur_rule = (f"below the regime classifier's {macro.REGIME_UNRATE_TIGHT:.1f}% "
                                "tight-labor threshold, a late-cycle signal")
                elif current_ur > macro.REGIME_UNRATE_EARLY:
                    _ur_rule = (f"above the classifier's {macro.REGIME_UNRATE_EARLY:.1f}% early-cycle "
                                "threshold, consistent with recessionary or early-recovery conditions")
                else:
                    _ur_rule = (f"between the classifier's {macro.REGIME_UNRATE_TIGHT:.1f}% and "
                                f"{macro.REGIME_UNRATE_EARLY:.1f}% thresholds, neither tight nor slack "
                                "by its rule")
                _ur_interp = (
                    f"Unemployment at {current_ur:.1f}% is in the {_ordinal(ur_pctile_w)} percentile "
                    f"of {ur_scope}, {_ur_rule}."
                )
                st.caption(
                    _ur_interp + " "
                    "Rising unemployment from a cyclical low is a key recession coincident indicator."
                )
                st.divider()
            else:
                _panel_error("Unemployment Rate", _unrate_err, "retry_ur")
                st.divider()

        # ── Manufacturing Activity — CFNAIDIFF (ISM PMI proxy) ────────────────────

        with st.container(key="endow-panel-macro-manufacturing"):
            st.markdown("#### Manufacturing Activity (CFNAIDIFF, ISM PMI Proxy)")
            if cfnai_diff is not None:

                cfnai_clean   = cfnai_diff.dropna()
                current_cfnai = float(cfnai_clean.iloc[-1])
                cfnai_as_of   = cfnai_clean.index[-1].strftime("%b %Y")
                sign_cfnai    = "+" if current_cfnai >= 0 else ""

                cfnai_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="cfnai_window", horizontal=True,
                )
                cfnai_start    = _window_start(cfnai_window)
                _cfnai_pct = _window_pctile(cfnai_clean, current_cfnai, cfnai_start)
                cfnai_pctile_w = _cfnai_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                cfnai_scope = (f"the {cfnai_window} window" if not _cfnai_pct.fell_back
                              else "the full series")
                cfnai_scope_short = (cfnai_window if not _cfnai_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_cfnai_pct, cfnai_window, cfnai_clean)
                cfnai_data     = cfnai_clean.loc[cfnai_start:]

                fig_cfnai = go.Figure()
                _add_recession_shading(fig_cfnai, rec_periods or [], cfnai_start)
                fig_cfnai.add_trace(go.Bar(
                    x=cfnai_data.index, y=cfnai_data.values,
                    name="CFNAIDIFF",
                    marker_color=[_C["primary"] if v >= 0 else "#C0392B" for v in cfnai_data.values],
                ))
                fig_cfnai.add_hline(
                    y=0, line_color=_C["ref"], line_width=1, line_dash="dash",
                )
                _add_current_annotation(
                    fig_cfnai, current_cfnai,
                    f"Current {sign_cfnai}{current_cfnai:.2f} ({_ordinal(cfnai_pctile_w)} pct, {cfnai_scope_short})",
                )
                _apply_style(fig_cfnai)
                fig_cfnai.update_yaxes(title_text="Diffusion Index")
                _yr = _tight_yrange(cfnai_data, [current_cfnai, 0.0])
                if _yr:
                    fig_cfnai.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_cfnai), width='stretch')
                st.metric("CFNAIDIFF (PMI Proxy)", f"{sign_cfnai}{current_cfnai:.2f}")
                _reading("CFNAI diffusion index", f"{sign_cfnai}{current_cfnai:.2f}",
                         cfnai_pctile_w, cfnai_scope, cfnai_diff.dropna().index[-1])
                st.caption(
                    f"As of {cfnai_as_of} (monthly, ~1-month lag) · "
                    f"{_ordinal(cfnai_pctile_w)} percentile of {cfnai_scope}"
                )

                st.caption(
                    "CFNAIDIFF (ISM PMI proxy; NAPM series unavailable on FRED) measures the breadth of "
                    "economic indicators above vs. below trend. Zero is the neutral line; positive is expansionary. "
                    + macro.cfnai_sentence(current_cfnai)
                    + " FRED CFNAIDIFF."
                )
                st.divider()
            else:
                _panel_error("Manufacturing Activity (CFNAIDIFF)", _cfnai_err, "retry_cfnai")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 3. INFLATION & REAL RATES
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Inflation & Real Rates")

    with st.container(key="endow-grid-macro-inflation"):
        # ── PCE, headline and core ───────────────────────────────────────────────

        with st.container(key="endow-panel-macro-pce"):
            st.markdown("#### PCE Inflation, Headline and Core: Year-over-Year")
            _pce_all, _cpce_all = (macro.twelve_month_change(s) if s is not None
                                   else pd.Series(dtype=float) for s in (pce, core_pce))
            # One month for both: the last that both have. They are published together, so this
            # only matters when FRED has taken in one and not yet the other.
            _both = _pce_all.index.intersection(_cpce_all.index)
            if len(_both):

                pce_month    = _both[-1]
                pce_yoy      = _pce_all.loc[:pce_month]
                cpce_yoy     = _cpce_all.loc[:pce_month]
                current_pce  = float(pce_yoy.iloc[-1])
                current_cpce = float(cpce_yoy.iloc[-1])

                pce_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="pce_window", horizontal=True,
                )
                pce_start    = _window_start(pce_window)
                _pce_pct     = _window_pctile(pce_yoy, current_pce, pce_start)
                _cpce_pct    = _window_pctile(cpce_yoy, current_cpce, pce_start)
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                pce_scope = (f"the {pce_window} window" if not _cpce_pct.fell_back
                             else "the full series")
                pce_scope_short = (pce_window if not _cpce_pct.fell_back
                                   else "full series")
                _pctile_scope_note(_cpce_pct, pce_window, cpce_yoy)

                fig_pce = go.Figure()
                _add_recession_shading(fig_pce, rec_periods or [], pce_start)
                for _yoy, _name, _color in ((pce_yoy, "Headline PCE", _C["second"]),
                                            (cpce_yoy, "Core PCE", _C["primary"])):
                    _shown = _yoy.loc[pce_start:]
                    fig_pce.add_trace(go.Scatter(
                        x=_shown.index, y=_shown.values, mode="lines", name=_name,
                        line=dict(color=_color, width=2),
                    ))
                _add_reference_line(fig_pce, 2.0, macro.PCE_TARGET_LINE, away_from=current_cpce)
                _add_current_annotation(
                    fig_pce, current_cpce,
                    f"Current core {current_cpce:.1f}% ({_ordinal(_cpce_pct.value)} pct, "
                    f"{pce_scope_short})",
                    clear_of=2.0,
                )
                _apply_style(fig_pce)
                fig_pce.update_layout(
                    showlegend=True,
                    legend=dict(orientation="h", yanchor="bottom", y=1.02,
                                xanchor="left", x=0),
                )
                fig_pce.update_yaxes(title_text="YoY Change (%)")
                _yr = _tight_yrange(pd.concat([pce_yoy.loc[pce_start:], cpce_yoy.loc[pce_start:]]),
                                    [current_pce, current_cpce, 2.0])
                if _yr:
                    fig_pce.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_pce), width='stretch')
                _pc1, _pc2 = st.columns(2)
                _pc1.metric("Headline PCE YoY", f"{current_pce:.1f}%")
                _pc2.metric("Core PCE YoY", f"{current_cpce:.1f}%")
                _reading("Headline PCE, 12-month", f"{current_pce:.1f}%", _pce_pct.value, pce_scope,
                         pce_month)
                _reading("Core PCE, 12-month", f"{current_cpce:.1f}%", _cpce_pct.value, pce_scope,
                         pce_month)
                st.caption(
                    f"As of {pce_month:%b %Y} · headline: {_ordinal(_pce_pct.value)} percentile, core: "
                    f"{_ordinal(_cpce_pct.value)} percentile of {pce_scope}"
                )

                def _at(yoy: pd.Series, month: pd.Timestamp) -> "float | None":
                    return float(yoy[month]) if month in yoy.index else None

                st.caption(
                    macro.interpret_pce(
                        current_pce, current_cpce,
                        core_before=_at(cpce_yoy, pce_month - pd.DateOffset(months=3)),
                        core_cpi=_at(cpi_yoy, pce_month))
                    + " FRED PCEPI and PCEPILFE: chain-type price indexes of personal consumption "
                    "expenditures, in full and less food and energy, 12-month percent change."
                )
                st.divider()
            else:
                _panel_error("PCE Inflation", _pce_err or _cpce_err or ValueError(
                    "no month has a level a year before it"), "retry_pce")
                st.divider()

        # ── Core CPI ─────────────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-core-cpi"):
            st.markdown("#### Core CPI (ex Food & Energy): Year-over-Year")
            if not cpi_yoy.empty:

                current_cpi  = float(cpi_yoy.iloc[-1])
                cpi_as_of    = cpi_yoy.index[-1].strftime("%b %Y")

                cpi_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="cpi_window", horizontal=True,
                )
                cpi_start    = _window_start(cpi_window)
                _cpi_pct = _window_pctile(cpi_yoy, current_cpi, cpi_start)
                cpi_pctile_w = _cpi_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                cpi_scope = (f"the {cpi_window} window" if not _cpi_pct.fell_back
                              else "the full series")
                cpi_scope_short = (cpi_window if not _cpi_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_cpi_pct, cpi_window, cpi_yoy)
                cpi_data     = cpi_yoy.loc[cpi_start:]
                fig_cpi = go.Figure()
                _add_recession_shading(fig_cpi, rec_periods or [], cpi_start)
                fig_cpi.add_trace(go.Scatter(
                    x=cpi_data.index, y=cpi_data.values,
                    mode="lines", name="Core CPI YoY (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_cpi, 2.0, macro.INFLATION_TARGET_LINE, away_from=current_cpi)
                _add_current_annotation(
                    fig_cpi, current_cpi,
                    f"Current {current_cpi:.1f}% ({_ordinal(cpi_pctile_w)} pct, {cpi_scope_short})",
                    clear_of=2.0,
                )
                _apply_style(fig_cpi)
                fig_cpi.update_yaxes(title_text="YoY Change (%)")
                _yr = _tight_yrange(cpi_data, [current_cpi, 2.0])
                if _yr:
                    fig_cpi.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_cpi), width='stretch')
                st.metric("Core CPI YoY", f"{current_cpi:.1f}%")
                _reading("Core CPI, 12-month", f"{current_cpi:.1f}%", cpi_pctile_w, cpi_scope,
                         cpi_yoy.index[-1])
                st.caption(
                    f"As of {cpi_as_of} · "
                    f"{_ordinal(cpi_pctile_w)} percentile of {cpi_scope}"
                )
                # It went on to call core CPI "the Fed's preferred gauge of underlying inflation
                # trends"; the Fed's 2% target is set for PCE inflation (#424).
                st.caption(
                    "Core CPI strips out food and energy because commodity-price shocks make them "
                    "volatile month to month."
                )

                st.caption(
                    macro.interpret_core_cpi(current_cpi) + " "
                    "FRED CPILFESL: CPI for All Urban Consumers, All Items Less Food and Energy, "
                    "12-month percent change."
                )
                st.divider()
            else:
                _panel_error("Core CPI YoY", _cpi_err or ValueError(
                    "no month has a level a year before it"), "retry_cpi")
                st.divider()

        # ── 10Y Breakeven Inflation (T10YIE) ─────────────────────────────────────

        with st.container(key="endow-panel-macro-breakeven"):
            st.markdown("#### 10-Year Breakeven Inflation (T10YIE)")
            if t10yie is not None:

                be_clean    = t10yie.dropna()
                current_be  = float(be_clean.iloc[-1])
                be_as_of    = be_clean.index[-1].strftime("%b %Y")
                be_since    = be_clean.index[0].strftime("%b %Y")

                be_window = st.radio(
                    "Window", ["5Y", "10Y", "Max"],
                    index=1, key="be_window", horizontal=True,
                )
                be_start    = _window_start(be_window)
                _be_pct = _window_pctile(be_clean, current_be, be_start)
                be_pctile_w = _be_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                be_scope = (f"the {be_window} window" if not _be_pct.fell_back
                              else "the full series")
                be_scope_short = (be_window if not _be_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_be_pct, be_window, be_clean)
                be_data     = be_clean.loc[be_start:]

                fig_be = go.Figure()
                _add_recession_shading(fig_be, rec_periods or [], be_start)
                fig_be.add_trace(go.Scatter(
                    x=be_data.index, y=be_data.values,
                    mode="lines", name="Breakeven (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_be, 2.0, macro.INFLATION_TARGET_LINE, away_from=current_be)
                _add_current_annotation(
                    fig_be, current_be,
                    f"Current {current_be:.2f}% ({_ordinal(be_pctile_w)} pct, {be_scope_short})",
                    clear_of=2.0,
                )
                _apply_style(fig_be)
                fig_be.update_yaxes(title_text="Breakeven Inflation (%)")
                _yr = _tight_yrange(be_data, [current_be, 2.0])
                if _yr:
                    fig_be.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_be), width='stretch')
                st.metric("10Y Breakeven Inflation", f"{current_be:.2f}%")
                _reading("10-year breakeven inflation", f"{current_be:.2f}%", be_pctile_w, be_scope,
                         be_clean.index[-1], daily=True)
                st.caption(
                    f"As of {be_as_of} · {_ordinal(be_pctile_w)} percentile of {be_scope} "
                    f"(data since {be_since})"
                )

                _be_vs_cpi = macro.breakeven_vs_cpi(current_be, _shared_cpi_pct)
                st.caption(
                    f"10Y breakeven at {current_be:.2f}% is the market-implied average inflation rate "
                    f"over 10 years (nominal 10Y yield minus TIPS yield, FRED-computed). "
                    + (f"{_be_vs_cpi} " if _be_vs_cpi else "")
                    + f"Breakeven is the hurdle rate for TIPS-vs-nominal-Treasury outperformance, "
                    f"directly relevant to the {_sized('TIPS', 'TIPS')} sleeve."
                )
                st.divider()
            else:
                _panel_error("10Y Breakeven Inflation (T10YIE)", _t10yie_err, "retry_be")
                st.divider()

        # ── Real 10Y Treasury Yield (DFII10) ─────────────────────────────────────

        with st.container(key="endow-panel-macro-real-yield"):
            st.markdown("#### Real 10-Year Treasury Yield (DFII10, TIPS)")
            if dfii10 is not None:

                dfii10_clean    = dfii10.dropna()
                current_real10y = float(dfii10_clean.iloc[-1])
                real10y_as_of   = dfii10_clean.index[-1].strftime("%b %Y")
                real10y_since   = dfii10_clean.index[0].strftime("%b %Y")

                real10y_window = st.radio(
                    "Window", ["5Y", "10Y", "Max"],
                    index=1, key="real10y_window", horizontal=True,
                )
                real10y_start    = _window_start(real10y_window)
                _real10y_pct = _window_pctile(dfii10_clean, current_real10y, real10y_start)
                real10y_pctile_w = _real10y_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                real10y_scope = (f"the {real10y_window} window" if not _real10y_pct.fell_back
                              else "the full series")
                real10y_scope_short = (real10y_window if not _real10y_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_real10y_pct, real10y_window, dfii10_clean)
                real10y_data     = dfii10_clean.loc[real10y_start:]

                fig_r10 = go.Figure()
                _add_recession_shading(fig_r10, rec_periods or [], real10y_start)
                fig_r10.add_trace(go.Scatter(
                    x=real10y_data.index, y=real10y_data.values,
                    mode="lines", name="Real 10Y (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(
                    fig_r10, 0, "0 = zero real yield", away_from=current_real10y)
                _add_current_annotation(
                    fig_r10, current_real10y,
                    f"Current {current_real10y:+.2f}% ({_ordinal(real10y_pctile_w)} pct, {real10y_scope_short})",
                    clear_of=0,
                )
                _apply_style(fig_r10)
                fig_r10.update_yaxes(title_text="Real Yield (%)")
                _yr = _tight_yrange(real10y_data, [current_real10y, 0.0])
                if _yr:
                    fig_r10.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_r10), width='stretch')
                st.metric("Real 10Y Yield (TIPS)", f"{current_real10y:+.2f}%")
                _reading("10-year real yield (TIPS)", f"{current_real10y:+.2f}%", real10y_pctile_w,
                         real10y_scope, dfii10_clean.index[-1], daily=True)
                st.caption(
                    f"As of {real10y_as_of} · {_ordinal(real10y_pctile_w)} percentile of {real10y_scope} "
                    f"(data since {real10y_since})"
                )

                st.caption(
                    macro.interpret_real_10y(current_real10y) + " "
                    "FRED DFII10: 10-Year Treasury Inflation-Indexed Security Yield (TIPS)."
                )
                st.divider()
            else:
                _panel_error("Real 10Y Treasury Yield (DFII10)", _dfii10_err, "retry_real10y")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 4. MONETARY POLICY & RATE VOLATILITY
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Monetary Policy & Rate Volatility")

    with st.container(key="endow-grid-macro-monetary-policy"):
        # ── 2/10 Yield Curve ─────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-curve-spread"):
            st.markdown("#### 2/10 Yield Curve Spread")
            if t10y2y is not None:

                t10y2y_clean       = t10y2y.dropna()
                current_spread_bps = float(t10y2y_clean.iloc[-1]) * 100
                curve_state        = _yield_curve_state(t10y2y_clean)
                t10y2y_bps         = t10y2y_clean * 100

                yc_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="yc_window", horizontal=True,
                )
                yc_start    = _window_start(yc_window)
                _yc_pct = _window_pctile(t10y2y_bps, current_spread_bps, yc_start)
                yc_pctile_w = _yc_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                yc_scope = (f"the {yc_window} window" if not _yc_pct.fell_back
                              else "the full series")
                yc_scope_short = (yc_window if not _yc_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_yc_pct, yc_window, t10y2y_bps)
                yc_data     = t10y2y_bps.loc[yc_start:]
                sign = "+" if current_spread_bps >= 0 else ""
                fig_yc = go.Figure()
                _add_recession_shading(fig_yc, rec_periods or [], yc_start)
                fig_yc.add_trace(go.Scatter(
                    x=yc_data.index, y=yc_data.values,
                    mode="lines", name="10Y−2Y (bps)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(
                    fig_yc, 0, "0 = flat  |  above: normal  |  below: inverted", away_from=current_spread_bps)
                _add_current_annotation(
                    fig_yc, current_spread_bps,
                    f"Current {current_spread_bps:+.0f} bps ({_ordinal(yc_pctile_w)} pct, {yc_scope_short})",
                    clear_of=0,
                )
                _apply_style(fig_yc)
                fig_yc.update_yaxes(title_text="Spread (bps)")
                _yr = _tight_yrange(yc_data, [current_spread_bps, 0.0])
                if _yr:
                    fig_yc.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_yc), width='stretch')
                st.metric("10Y − 2Y Spread", f"{sign}{current_spread_bps:.0f} bps")
                _reading("10-year less 2-year yield", f"{sign}{current_spread_bps:.0f} bps",
                         yc_pctile_w, yc_scope, t10y2y.dropna().index[-1], daily=True)
                st.caption(
                    f"{curve_state} · "
                    f"{_ordinal(yc_pctile_w)} percentile of {yc_scope}"
                )

                st.caption(interpret_curve_spread(current_spread_bps))
                # "Percentile computed relative to the selected window" followed, false whenever
                # the window fell back to the full series (#424); the caption above names
                # the scope the percentile was computed on.
                st.divider()
            else:
                _panel_error("2/10 Yield Curve Spread", _t10y2y_err, "retry_yc")
                st.divider()

        # ── Treasury Yield Curve (spot) ───────────────────────────────────────────

        with st.container(key="endow-panel-macro-treasury-curve"):
            st.markdown("#### Treasury Yield Curve")

            def _last(s) -> float | None:
                return float(s.dropna().iloc[-1]) if s is not None and not s.dropna().empty else None

            _yc_3m  = _last(dgs3mo)
            _yc_1y  = _last(dgs1)
            _yc_2y  = _last(dgs2)
            _yc_5y  = _last(dgs5)
            _yc_7y  = _last(dgs7)
            _yc_10y = _last(dgs10)
            _yc_20y = _last(dgs20)
            _yc_30y = _last(dgs30)

            _yc_maturities = [
                ("3M",  _yc_3m),
                ("1Y",  _yc_1y),
                ("2Y",  _yc_2y),
                ("5Y",  _yc_5y),
                ("7Y",  _yc_7y),
                ("10Y", _yc_10y),
                ("20Y", _yc_20y),
                ("30Y", _yc_30y),
            ]
            _yc_pts = [(m, v) for m, v in _yc_maturities if v is not None]

            if _yc_3m is not None and _yc_2y is not None and _yc_10y is not None:
                fig_yc_spot = go.Figure()
                fig_yc_spot.add_trace(go.Scatter(
                    x=[m for m, _ in _yc_pts],
                    y=[v for _, v in _yc_pts],
                    mode="lines+markers",
                    line=dict(color=_C["primary"], width=2),
                    marker=dict(size=8, color=_C["primary"]),
                    name="Treasury Yield (%)",
                ))
                _apply_style(fig_yc_spot)
                fig_yc_spot.update_layout(
                    height=240,
                    xaxis=dict(title="Maturity"),
                    yaxis=dict(title="Yield (%)"),
                )
                _yr_spot = _tight_yrange(pd.Series([v for _, v in _yc_pts]), [])
                if _yr_spot:
                    fig_yc_spot.update_yaxes(range=_yr_spot)
                st.plotly_chart(labels_beside(fig_yc_spot), width="stretch")

                _metric_pts = [(m, v) for m, v in [("3M", _yc_3m), ("2Y", _yc_2y), ("10Y", _yc_10y)] if v is not None]
                _mcols = st.columns(len(_metric_pts))
                for _ci, (m, v) in enumerate(_metric_pts):
                    with _mcols[_ci]:
                        st.metric(f"{m} Yield", f"{v:.2f}%")

                # Three points decide this branch, so the claim is about those three (#239):
                # the chart plots eight tenors, and a curve rising 3M -> 2Y -> 10Y can still
                # dip beyond 10Y.
                if _yc_10y > _yc_2y > _yc_3m:
                    _yc_shape = "upward-sloping across those three maturities"
                elif _yc_10y > _yc_3m and _yc_2y >= _yc_10y:
                    _yc_shape = "humped (2Y above 10Y, with the front end elevated relative to the back end)"
                elif _yc_3m > _yc_10y:
                    _yc_shape = "inverted at the front end (short rates above long rates)"
                elif _yc_10y > _yc_2y and _yc_2y < _yc_3m:
                    _yc_shape = "mildly inverted at the front end, steepening beyond the 2-year maturity"
                else:
                    _yc_shape = "flat to mildly upward-sloping"

                _series_list = ", ".join(macro.treasury_series_id(m) for m, _ in _yc_pts)
                st.caption(
                    f"The Treasury yield curve is the term structure of risk-free nominal yields across "
                    f"maturities. Its shape conveys market expectations of future short rates plus a term "
                    f"premium. A positively sloped curve implies markets expect higher short rates ahead, "
                    f"demand compensation for duration risk, or both; an inverted curve (short above long) "
                    f"has historically preceded recessions. At 3M {_yc_3m:.2f}%, "
                    f"2Y {_yc_2y:.2f}%, and 10Y {_yc_10y:.2f}%, the curve is {_yc_shape}, reflecting current "
                    f"Fed policy and market rate expectations. FRED {_series_list}."
                )
                st.divider()
            else:
                _missing = [s for s, v in [("DGS3MO", _yc_3m), ("DGS2", _yc_2y), ("DGS10", _yc_10y)] if v is None]
                st.info(f"Treasury Yield Curve unavailable. Missing series: {', '.join(_missing)}")
                st.divider()

        # ── Fed Funds Rate ────────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-fed-funds"):
            st.markdown("#### Effective Federal Funds Rate")
            if dff is not None:

                dff_clean  = dff.dropna()
                current_ff = float(dff_clean.iloc[-1])

                dff_1y_data = dff_clean[dff_clean.index <= ONE_YR_AGO]
                ff_1y_ago   = float(dff_1y_data.iloc[-1]) if not dff_1y_data.empty else current_ff
                ff_1y_date  = dff_1y_data.index[-1].strftime("%b %Y") if not dff_1y_data.empty else ""
                ff_chg_bps  = (current_ff - ff_1y_ago) * 100

                ff_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="ff_window", horizontal=True,
                )
                ff_start    = _window_start(ff_window)
                _ff_pct = _window_pctile(dff_clean, current_ff, ff_start)
                ff_pctile_w = _ff_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                ff_scope = (f"the {ff_window} window" if not _ff_pct.fell_back
                              else "the full series")
                ff_scope_short = (ff_window if not _ff_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_ff_pct, ff_window, dff_clean)
                ff_data     = dff_clean.loc[ff_start:]
                chg_sign = "+" if ff_chg_bps >= 0 else ""
                fig_ff = go.Figure()
                _add_recession_shading(fig_ff, rec_periods or [], ff_start)
                fig_ff.add_trace(go.Scatter(
                    x=ff_data.index, y=ff_data.values,
                    mode="lines", name="Fed Funds (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_current_annotation(
                    fig_ff, current_ff,
                    f"Current {current_ff:.2f}% ({_ordinal(ff_pctile_w)} pct, {ff_scope_short})",
                )
                _apply_style(fig_ff)
                fig_ff.update_yaxes(title_text="Rate (%)")
                _yr = _tight_yrange(ff_data, [current_ff])
                if _yr:
                    _yr[0] = max(0.0, _yr[0])
                    fig_ff.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_ff), width='stretch')
                st.metric("Fed Funds Rate", f"{current_ff:.2f}%")
                _reading("Fed funds rate", f"{current_ff:.2f}%", ff_pctile_w, ff_scope,
                         dff.dropna().index[-1], daily=True)
                st.caption(
                    f"{chg_sign}{ff_chg_bps:.0f} bps from {ff_1y_date} · "
                    f"{_ordinal(ff_pctile_w)} percentile of {ff_scope}"
                )

                st.caption(" ".join(filter(None, (
                    _ff_interpretation(current_ff, ff_chg_bps),
                    macro.policy_path_sentence(_yc_2y, current_ff)))))
                st.divider()
            else:
                _panel_error("Effective Federal Funds Rate", _dff_err, "retry_ff")
                st.divider()

        # ── FOMC Meeting Calendar ─────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-fomc"):
            st.markdown("#### FOMC Meeting Calendar")
            _fomc_today = date.fromisoformat(TODAY)
            st.markdown(fomc.next_meeting_line(_fomc_today))
            _fomc_ahead = fomc.upcoming(_fomc_today)
            if _fomc_ahead:
                st.dataframe(
                    pd.DataFrame({
                        "Meeting":   [fomc.date_range(m) for m in _fomc_ahead],
                        "Ends with": [fomc.agenda(m) for m in _fomc_ahead],
                    }),
                    hide_index=True,
                    height="content",
                    width="stretch",
                )
            st.caption(
                "The economic projections include the dot plot, each participant's path for the "
                "federal funds rate. Each date is tentative until the meeting before it confirms it. "
                "Market-implied odds of a rate change at each meeting are on CME's "
                "[FedWatch tool](https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html). "
                f"Source: {fomc.SOURCE}, read {format_long_date(fomc.READ_ON)}."
            )
            st.divider()

        # ── Rate Volatility (10Y Realized — VXTLT proxy) ─────────────────────────

        with st.container(key="endow-panel-macro-rate-volatility"):
            st.markdown("#### Rate Volatility (10Y Realized, DGS10 Rolling 21-Day)")
            if rate_vol_21 is not None and not rate_vol_21.empty:

                current_rv = float(rate_vol_21.iloc[-1])
                rv_as_of   = format_long_date(rate_vol_21.index[-1])

                rv_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="rv_window", horizontal=True,
                )
                rv_start    = _window_start(rv_window)
                _rv_pct = _window_pctile(rate_vol_21, current_rv, rv_start)
                rv_pctile_w = _rv_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                rv_scope = (f"the {rv_window} window" if not _rv_pct.fell_back
                              else "the full series")
                rv_scope_short = (rv_window if not _rv_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_rv_pct, rv_window, rate_vol_21)
                rv_data     = rate_vol_21.loc[rv_start:]

                fig_rv = go.Figure()
                _add_recession_shading(fig_rv, rec_periods or [], rv_start)
                # In basis points: the volatility of daily changes in a YIELD, so 0.79 (percentage
                # points) is 79 bp, not "0.79%" (audit item 5).
                rv_bp         = rv_data * 100.0
                current_rv_bp = current_rv * 100.0
                fig_rv.add_trace(go.Scatter(
                    x=rv_bp.index, y=rv_bp.values,
                    mode="lines", name="Rate vol (bp)",
                    line=dict(color=_C["primary"], width=1.5),
                ))
                _add_current_annotation(
                    fig_rv, current_rv_bp,
                    f"Current {current_rv_bp:.0f} bps ({_ordinal(rv_pctile_w)} pct, {rv_scope_short})",
                )
                _apply_style(fig_rv)
                fig_rv.update_yaxes(title_text="Annualized vol (bp)")
                _yr = _tight_yrange(rv_bp, [current_rv_bp])
                if _yr:
                    _yr[0] = max(0.0, _yr[0])
                    fig_rv.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_rv), width='stretch')
                st.metric("Rate Volatility (10Y Realized)", f"{current_rv_bp:.0f} bps")
                _reading("10-year rate volatility", f"{current_rv_bp:.0f} bps", rv_pctile_w, rv_scope,
                         rate_vol_21.index[-1], daily=True)
                st.caption(
                    f"As of {rv_as_of} · {_ordinal(rv_pctile_w)} percentile of {rv_scope}  \n"
                    "Rolling 21-day stdev of daily DGS10 changes, annualized (×√252), in basis points. "
                    "It stands in for the MOVE index, which has no free source."
                )

                st.caption(macro.rate_vol_reading(current_rv_bp, rv_pctile_w, rv_scope))
                st.divider()
            else:
                if _dgs10_err:
                    _panel_error("Rate Volatility (10Y Realized)", _dgs10_err, "retry_rv")
                else:
                    st.info("Rate volatility requires DGS10 data (insufficient history for 21-day window).")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 5. CREDIT
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Credit")

    with st.expander("About credit spreads on this page", expanded=False):
        st.caption(
            "**Option-Adjusted Spread (OAS)** is the yield premium a corporate bond offers above "
            "a duration-matched Treasury, adjusted for embedded options like callability. OAS "
            "isolates the compensation investors demand for credit risk; wider OAS means more "
            "compensation per unit of duration."
        )
        st.caption(
            "The three indices displayed are nested by credit quality:\n"
            "- **IG (BAMLC0A0CM):** all US investment-grade corporates rated BBB and above\n"
            "- **HY (BAMLH0A0HYM2):** all US high-yield corporates rated BB+ and below\n"
            "- **CCC (BAMLH0A3HYC):** the lowest-rated subset of HY (CCC and lower ratings)"
        )
        st.caption(
            "HY OAS can be tight while CCC OAS is elevated because the HY index is dominated by "
            "BB and B issuers (roughly 85% of HY index weight). CCC names are only ~12–15% of HY "
            "weight, so distress concentrated in the tail can leave headline HY spreads compressed "
            "while CCC widens. The gap between the two is worth watching for that reason: stress "
            "tends to show in the weakest issuers first."
        )

    with st.container(key="endow-grid-macro-credit"):
        # ── IG Credit Spreads ────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-ig-spread"):
            st.markdown("#### IG Credit Spreads (OAS): BAMLC0A0CM")
            if ig_oas is not None:

                ig_clean      = ig_oas.dropna()
                ig_bps        = ig_clean * 100
                current_ig    = float(ig_bps.iloc[-1])
                ig_median_bps = float(ig_bps.median())
                ig_since      = ig_bps.index[0].strftime("%b %Y")
                ig_data_start = ig_bps.index[0]

                ig_start    = "1800-01-01"
                # .value: _window_pctile returns a WindowedPctile since aaf5d32, and this
                # panel missed the change; round() on the tuple crashed the page whenever
                # FRED answered (#372). The Max sentinel never falls back, so there is no
                # scope to disclose here, unlike the windowed panels.
                ig_pctile_w = _window_pctile(ig_bps, current_ig, ig_start).value
                ig_data     = ig_bps

                fig_ig = go.Figure()
                _add_recession_shading(fig_ig, rec_periods or [], ig_data_start.isoformat())
                fig_ig.add_trace(go.Scatter(
                    x=ig_data.index, y=ig_data.values,
                    mode="lines", name="IG OAS (bps)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_ig, ig_median_bps, f"Median {ig_median_bps:.0f} bps")
                _add_current_annotation(
                    fig_ig, current_ig,
                    f"Current {current_ig:.0f} bps ({_ordinal(ig_pctile_w)} pct, {ig_since}+)",
                )
                _apply_style(fig_ig)
                fig_ig.update_xaxes(range=[ig_data_start.isoformat(), TODAY])
                fig_ig.update_yaxes(title_text="OAS (bps)")
                _yr = _tight_yrange(ig_data, [current_ig, ig_median_bps])
                if _yr:
                    _yr[0] = max(0.0, _yr[0])
                    fig_ig.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_ig), width='stretch')
                st.metric("IG OAS", f"{current_ig:.0f} bps")
                _reading("Investment-grade spread", f"{current_ig:.0f} bps", ig_pctile_w,
                         f"since {ig_since}", ig_bps.index[-1], daily=True)
                st.caption(
                    f"{_ordinal(ig_pctile_w)} percentile of available history (data from {ig_since})"
                )

                _hy_ig_extra = ""
                if _shared_hy_bps is not None and current_ig > 0:
                    # The ratio alone (#606): it was graded "elevated", "moderate, within
                    # historical mid-cycle norms" or "compressed" on fixed cuts of 4.5× and 3.0×.
                    _hy_ig_extra = f" HY/IG ratio: {_shared_hy_bps / current_ig:.1f}×."

                st.caption(
                    macro.credit_reading("IG", current_ig, ig_pctile_w, ig_since)
                    + f"{_hy_ig_extra} "
                    "FRED BAMLC0A0CM: ICE BofA US Corporate Index OAS."
                )
                st.divider()
            else:
                _panel_error("IG Credit Spreads (OAS)", _ig_oas_err, "retry_ig")
                st.divider()

        # ── HY Credit Spreads ────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-hy-spread"):
            st.markdown("#### HY Credit Spreads (OAS)")
            if hy_oas is not None:

                hy_clean       = hy_oas.dropna()
                hy_bps         = hy_clean * 100
                current_hy     = float(hy_bps.iloc[-1])
                hy_median_bps  = float(hy_bps.median())
                hy_since       = hy_bps.index[0].strftime("%b %Y")
                hy_data_start  = hy_bps.index[0]

                hy_start    = "1800-01-01"
                # .value: see the IG panel (#372).
                hy_pctile_w = _window_pctile(hy_bps, current_hy, hy_start).value
                hy_data     = hy_bps
                fig_hy = go.Figure()
                _add_recession_shading(fig_hy, rec_periods or [], hy_data_start.isoformat())
                fig_hy.add_trace(go.Scatter(
                    x=hy_data.index, y=hy_data.values,
                    mode="lines", name="HY OAS (bps)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_hy, hy_median_bps, f"Median {hy_median_bps:.0f} bps")
                _add_current_annotation(
                    fig_hy, current_hy,
                    f"Current {current_hy:.0f} bps ({_ordinal(hy_pctile_w)} pct, {hy_since}+)",
                )
                _apply_style(fig_hy)
                fig_hy.update_xaxes(range=[hy_data_start.isoformat(), TODAY])
                fig_hy.update_yaxes(title_text="OAS (bps)")
                _yr = _tight_yrange(hy_data, [current_hy, hy_median_bps])
                if _yr:
                    _yr[0] = max(0.0, _yr[0])
                    fig_hy.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_hy), width='stretch')
                st.metric("HY OAS", f"{current_hy:.0f} bps")
                _reading("High-yield spread", f"{current_hy:.0f} bps", hy_pctile_w,
                         f"since {hy_since}", hy_bps.index[-1], daily=True)
                st.caption(
                    f"{_ordinal(hy_pctile_w)} percentile of available history "
                    f"(data from {hy_since})"
                )

                st.caption(interpret_hy_spread(current_hy))
                # The series' first month, read from it (#535): it typed "pre-2023" for a window
                # FRED moves forward with each fetch.
                st.caption(
                    f"*FRED restricts this ICE BofA series to {hy_since}+: its history before that "
                    "is unavailable from FRED's API.*"
                )
                st.divider()
            else:
                _panel_error("HY Credit Spreads (OAS)", _hy_oas_err, "retry_hy")
                st.divider()

        # ── CCC Credit Spreads ────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-ccc-spread"):
            st.markdown("#### CCC Credit Spreads (OAS): BAMLH0A3HYC")
            if ccc_oas is not None:

                ccc_clean      = ccc_oas.dropna()
                ccc_bps        = ccc_clean * 100
                current_ccc    = float(ccc_bps.iloc[-1])
                ccc_median_bps = float(ccc_bps.median())
                ccc_since      = ccc_bps.index[0].strftime("%b %Y")
                ccc_data_start = ccc_bps.index[0]

                ccc_start    = "1800-01-01"
                # .value: see the IG panel (#372).
                ccc_pctile_w = _window_pctile(ccc_bps, current_ccc, ccc_start).value
                ccc_data     = ccc_bps

                fig_ccc = go.Figure()
                _add_recession_shading(fig_ccc, rec_periods or [], ccc_data_start.isoformat())
                fig_ccc.add_trace(go.Scatter(
                    x=ccc_data.index, y=ccc_data.values,
                    mode="lines", name="CCC OAS (bps)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_ccc, ccc_median_bps, f"Median {ccc_median_bps:.0f} bps")
                _add_current_annotation(
                    fig_ccc, current_ccc,
                    f"Current {current_ccc:.0f} bps ({_ordinal(ccc_pctile_w)} pct, {ccc_since}+)",
                )
                _apply_style(fig_ccc)
                fig_ccc.update_xaxes(range=[ccc_data_start.isoformat(), TODAY])
                fig_ccc.update_yaxes(title_text="OAS (bps)")
                _yr = _tight_yrange(ccc_data, [current_ccc, ccc_median_bps])
                if _yr:
                    _yr[0] = max(0.0, _yr[0])
                    fig_ccc.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_ccc), width='stretch')
                st.metric("CCC OAS", f"{current_ccc:.0f} bps")
                _reading("CCC spread", f"{current_ccc:.0f} bps", ccc_pctile_w,
                         f"since {ccc_since}", ccc_bps.index[-1], daily=True)
                st.caption(
                    f"{_ordinal(ccc_pctile_w)} percentile of available history (data from {ccc_since})"
                )

                st.caption(
                    macro.credit_reading("CCC", current_ccc, ccc_pctile_w, ccc_since, _shared_hy_bps)
                    + " FRED BAMLH0A3HYC: ICE BofA US High Yield CCC and Lower OAS."
                )
                st.divider()
            else:
                _panel_error("CCC Credit Spreads (OAS)", _ccc_oas_err, "retry_ccc")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 5b. FINANCIAL CONDITIONS (NFCI)
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Financial Conditions")

    with st.container(key="endow-grid-macro-financial-conditions"):
        with st.container(key="endow-panel-macro-nfci"):
            st.markdown("#### National Financial Conditions Index (NFCI)")
            if nfci is not None and not nfci.dropna().empty:

                nfci_clean   = nfci.dropna()
                current_nfci = float(nfci_clean.iloc[-1])
                nfci_as_of   = format_long_date(nfci_clean.index[-1])
                nfci_since   = nfci_clean.index[0].strftime("%b %Y")
                # Full-history percentile (NOT windowed) — consistent with the valuation and
                # factor-regime reads; a windowed percentile on financial conditions would rest
                # on too few independent observations to be meaningful.
                nfci_pctile  = macro.percentile(nfci_clean, current_nfci)

                fig_nfci = go.Figure()
                _add_recession_shading(fig_nfci, rec_periods or [], nfci_clean.index[0].isoformat())
                fig_nfci.add_trace(go.Scatter(
                    x=nfci_clean.index, y=nfci_clean.values,
                    mode="lines", name="NFCI",
                    line=dict(color=_C["primary"], width=1.5),
                ))
                _add_reference_line(
                    fig_nfci, 0, "0 = average  |  above: tighter  |  below: looser", away_from=current_nfci)
                _add_current_annotation(
                    fig_nfci, current_nfci,
                    f"Current {current_nfci:+.2f} ({_ordinal(nfci_pctile)} pct, full history)",
                    clear_of=0,
                )
                _apply_style(fig_nfci)
                fig_nfci.update_yaxes(title_text="NFCI (std. units)")
                _yr = _tight_yrange(nfci_clean, [current_nfci, 0.0])
                if _yr:
                    fig_nfci.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_nfci), width='stretch')
                st.metric("NFCI", f"{current_nfci:+.2f}")
                _reading("Chicago Fed NFCI", f"{current_nfci:+.2f}", nfci_pctile,
                         f"since {nfci_since}", nfci_clean.index[-1], daily=True)
                st.caption(
                    f"As of {nfci_as_of} (weekly) · {_ordinal(nfci_pctile)} percentile vs full history "
                    f"(data since {nfci_since})"
                )
                st.caption(interpret_nfci(current_nfci))
                st.caption(
                    "The Chicago Fed's National Financial Conditions Index is a broad weekly composite of "
                    "over 100 measures of US financial activity across money markets, debt and equity "
                    "markets, and the traditional and shadow banking systems. It summarizes system-wide "
                    "financial conditions in one reading, distinct from the rate-volatility and credit-spread "
                    "components shown above. Positive values indicate conditions tighter than the historical "
                    "average; negative, looser. Percentile is measured against full history (since "
                    f"{nfci_since}), consistent with the valuation and factor-regime reads. FRED NFCI."
                )
                st.divider()
            else:
                _panel_error("National Financial Conditions Index (NFCI)", _nfci_err, "retry_nfci")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 6. VALUATION
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Valuation")

    with st.container(key="endow-grid-macro-valuation"):
        # ── CAPE ─────────────────────────────────────────────────────────────────

        with st.container(key="endow-panel-macro-cape"):
            st.markdown("#### CAPE / Shiller P/E")

            try:
                with st.spinner("Loading CAPE data…"):
                    cape_series = _load_cape_series()
                    cape_reading = _load_cape_reading()
                cape_val     = float(cape_series.dropna().iloc[-1])
                cape_pctile  = macro.percentile(cape_series, cape_val)
                cape_median  = float(cape_series.median())
                cape_std     = float(cape_series.std())
                cape_ok = True
            except Exception:
                cape_ok = False
                logging.exception("CAPE data load failed")
                st.error("CAPE data unavailable. Please try again later.")

            if cape_ok:
                cape_last_date = cape_series.dropna().index[-1]
                # Committed-data staleness surface (shared thresholds/prose with the
                # SAA label and the PDF): data frontier, never mtime; the old ad-hoc
                # 95-day warning pointed at the removed Force-refresh path.
                from src.asof import MARKET_DATA_STALE_DAYS_VALUATION, staleness_note
                _cape_stale = staleness_note(
                    "Shiller CAPE", cape_last_date.date(), MARKET_DATA_STALE_DAYS_VALUATION
                )
                if _cape_stale:
                    st.warning(_cape_stale)

                cape_window = st.radio(
                    "Window", ["20Y", "50Y", "Max"],
                    index=2, key="cape_window", horizontal=True,
                )
                # Wherever the CAPE figure prints on this page, its date prints with it (#478
                # I06): Shiller's file holds the current month's reading so far under the month,
                # and only the file's date tells it from the month's own figure.
                cape_read       = shiller.read_clause(cape_reading)
                cape_read_short = shiller.read_short(cape_reading)
                w_start_cape  = _window_start(cape_window)
                cape_filtered = cape_series[cape_series.index >= w_start_cape].dropna()
                _cape_pct = _window_pctile(cape_series, cape_val, w_start_cape)
                cape_pctile_w = _cape_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                cape_scope = (f"the {cape_window} window" if not _cape_pct.fell_back
                              else "the full series")
                cape_scope_short = (cape_window if not _cape_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_cape_pct, cape_window, cape_series)

                fig_cape = go.Figure()
                fig_cape.add_trace(go.Scatter(
                    x=cape_filtered.index, y=cape_filtered.values,
                    mode="lines", name="CAPE",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_cape, cape_median, f"Median {cape_median:.0f}×")
                _add_reference_line(
                    fig_cape, cape_median + cape_std, f"+1σ  {cape_median+cape_std:.0f}×", dash="dot")
                _add_reference_line(
                    fig_cape, max(1.0, cape_median - cape_std), f"-1σ  {cape_median-cape_std:.0f}×", dash="dot")
                _add_current_annotation(
                    fig_cape, cape_val,
                    f"Current {cape_val:.1f}× ({_ordinal(cape_pctile_w)} pct, {cape_scope_short}; "
                    f"{cape_read_short})",
                )
                _apply_style(fig_cape, height=_CHART_H_CAPE)
                fig_cape.update_yaxes(title_text="CAPE (×)")
                _yr = _tight_yrange(cape_filtered, [cape_val, cape_median,
                                                    cape_median + cape_std, max(1.0, cape_median - cape_std)])
                if _yr:
                    fig_cape.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_cape), width='stretch')
                st.metric(f"Shiller CAPE ({cape_last_date.strftime('%b %Y')}, {cape_read_short})",
                          f"{cape_val:.1f}×")
                _reading("Shiller CAPE", f"{cape_val:.1f}×", cape_pctile_w,
                         cape_scope if cape_window != "Max" else
                         f"since {cape_record_span(cape_series)[0]}", cape_last_date)
                # The record's span and the earlier years at or above 40, from the committed
                # series (#401): the captions said "since 1881", "145-year" and "1999–2001",
                # where the file begins in 1871, spans 155 years, and last reached 40 before
                # the current run in September 2000.
                _cape_first, _ = cape_record_span(cape_series)
                st.caption(
                    f"{_ordinal(cape_pctile_w)} percentile of {cape_scope} "
                    f"· full history: {_ordinal(cape_pctile)} pct since {_cape_first} "
                    f"· {cape_last_date.strftime('%B %Y')} reading, {cape_read} "
                    f"· Source: {shiller.SITE}, monthly"
                    # The implied 10-year real return went (#625): its formula cited no source.
                )

                pctile_label_cape = percentile_label(cape_pctile)
                # Two sentences went (#627, decided by the owner on October 16, 2026): "Periods of
                # extreme valuation have preceded materially below-average decade-ahead returns"
                # cited nothing and printed at every percentile, and the next tied US Large Value's
                # thesis to US CAPE, where src/seed_investment_theses.py has that sleeve read the
                # value-growth CAPE spread.
                st.caption(
                    (f"CAPE ({cape_read_short}) is in the {_ordinal(cape_pctile)} percentile of its "
                     f"history: {pctile_label_cape}. "
                     + cape_forty_sentence(cape_series, cape_val)).rstrip()
                )

            st.divider()

        # ── Trailing P/E (TTM) — second valuation lens beside CAPE ────────────────

        with st.container(key="endow-panel-macro-trailing-pe"):
            st.markdown("#### S&P 500 Trailing P/E (TTM)")

            try:
                with st.spinner("Loading trailing P/E data…"):
                    _ttm_df = _load_trailing_pe()
                ttm_series = pd.Series(
                    _ttm_df["pe"].values, index=pd.DatetimeIndex(_ttm_df["date"])
                ).sort_index()
                ttm_val    = float(ttm_series.iloc[-1])
                ttm_asof   = format_long_date(pd.Timestamp(_ttm_df["obs_date"].iloc[-1]))
                ttm_through = f"{pd.Timestamp(_ttm_df['earnings_through'].iloc[-1]):%B %Y}"
                ttm_median = float(ttm_series.median())
                ttm_ok = True
            except Exception:
                ttm_ok = False
                logging.exception("Trailing P/E data load failed")
                st.error("Trailing P/E data unavailable. Please try again later.")

            if ttm_ok:
                # Committed-data staleness surface (same shared prose as CAPE above). Dated by
                # the reading's own observation date, the date the panel shows: the warning
                # read the month-start row ("2026-08-01") beside a panel dated Aug 11.
                from src.asof import MARKET_DATA_STALE_DAYS_VALUATION as _VAL_STALE
                from src.asof import staleness_note as _stale_note_fn
                _ttm_stale = _stale_note_fn(
                    "Trailing P/E", pd.Timestamp(_ttm_df["obs_date"].iloc[-1]).date(), _VAL_STALE
                )
                if _ttm_stale:
                    st.warning(_ttm_stale)

                # Same window selection as the CAPE chart above, so the two lenses are
                # compared over the same span rather than each picking its own frame.
                _ttm_window  = cape_window if cape_ok else "Max"
                w_start_ttm  = _window_start(_ttm_window)
                ttm_filtered = ttm_series[ttm_series.index >= w_start_ttm].dropna()
                _ttm_pct = _window_pctile(ttm_series, ttm_val, w_start_ttm)
                ttm_pctile_w = _ttm_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                ttm_scope = (f"the {_ttm_window} window" if not _ttm_pct.fell_back
                              else "the full series")
                ttm_scope_short = (_ttm_window if not _ttm_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_ttm_pct, _ttm_window, ttm_series)
                ttm_pctile   = macro.percentile(ttm_series, ttm_val)

                fig_ttm = go.Figure()
                fig_ttm.add_trace(go.Scatter(
                    x=ttm_filtered.index, y=ttm_filtered.values,
                    mode="lines", name="P/E (TTM)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_ttm, ttm_median, f"Median {ttm_median:.0f}×")
                _add_current_annotation(
                    fig_ttm, ttm_val,
                    f"Current {ttm_val:.1f}× ({_ordinal(ttm_pctile_w)} pct, {ttm_scope_short})",
                )
                _apply_style(fig_ttm, height=_CHART_H)
                fig_ttm.update_yaxes(title_text="P/E (TTM)")
                _yr_ttm = _tight_yrange(ttm_filtered, [ttm_val, ttm_median])
                if _yr_ttm:
                    fig_ttm.update_yaxes(range=_yr_ttm)
                st.plotly_chart(labels_beside(fig_ttm), width='stretch')
                st.metric("Trailing P/E (TTM)", f"{ttm_val:.1f}×")
                _reading("Trailing P/E", f"{ttm_val:.1f}×", ttm_pctile_w,
                         ttm_scope if _ttm_window != "Max" else
                         f"since {ttm_series.dropna().index[0].year}", ttm_series.dropna().index[-1])
                # The full-history percentile ranks the reading within the committed series, so
                # its first year is the series' own (#545): the caption typed "since 1871", true
                # of data/trailing_pe.csv today and of nothing that holds it there.
                _ttm_first = int(ttm_series.dropna().index[0].year)
                st.caption(
                    f"{_ordinal(ttm_pctile_w)} percentile of {ttm_scope} "
                    f"· full history: {_ordinal(ttm_pctile)} pct since {_ttm_first} "
                    f"· data as of {ttm_asof} · Source: {shiller.SITE}, monthly. "
                    f"Earnings are the S&P 500's for the four quarters through {ttm_through}, the "
                    "latest in Shiller's file."
                )

                if cape_ok:
                    st.markdown(macro.earnings_gap_paragraph(ttm_val, cape_val, cape_read_short))
                    st.markdown(
                        "**Each lens's weakness.** CAPE drifts upward across decades because "
                        "accounting-standard changes, buyback-driven per-share growth, and sector mix "
                        "have all raised the \"normal\" level. An elevated reading is therefore context, "
                        "not a sell signal, and CAPE has been a poor timing tool. Trailing P/E is "
                        "backward-looking: it says nothing about whether the current earnings level is "
                        "sustainable, and margin compression would raise the ratio with prices "
                        "unchanged. The ECY panel below adds the rates leg of the comparison."
                    )

            st.divider()

        # ── Forward P/E — live price over a manually-maintained consensus EPS ─────

        with st.container(key="endow-panel-macro-forward-pe"):
            from src.forward_pe import (
                PRICE_TICKER, STALE_SUPPRESS_DAYS, STALE_WARN_DAYS,
                compute_forward_pe, forward_pe_state, load_forward_eps, staleness_days,
            )

            try:
                _fwd_info = load_forward_eps()
                _fwd_file_err = None
            except Exception as _e:  # malformed file must render an error, not crash the page
                _fwd_info, _fwd_file_err = None, str(_e)

            # On the public demo, no estimate on file means no panel: its text is the
            # maintainer's procedure for entering one, which a visitor cannot follow.
            _fwd_hidden = IS_DEMO and (_fwd_file_err is not None or _fwd_info is None)
            if not _fwd_hidden:
                st.markdown("#### S&P 500 Forward P/E (next-12-month consensus)")

            if _fwd_hidden:
                pass
            elif _fwd_file_err:
                st.error(
                    f"`data/forward_eps.json` is present but unusable: {_fwd_file_err}. "
                    "Fix the file to restore this panel. The panel reports the error instead "
                    "of skipping silently, because a vanished estimate would be "
                    "indistinguishable from one never entered."
                )
            elif _fwd_info is None:
                st.info(
                    "**No forward EPS estimate on file.** The denominator, next-12-month "
                    "consensus EPS, has no free machine-readable source: FRED carries no "
                    "estimate series, and S&P DJI's official workbook is bot-blocked to "
                    "automated fetch. It is entered manually: download "
                    "`sp-500-eps-est.xlsx` from S&P DJI in a browser, then set "
                    "`forward_eps` and its `as_of` date in `data/forward_eps.json`. "
                    "The panel activates once an estimate is on file, warns when it ages "
                    f"past {STALE_WARN_DAYS} days, and suppresses itself past "
                    f"{STALE_SUPPRESS_DAYS} days rather than render a misleading number."
                )
            else:
                _fwd_days  = staleness_days(_fwd_info)
                _fwd_state = forward_pe_state(_fwd_info)
                if _fwd_state == "suppressed":
                    st.warning(
                        f"Forward P/E is **suppressed**: the EPS estimate on file is "
                        f"{_fwd_days} days old (estimate as of {_fwd_info['as_of']}, "
                        f"threshold {STALE_SUPPRESS_DAYS} days). A ratio computed from a "
                        "months-old consensus would present a stale number as a current one; "
                        "the panel withholds it for the same reason it does not fabricate a "
                        "missing estimate. Refresh "
                        "`data/forward_eps.json` from the S&P DJI workbook to restore it."
                    )
                else:
                    try:
                        _spx = get_prices(
                            PRICE_TICKER,
                            (today_et() - timedelta(days=14)).isoformat(),
                            TODAY,
                        )
                        _spx_price = float(_spx["close"].iloc[-1])
                        _spx_date  = str(_spx.index[-1])[:10]
                        _fwd_ok = True
                    except Exception:
                        _fwd_ok = False
                        logging.exception("S&P 500 price load failed for forward P/E")
                        st.error("S&P 500 price unavailable, so forward P/E cannot be computed.")

                    if _fwd_ok:
                        _fwd_pe = compute_forward_pe(_spx_price, _fwd_info)
                        st.metric("Forward P/E", f"{_fwd_pe:.1f}×")
                        st.caption(
                            "The division, explicitly: Forward P/E = S&P 500 price ÷ forward "
                            f"12-mo EPS = {_spx_price:,.2f} (close, {_spx_date}) ÷ "
                            f"{_fwd_info['eps']:,.2f} (estimate as of {_fwd_info['as_of']}) "
                            f"= {_fwd_pe:.1f}×."
                        )
                        st.caption(
                            f"EPS source: {_fwd_info['source']}, downloaded manually because the "
                            "workbook is bot-blocked to automated fetch. Price source: "
                            "the tracker's live price pipeline. The two inputs carry separate "
                            "as-of dates by design."
                        )
                        if _fwd_state == "stale_warn":
                            st.warning(
                                f"The EPS estimate is {_fwd_days} days old (warning "
                                f"threshold {STALE_WARN_DAYS} days). Consensus drifts with "
                                "revisions; refresh `data/forward_eps.json` from the S&P "
                                "DJI workbook."
                            )
                        st.markdown(
                            "**What forward P/E hides.** The denominator is what analysts "
                            "*expect*, and consensus estimates run systematically optimistic, "
                            "then get revised down as the year approaches. Forward P/E "
                            "therefore understates expensiveness roughly as reliably as CAPE "
                            "overstates it."
                        )
                        if ttm_ok and cape_ok:
                            st.markdown(macro.three_lenses_paragraph(
                                ttm_val, _fwd_pe, cape_val, cape_read_short))

            if not _fwd_hidden:
                st.divider()

        # ── Excess CAPE Yield ─────────────────────────────────────────────────────

        # The real 10Y is DFII10 here as on its own panel: ONE source (audit item 5). ECY read
        # nominal minus breakeven (2.84%) while the Real 10Y panel read DFII10 (2.85%).
        with st.container(key="endow-panel-macro-ecy"):
            if cape_ok and (dfii10 is not None) and not dfii10.dropna().empty:
                st.markdown("#### Excess CAPE Yield (ECY)")

                _real_clean = dfii10.dropna()
                _real_rate  = float(_real_clean.iloc[-1])
                current_ecy = macro.compute_ecy_real(cape_val, _real_rate)

                _ecy_start = "2003-01-01"
                _real_m    = _real_clean.loc[_ecy_start:].resample("MS").mean()
                _cape_m    = cape_series.dropna().loc[_ecy_start:]
                _ecy_df    = pd.concat([_cape_m, _real_m], axis=1).dropna()
                _ecy_df.columns = ["cape", "real10y"]
                _ecy_hist  = (100.0 / _ecy_df["cape"]) - _ecy_df["real10y"]

                ecy_since   = _ecy_hist.index[0].strftime("%b %Y")
                _ecy_median = float(_ecy_hist.median())

                ecy_window    = st.radio(
                    "Window", ["5Y", "10Y", "Max"],
                    index=2, key="ecy_window", horizontal=True,
                )
                w_start_ecy   = _window_start(ecy_window)
                _ecy_pct = _window_pctile(_ecy_hist, current_ecy, w_start_ecy)
                ecy_pctile_w = _ecy_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                ecy_scope = (f"the {ecy_window} window" if not _ecy_pct.fell_back
                              else "the full series")
                ecy_scope_short = (ecy_window if not _ecy_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_ecy_pct, ecy_window, _ecy_hist)
                ecy_pctile    = macro.percentile(_ecy_hist, current_ecy)

                _ecy_w = _ecy_hist[_ecy_hist.index >= pd.Timestamp(w_start_ecy)]
                fig_ecy = go.Figure()
                fig_ecy.add_trace(go.Scatter(
                    x=_ecy_w.index, y=_ecy_w.values,
                    mode="lines", name="ECY (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_ecy, _ecy_median, f"Median {_ecy_median:.1f}%")
                _add_reference_line(
                    fig_ecy, 0, "0 = bonds match equities", dash="dot", away_from=current_ecy)
                _add_current_annotation(
                    fig_ecy, current_ecy,
                    f"Current {current_ecy:.2f}% ({_ordinal(ecy_pctile_w)} pct, {ecy_scope_short})",
                    clear_of=0,
                )
                _apply_style(fig_ecy, height=_CHART_H_CAPE)
                fig_ecy.update_yaxes(title_text="ECY (%)")
                _yr = _tight_yrange(_ecy_w, [current_ecy, _ecy_median, 0.0])
                if _yr:
                    fig_ecy.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_ecy), width='stretch')
                st.metric("ECY", f"{current_ecy:.2f}%")
                _reading("Excess CAPE yield", f"{current_ecy:.2f}%", ecy_pctile_w,
                         ecy_scope if ecy_window != "Max" else f"since {ecy_since}",
                         dfii10.dropna().index[-1], daily=True)
                st.caption(
                    f"{_ordinal(ecy_pctile_w)} percentile of {ecy_scope} "
                    f"(full history since {ecy_since}: {_ordinal(ecy_pctile)} pct)  \n"
                    f"CAPE yield {100/cape_val:.2f}% (CAPE {cape_read_short}) vs real rate "
                    f"{_real_rate:.2f}% (DFII10, the 10-year TIPS yield, as on the Real 10-Year panel)"
                )

                st.caption(interpret_excess_cape(current_ecy, ecy_pctile / 100))
                st.divider()

            elif cape_ok:
                _panel_error("Excess CAPE Yield (ECY)", _dfii10_err, "retry_ecy")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 7. CROSS-ASSET PERFORMANCE
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Cross-Asset Performance")
    st.caption(
        "Relative performance trends across equity geographies and currency, as "
        "context for the SAA's developed-international and emerging-markets allocations."
    )

    with st.container(key="endow-grid-macro-cross-asset"):
        # ── US vs. International Equity ───────────────────────────────────────────

        with st.container(key="endow-panel-macro-us-vs-international"):
            st.markdown("#### US vs. International Equity")

            try:
                with st.spinner("Loading SPY / EFA price data…"):
                    spy_raw = _load_price_series("SPY", "2004-01-01")
                    efa_raw = _load_price_series("EFA", "2004-01-01")

                aligned = pd.concat([spy_raw, efa_raw], axis=1).dropna()
                aligned.columns = ["SPY", "EFA"]
                aligned.index   = pd.to_datetime(aligned.index)

                spy_ret12 = aligned["SPY"].pct_change(252) * 100
                efa_ret12 = aligned["EFA"].pct_change(252) * 100
                spread12  = (spy_ret12 - efa_ret12).dropna()

                current_spread_pp = float(spread12.iloc[-1])

                rolling_mean_5y = spread12.rolling(252 * 5).mean()
                current_mean_5y = (
                    float(rolling_mean_5y.dropna().iloc[-1])
                    if not rolling_mean_5y.dropna().empty else 0.0
                )

                us_window = st.radio(
                    "Window", ["5Y", "10Y", "20Y", "Max"],
                    index=1, key="us_window", horizontal=True,
                )
                us_start    = _window_start(us_window)
                spread_w    = spread12[spread12.index >= pd.Timestamp(us_start)]
                mean_w      = float(spread_w.mean()) if not spread_w.empty else 0.0
                spread_sign = "+" if current_spread_pp >= 0 else ""

                fig_us = go.Figure()
                fig_us.add_trace(go.Scatter(
                    x=spread_w.index, y=spread_w.values,
                    mode="lines", name="12M return spread (%)",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_reference_line(fig_us, 0, "0 = parity", away_from=current_spread_pp)
                _add_reference_line(fig_us, mean_w, f"{us_window} mean {mean_w:+.1f}%", dash="dot")
                _add_current_annotation(
                    fig_us, current_spread_pp,
                    f"Current {spread_sign}{current_spread_pp:.1f}%",
                    clear_of=0,
                )
                _apply_style(fig_us)
                fig_us.update_yaxes(title_text="US less international (%)")
                _yr = _tight_yrange(spread_w, [current_spread_pp, 0.0, mean_w])
                if _yr:
                    fig_us.update_yaxes(range=_yr)
                fig_us.add_annotation(
                    xref="paper", yref="paper",
                    x=0.01, y=0.98,
                    text="Positive = US outperforming international",
                    showarrow=False,
                    font=dict(color="#888"),
                    xanchor="left", yanchor="top",
                )
                st.plotly_chart(labels_beside(fig_us), width='stretch')
                st.metric(
                    "Trailing 12M return spread (US − International)",
                    f"{spread_sign}{current_spread_pp:.1f}%",
                )
                _reading("US less international, 12-month", f"{spread_sign}{current_spread_pp:.1f}%",
                         None, "", spread12.index[-1], daily=True)
                st.caption(
                    f"Rolling 12-month total return spread: SPY minus EFA. "
                    f"Positive = US outperforming. {us_window} window mean: {mean_w:+.1f}%."
                )

                st.caption(interpret_us_vs_intl_spread(current_spread_pp, current_mean_5y))

            except Exception:
                logging.exception("US vs. International data load failed")
                st.error("US vs. International data unavailable. Please try again later.")

            st.divider()

        # ── Broad Trade-Weighted USD Index ────────────────────────────────────────

        with st.container(key="endow-panel-macro-dollar"):
            st.markdown("#### Broad Trade-Weighted USD Index (DTWEXBGS)")
            if dtwexbgs is not None:

                dtwex_clean    = dtwexbgs.dropna()
                current_dtwex  = float(dtwex_clean.iloc[-1])
                dtwex_since    = dtwex_clean.index[0].strftime("%b %Y")

                dtwex_1y_chg   = macro.year_change_phrase(dtwex_clean, ONE_YR_AGO)

                dtwex_window = st.radio(
                    "Window", ["5Y", "10Y", "Max"],
                    index=1, key="dtwex_window", horizontal=True,
                )
                dtwex_start    = _window_start(dtwex_window)
                _dtwex_pct = _window_pctile(dtwex_clean, current_dtwex, dtwex_start)
                dtwex_pctile_w = _dtwex_pct.value
                # The percentile's scope IN PROSE. On a fallback the label the reader
                # selected is not the basis of the number, so the caption says what is.
                dtwex_scope = (f"the {dtwex_window} window" if not _dtwex_pct.fell_back
                              else "the full series")
                dtwex_scope_short = (dtwex_window if not _dtwex_pct.fell_back
                                    else "full series")
                _pctile_scope_note(_dtwex_pct, dtwex_window, dtwex_clean)
                dtwex_data     = dtwex_clean.loc[dtwex_start:]

                fig_dtwex = go.Figure()
                _add_recession_shading(fig_dtwex, rec_periods or [], dtwex_start)
                fig_dtwex.add_trace(go.Scatter(
                    x=dtwex_data.index, y=dtwex_data.values,
                    mode="lines", name="Broad USD Index",
                    line=dict(color=_C["primary"], width=2),
                ))
                _add_current_annotation(
                    fig_dtwex, current_dtwex,
                    f"Current {current_dtwex:.1f} ({_ordinal(dtwex_pctile_w)} pct, {dtwex_scope_short})",
                )
                _apply_style(fig_dtwex)
                fig_dtwex.update_yaxes(title_text="Index Level")
                _yr = _tight_yrange(dtwex_data, [current_dtwex])
                if _yr:
                    fig_dtwex.update_yaxes(range=_yr)
                st.plotly_chart(labels_beside(fig_dtwex), width='stretch')
                st.metric("Broad USD Index (DTWEXBGS)", f"{current_dtwex:.1f}")
                _reading("Broad dollar index", f"{current_dtwex:.1f}", dtwex_pctile_w, dtwex_scope,
                         dtwex_clean.index[-1], daily=True)
                st.caption(
                    (f"{dtwex_1y_chg} · " if dtwex_1y_chg else "")
                    + f"{_ordinal(dtwex_pctile_w)} percentile of {dtwex_scope} "
                    f"(data since {dtwex_since})"
                )

                _dtwex_strength, _dtwex_impl = macro.dollar_reading(
                    dtwex_pctile_w, "series" if _dtwex_pct.fell_back else "window")

                st.caption(
                    "The Broad Trade-Weighted USD Index (DTWEXBGS) measures the value of the US dollar "
                    "against a basket of currencies of US trading partners, weighted by trade flow (goods "
                    "plus services). The basket includes major currencies (euro, yen, pound, Canadian "
                    "dollar, Swiss franc, Australian dollar) plus emerging-market currencies including "
                    "Chinese renminbi, Mexican peso, Korean won, and others. The 'broad' version "
                    "distinguishes it from the narrower DXY, which only covers six major currencies."
                )
                st.caption(
                    f"Current value of {current_dtwex:.1f} is at the {_ordinal(dtwex_pctile_w)} percentile "
                    f"of {dtwex_scope} ({_dtwex_strength}). "
                    + _dtwex_impl + " "
                    f"Dollar direction is a meaningful translation factor on the {_NON_US_PCT} non-US equity "
                    "allocation (developed and emerging sleeves). "
                    "FRED DTWEXBGS: Nominal Broad U.S. Dollar Index (goods and services)."
                )
                st.divider()
            else:
                _panel_error("Broad USD Index (DTWEXBGS)", _dtwex_err, "retry_usd")
                st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 8. SECTOR LEADERSHIP
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Sector Leadership")
    st.caption(
        "The 11 SPDR Select Sector ETFs ranked by trailing return, showing which slices "
        "of the US equity market are leading and lagging. The ranking reads recent moves "
        "and complements the structural size and style factor charts below."
    )

    _sector_prices = _load_sector_prices(ONE_YR_AGO)
    if not _sector_prices:
        st.info("Sector data unavailable.")
    else:
        _sec_rt  = trailing_returns(_sector_prices)
        _sec_win = st.radio(
            "Window", WINDOWS, index=WINDOWS.index("YTD"), horizontal=True,
            key="sector_leadership_window",
            format_func=lambda w: "1D (since prior close)" if w == "1D" else w,
        )
        _ranked = rank_sectors(_sec_rt, _sec_win)
        if _ranked.empty:
            st.info("Sector data unavailable for this window.")
        else:
            _asc = _ranked.iloc[::-1]  # ascending → highest at top of horizontal bar
            _sec_fig = go.Figure(go.Bar(
                x=(_asc[_sec_win] * 100).values,
                y=_asc["Sector"].values,
                orientation="h",
                marker_color=[_C["primary"] if v >= 0 else "#C0392B"
                              for v in _asc[_sec_win].values],
                text=[f"{v * 100:+.1f}%" for v in _asc[_sec_win].values],
                textposition="auto",
                hovertemplate="%{y}: %{x:+.2f}%<extra></extra>",
            ))
            _sec_fig.add_vline(x=0, line_dash="dash", line_color=_C["ref"], line_width=1)
            _sec_fig.update_layout(
                height=380,
                margin=dict(l=0, r=0, t=8, b=0),
                paper_bgcolor="white",
                plot_bgcolor="#FAFAFA",
                font=dict(color="#333333"),
                xaxis=dict(title=f"{_sec_win} return (%)", gridcolor="#EBEBEB", zeroline=False),
            )
            st.plotly_chart(_sec_fig, width="stretch", config={"displayModeBar": False})
            _left_out = missing_sectors_note(_ranked)
            if _left_out:
                st.caption(_left_out)

            _best, _worst = _ranked.iloc[0], _ranked.iloc[-1]
            # A sector's name is the figure here, and on a phone the stylesheet wraps it
            # rather than cut "Consumer Discretionary" off (app.py, the 640px block).
            with st.container(key="endow-sector-extremes"):
                _b_col, _w_col = st.columns(2)
                _b_col.metric(f"Best ({_sec_win})",  _best["Sector"],  f"{_best[_sec_win] * 100:+.2f}%")
                _w_col.metric(f"Worst ({_sec_win})", _worst["Sector"], f"{_worst[_sec_win] * 100:+.2f}%")
            st.caption(
                "Simple trailing total return on the dividend-adjusted close, keyed "
                "off each ETF's latest close. 1D is the move since the prior close "
                "(spans weekends: Fri → Mon)."
            )
    st.divider()

    # ═══════════════════════════════════════════════════════════════════════════
    # 9. FACTOR REGIME
    # ═══════════════════════════════════════════════════════════════════════════

    st.markdown("### Factor Regime")
    # Committed factor-data staleness surface (shared with Factor Profile / PDF).
    from src.asof import MARKET_DATA_STALE_DAYS_FACTORS as _FF_STALE
    from src.asof import staleness_note as _ff_stale_note_fn
    from src.factors import factor_frontier as _ff_frontier
    _ff_stale = _ff_stale_note_fn("Fama-French factor", _ff_frontier("us"), _FF_STALE)
    if _ff_stale:
        st.warning(_ff_stale)
    st.caption(
        "Trailing 12-month relative performance of the size and style factors. "
        "The SAA tilts toward small-cap and value; these charts show whether those "
        "tilts are currently being rewarded. Each chart overlays the academic "
        "Fama-French factor premium (long-short, the textbook factor) with a "
        "long-only ETF proxy (what a tradeable implementation captured). Above "
        "zero = the factor is outperforming over the trailing year; below zero = "
        "it is lagging. Crossings mark regime shifts."
    )

    fr_window = st.radio(
        "Lookback (chart view)", ["1Y", "3Y", "5Y", "10Y", "Max"],
        index=3, key="factor_regime_window", horizontal=True,
    )
    st.caption(
        "The lookback rescales the displayed date range of both charts together. "
        "The rolling-12M computation (trailing 252 trading days) and the percentile "
        "base (the full available history) stay fixed."
    )

    def _factor_regime_chart(
        frame: pd.DataFrame, ff_col: str, etf_col: str,
        ff_label: str, etf_label: str,
    ) -> "go.Figure | None":
        if frame is None or frame.empty:
            return None
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=frame.index, y=frame[ff_col],
            mode="lines", name=ff_label,
            line=dict(color=_C["primary"], width=2),
            connectgaps=True,
        ))
        fig.add_trace(go.Scatter(
            x=frame.index, y=frame[etf_col],
            mode="lines", name=etf_label,
            line=dict(color=_C["current"], width=2),
            connectgaps=True,
        ))
        _add_reference_line(fig, 0, "0 = factor flat over trailing year", side="left")
        _apply_style(fig)
        fig.update_layout(
            showlegend=True,
            legend=dict(orientation="h", yanchor="bottom", y=1.02,
                        xanchor="left", x=0),
        )
        fig.update_yaxes(title_text="Trailing 12M relative return (%)")
        _both = pd.concat([frame[ff_col], frame[etf_col]])
        _yr = _tight_yrange(_both, [0.0])
        if _yr:
            fig.update_yaxes(range=_yr)
        return fig

    def _last_valid(frame: pd.DataFrame, col: str):
        s = frame[col].dropna()
        return (float(s.iloc[-1]), s.index[-1]) if not s.empty else (None, None)

    def _render_factor_block(
        full_frame: pd.DataFrame, window: str,
        ff_col: str, etf_col: str, ff_label: str, etf_label: str,
        ff_metric: str, etf_metric: str, factor_name: str,
    ) -> None:
        # Display is windowed; current values and percentiles use the FULL frame.
        disp = factor_regime.filter_window(full_frame, window, TODAY)
        fig = _factor_regime_chart(disp, ff_col, etf_col, ff_label, etf_label)
        if fig is None:
            st.info("Factor data unavailable: no overlapping history in this window.")
            return
        st.plotly_chart(labels_beside(fig), width="stretch")

        ff_val,  ff_dt  = _last_valid(full_frame, ff_col)
        etf_val, etf_dt = _last_valid(full_frame, etf_col)

        def _leg_base(s: pd.Series) -> str:
            """A leg's own percentile base. The two legs' histories differ: in the demo
            IWB and IWF are priced only from April 2025, so their 12-month spreads begin
            in April 2026, and an IWM − IWB reading ranked against a few months read
            "2nd percentile of full history" beside a ~26-year Fama-French base."""
            s = s.dropna()
            if s.empty:
                return "no history"
            b0, b1 = s.index.min(), s.index.max()
            months = (b1.year - b0.year) * 12 + (b1.month - b0.month)
            span = (f"~{round((b1 - b0).days / 365)} years" if months >= 24
                    else f"{max(months, 1)} month{'s' if months != 1 else ''}")
            return f"{b0.strftime('%b %Y')}–{b1.strftime('%b %Y')}, {span}"

        _ff_base  = _leg_base(full_frame[ff_col])
        _etf_base = _leg_base(full_frame[etf_col])
        ff_pct = (
            factor_regime.factor_percentile(full_frame[ff_col].dropna(), ff_val)
            if ff_val is not None else None
        )
        etf_pct = (
            factor_regime.factor_percentile(full_frame[etf_col].dropna(), etf_val)
            if etf_val is not None else None
        )

        if ff_val is not None:
            _reading("Small less large, 12-month (SMB)" if factor_name == "size" else
                     "Value less growth, 12-month (HML)", f"{ff_val:+.1f}%", ff_pct,
                     f"since {full_frame[ff_col].dropna().index.min():%b %Y}", ff_dt, daily=True)
        _mc1, _mc2 = st.columns(2)
        with _mc1:
            st.metric(ff_metric, f"{ff_val:+.1f}%" if ff_val is not None else "—",
                      help="Trailing-12M cumulative Fama-French premium (academic long-short).")
            if ff_pct is not None:
                st.caption(f"{_ordinal(ff_pct)} percentile of its history ({_ff_base})")
        with _mc2:
            st.metric(etf_metric, f"{etf_val:+.1f}%" if etf_val is not None else "—",
                      help="Trailing-12M long-only ETF proxy relative return.")
            if etf_pct is not None:
                st.caption(f"{_ordinal(etf_pct)} percentile of its history ({_etf_base})")

        _ff_as_of  = format_long_date(ff_dt)  if ff_dt  is not None else "n/a"
        _etf_as_of = format_long_date(etf_dt) if etf_dt is not None else "n/a"
        from src.asof import data_vintage as _data_vintage
        st.caption(
            f"{_data_vintage('Fama-French factor', ff_dt.date() if ff_dt is not None else None)} "
            f"ETF proxy as of {_etf_as_of}. Each percentile is measured against its own series' "
            f"full available history (Fama-French: {_ff_base}; ETF proxy: {_etf_base}) and does "
            "not move with the lookback selector."
        )
        if ff_val is not None and etf_val is not None:
            st.caption(factor_regime.interpret_factor(
                ff_val, ff_pct, etf_val, etf_pct, factor_name,
                ff_as_of=ff_dt.date() if ff_dt is not None else None,
                proxy_as_of=etf_dt.date() if etf_dt is not None else None))

    with st.container(key="endow-grid-macro-factor-regime"):
        # ── Chart 1 — Size: Small-cap vs Large-cap ────────────────────────────────
        with st.container(key="endow-panel-macro-size"):
            st.markdown("#### Size: Small-cap vs Large-cap (trailing 12M)")
            try:
                with st.spinner("Loading size-factor data (Fama-French SMB, IWM/IWB)…"):
                    size_frame = _load_size_factor_frame()
                _render_factor_block(
                    size_frame, fr_window,
                    "ff_smb_12m", "etf_iwm_iwb_12m",
                    "Fama-French SMB", "IWM − IWB (proxy)",
                    "Fama-French SMB (12M)", "IWM − IWB proxy (12M)", "size",
                )
            except Exception:
                logging.exception("Size-factor data load failed")
                st.error("Size-factor data unavailable. Please try again later.")

            st.divider()

        # ── Chart 2 — Style: Value vs Growth ──────────────────────────────────────
        with st.container(key="endow-panel-macro-style"):
            st.markdown("#### Style: Value vs Growth (trailing 12M)")
            try:
                with st.spinner("Loading style-factor data (Fama-French HML, IWD/IWF)…"):
                    style_frame = _load_style_factor_frame()
                _render_factor_block(
                    style_frame, fr_window,
                    "ff_hml_12m", "etf_iwd_iwf_12m",
                    "Fama-French HML", "IWD − IWF (proxy)",
                    "Fama-French HML (12M)", "IWD − IWF proxy (12M)", "style",
                )
            except Exception:
                logging.exception("Style-factor data load failed")
                st.error("Style-factor data unavailable. Please try again later.")

            st.divider()

        # ── Factor Valuation sub-block — Value vs Growth ──────────────────────────
        with st.container(key="endow-panel-macro-value-spread"):
            st.markdown("#### Factor Valuation: Value vs Growth")
            st.caption(
                "Beyond performance: the *value spread* measures how cheap value is relative "
                "to growth on book-to-market, a mean-reversion-relevant signal distinct from "
                "the trailing-return charts above. It is the log ratio of book-to-market at the "
                "70th vs 30th NYSE percentiles (the same breakpoints that define HML's value and "
                "growth portfolios); wider = value unusually cheap relative to growth. Source: "
                "Ken French BE/ME breakpoints, formed annually each June."
            )
            from src.asof import MARKET_DATA_STALE_DAYS_BREAKPOINTS as _BEME_STALE
            from src.factors import beme_frontier as _beme_frontier
            _beme_stale = _ff_stale_note_fn("Book-to-market breakpoint", _beme_frontier(), _BEME_STALE)
            if _beme_stale:
                st.warning(_beme_stale)
            try:
                vspread = _load_value_spread_series()

                if vspread is None or vspread.empty:
                    st.info("Value-spread data unavailable: no breakpoint history.")
                else:
                    _vs_cur    = float(vspread.iloc[-1])
                    _vs_dt     = vspread.index[-1]
                    _vs_median = float(vspread.median())
                    _vs_pct    = factor_valuation.valuation_percentile(vspread, _vs_cur)

                    fig_vs = go.Figure()
                    fig_vs.add_trace(go.Scatter(
                        x=vspread.index, y=vspread.values,
                        mode="lines", name="Value spread",
                        line=dict(color=_C["primary"], width=2),
                    ))
                    _add_reference_line(fig_vs, _vs_median, f"Median {_vs_median:.2f}")
                    _add_current_annotation(
                        fig_vs, _vs_cur,
                        f"Current {_vs_cur:.2f} ({_ordinal(_vs_pct)} pct)",
                    )
                    _apply_style(fig_vs)
                    fig_vs.update_yaxes(title_text="Log B/M ratio, value ÷ growth")
                    _yr = _tight_yrange(vspread, [_vs_cur, _vs_median])
                    if _yr:
                        fig_vs.update_yaxes(range=_yr)
                    st.plotly_chart(labels_beside(fig_vs), width="stretch")

                    st.metric("Value spread (B/M, value vs growth)", f"{_vs_cur:.2f}")
                    _reading("Value spread (book-to-market)", f"{_vs_cur:.2f}", _vs_pct,
                             f"since {vspread.index.min():%Y}", _vs_dt)
                    st.caption(
                        f"{_ordinal(_vs_pct)} percentile of full history "
                        f"({vspread.index.min():%Y}–{vspread.index.max():%Y}); "
                        "higher = value cheaper relative to growth. Percentile is measured "
                        "against the full available history (fixed denominator), the same method "
                        "as CAPE and the performance percentiles above."
                    )
                    st.caption(factor_valuation.interpret_value_spread(_vs_cur, _vs_pct / 100.0))
                    st.caption(
                        "Annual cadence: breakpoints are formed each June from prior-fiscal-year "
                        "book equity (~1-year formation lag), so this series updates yearly, "
                        f"unlike the daily performance charts above. Latest formation: {_vs_dt:%Y}."
                    )
                    st.caption(
                        "**Size valuation is intentionally omitted.** No clean academic series "
                        "isolates size valuation, and constructing one from size-and-value-sorted "
                        "portfolios conflates the two factors. Small-caps structurally trade at "
                        "different multiples for reasons unrelated to mean reversion, so a size "
                        "\"valuation spread\" would be more misleading than informative."
                    )
            except Exception:
                logging.exception("Value-spread data load failed")
                st.error("Value-spread data unavailable. Please try again later.")

    with st.expander("Factor Regime methodology", expanded=False):
        st.caption(
            "**Fama-French legs (SMB, HML).** SMB (small-minus-big) and HML "
            "(high-minus-low book-to-market, i.e. value-minus-growth) are long-short "
            "academic factor returns from the Ken French Data Library (Dartmouth). "
            "Each is already a long-short spread, so its trailing-12-month "
            "*cumulative* return is the realized factor premium an academic "
            "long-short investor would have earned over the past year. That return "
            "compounds the daily factor returns over the most recent ~252 trading days."
        )
        st.caption(
            "**ETF proxy legs.** IWM/IWB (size) and IWD/IWF (style) are long-only "
            "Russell index funds. The relative return (small minus large, value minus "
            "growth) is each leg's trailing-12-month total return (dividend-adjusted "
            "close) differenced. This approximates the factor as a tradeable investor "
            "experiences it, net of the long-only constraint."
        )
        st.caption(
            "**Why the two lines can diverge.** The long-short academic factor and the "
            "long-only ETF spread capture the factor differently. The academic factor "
            "can short the unattractive leg, weights by book-to-market or size across "
            "the full cross-section, and ignores fees. The ETF spread is constrained to "
            "long-only Russell construction with fund-level weighting and expense ratios. "
            "Divergence between the lines reflects these implementation effects rather "
            "than a data error."
        )
        st.caption(
            "**Relation to the SAA.** The SAA's actual small-cap sleeve (AVUV) is "
            "small-*value*, so it straddles both factors at once. These charts isolate "
            "each single factor (size and style separately) for clarity; neither line "
            "alone maps one-to-one onto AVUV. Source: Ken French Data Library (SMB, HML "
            "daily); ETF dividend-adjusted close, locally cached (IWM, IWB, IWD, IWF)."
        )
        st.caption(
            "**Percentile and lookback.** Each current reading is ranked against the "
            "full available history of that same series. The percentile is the fraction "
            "of historical observations at or below the current value, the same method "
            "used elsewhere on this page (e.g. CAPE, credit spreads). The lookback "
            "selector rescales only the displayed date range; the percentile "
            "denominator is fixed to the full history and does not move with it. The "
            "percentile here measures *performance* (how strong the trailing-12M factor "
            "return is versus its own past), distinct from the *valuation* read below."
        )
        st.caption(
            "**Factor Valuation: value spread.** The valuation sub-block shows how cheap "
            "value is relative to growth, independent of trailing performance. It is the "
            "log ratio of book-to-market at the 70th vs 30th NYSE percentiles, the same "
            "breakpoints HML uses to form its value and growth portfolios. The source is the "
            "Ken French BE/ME breakpoints file (annual, formed each June, ~1-year formation "
            "lag; history to 1926). Its percentile reuses the same full-history method as "
            "the performance percentiles and CAPE. A wide spread (high percentile) means "
            "value is historically cheap relative to growth, a mean-reversion tailwind "
            "that can persist even when value has performed well recently. Size valuation "
            "is deliberately omitted, for the reasons stated beside the value-spread chart."
        )

    # The table at the top, from the panels that read. One that could not says so there.
    for _row in _glance.values():
        if _row["Latest"] == "…":
            _row.update({"Latest": "Unavailable", "Percentile": "—", "Ranked within": "—",
                         "As of": "—"})
    _draw_glance()

    st.divider()

    # ── Sources ───────────────────────────────────────────────────────────────

    with st.expander("Data sources & freshness"):
        def _fred_src(label: str, series: "pd.Series | None") -> str:
            # Each series' window as the page holds it, its first and last observation
            # read from the series it charts (#535), as the report states the HY
            # spread's (#529). The list typed "starts May 2023 (FRED restriction)" for
            # the two ICE spreads, which FRED serves over a window that moves with each
            # fetch, and "starts Jan 2003" for two more.
            if series is not None:
                held = series.dropna()
                first = format_long_date(held.index[0])
                last = format_long_date(held.index[-1])
                stored = _stored_on.get(label.split()[1])
                copy = f" · stored copy fetched {_long_date(stored)}" if stored else ""
                return f"**{label}**: first observation **{first}**, last observation **{last}**{copy}"
            return f"**{label}**: unavailable"

        def _change_note(series: "pd.Series | None") -> str:
            # A 12-month change is by month, so a month FRED has no level for leaves two
            # without one: itself, and the same month a year on.
            gaps = macro.missing_months(series) if series is not None else []
            blank = and_list([f"{m:%B %Y}" for m in gaps])
            return " · YoY change computed" + (f"; FRED has no value for {blank}" if gaps else "")

        _daily = [
            _fred_src("FRED DGS3MO (3-Month Treasury Rate)",                   dgs3mo),
            _fred_src("FRED DGS1 (1-Year Treasury Rate)",                      dgs1),
            _fred_src("FRED DGS2 (2-Year Treasury Rate)",                      dgs2),
            _fred_src("FRED DGS5 (5-Year Treasury Rate)",                      dgs5),
            _fred_src("FRED DGS7 (7-Year Treasury Rate)",                      dgs7),
            _fred_src("FRED DGS10 (10-Year Treasury Rate)",                    dgs10),
            _fred_src("FRED DGS20 (20-Year Treasury Rate)",                    dgs20),
            _fred_src("FRED DGS30 (30-Year Treasury Rate)",                    dgs30),
            _fred_src("FRED T10YIE (10-Year Breakeven Inflation)",             t10yie),
            _fred_src("FRED DFII10 (10-Year TIPS Yield, Real Rate)",          dfii10),
            _fred_src("FRED T10Y2Y (10Y−2Y Treasury spread)",                  t10y2y),
            _fred_src("FRED DFF (Fed Funds Rate)",                             dff),
            _fred_src("FRED BAMLC0A0CM (ICE BofA IG OAS)",                    ig_oas),
            _fred_src("FRED BAMLH0A0HYM2 (ICE BofA HY OAS)",                  hy_oas),
            _fred_src("FRED BAMLH0A3HYC (ICE BofA CCC OAS)",                  ccc_oas),
            _fred_src("FRED DTWEXBGS (Broad Trade-Weighted USD Index)",        dtwexbgs),
            "**ETF price series** (SPY, EFA): daily adjusted-close, locally cached in SQLite",
            "**Rate Volatility**: 21-day rolling realized vol of DGS10 daily changes, annualized (×√252); "
            "a MOVE Index proxy, since VXTLT is unavailable via public price feeds",
        ]
        _monthly = [
            _fred_src("FRED UNRATE (Unemployment Rate)",                        unrate),
            _fred_src("FRED PCEPI (PCE price index, level)",                   pce) + _change_note(pce),
            _fred_src("FRED PCEPILFE (Core PCE price index, level)",           core_pce) + _change_note(core_pce),
            _fred_src("FRED CPILFESL (Core CPI, level)",                       core_cpi) + _change_note(core_cpi),
            _fred_src("FRED CFNAIDIFF (Chicago Fed Activity Diffusion Index)", cfnai_diff) + " · ISM PMI proxy",
            "**FRED USREC** (NBER recession indicator): lags recession end by ~12 months"
            + ("" if rec_periods is not None else " · unavailable"),
            (
                f"**Shiller CAPE** ({shiller.SITE}): latest reading "
                f"**{cape_series.dropna().index[-1].strftime('%b %Y')}**, {cape_read}"
                if cape_ok else "**Shiller CAPE**: unavailable"
            ),
            (
                f"**S&P 500 trailing P/E** ({shiller.SITE}): latest reading "
                f"**{ttm_series.dropna().index[-1].strftime('%b %Y')}**, on earnings through "
                f"{ttm_through}"
                if ttm_ok else "**S&P 500 trailing P/E**: unavailable"
            ),
        ]
        _quarterly = [
            _fred_src("FRED A191RL1Q225SBEA (Real GDP QoQ ann.)",              gdp_gr)   + " · 1-2 quarter lag",
        ]

        st.markdown("**Daily**")
        st.caption("  \n".join(_daily))
        st.markdown("**Monthly**")
        st.caption("  \n".join(_monthly))
        st.markdown("**Quarterly**")
        st.caption("  \n".join(_quarterly))
        st.caption(
            "**ICE Data Indices licensing:** The ICE BofA credit spread series "
            "(BAMLH0A0HYM2, BAMLC0A0CM, BAMLH0A3HYC) are licensed by ICE Data Indices, LLC "
            "to the Federal Reserve Bank of St. Louis (FRED) for non-commercial personal, "
            "educational, or scholarly use. Display on this site is consistent with that use case."
        )
    render_footer()
