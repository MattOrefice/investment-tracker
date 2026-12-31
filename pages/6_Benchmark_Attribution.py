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
    factor_frontier,
    interpret_benchmark_attribution,
    run_benchmark_attribution_regression,
    SIG_LEGEND,
    fmt_p,
    sig_marker,
)
from src.prose_helpers import signed
from src.reports import build_bf_cross_reference, not_computed_sentence
from src.simulated_history import (disclosure, portfolio_history, unavailable_note,
                                   years_or_reason)
from src.ui_helpers import (demo_portfolio_phrase, figures_table, key_figures, page_head,
                            page_notes, panel_head, panels, render_footer, render_page_header,
                            require_portfolio_account)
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

# The price date the banner names and the Performance page computes through.
_price_date = committed_price_frontier()
_FACTOR_WINDOW = (
    "The regression window ends with the factor data. "
    f"{data_vintage('Fama-French factor', factor_frontier('us'))} "
    + (f"Prices through {format_long_date(_price_date)} are shown on the "
       "Performance page. " if _price_date else
       "The Performance page shows the latest stored prices. ")
    + f"Standard errors are Newey-West HAC, on daily excess returns {_since}.")

_status = page_head("Benchmark Attribution",
                    "The portfolio's daily excess return regressed on its policy benchmark and three "
                    "style factors.")
_status.caption(as_of_banner())
_figures = st.container()
_scope = (f"Scope: {demo_portfolio_phrase(_years.since if _years else None)}." if IS_DEMO else
          f"Scope: **{get_portfolio_account()['display_name']}**, the self-directed "
          "taxable book (traded ledger); retirement and externally-managed accounts "
          "are excluded.")
_notes = st.container()
_col = st.container()
with _notes:
    _how = page_notes(
        "benchmark",
        " ".join(x for x in (get_demo_banner_text() if IS_DEMO else "", _scope,
                             disclosure(_years) if _years else "") if x),
        _FACTOR_WINDOW)
with _col:
    if _why_no_years:
        st.warning(unavailable_note(inception, _why_no_years))

    with _how.expander("How to read this page", expanded=False):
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

    _regression, _reading, _definitions = panels(
        "thirds", "benchmark-regression", "table", "interpretation", "definitions")
    with _regression:
        panel_head("Regression")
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

        figures_table(pd.DataFrame(table_rows).set_index("Factor"), "benchmark-loadings",
                      strong=("Loading (β)",), widths=(28, 30, 14, 14, 14))
        d_start = date.fromisoformat(result["sample_start"])
        d_end   = date.fromisoformat(result["sample_end"])
        st.caption(f"{SIG_LEGEND}. Sample window: {format_long_date(d_start)} to "
                   f"{format_long_date(d_end)}.")

    # ── Fit statistics ────────────────────────────────────────────────────────
    with _figures:
        key_figures("benchmark", [
            ("Alpha, a year", f"{signed(result['alpha_annual_bps'])} bps",
             "Not explained by the benchmark or the tilts"),
            ("Benchmark beta", f"{result['betas']['Bench-RF']:.2f}", "Market exposure against policy"),
            ("R²", f"{result['r_squared']:.3f}", "Share of the variance explained"),
            ("Adjusted R²", f"{result['adj_r_squared']:.3f}", "After counting the factors"),
            ("Observations", f"{result['T']:,}", "Trading days"),
            ("Newey-West lags", str(result["nw_lags"]), "For the standard errors"),
        ])

    with _reading:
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

        panel_head("Interpretation")
        if _bf_price_gaps:
            st.warning(price_gap_notice(_bf_price_gaps))
        if _bf_benchmark_gaps:
            st.warning(benchmark_gap_notice(_bf_benchmark_gaps))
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

    # ── Factor definitions panel ─────────────────────────────────────────────
    with _definitions:
        panel_head("Factor Definitions")
        figures_table(pd.DataFrame({"What it is": {
            "Bench-RF": "The custom blended benchmark's return, at the SAA targets, less the "
                        "risk-free rate",
            "HML": "High Minus Low: value less growth",
            "SMB": "Small Minus Big: small-cap less large-cap",
            "RMW": "Robust Minus Weak: high less low profitability",
        }}).rename_axis("Factor"), "benchmark-factors", left=("What it is",), widths=(22, 78),
            wrap=True)
        st.caption(
            "The regression isolates style tilts beyond the SAA policy benchmark's own. The "
            "Brinson-Fachler split into allocation and selection is on the Performance page."
        )

    # ── Methodology ───────────────────────────────────────────────────────────
    with _definitions.expander("Methodology & Disclosure", expanded=False):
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
