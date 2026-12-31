"""Risk — Portfolio Factor-Risk Decomposition (Phase 1).

First section of the Risk page: regresses the portfolio's daily excess return on
five systematic factors simultaneously (market, size, value, rates, credit) to
show what drives its risk. Scenario stress-testing (Phase 2) and risk
contribution (Phase 3) follow as later sections.
"""
import logging
import streamlit as st
from datetime import date

import pandas as pd
import plotly.graph_objects as go

st.set_page_config(page_title="Risk", layout="wide")

from src.asof import as_of_banner, format_long_date, today_et
from src.asset_evaluation import sleeves_left_out
from src.config import get_demo_banner_text, IS_DEMO
from src.factors import SIG_LEGEND, fmt_p, sig_marker
from src.holdings import (UnpricedHoldingError, get_current_market_value, get_inception_date,
                          get_portfolio_account, get_portfolio_account_id)
from src.prose_helpers import signed
from src.reports import not_computed_sentence
from src.risk import (
    CREDIT_PROXY_DISCLOSURE,
    FACTORS,
    RATES_PROXY_DISCLOSURE,
    insufficient_history_message,
    low_confidence_caveat,
    methodology_notes,
    risk_contribution_insufficient_history_message,
    risk_contribution_low_confidence_caveat,
    risk_contribution_methodology_notes,
    run_portfolio_factor_regression,
    run_risk_contribution,
    run_scenarios,
    scenario_insufficient_history_message,
    scenario_methodology_notes,
)
from src.simulated_history import (disclosure, portfolio_history, unavailable_note,
                                   years_or_reason)
from src.charts import NAVY, sleeve_bars
from src.ui_helpers import (demo_portfolio_phrase, figures_table, key_figures, page_head,
                            page_notes, panel_head, panels, render_footer, render_page_header,
                            require_portfolio_account, show_chart, show_legend)


def _usd(v: float) -> str:
    """'+$1,250' and '-$40' (synthetic): the sign before the dollar sign (audit item 13)."""
    return f"{'-' if round(v) < 0 else '+'}${abs(v):,.0f}"

render_page_header()
require_portfolio_account("Risk")


# Human-readable labels for the five factors (table display only).
_FACTOR_LABEL = {
    "Mkt-RF": "Market (Mkt-RF)",
    "SMB":    "Size (SMB)",
    "HML":    "Value (HML)",
    "RATES":  "Rates (IEF excess)",
    "CREDIT": "Credit (HYG − IEF)",
}


@st.cache_data(ttl=3600, show_spinner=False)
def _load_years(inception_date: str):
    return years_or_reason(inception_date)


# The public demo's history starts with its simulated years, the personal book's with its
# first trade (src/simulated_history.py).
_acct_id  = get_portfolio_account_id()
inception = get_inception_date(account_id=_acct_id)
_years, _why_no_years = _load_years(inception)
_start    = _years.base if _years else inception
_from     = _years.since if _years else "inception"

# The banner's slot is written again once the current value is priced below: in personal mode
# during market hours that read can serve today's unsettled bar (#160, item 4i).
_status = page_head("Risk", "What drives the portfolio's volatility: five factors, the sleeves, "
                            "and what five hypothetical shocks would do to it.")
_status.caption(as_of_banner())
_figures = st.container()
_notes = st.container()

col = st.container()
with col:
    if _why_no_years:
        st.warning(unavailable_note(inception, _why_no_years))

    # The factors, then the shocks that apply their betas. The decomposition's panel is
    # written in two parts, around the paths that stop before the scenarios.
    _decomposition, _scenarios = panels("tail", "risk-factors", "decomposition", "scenarios")
    with _decomposition:
        panel_head("Factor Decomposition")
        _decomposition_table = st.container()

        with st.expander("How to read this section", expanded=False):
            st.markdown(
                "This decomposes the portfolio's **systematic risk** into five factor "
                "exposures. The portfolio's daily excess return is regressed on all "
                "five factors **at once**, in a single multiple regression rather than "
                "five separate ones:\n\n"
                "> **R_portfolio − RF = α + β₁·Mkt-RF + β₂·SMB + β₃·HML + "
                "β₄·RATES + β₅·CREDIT + ε**\n\n"
                "Because the factors enter simultaneously, each **beta is a marginal "
                "exposure**: the loading on that factor *controlling for the other "
                "four*. Five univariate regressions would double-count exposure "
                "shared across correlated factors.\n\n"
                "- **Market / Size / Value** are the Fama-French US factors.\n"
                f"- **Rates**: {RATES_PROXY_DISCLOSURE} *(ETF-based proxy.)*\n"
                f"- **Credit**: {CREDIT_PROXY_DISCLOSURE} *(ETF-based proxy.)*\n\n"
                "**R²** is the share of return variance the factors jointly explain; "
                "the **residual (unexplained) share = 1 − R²** is the portion they "
                "do *not* explain. It includes any Emerging Markets and Real Assets "
                "return the five factors are not built to span, so this residual is "
                "not purely security-specific noise. Sample size (n) and the date "
                "window are shown so the estimates can be judged in context."
            )

    _scope = (f"Scope: {demo_portfolio_phrase(_years.since if _years else None)}." if IS_DEMO else
              f"Scope: **{get_portfolio_account()['display_name']}**, the self-directed "
              "taxable book (traded ledger); retirement and externally-managed accounts "
              "are excluded and appear on the Household View.")

    def _page_notes(*more: str) -> None:
        with _notes:
            page_notes("risk", " ".join(x for x in (
                get_demo_banner_text() if IS_DEMO else "", _scope,
                disclosure(_years) if _years else "") if x), *more)

    end_date  = today_et().isoformat()

    @st.cache_data(ttl=3600, show_spinner=False)
    def _get_decomposition(account_id: int, end: str) -> dict:
        history = portfolio_history(end, account_id=account_id)
        return run_portfolio_factor_regression(history.start, end, pv=history.values,
                                               cashflows=history.flows)

    @st.cache_data(ttl=3600, show_spinner=False)
    def _get_risk_contribution(start: str, end: str) -> dict:
        return run_risk_contribution(start, end)

    _unpriced = None
    try:
        result = _get_decomposition(_acct_id, end_date)
    except UnpricedHoldingError as exc:
        # A holding with no price on a date it was held: nothing is computed from the
        # portfolio's value, and the sentence says why (#639, #643).
        result, _unpriced = None, exc
    except Exception:  # pragma: no cover - defensive
        logging.exception("Factor decomposition failed")
        st.error("Factor decomposition unavailable. Please try again later.")
        st.stop()

    def _render_risk_contribution_section() -> None:
        """Section 3, rendered from risk contribution's OWN status (#318).

        Called from both branches below. The insufficient-regression branch used to
        infer that risk contribution was insufficient too, and read its min_obs. But
        the regression runs on the lagging factor cache and risk contribution runs on
        prices, so with current prices it returned `ok`, which has no min_obs, and the
        page raised KeyError. Each result carries its own status; read that one.

        Returns its result, or None where there is too little history for one."""
        # ══════════════════════════════════════════════════════════════════════════
        #  Section 3 — Risk contribution (Euler / marginal-contribution-to-risk)
        # ══════════════════════════════════════════════════════════════════════════
        _head = panel_head("Risk Contribution")
        _chart, _table, _reading = panels("thirds", "risk-contribution", "chart", "table", "notes")
        with _reading:
            st.markdown(
                "Total policy volatility decomposed into each sleeve's contribution: "
                "risk share beside capital share, because correlation makes them differ.")
            _reading_figures = st.container()
            _how = st.expander("How to read this section", expanded=False)
        with _how:
            st.markdown(
                "Policy volatility is split into per-sleeve **risk contributions** "
                "via the **Euler decomposition**: each sleeve's marginal contribution "
                "to risk weighted by its allocation. The contributions **sum exactly "
                "to total policy volatility** (and the percentages to 100%); that "
                "summation is the correctness check.\n\n"
                "What matters is the gap between **risk share and weight share**. A "
                "high-volatility or highly-correlated sleeve contributes **more** risk "
                "than its weight, while a diversifying (low/negative-correlation) "
                "sleeve contributes **less**: *a 10% allocation is not 10% of the "
                "risk*. This is a decomposition of **total volatility**, not VaR or "
                "downside risk, using realized **sample covariance** over the window."
            )

        rc = _get_risk_contribution(_start, end_date)

        if rc["status"] == "insufficient_history":
            _reading_figures.info(
                risk_contribution_insufficient_history_message(rc["n"], rc["min_obs"]))
        else:
            if _left_out := sleeves_left_out([s["sleeve"] for s in rc["sleeves"]]):
                _reading_figures.warning(_left_out)

            # ── Low-confidence caveat on the [60, 120) observation band ───────────
            if rc.get("low_confidence"):
                _reading_figures.warning(risk_contribution_low_confidence_caveat(rc["n"]))

            with _chart:
                # Each sleeve's risk share beside its capital share, sorted by risk share
                # (rc["sleeves"] is already risk_pct-desc). Where the navy bar exceeds the grey
                # the sleeve concentrates risk; where it falls short it diversifies. The same
                # values as the table's, not computed again.
                show_legend({"Risk share": NAVY, "Capital share": "#b9c4d1"}, into=_head)
                _rc_names   = [s["sleeve"] for s in rc["sleeves"]]
                _rc_weights = [s["weight"] * 100 for s in rc["sleeves"]]
                _rc_risks   = [s["risk_pct"] * 100 for s in rc["sleeves"]]
                _fig_rc = go.Figure()
                for _name, _values, _color in (("Risk", _rc_risks, NAVY),
                                               ("Capital", _rc_weights, "#b9c4d1")):
                    _fig_rc.add_trace(go.Bar(
                        y=_rc_names, x=_values, name=_name, orientation="h", marker_color=_color,
                        hovertemplate=f"{_name}: %{{x:.1f}}%<extra></extra>"))
                sleeve_bars(_fig_rc)
                _fig_rc.update_layout(barmode="group", bargap=0.35, bargroupgap=0.0,
                                      hovermode="y unified")
                _fig_rc.update_xaxes(ticksuffix="%")
                _fig_rc.update_yaxes(autorange="reversed")   # highest risk share at top
                show_chart(_fig_rc, "risk-contribution")

            with _table:
                figures_table(pd.DataFrame({
                    s["sleeve"]: {
                        "Risk": f"{s['risk_pct'] * 100:.1f}%",
                        "Capital": f"{s['weight'] * 100:.1f}%",
                        "Difference": f"{signed((s['risk_pct'] - s['weight']) * 100, 1)} pp",
                        "Sleeve volatility": f"{s['vol'] * 100:.1f}%",
                    } for s in rc["sleeves"]}).T.rename_axis("Sleeve"), "risk-contribution",
                    strong=("Difference",))

            with _reading_figures:
                st.markdown(
                    f"Policy volatility is **{rc['portfolio_vol'] * 100:.1f}%** a year, computed "
                    "from SAA target weights and sleeve-benchmark proxies: this is the policy "
                    "portfolio's volatility, not the realized volatility of current holdings, "
                    "which the Performance page shows.")
                # The Euler summation, surfaced as the correctness proof.
                _rc_sum_pct = sum(s["risk_pct"] for s in rc["sleeves"]) * 100
                st.caption(
                    f"Euler check: the sleeve risk contributions sum to total policy "
                    f"volatility, Σ RC = {rc['rc_sum_check'] * 100:.2f}% = "
                    f"σ_p ({rc['portfolio_vol'] * 100:.2f}%), and risk shares sum to "
                    f"{_rc_sum_pct:.1f}%. A positive **difference** means the sleeve carries more "
                    "risk than capital, and a negative one means it diversifies."
                )
                st.caption(
                    f"Sample covariance over {rc['n']:,} trading days since {_from}, "
                    "annualized (√252). Sample (realized) covariance is an estimate, the "
                    "off-diagonal correlation terms especially, so the shares carry the "
                    "uncertainty of a window this length."
                )

        with _reading.expander("Risk-contribution methodology & disclosure", expanded=False):
            for note in risk_contribution_methodology_notes(_from):
                st.markdown(f"- {note}")
        return None if rc["status"] == "insufficient_history" else rc

    if _unpriced is not None:
        _decomposition_table.info(not_computed_sentence(
            "The portfolio factor decomposition", _unpriced,
            "no factor betas, fit statistics or scenario stress results are shown",
            reason=_unpriced.reason, where="this page"))
        # Risk contribution runs on PRICES, not the value series: its own status (#318).
        _page_notes()
        _render_risk_contribution_section()
        render_footer()
        st.stop()

    # ── Insufficient-history empty state (the #38-analog) ─────────────────────
    # Phase 2 (scenarios) is GATED on Phase 1: with no betas there is nothing to
    # shock, so BOTH sections show the empty state — never garbage P&L.
    if result["status"] == "insufficient_history":
        _decomposition_table.info(insufficient_history_message(result["n"], result["min_obs"]))
        _decomposition_table.caption(
            "Factor betas are deliberately suppressed on thin samples: an "
            "explicit empty state rather than unstable coefficients, consistent "
            "with the rest of the app's treatment of short histories."
        )
        with _scenarios:
            panel_head("Scenario Stress Test")
            _scn_empty = run_scenarios(result)  # inherits the insufficient-history state
            st.info(scenario_insufficient_history_message(_scn_empty["n"], _scn_empty["min_obs"]))
        # Risk contribution runs on PRICES, not the factor cache, so the
        # regression being short says nothing about it: render it from its own
        # status (#318).
        _page_notes()
        _render_risk_contribution_section()
        render_footer()
        st.stop()

    with _decomposition_table:
        # ── Low-confidence caveat on the [30, 60) observation band ────────────────
        if result.get("low_confidence"):
            st.warning(low_confidence_caveat(result["n"]))

        # ── Beta table ────────────────────────────────────────────────────────────
        table_rows = [{
            "Factor":       "Alpha (annualized)",
            "Beta (β)":     f"{signed(result['alpha_annual_bps'])} bps",
            "t-stat":       f"{result['t_alpha']:.2f}",
            "p-value":      fmt_p(result['p_alpha']),
            "Significance": sig_marker(result["p_alpha"]),
        }]
        for f in FACTORS:
            p = result["p_values"][f]
            table_rows.append({
                "Factor":       _FACTOR_LABEL[f],
                "Beta (β)":     signed(result['betas'][f], 3),
                "t-stat":       f"{result['t_stats'][f]:.2f}",
                "p-value":      fmt_p(p),
                "Significance": sig_marker(p),
            })

        figures_table(pd.DataFrame(table_rows).set_index("Factor"), "risk-betas",
                      strong=("Beta (β)",))
        d_start = date.fromisoformat(result["sample_start"])
        d_end   = date.fromisoformat(result["sample_end"])
        st.caption(
            f"{SIG_LEGEND}. Standard errors: Newey-West HAC, {result['nw_lags']} lags. "
            f"Sample window: {format_long_date(d_start)} to {format_long_date(d_end)}, "
            f"{result['n']:,} trading days.")

    with _decomposition:
        with st.expander("Methodology & Disclosure", expanded=False):
            for note in methodology_notes():
                st.markdown(f"- {note}")

    # ══════════════════════════════════════════════════════════════════════════
    #  Section 2 — Scenario stress test (consumes the Phase 1 betas above)
    # ══════════════════════════════════════════════════════════════════════════
    with _scenarios:
        panel_head("Scenario Stress Test")
        _scenario_table = st.container()
        with st.expander("How to read this section", expanded=False):
            st.markdown(
                "Each scenario applies the **same factor betas** as the factor "
                "decomposition to a set of factor shocks: **estimated P&L = Σ (β × factor "
                "move)**. Yield and spread shocks are **translated to factor returns "
                "through duration** before the beta is applied: a rate move becomes a "
                "duration-implied price return, not a raw basis-point number. The "
                "translation chain is shown on every line so the units are "
                "transparent.\n\n"
                "These are **instantaneous sensitivities, not forecasts**: what the "
                "book would gain or lose if the move happened at once. They are "
                "**linear first-order** estimates and do not capture convexity or beta "
                "instability in large moves. Magnitudes are illustrative stress "
                "sizes, not predictions."
            )

        current_mv = get_current_market_value()
        _status.caption(as_of_banner())
        scen = run_scenarios(result, current_mv if current_mv and current_mv > 0 else None)

        if scen.get("low_confidence"):
            _scenario_table.warning(low_confidence_caveat(scen.get("n", result["n"])))

        # The five side by side, then how each is built.
        with _scenario_table:
            figures_table(pd.DataFrame({
                s["name"]: {
                    "What moves": ", ".join(leg["native"] for leg in s["legs"]),
                    "What it is": s["summary"],
                    "Estimated impact": f"{signed(s['total_pct'] * 100, 2)}%",
                    "In dollars": _usd(s["total_usd"]) if s["total_usd"] is not None else "—",
                } for s in scen["scenarios"]}).T.rename_axis("Scenario"), "risk-scenarios",
                left=("What moves", "What it is"), strong=("Estimated impact",),
                widths=(20, 18, 42, 11, 9), wrap=True)
            st.caption(
                "Estimated instantaneous portfolio impact, applying the factor betas to "
                "duration-translated factor moves. "
                "In the risk-off case diversification works: a rate rally offsets part of the "
                "equity loss. In the 2022-style case it fails: rates and equity fall together and "
                "the losses compound."
            )
        with st.expander("How each estimate is built", expanded=False):
            for s in scen["scenarios"]:
                usd = f" &nbsp;·&nbsp; **{_usd(s['total_usd'])}**" if s["total_usd"] is not None else ""
                st.markdown(
                    f"**{s['name']}** &nbsp;·&nbsp; estimated impact "
                    f"**{signed(s['total_pct'] * 100, 2)}%**{usd}\n\n"
                    + "\n".join(f"- {leg['chain']}" for leg in s["legs"]))

        with st.expander("Scenario methodology & disclosure", expanded=False):
            for note in scenario_methodology_notes(scen.get("durations")):
                st.markdown(f"- {note}")

    _rc = _render_risk_contribution_section()

    # ── The page's figures and notes, once every section has its own ──────────
    _page_notes(
        f"The five factors jointly explain {result['r_squared'] * 100:.1f}% of "
        f"the portfolio's return variance. The remaining "
        f"{result['residual_share'] * 100:.1f}% is unexplained: return the "
        "systematic factors do not account for, including any Emerging "
        "Markets and Real Assets return the five factors don't span.",
        f"**Proxies.** {RATES_PROXY_DISCLOSURE} {CREDIT_PROXY_DISCLOSURE} "
        "Both are tradeable ETF stand-ins for the academic term and credit premia.")
    _worst = min(scen["scenarios"], key=lambda s: s["total_pct"])
    with _figures:
        key_figures("risk", [
            ("Variance the factors explain", f"{result['r_squared'] * 100:.1f}%", "R² of the regression"),
            ("Unexplained", f"{result['residual_share'] * 100:.1f}%", "The residual's share"),
            ("Market beta", f"{result['betas']['Mkt-RF']:.2f}", "With the other four held fixed"),
            ("Policy volatility", "—" if _rc is None else f"{_rc['portfolio_vol'] * 100:.1f}%",
             "A year, at the SAA targets"),
            ("Worst scenario", f"{_worst['total_pct'] * 100:.1f}%", _worst["name"]),
            ("Largest share of the risk",
             "—" if _rc is None else f"{_rc['sleeves'][0]['risk_pct'] * 100:.1f}%",
             "" if _rc is None else _rc["sleeves"][0]["sleeve"]),
        ])

    render_footer()
