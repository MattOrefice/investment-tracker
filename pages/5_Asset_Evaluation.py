"""Asset Evaluation Framework — structured analysis for SAA candidate assets."""

import streamlit as st

st.set_page_config(page_title="Asset Evaluation", layout="wide")

import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from src import asset_evaluation as ae
from src.asof import as_of_banner, today_et
from src.charts import GRAY, NAVY, OCHRE, SLATE, correlation_bars, house_style
from src import macro
from src.prices import is_valid_ticker
from src.prose_helpers import a_or_an, places_that_add, signed
from src.ui_helpers import (figures_table, jump_links, key_figures, page_head, panel_head, panels,
                            render_footer, render_page_header, show_chart, show_legend)

_c = ae.fmt_corr
render_page_header()


TODAY = today_et().isoformat()


# ── Cached data loaders ───────────────────────────────────────────────────────

@st.cache_data(ttl=3600, show_spinner=False)
def _load_btc_returns() -> pd.Series:
    try:
        return ae.get_candidate_returns("BTC-USD", ae.SAMPLE_START)
    except Exception:
        return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_sleeve_returns() -> pd.DataFrame:
    try:
        return ae.get_sleeve_returns(ae.SAMPLE_START)
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=3600, show_spinner=False)
def _load_price_gap_note(screened: str) -> "str | None":
    return ae.price_gap_note(screened=screened)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_spy_returns() -> pd.Series:
    try:
        return ae.get_candidate_returns("SPY", ae.SAMPLE_START)
    except Exception:
        return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_candidate_returns(ticker: str) -> pd.Series:
    """Daily returns for an arbitrary candidate ticker (Candidate Screen)."""
    try:
        return ae.get_candidate_returns(ticker, ae.SAMPLE_START)
    except Exception:
        return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_univariate_table() -> pd.DataFrame:
    try:
        return ae.build_univariate_table(rf_annual=_rf_annual())
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=3600, show_spinner=False)
def _load_full_sample_correlations(
    btc_key: str, sleeve_key: str
) -> pd.Series:
    """Cache key args are string digests passed by caller to bust cache on data refresh."""
    try:
        btc = _load_btc_returns()
        slv = _load_sleeve_returns()
        if btc.empty or slv.empty:
            return pd.Series(dtype=float)
        return ae.compute_full_sample_correlations(btc, slv)
    except Exception:
        return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_rolling_correlation() -> pd.Series:
    try:
        btc = _load_btc_returns()
        spy = _load_spy_returns()
        if btc.empty or spy.empty:
            return pd.Series(dtype=float)
        return ae.compute_rolling_correlation(btc, spy, window=60)
    except Exception:
        return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_weekly_correlations() -> pd.Series:
    try:
        btc = _load_btc_returns()
        slv = _load_sleeve_returns()
        if btc.empty or slv.empty:
            return pd.Series(dtype=float)
        return ae.compute_weekly_correlations(btc, slv)
    except Exception:
        return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _load_risk_free():
    """(rate, reason): the sample's average 3-month Treasury bill rate (audit item
    15a), or None and why there is none."""
    try:
        btc = _load_btc_returns()
        slv = _load_sleeve_returns()
        if btc.empty or slv.empty:
            return None, "the return series are empty"
        return ae.sample_risk_free(btc, slv), None
    except Exception as exc:
        return None, str(exc)


def _rf_annual() -> float:
    _r = _load_risk_free()[0]
    return _r.annual if _r is not None else float("nan")


@st.cache_data(ttl=3600, show_spinner=False)
def _load_mv_analysis() -> dict:
    try:
        btc = _load_btc_returns()
        slv = _load_sleeve_returns()
        if btc.empty or slv.empty or _load_risk_free()[0] is None:
            return {}
        return ae.compute_mv_analysis(btc, slv, _rf_annual())
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def _load_marginal_sharpe_curve() -> pd.DataFrame:
    try:
        btc = _load_btc_returns()
        slv = _load_sleeve_returns()
        if btc.empty or slv.empty or _load_risk_free()[0] is None:
            return pd.DataFrame()
        return ae.compute_marginal_sharpe_curve(btc, slv, ae.sleeve_weights(), _rf_annual())
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=3600, show_spinner=False)
def _load_drawdown_sensitivity() -> pd.DataFrame:
    try:
        btc = _load_btc_returns()
        slv = _load_sleeve_returns()
        if btc.empty or slv.empty or _load_risk_free()[0] is None:
            return pd.DataFrame()
        return ae.compute_drawdown_sensitivity(btc, slv, ae.sleeve_weights(), rf_annual=_rf_annual())
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=7200, show_spinner=False)
def _load_regime_conditional_correlation() -> pd.DataFrame:
    try:
        btc = _load_btc_returns()
        spy = _load_spy_returns()
        if btc.empty or spy.empty:
            return pd.DataFrame()
        return ae.compute_regime_conditional_correlation(btc, spy, ae.SAMPLE_START)
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=7200, show_spinner=False)
def _load_recessions() -> "tuple[list, str | None]":
    """(periods, stored_on). Past FRED's wait (#435) the shading comes from the stored
    USREC copy, and stored_on is the date it was fetched; None for today's series."""
    try:
        usrec, stored_on = macro.series_or_stored("USREC", "1945-01-01")
        return macro.recession_periods(usrec, ae.SAMPLE_START, TODAY), stored_on
    except Exception:
        return [], None


def _load_recession_periods() -> list:
    return _load_recessions()[0]


# ── Page ─────────────────────────────────────────────────────────────────────

# The case study's sections, in the order the page renders them. Each heading and each
# reference to a section takes its number from here.
_SECTIONS = (
    "Univariate Statistics",
    "Full-Sample Correlation vs SAA Sleeves",
    "Rolling 60-Day Correlation: BTC vs SPY",
    "Robustness: Daily vs Weekly Correlations",
    "Mean-Variance: Unconstrained Tangency",
    "Mean-Variance: Constrained Tangency (max 25%)",
    "Marginal Sharpe Contribution",
    "Drawdown Sensitivity",
    "Regime-Conditional Correlation",
    "Decision Framework Summary",
)


def _section(title: str):
    return panel_head(f"{_SECTIONS.index(title) + 1}. {title}")


def _over_time(series: pd.Series, name: str, recessions: list, *, average=None) -> go.Figure:
    """A rolling correlation from -1 to 1, with recessions shaded and zero marked."""
    fig = go.Figure(go.Scatter(x=series.index, y=series.values, mode="lines", name=name,
                               line=dict(color=NAVY, width=1.75)))
    for start, end in recessions:
        fig.add_vrect(x0=str(start), x1=str(end), fillcolor=SLATE, opacity=0.12, line_width=0,
                      layer="below")
    fig.add_hline(y=0, line_dash="dash", line_color=GRAY, line_width=1)
    if average is not None:
        fig.add_hline(y=average, line_dash="dot", line_color=OCHRE, line_width=1.5)
    house_style(fig)
    fig.update_layout(margin_t=8, showlegend=False, hovermode="x unified")
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(range=[-1.05, 1.05], zeroline=False)
    return fig


def _table(frame: pd.DataFrame, key: str, formats: dict, **looks) -> None:
    """A frame of numbers as the page prints it: each column by its own format, and a dash
    where there is none."""
    figures_table(pd.DataFrame({
        column: [("—" if isinstance(v, float) and np.isnan(v) else
                  formats[column](v) if column in formats else str(v)) for v in frame[column]]
        for column in frame.columns}, index=frame.index), key, **looks)


def _percent(v: float) -> str:
    return f"{v:.1%}"


def _two_places(v: float) -> str:
    return f"{v:.2f}"


# 1. Header
page_head("Asset Evaluation Framework",
          "How a new asset is judged against the SAA, worked through for Bitcoin."
          ).caption(as_of_banner())
_links, _how, _method = panels("thirds", "evaluation-notes", "links", "how", "method")
with _links:
    jump_links("Candidate Correlation Screen", "Case Study: Bitcoin",
               *(f"{n}. {title}" for n, title in enumerate(_SECTIONS, start=1)))

# 2. How to read this page
col = st.container()
with col:
    with _how.expander("How to read this page", expanded=False):
        st.markdown(
            "The **candidate correlation screen** takes any ticker and shows how closely it "
            "has moved with each SAA sleeve. The **case study** puts Bitcoin through the "
            "whole framework, which describes the 2018–present sample and forecasts "
            "nothing.\n\n"
            "- **The asset alone** (section 1): annualized return and volatility, Sharpe ratio, "
            "maximum drawdown, skewness (tail asymmetry), and excess kurtosis (fat tails "
            "against a normal distribution).\n"
            "- **Correlation** (sections 2, 3, 4, and 9): with each sleeve over the full "
            "sample, with SPY over rolling 60-day windows, daily against weekly, and by phase "
            "of the business cycle. A correlation that looks low on average can rise toward 1 "
            "in market stress, when diversification is most needed.\n"
            "- **Mean-variance** (sections 5 and 6): the maximum-Sharpe portfolio with and "
            "without the asset. It is a sanity check, not an allocation: its weights swing "
            "with small errors in the estimated returns (Michaud 1989), and without limits it "
            "takes short positions no one could hold. The version capped at 25% a sleeve is "
            "the more realistic one.\n"
            "- **The actual portfolio** (sections 7 and 8): what adding the asset to the SAA's "
            "own weights does to the Sharpe ratio and to the worst falls. This is the main "
            "test.\n"
            "- **The decision** (section 10): the conclusion, which also weighs what a Sharpe "
            "ratio leaves out: liquidity, tax, operational complexity, and fit with the "
            "mandate. A better Sharpe ratio is necessary for inclusion and does not justify "
            "it on its own.\n\n"
            "**Sample start:** 2018-01-01. Earlier BTC history exists but covers only one "
            "bull market. Starting from 2018 captures the 2018 bear, the 2020 COVID crash, "
            "the 2021 peak, and the 2022 drawdown, which together give a more complete picture "
            "of the asset's behavior."
        )

# 2.5 Candidate Correlation Screen (generic — any ticker)
col = st.container()
with col:
    with panel_head("Candidate Correlation Screen"):
        cand_ticker = st.text_input("Candidate ticker", value="QQQ", key="cand_ticker",
                                    label_visibility="collapsed", width=210,
                                    placeholder="Any ticker").strip().upper()

    _scr_sleeves = _load_sleeve_returns()
    _scr_recessions = _load_recession_periods()

    if not cand_ticker:
        st.info("Enter a ticker to screen its correlation to the SAA sleeves.")
    elif not is_valid_ticker(cand_ticker):
        # Rejected on FORMAT, before any request. Distinct from the
        # "fetched but found nothing" case below: this input could not be a
        # symbol at all, so say that rather than blaming the connection.
        # The echo is truncated and code-quoted: st.warning escapes HTML, but
        # this box is on the public demo, so reflecting an arbitrary-length
        # string back at the page earns nothing.
        _shown = cand_ticker[:20] + ("…" if len(cand_ticker) > 20 else "")
        st.warning(
            f"`{_shown}` isn't a valid ticker format. Use an exchange-listed "
            "symbol of up to 15 characters (e.g. QQQ, TLT, BRK-B): letters, "
            "digits, and `.` `-` `=` `^` only."
        )
    elif _scr_sleeves.empty:
        st.warning("Sleeve benchmark prices unavailable. Check the connection or API limits.")
    else:
        with st.spinner(f"Screening {cand_ticker}…"):
            cand_ret = _load_candidate_returns(cand_ticker)

        if cand_ret.empty:
            st.warning(
                f"Couldn't fetch data for **{cand_ticker}**. Check the symbol "
                "(e.g. QQQ, TLT, GLD, VNQ) and use a valid exchange-listed ticker."
            )
        else:
            per_sleeve = ae.compute_full_sample_correlations(cand_ret, _scr_sleeves)
            per_sleeve = per_sleeve.reindex(ae.sleeve_names()).dropna()

            if per_sleeve.empty:
                st.warning(f"Not enough overlapping history to correlate {cand_ticker}.")
            else:
                avg_corr = float(per_sleeve.mean())

                _bars, _rolling, _reading = panels(
                    "thirds", "evaluation-screen", "bars", "rolling", "average")
                with _bars:
                    # (a) Per-sleeve correlation — the headline
                    show_legend({f"{cand_ticker} with each sleeve, full sample": None})
                    show_chart(correlation_bars(per_sleeve), "evaluation-screen",
                               config={"displayModeBar": False})

                with _reading:
                    # (b) Average + verdict
                    with st.container(key="fs-figure-evaluation-screen"):
                        st.metric("Avg correlation to SAA sleeves", signed(avg_corr, 2))
                    st.markdown(
                        ae.interpret_candidate_diversification(avg_corr, per_sleeve, cand_ticker)
                    )

                with _rolling:
                    # (c) Rolling candidate-to-sleeves average over time
                    roll_set = ae.rolling_correlation_to_set(cand_ret, _scr_sleeves, window=60)
                    if not roll_set.empty:
                        _rs_cur = float(roll_set.iloc[-1])
                        show_legend({f"{cand_ticker} with the sleeves, rolling 60 days": NAVY,
                                     f"Full-sample average {signed(avg_corr, 2)}": OCHRE})
                        show_chart(_over_time(roll_set, f"{cand_ticker} 60d avg corr to sleeves",
                                              _scr_recessions, average=avg_corr),
                                   "evaluation-screen-rolling", config={"displayModeBar": False})
                        st.caption(
                            f"{cand_ticker}'s average rolling 60-day correlation to the "
                            f"{len(_scr_sleeves.columns)} SAA "
                            f"sleeves (recession-shaded). Current ρ ≈ {signed(_rs_cur, 2)} vs the "
                            f"full-sample average of {signed(avg_corr, 2)}. A line that rises in the "
                            "shaded stress windows means the candidate's diversification weakens "
                            "when it is most needed."
                        )

                # (d) Stress-vs-normal: regime-conditional correlation vs SPY (section 9's helper)
                _spy = _load_spy_returns()
                if not _spy.empty:
                    try:
                        _reg = ae.compute_regime_conditional_correlation(
                            cand_ret, _spy, ae.SAMPLE_START
                        )
                        if not _reg.empty and _reg["Correlation"].notna().any():
                            with _reading:
                                show_legend({f"{cand_ticker} with SPY, by regime": None})
                                _table(_reg.set_index("Regime").rename(
                                           columns={"N Obs": "Trading days"}),
                                       "evaluation-screen-regimes",
                                       {"Correlation": _two_places,
                                        "Trading days": lambda v: f"{v:,.0f}"})
                                st.caption(
                                    f"{cand_ticker} vs SPY Pearson correlation conditioned on the "
                                    "NBER cycle phase (FRED USREC/T10Y2Y/UNRATE). A recession "
                                    "or late-cycle reading above the mid-cycle one means the "
                                    "candidate couples to equities in stress."
                                )
                    except Exception:
                        logging.exception("the correlation by regime failed for %s", cand_ticker)
                        _reading.caption(
                            f"{cand_ticker}'s correlation by regime could not be computed.")

                _bars.caption(
                    "Correlations look back, over equity trading days since 2018. The screen "
                    "measures overlap with the SAA and nothing else: a low correlation is "
                    "necessary for inclusion but does not justify it on its own."
                )

# 3. Case Study header
col = st.container()
with col:
    panel_head("Case Study: Bitcoin")
    # The answer before the work: section 10's own sentence.
    st.markdown(f"{ae.verdict(_load_rolling_correlation())} Section 10 gives the reasons, and "
                "what would change them.")
    st.caption(f"BTC-USD, {ae.SAMPLE_START} to present, daily returns, 252-day annualization.")
    _figures = st.container()

# ── Load all data up front ────────────────────────────────────────────────────

btc_ret  = _load_btc_returns()
slv_ret  = _load_sleeve_returns()
def _rf_line() -> str:
    """The rate this page's Sharpe figures use, and where it came from."""
    from src import risk_free
    _r, _why = _load_risk_free()
    if _r is None:
        return (f"not available ({_why}), so the Sharpe figures and the mean-variance "
                "analysis are not shown.")
    return risk_free.describe(_r, name_series=True, window="the sample's own window") + "."


uni_tbl  = _load_univariate_table()
corr     = _load_full_sample_correlations(
    btc_key=TODAY,   # daily cache bust key
    sleeve_key=TODAY,
)
rolling_corr = _load_rolling_correlation()
weekly_corr  = _load_weekly_correlations()
mv           = _load_mv_analysis()
msc          = _load_marginal_sharpe_curve()
dd_sens      = _load_drawdown_sensitivity()
recession_periods = _load_recession_periods()


def _stored_fred_note() -> "str | None":
    """Which FRED series this page shows as stored copies, and the date each was
    fetched (#435): past the wait, the page renders what is stored rather than hold on
    FRED. The risk-free rate says so in its own line."""
    stored = {}
    if _load_recessions()[1]:
        stored["USREC (recession shading)"] = _load_recessions()[1]
    for sid, on in _load_regime_conditional_correlation().attrs.get("fred_stored", {}).items():
        stored[f"{sid} (regime table)"] = on
    if not stored:
        return None
    from src.asof import format_long_date
    return (f"Today's FRED data did not arrive within {macro.PAGE_WAIT_SECONDS:.0f} "
            "seconds, so these are shown as stored, with the date each was fetched: "
            + "; ".join(f"{k}, {format_long_date(v)}" for k, v in stored.items())
            + ". The fetch continues in the background; reload the page to read it.")


_fred_note = _stored_fred_note()
if _fred_note:
    col = st.container()
    with col:
        st.info(_fred_note)

# A close the book lacks inside the history of a ticker read above, named with its
# date. Cached as the series are, so the note describes the data the figures came from.
_gap_note = _load_price_gap_note(cand_ticker)
if _gap_note:
    col = st.container()
    with col:
        st.info(_gap_note)
_left_out = None if slv_ret.empty else ae.sleeves_left_out(slv_ret.columns)
if _left_out:
    col = st.container()
    with col:
        st.warning(_left_out)

data_ok = not btc_ret.empty and not slv_ret.empty

if not data_ok:
    col = st.container()
    with col:
        st.warning(
            "Price data unavailable. Check the internet connection or API rate limits. "
            "All sections below require BTC-USD and sleeve benchmark prices."
        )
    render_footer()
    st.stop()

# The case study's first nine sections, three to a row: the asset alone and beside the
# sleeves, what an optimizer does with it, and what it does to the portfolio.
_univariate, _correlation, _rolling_panel = panels(
    "thirds", "evaluation-asset", "univariate", "correlation", "rolling")
_weekly, _unconstrained, _constrained = panels(
    "thirds", "evaluation-optimizer", "weekly", "unconstrained", "constrained")
_marginal, _drawdowns, _regimes = panels(
    "thirds", "evaluation-portfolio", "marginal", "drawdowns", "regimes")

col = _univariate
with col:
    _section("Univariate Statistics")

    if uni_tbl.empty:
        st.info("Univariate table unavailable.")
    else:
        _table(uni_tbl.rename_axis("Asset").rename(columns={
            "ann_return":   "Return",
            "ann_vol":      "Volatility",
            "sharpe":       "Sharpe",
            "max_drawdown": "Drawdown",
            "skewness":     "Skewness",
            "kurtosis":     "Kurtosis",
        }), "evaluation-univariate", {
            "Return": _percent, "Volatility": _percent, "Sharpe": _two_places,
            "Drawdown": _percent, "Skewness": _two_places, "Kurtosis": _two_places})
        st.caption("Return and volatility are annualized, and the drawdown is the deepest in the "
                   "sample. Kurtosis is the excess over a normal distribution's.")
        # Why a row's Sharpe ratio, skewness and kurtosis are "—" when its returns never
        # move (#678, #690).
        _never_moves_note = ae.never_moves_note(uni_tbl)
        if _never_moves_note:
            st.caption(_never_moves_note)

# ── 5b. Full-sample correlation heatmap ───────────────────────────────────────

col = _correlation
with col:
    _section("Full-Sample Correlation vs SAA Sleeves")

    if corr.empty:
        st.info("Correlation data unavailable.")
    else:
        show_chart(correlation_bars(corr.reindex(ae.sleeve_names())), "evaluation-correlation",
                   config={"displayModeBar": False})

        # Prose paragraph
        btc_spy_corr  = float(corr.get("US Large Core", float("nan")))
        highest_sleeve = corr.idxmax()
        highest_val    = float(corr.max())
        lowest_sleeve  = corr.idxmin()
        lowest_val     = float(corr.min())
        fi_corr        = float(corr.get("Core Fixed Income", float("nan")))
        ra_corr        = float(corr.get("Real Assets", float("nan")))

        # The figures, whatever they are. Above 0.3 this opened "contradicts the
        # uncorrelated-alternative narrative that dominated pre-2020 institutional thinking
        # on Bitcoin", a claim about what institutions thought that cited nothing.
        spy_note = ("" if np.isnan(btc_spy_corr) else
                    f"BTC's correlation with US Large Core since 2018 is {_c(btc_spy_corr, '+')}. ")
        hi_lo_note = (f"The highest is with {highest_sleeve} ({_c(highest_val, '+')}) and the "
                      f"lowest with {lowest_sleeve} ({_c(lowest_val, '+')}). ")

        # The figure, with no reading of it: "is near zero, which is consistent with
        # Bitcoin offering some diversification relative to duration" printed whatever
        # the correlation was (#425). Named once: as the lowest it was printed twice.
        fi_note = ""
        if (not np.isnan(fi_corr)
                and "Core Fixed Income" not in (highest_sleeve, lowest_sleeve)):
            fi_note = f"The Core Fixed Income correlation is {_c(fi_corr)}. "
        fi_note += ("A full-sample correlation says nothing about behavior during equity "
                    "stress, which sections 8 and 9 read. ")

        ra_note = ""
        if not np.isnan(ra_corr):
            ra_note = (
                f"The Real Assets correlation ({_c(ra_corr)}) is relevant to the 'digital gold' "
                "thesis: if Bitcoin were an inflation hedge or commodity substitute, "
                "one would expect higher co-movement with this sleeve. "
            )

        st.markdown(spy_note + hi_lo_note + fi_note + ra_note)

# ── 5c. Rolling 60-day BTC-SPY correlation ────────────────────────────────────

col = _rolling_panel
with col:
    _section("Rolling 60-Day Correlation: BTC vs SPY")

    if rolling_corr.empty:
        st.info("Rolling correlation data unavailable.")
    else:
        show_chart(_over_time(rolling_corr, "BTC-SPY 60d corr", recession_periods),
                   "evaluation-rolling", config={"displayModeBar": False})

        # The two averages, as the PDF states them since #600, and no reading of them
        # (#601): rolling_averages_sentence says what the paragraph said before.
        _averages = ae.rolling_averages_sentence(*ae.pre_post_2020(rolling_corr)[:2])
        if _averages:
            st.markdown(_averages)

# ── 5d. Robustness: weekly correlations ───────────────────────────────────────

col = _weekly
with col:
    _section("Robustness: Daily vs Weekly Correlations")

    if corr.empty or weekly_corr.empty:
        st.info("Correlation data unavailable.")
    else:
        _rb_names = ae.sleeve_names()
        daily_corr  = corr.reindex(_rb_names)
        weekly_corr_aligned = weekly_corr.reindex(_rb_names)
        diff_corr   = weekly_corr_aligned - daily_corr

        _table(pd.DataFrame({
            "Daily":      daily_corr.values,
            "Weekly":     weekly_corr_aligned.values,
            "Difference": diff_corr.values,
        }, index=pd.Index(_rb_names, name="Sleeve")), "evaluation-weekly",
            {"Daily": _c, "Weekly": _c, "Difference": lambda v: _c(v, "+")})

        st.markdown(
            "Weekly correlation uses Friday-to-Friday compounded returns to reduce "
            "the effect of asynchronous trading across markets: BTC trades continuously, "
            "while equity benchmarks observe exchange hours and holiday schedules. "
            "Small differences between daily and weekly estimates indicate the results "
            "are not driven by microstructure noise; large differences would suggest "
            "settlement lags or thin-market days materially distort the daily figure."
        )

        # Which sleeves' differences are positive, read from the table (#425). This said
        # "TIPS shows the only positive daily-to-weekly difference" whenever TIPS's was
        # positive, whatever the others were, and followed it with an explanation and a
        # verdict ("the overall robustness conclusion stands") that read no figure.
        _only_positive = ae.only_positive_difference(diff_corr)
        if _only_positive:
            st.markdown(_only_positive)

# ── 5e. MV optimization — unconstrained ───────────────────────────────────────

col = _unconstrained
with col:
    _section("Mean-Variance: Unconstrained Tangency")

    if not mv:
        st.info("Mean-variance analysis unavailable.")
    else:
        sleeves_list = mv["sleeves"]
        w_unc_no   = mv["w_unc_no"]
        w_unc_with = mv["w_unc_with"]   # length = n_sleeves + 1 (BTC last)
        sharpe_unc_no   = mv["sharpe_unc_no"]
        sharpe_unc_with = mv["sharpe_unc_with"]

        _table(pd.DataFrame({
            "Without BTC": list(w_unc_no) + [float("nan")],
            "With BTC":    list(w_unc_with),
        }, index=pd.Index(sleeves_list + ["BTC"], name="Sleeve")), "evaluation-unconstrained",
            {"Without BTC": _percent, "With BTC": _percent}, rule_above=("BTC",))
        st.markdown(
            "The unconstrained tangency portfolio assigns extreme long/short positions "
            "because small estimation errors in expected returns are magnified through matrix "
            "inversion. The table shows which assets dominate the tangency frontier in "
            "mean-variance space; its weights are not actionable allocations."
        )
        st.markdown(
            f"**Sharpe ratio:** {sharpe_unc_no:.3f} without Bitcoin and {sharpe_unc_with:.3f} "
            f"with it, a change of {sharpe_unc_with - sharpe_unc_no:+.3f}.")
        st.caption(
            "Unconstrained Sharpe = √[(μ−rf)'Σ⁻¹(μ−rf)] × √252, "
            "the theoretical maximum of the unconstrained efficient frontier. "
            "The normalized weights indicate direction only."
        )

        st.caption(
            "Unconstrained optimization is presented for completeness. "
            "The constrained result in the next section is the operationally relevant case."
        )

# ── 5f. MV optimization — constrained ────────────────────────────────────────

col = _constrained
with col:
    _section("Mean-Variance: Constrained Tangency (max 25%)")

    if not mv:
        st.info("Mean-variance analysis unavailable.")
    else:
        sleeves_list = mv["sleeves"]
        w_con_no    = mv["w_con_no"]
        w_con_with  = mv["w_con_with"]
        sharpe_con_no   = mv["sharpe_con_no"]
        sharpe_con_with = mv["sharpe_con_with"]
        delta_sharpe_con = sharpe_con_with - sharpe_con_no
        _years = (btc_ret.index[-1] - btc_ret.index[0]).days / 365.25
        _years_s = f"{_years:.1f}"

        _table(pd.DataFrame({
            "Without BTC": list(w_con_no) + [float("nan")],
            "With BTC":    list(w_con_with),
        }, index=pd.Index(sleeves_list + ["BTC"], name="Sleeve")), "evaluation-constrained",
            {"Without BTC": _percent, "With BTC": _percent}, rule_above=("BTC",))
        st.caption(
            "With a 25% per-sleeve cap, the constraint Σw=1 is feasible for any universe of "
            "four or more assets (4×25%=100%), so the optimizer can concentrate weights by "
            "Sharpe contribution rather than fill them uniformly."
        )

        btc_wt_con = float(mv["w_con_with"][-1])
        if btc_wt_con >= 0.249:
            btc_wt_note = (
                "the mean-variance optimizer fills Bitcoin to its 25% cap, "
                "driven by BTC's exceptional sample-period realized return, which is "
                "not a forward-looking expected return"
            )
        else:
            btc_wt_note = (
                f"the mean-variance optimizer assigns Bitcoin a {btc_wt_con:.1%} weight"
            )

        _dp = places_that_add([sharpe_con_with, -sharpe_con_no], delta_sharpe_con, least=3)
        st.markdown(
            f"Under realistic institutional constraints (max 25% per sleeve), "
            f"{btc_wt_note}. "
            f"The constrained Sharpe is {sharpe_con_no:.{_dp}f} (without BTC) "
            f"and {sharpe_con_with:.{_dp}f} (with BTC), a change of {delta_sharpe_con:+.{_dp}f}. "
            "This result is driven by BTC's high sample return. "
            "It does not account for estimation error in the mean, which is extremely large "
            f"for {a_or_an(_years_s)} {_years_s}-year history of a volatile, regime-shifting asset. "
            "Section 7's SAA-anchored marginal contribution analysis is the primary "
            "analytical frame."
        )
        st.caption(
            f"The {btc_wt_con:.1%} allocation is the sample-period mean-variance optimum. "
            "It does not account for tax treatment, operational complexity, liquidity "
            "constraints, or out-of-sample expected-return shrinkage. The decision framework "
            "in Section 10 weighs the first three; it does not model shrinkage."
        )

# ── 5g. Marginal Sharpe curve ─────────────────────────────────────────────────

col = _marginal
with col:
    _head = _section("Marginal Sharpe Contribution")

    if msc.empty:
        st.info("Marginal Sharpe curve unavailable.")
    else:
        fig_msc = go.Figure()
        fig_msc.add_trace(go.Scatter(
            x=msc["btc_alloc"] * 100,
            y=msc["sharpe"],
            mode="lines+markers",
            line=dict(color=NAVY, width=2),
            marker=dict(size=8),
            name="Portfolio Sharpe",
            hovertemplate="%{x:.1f}% Bitcoin: Sharpe %{y:.3f}<extra></extra>",
        ))
        house_style(fig_msc)
        fig_msc.update_layout(margin_t=8)
        fig_msc.update_xaxes(ticksuffix="%", showgrid=False)
        show_legend({"Portfolio Sharpe ratio, by share in Bitcoin": None}, into=_head)
        show_chart(fig_msc, "evaluation-marginal", config={"displayModeBar": False})
        st.markdown(
            "This curve is mechanical, not predictive. Any asset with exceptional realized "
            "returns over a sample period will produce a monotonically increasing Sharpe "
            "contribution curve at low allocations, so the shape itself is not evidence of "
            "an attractive forward-looking opportunity."
        )

        sharpe_0   = float(msc.loc[msc["btc_alloc"] == msc["btc_alloc"].min(), "sharpe"].iloc[0])
        sharpe_max = float(msc["sharpe"].max())
        btc_at_max = float(msc.loc[msc["sharpe"].idxmax(), "btc_alloc"]) * 100
        monotone   = all(
            msc["sharpe"].iloc[i] <= msc["sharpe"].iloc[i + 1]
            for i in range(len(msc) - 1)
        )

        if monotone:
            curve_desc = (
                f"The Sharpe curve is monotonically increasing across the BTC allocation range, "
                f"rising from {sharpe_0:.3f} at 0.0% BTC to {sharpe_max:.3f} at {btc_at_max:.1f}% BTC. "
                "Each incremental unit of BTC improves the risk-adjusted portfolio "
                "return within this allocation range, driven primarily by BTC's high realized "
                "return over the sample period."
            )
        else:
            curve_desc = (
                f"The Sharpe curve peaks at {btc_at_max:.0f}% BTC allocation ({sharpe_max:.3f}), "
                f"against {sharpe_0:.3f} at 0%. "
                "Beyond the peak, BTC's volatility begins to dominate and erodes risk-adjusted returns."
            )

        st.markdown(
            curve_desc
            + " The curve reflects sample-period arithmetic: BTC's realized return since 2018 "
            "is exceptional and is not an expected return for forward-looking "
            "allocation decisions."
        )

# ── 5h. Drawdown sensitivity ──────────────────────────────────────────────────

col = _drawdowns
with col:
    _section("Drawdown Sensitivity")

    if dd_sens.empty:
        st.info("Drawdown sensitivity data unavailable.")
    else:
        _table(dd_sens.set_index("BTC Alloc").rename_axis("Bitcoin").rename(
            columns={"CAGR": "Return", "Max DD": "Drawdown", "2022 MDD": "In 2022"}),
            "evaluation-drawdowns", {"Return": _percent, "Drawdown": _percent,
                                     "Sharpe": _two_places, "In 2022": _percent},
            strong=("In 2022",))
        st.caption("Return is annualized. Drawdown is the portfolio's deepest over the sample, "
                   "and then within calendar 2022.")

        # Compute incremental max DD at 10% BTC vs 0%
        dd_0_row  = dd_sens[dd_sens["BTC Alloc"] == "0.0%"]
        dd_10_row = dd_sens[dd_sens["BTC Alloc"] == "10.0%"]
        dd_note = ""
        # 2022 from the book's own prices, stated once: each series' calendar-year return
        # (#425, decided by the owner on October 15, 2026). Bitcoin's 2022 fall printed
        # twice here as a peak-to-trough decline within the year, and again in 5j's
        # bullet as its 2022 drawdown; 5j now leaves 2022 to this paragraph. Equities and
        # bonds are the naive benchmark's two legs (#406 item 6).
        from src.benchmarks import NAIVE_60_40
        (_eq_t, _), (_bd_t, _) = NAIVE_60_40
        _r22 = {_eq_t: ae.return_in_year(_load_candidate_returns(_eq_t)),
                _bd_t: ae.return_in_year(_load_candidate_returns(_bd_t)),
                "BTC": ae.return_in_year(btc_ret)}
        if not dd_0_row.empty and not dd_10_row.empty:
            dd_0   = float(dd_0_row["Max DD"].iloc[0])
            dd_10  = float(dd_10_row["Max DD"].iloc[0])
            mdd22_0  = float(dd_0_row["2022 MDD"].iloc[0])
            mdd22_10 = float(dd_10_row["2022 MDD"].iloc[0])
            _dd_verb = ("deepens" if dd_10 < dd_0 else "narrows" if dd_10 > dd_0
                        else "leaves unchanged")
            dd_note = (
                f"Adding a 10% BTC allocation {_dd_verb} portfolio maximum drawdown "
                f"from {dd_0:.1%} to {dd_10:.1%} over the full sample. "
                f"Within calendar 2022, the portfolio's maximum drawdown shifts from "
                f"{mdd22_0:.1%} (0% BTC) to {mdd22_10:.1%} (10% BTC). "
            )

        # "All at the same time ... That eliminated any diversification benefit and
        # amplified drawdown" printed whatever the figures were. The joint-stress
        # sentence now renders only when all three fell over the year.
        st.markdown(
            dd_note
            + "2022 is the most important stress-test period for evaluating Bitcoin's "
            "portfolio impact. "
            + ae.stress_2022_sentences(_r22)
        )

# ── 5i. Regime-conditional correlation ───────────────────────────────────────

col = _regimes
with col:
    _section("Regime-Conditional Correlation")

    try:
        regime_corr = _load_regime_conditional_correlation()
        if regime_corr.empty:
            st.info("Regime data unavailable: it requires a FRED API key.")
        else:
            _table(regime_corr.set_index("Regime").rename(columns={"N Obs": "Trading days"}),
                   "evaluation-regimes", {"Correlation": _two_places,
                                          "Trading days": lambda v: f"{v:,.0f}"})

            st.markdown(ae.regime_correlation_reading(regime_corr))
            st.caption("Each day's regime is the Macro page classifier's: FRED USREC, T10Y2Y "
                       "and UNRATE.")

    except Exception:
        st.info("Regime data unavailable: it requires a FRED API key.")

# ── The asset in six figures ─────────────────────────────────────────────────

with _figures:
    _btc = uni_tbl.iloc[0] if not uni_tbl.empty else None
    _with_equity = float(corr.get("US Large Core", float("nan"))) if not corr.empty else float("nan")
    _ten = dd_sens[dd_sens["BTC Alloc"] == "10.0%"] if not dd_sens.empty else dd_sens
    key_figures("evaluation", [
        ("Annualized return", "—" if _btc is None else _percent(_btc["ann_return"]), "Bitcoin"),
        ("Annualized volatility", "—" if _btc is None else _percent(_btc["ann_vol"]), "Bitcoin"),
        ("Sharpe ratio", "—" if _btc is None or np.isnan(_btc["sharpe"]) else
         _two_places(_btc["sharpe"]), "Bitcoin"),
        ("Maximum drawdown", "—" if _btc is None else _percent(_btc["max_drawdown"]), "Bitcoin"),
        ("Correlation with US Large Core", "—" if np.isnan(_with_equity) else _c(_with_equity, "+"),
         "Full sample, daily"),
        ("Portfolio drawdown at 10%", "—" if _ten.empty else _percent(float(_ten["Max DD"].iloc[0])),
         "With a tenth in Bitcoin"),
    ])

# ── 5j. Decision framework summary ───────────────────────────────────────────

col = st.container()
with col:
    _section("Decision Framework Summary")

    # Build argument lists dynamically
    args_for: list[str] = []
    args_against: list[str] = []

    # The case the marginal-Sharpe curve (section 5g) makes, read as the PDF reads it
    # (#629): the curve's best weight above 0% against its 0% point. It compared the 10%
    # point alone, which #426 had already moved the PDF off.
    _sharpe_case, _ = ae.sharpe_argument(msc, mv)
    if _sharpe_case:
        args_for.append(_sharpe_case)

    if not corr.empty:
        low_corr_sleeves = [s for s in ae.sleeve_names() if not np.isnan(corr.get(s, float("nan"))) and corr[s] < 0.1]
        for s in low_corr_sleeves:
            args_for.append(f"Low correlation ({_c(corr[s])}) with {s}")

        btc_spy_j = float(corr.get("US Large Core", float("nan")))
        _equity_like = ae.equity_like_argument(btc_spy_j)
        if _equity_like:
            args_against.append(_equity_like)

    # The drawdown bullet's inputs, built as the PDF builds them (src/reports.py).
    _max_drawdown, _drawdown_argument = ae.max_drawdown, ae.drawdown_argument
    _port: dict = {}
    if not dd_sens.empty:
        _b, _t = dd_sens.iloc[0], dd_sens.iloc[-1]
        if not np.isnan(_b["2022 MDD"]) and not np.isnan(_t["2022 MDD"]):
            _port = {"max_dd": float(_b["Max DD"]), "alloc_top": str(_t["BTC Alloc"]),
                     "mdd22_lo": float(_b["2022 MDD"]), "mdd22_hi": float(_t["2022 MDD"])}
    args_against.extend([
        _drawdown_argument(_max_drawdown(btc_ret), _port, ae.SAMPLE_START),
        ae.BITCOIN_TAX_LINE,
        "Operational complexity: self-custody introduces key management risk "
        "and exchange-held BTC introduces counterparty risk (FTX 2022). "
        # Three sentences went (#627, decided by the owner on October 16, 2026), none cited:
        # spot ETFs "materially reduce these operational frictions", bitcoin held "with
        # creation/redemption mechanics that mirror commodity ETF wrappers", and "the
        # expense drag ... and tax classification" as what remains.
        # Cited, as #604 decided on October 15, 2026. A typed "0.12–0.25%" fee range went,
        # as did "no qualified-dividend treatment" and "the wash-sale rule does not apply
        # under current IRS guidance", which cited nothing.
        "IBIT's sponsor treats the trust as a grantor trust for U.S. federal income tax "
        "purposes, so its shareholders are taxed as if they directly owned a pro rata "
        "share of its bitcoin (iShares Bitcoin Trust ETF, annual report on Form 10-K for "
        "2025, filed February 27, 2026)",
        "No intrinsic cash flow, earnings, or fundamental anchor for valuation: "
        "expected return is purely sentiment-driven, making MV inputs highly unreliable",
    ])

    for_bullets  = "\n".join(f"- {a}" for a in args_for)  if args_for  else "- None identified from available data"
    against_bullets = "\n".join(f"- {a}" for a in args_against)

    _for, _against, _so = panels("thirds", "evaluation-decision", "for", "against", "conclusion")
    _for.markdown(f"**Arguments for inclusion:**\n{for_bullets}")
    _against.markdown(f"**Arguments against inclusion:**\n{against_bullets}")
    with _for:
        st.markdown(
            "**Allocator-side considerations:**\n"
            "- **Liquidity:** BTC is highly liquid on a 24/7 basis, but institutional "
            "liquidity in regulated ETF wrappers is limited to equity market hours\n"
            # A "Tax: commodity classification" bullet went (#425): it contradicted the case
            # against's tax line two bullets up, the IRS treating bitcoin as property
            # (Notice 2014-21), which stays.
            # "ETF alternatives simplify ops at the cost of fee drag and tracking risk" went
            # (#627): it cited nothing.
            "- **Operational:** custodial complexity\n"
            "- **Mandate fit:** no explicit SAA mandate; would require a new sleeve "
            "or an overweight to Real Assets with a sub-allocation"
        )

    with _so:
        # The second trigger names the range this page's own curve was read over (#627).
        st.markdown(f"**Conclusion:**\n\n{ae.conclusion(rolling_corr, ae.curve_top_allocation(msc))}")

# ── 6. Methodology expander ───────────────────────────────────────────────────

col = st.container()
with col:
    with _method.expander("Methodology", expanded=False):
        st.markdown(
            "**Data source:** Daily adjusted-close prices from the app's price cache "
            "(SQLite; refreshed on a cache miss). Sleeve benchmark prices come from "
            "the same cache, for each sleeve's benchmark tickers.\n\n"
            f"**Date range:** {ae.SAMPLE_START} to present. BTC-USD data available "
            "from approximately 2014; 2018-01-01 is used as the start date because "
            "it precedes the first major post-ICO bear market (2018) and provides a "
            "full bull/bear cycle for statistical estimation.\n\n"
            "**Return computation:** The daily percentage change of the adjusted close. "
            "Bitcoin's adjusted close equals its close (no dividends or splits in the "
            "traditional sense).\n\n"
            f"**Annualization:** {ae.TRADING_DAYS} trading days. Annualized return "
            "uses geometric compounding: (∏(1+r_t))^(252/n) − 1. "
            "Annualized volatility uses sample standard deviation × √252.\n\n"
            "**Sharpe ratios:** An asset's, in section 1, divides its annualized return "
            "less the risk-free rate by its volatility, the columns beside it. A "
            "portfolio's, in sections 5 to 8, takes the mean daily return × 252 in place "
            "of the compound one, as mean-variance analysis does.\n\n"
            "**Trading-day alignment:** BTC trades continuously; all correlation and "
            "MV estimates are restricted to dates present in both the BTC index and "
            "the equity sleeve returns index. Days on which every equity sleeve's return "
            "is near zero (weekends and holidays) are left out.\n\n"
            "**Correlation:** Pearson correlation coefficient. Full-sample uses all "
            "aligned trading days since 2018-01-01. Rolling uses a 60-day trailing "
            "window. Weekly resamples to Friday-to-Friday cumulative returns before "
            "correlating.\n\n"
            "**MV optimization:** Unconstrained tangency direction w_raw = Σ⁻¹(μ − rf·1). "
            "The headline Sharpe is √[(μ−rf)'Σ⁻¹(μ−rf)] × √252, the theoretical "
            "maximum of the unconstrained efficient frontier, non-negative by construction. "
            "Normalized weights w* = w_raw / (1'w_raw) are shown for directional "
            "interpretation only. When the normalization denominator is negative, the "
            "normalized weights flip sign and their portfolio Sharpe is negative, which is "
            "why the headline metric uses the information-ratio formula instead. "
            "Constrained tangency uses scipy.optimize.minimize (SLSQP) with bounds "
            "0 ≤ w_i ≤ 25% and Σw = 1, maximizing annualized Sharpe.\n\n"
            f"**Risk-free rate:** {_rf_line()} The Performance page averages the same "
            "series over each of its own windows. "
            "For the MV optimization it is converted to a daily rate by geometric "
            "compounding, (1+rf)^(1/252) − 1, the convention the Performance page "
            "also uses, rather than by simple division by 252.\n\n"
            "**Regime classification:** FRED USREC (NBER monthly indicator), T10Y2Y "
            "(daily yield-curve spread), and UNRATE (monthly unemployment) are fetched "
            "from FRED and vectorized into four labels: "
            "Recession, Early-cycle, Mid-cycle, and Late-cycle. The labels follow the same "
            "priority ordering as the Macro page's regime classifier."
        )

render_footer()
