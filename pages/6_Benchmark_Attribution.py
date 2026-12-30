"""Benchmark Attribution — Portfolio vs Custom Blended SAA Regression."""
import logging
import streamlit as st
from datetime import date

import pandas as pd

st.set_page_config(page_title="Benchmark Attribution", layout="wide")

from src.asof import as_of_banner, data_vintage, format_long_date, today_et
from src.attribution import benchmark_gap_notice, brinson_fachler_period, price_gap_notice
from src.benchmarks import blended_rule_note
from src.cache import valuation_basis
from src.config import get_demo_banner_text, IS_DEMO
from src.holdings import (UnpricedHoldingError, committed_price_frontier,
                          get_inception_date, get_portfolio_account,
                          get_portfolio_account_id)
from src.factors import (
    alpha_ci_str,
    build_benchmark_methodology,
    build_benchmark_prose,
    interpret_benchmark_attribution,
    run_benchmark_attribution_regression,
    SIG_LEGEND,
    fmt_p,
    sig_marker,
)
from src.reports import build_bf_cross_reference, not_computed_sentence
from src.simulated_history import (disclosure, portfolio_history, unavailable_note,
                                   years_or_reason)
from src.ui_helpers import (demo_portfolio_phrase, figures_right, loading_column,
                            render_footer, render_page_header, require_portfolio_account)
render_page_header()
require_portfolio_account("Benchmark Attribution")


@st.cache_data(ttl=3600, show_spinner=False)
def _load_years(inception: str):
    return years_or_reason(inception)


# The public demo's history starts with its simulated years, the personal book's with its
# first trade (src/simulated_history.py).
_acct_id  = get_portfolio_account_id()
inception = get_inception_date(account_id=_acct_id)
_years, _why_no_years = _load_years(inception)
_since    = f"since {_years.since}" if _years else "since inception"

if IS_DEMO:
    st.info(get_demo_banner_text())

col = st.container()
with col:
    st.title("Benchmark Attribution")
    st.caption(
        "Portfolio vs Custom Blended SAA Benchmark · "
        f"Newey-West HAC standard errors, daily excess returns {_since}."
    )
    st.caption(
        f"Scope: {demo_portfolio_phrase(_years.since if _years else None)}." if IS_DEMO else
        f"Scope: **{get_portfolio_account()['display_name']}**, the self-directed "
        "taxable book (traded ledger); retirement and externally-managed accounts "
        "are excluded."
    )
    st.caption(as_of_banner())
    if _years:
        st.caption(disclosure(_years))
    elif _why_no_years:
        st.warning(unavailable_note(inception, _why_no_years))
    st.divider()

    with st.expander("How to read this page", expanded=False):
        st.markdown(
            "This page is **distinct from the Brinson-Fachler attribution** on the Performance "
            "page. BF decomposes active return into allocation and selection effects per sleeve: "
            "the weights held, and whether each ETF beat its sleeve benchmark.\n\n"
            "This page measures which factor tilts explain portfolio performance relative to the "
            "SAA policy benchmark. The model is:\n\n"
            "> **R_portfolio − RF = α + β₁·(R_benchmark − RF) + β₂·HML + β₃·SMB + β₄·RMW + ε**\n\n"
            "**R_benchmark − RF** is the custom SAA-target-weighted blended benchmark excess "
            f"return (not the S&P 500), {blended_rule_note()}. "
            "**HML, SMB, RMW** are Fama-French style factors. "
            "**Alpha (α)** is the active return unexplained by benchmark beta or factor tilts.\n\n"
            "CMA is excluded for this passive/semi-passive implementation; the Methodology "
            "section gives the reason."
        )

    end_date  = today_et().isoformat()

    @st.cache_data(ttl=3600)
    def _get_benchmark_result(account_id: int, end: str) -> dict | None:
        history = portfolio_history(end, account_id=account_id)
        return run_benchmark_attribution_regression(history.start, end, pv=history.values,
                                                    cashflows=history.flows)

    try:
        result = _get_benchmark_result(_acct_id, end_date)
    except UnpricedHoldingError as exc:
        # A holding with no price on a date it was held (#639, #643).
        st.info(not_computed_sentence(
            "The benchmark attribution regression", exc,
            "no alpha, loadings or fit statistics are shown",
            reason=exc.reason, where="this page"))
        st.stop()
    except Exception:
        logging.exception("Benchmark attribution regression failed")
        st.error("Benchmark attribution regression unavailable. Please try again later.")
        st.stop()

    if result is None:
        st.info(
            "Insufficient data for the regression: it needs at least 30 aligned trading days. "
            "The section populates as the portfolio's history grows."
        )
        st.stop()

    _BENCH_FACTORS = ["Bench-RF", "HML", "SMB", "RMW"]

    # From 2,200px the regression, its fit and its window sit beside the Interpretation
    # (app.py's stylesheet). Below that they stack in this order.
    _grid = st.container(key="endow-grid-benchmark")
    with _grid.container(key="endow-panel-benchmark-regression"):
        # ── Regression table ──────────────────────────────────────────────────────
        table_rows = []
        p_a = result["p_alpha"]
        table_rows.append({
            "Factor":       "Alpha (annualized)",
            "Loading (β)":  alpha_ci_str(result),
            "t-stat":       f"{result['t_alpha']:.2f}",
            "p-value":      fmt_p(p_a),
            "Significance": sig_marker(p_a),
        })
        for f in _BENCH_FACTORS:
            p = result["p_values"][f]
            table_rows.append({
                "Factor":       f,
                "Loading (β)":  f"{result['betas'][f]:.3f}",
                "t-stat":       f"{result['t_stats'][f]:.2f}",
                "p-value":      fmt_p(p),
                "Significance": sig_marker(p),
            })

        _loadings = pd.DataFrame(table_rows).set_index("Factor")
        st.dataframe(
            _loadings,
            height="content",
            width='stretch',
            column_config=figures_right(_loadings, loading_column()),
        )
        st.caption(
            SIG_LEGEND + " &nbsp;|&nbsp; "
            "Standard errors: Newey-West HAC"
        )

        # ── Fit statistics ────────────────────────────────────────────────────────
        d_start = date.fromisoformat(result["sample_start"])
        d_end   = date.fromisoformat(result["sample_end"])
        window_str = (
            f"{d_start.strftime('%B')} {d_start.day}, {d_start.year} to "
            f"{d_end.strftime('%B')} {d_end.day}, {d_end.year}"
        )
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("R²",           f"{result['r_squared']:.3f}")
        c2.metric("Adj. R²",      f"{result['adj_r_squared']:.3f}")
        c3.metric("Observations", f"{result['T']:,}")
        c4.metric("NW Lags (L)",  str(result["nw_lags"]))
        st.caption(f"Sample window: {window_str}")
        # The price date the banner names and the Performance page computes through.
        _price_date = committed_price_frontier()
        from src.factors import factor_frontier
        st.caption(
            "The regression window ends with the factor data. "
            f"{data_vintage('Fama-French factor', factor_frontier('us'))} "
            + (f"Prices through {format_long_date(_price_date)} are shown on the "
               "Performance page." if _price_date else
               "The Performance page shows the latest stored prices.")
        )

        st.divider()

    with _grid.container(key="endow-panel-benchmark-interpretation"):
        # ── Interpretation ────────────────────────────────────────────────────────
        # Top-3 Brinson-Fachler selection effects since inception for prose cross-reference.
        # build_bf_cross_reference is the single source shared with src/reports.py's
        # PDF path — it reports raw_diff (r_p - r_b), not the weight-scaled selection
        # effect, so prose reads "AVUV outperformed IWM by 768 bps" correctly.
        # Left out where the regression reaches into the simulated years: these are measured
        # from the ledger's holdings, over a shorter span.
        _bhb_top = None
        _bf_price_gaps = None
        _bf_benchmark_gaps = None
        try:
            if _years is None:
                _bf_df = brinson_fachler_period(inception, end_date, account_id=_acct_id)
                _bhb_top = build_bf_cross_reference(_bf_df) or None
                _bf_price_gaps = _bf_df.attrs.get("price_gaps")
                _bf_benchmark_gaps = _bf_df.attrs.get("benchmark_gaps")
        except Exception:
            # The regression and its reading stand without it.
            logging.exception("the Brinson-Fachler cross-reference failed")

        if _bf_price_gaps:
            st.warning(price_gap_notice(_bf_price_gaps))
        if _bf_benchmark_gaps:
            st.warning(benchmark_gap_notice(_bf_benchmark_gaps))

        st.subheader("Interpretation")
        # What the table means, then the alpha's estimate and interval. The report's first
        # paragraph lists the table's figures again, and the page does not repeat it.
        st.write(interpret_benchmark_attribution(result))
        _sentences = build_benchmark_prose(result, bhb_top_selection=_bhb_top)[1:]
        if _years:
            # The report's closing note tells two spans apart; here both pages open on one.
            _sentences[-1] = (
                "Note: Stage 2 on the Performance page is the whole gap between the portfolio and "
                "this benchmark. The intercept is what is left of it once the style tilts are taken "
                "out, so the two differ over the same window.")
        for sentence in _sentences:
            st.write(sentence)

        st.divider()

    # ── Factor definitions panel ─────────────────────────────────────────────
    with st.container(border=True):
        st.markdown("**Factor Definitions**")
        # Four columns, each name over its definition: a table of two filled a third of
        # the box. On a phone they stack.
        for _column, (_factor, _definition) in zip(st.columns(4), (
                ("Bench-RF", "The custom blended benchmark's return, at the SAA targets, "
                             "less the risk-free rate"),
                ("HML", "High Minus Low: value minus growth (Fama-French)"),
                ("SMB", "Small Minus Big: small-cap minus large-cap returns"),
                ("RMW", "Robust Minus Weak: high-profitability minus low-profitability"))):
            _column.markdown(f"**{_factor}**  \n{_definition}")
        st.caption(
            "The regression isolates style tilts beyond the SAA policy benchmark's own. The "
            "Brinson-Fachler split into allocation and selection is on the Performance page."
        )

    # ── Methodology ───────────────────────────────────────────────────────────
    with st.expander("Methodology & Disclosure", expanded=False):
        for note in build_benchmark_methodology(result):
            st.markdown(f"- {note}")
        st.markdown(
            "- **Alpha confidence intervals**: 95% CI = alpha_bps ± 1.96 × SE_bps, "
            "where SE_bps = HAC standard error of the intercept × 252 × 10,000. "
            "HAC SEs are authoritative: they correct for daily return autocorrelation. "
            "The CI applies to alpha only, not to factor betas. "
            f"A wide CI reflects the sample: {result['T']:,} trading days is short for judging "
            "a risk-adjusted return."
        )
        st.caption(
            f"Portfolio returns: the portfolio value series ({valuation_basis()[0]}). "
            f"Benchmark returns: the custom blended SAA target-weight basket, {blended_rule_note()}. "
            "RF, HML, SMB, RMW: Ken French US daily factors (mba.tuck.dartmouth.edu). "
            "A committed copy, refreshed by hand and never fetched on read."
        )
    render_footer()
