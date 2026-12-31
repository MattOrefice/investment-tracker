"""Factor Profile — Fama-French 5-Factor Regression (per-sleeve decomposition)."""
import logging
import streamlit as st
from datetime import date

import pandas as pd

st.set_page_config(page_title="Factor Profile", layout="wide")

from src.asof import as_of_banner, data_vintage, format_long_date, today_et
from src.config import demo_inception_month, get_demo_banner_text, IS_DEMO
from src.ui_helpers import (figures_table, heading_anchor, page_head, page_notes, panel_head, panels,
                            render_footer, render_page_header, require_portfolio_account)
render_page_header()
require_portfolio_account("Factor Profile")

_TILT_HEADING = "International Tilt Sleeves: Fund vs Canada-Matched Control"
_FI_HEADING = "Fixed Income Sleeve"

from src.factors import (
    em_disclosure,
    alpha_ci_str,
    fi_read_failed,
    read_cause,
    sleeves_read_failed,
    build_factor_methodology_notes,
    build_factor_prose,
    build_intl_tilt_disclosure,
    factor_data_caption,
    factor_frontier,
    fi_weights,
    intl_controls_note,
    intl_residual_reading_order,
    intl_sources_list,
    regress_fi_sleeve,
    run_intl_tilt_regressions,
    run_sleeve_regressions,
    run_sleeve_regressions_mom,
    momentum_caption,
    SIG_LEGEND,
    fmt_p,
    sig_marker,
    umd_frontier,
)
from src.holdings import committed_price_frontier, get_inception_date, get_portfolio_account_id
from src.prose_helpers import places_that_add, signed
from src.reports import not_computed_sentence
from src.simulated_history import POLICY_SET, unavailable_note, years_or_reason


@st.cache_data(ttl=3600, show_spinner=False)
def _load_years(inception_date: str):
    return years_or_reason(inception_date)


# The regressions read each fund's own returns, over the span the portfolio is measured on:
# the public demo's starts with its simulated years (src/simulated_history.py).
inception = get_inception_date(account_id=get_portfolio_account_id())
_years, _why_no_years = _load_years(inception)
_start    = _years.base if _years else inception
_since    = f"since {_years.since}" if _years else "since inception"

_status = page_head(
    "Factor Profile",
    "Fama-French five-factor regressions for the equity sleeves, and TERM and CREDIT for Fixed "
    "Income.")
_status.caption(as_of_banner())
_price_date = committed_price_frontier()
_how = page_notes(
    "factor",
    " ".join(x for x in (
        get_demo_banner_text() if IS_DEMO else "",
        f"Each regression reads its funds' own daily excess returns {_since}"
        + (f", from {format_long_date(_years.first_day)}, the first day every fund in the policy "
           "has one on file, at today's policy weights. The policy took its present form on "
           f"{format_long_date(POLICY_SET)}, so its funds were chosen with most of this period in "
           "view." if _years else ".")) if x),
    "Regression windows end with the factor data. "
    f"{data_vintage('Fama-French factor', factor_frontier('us'))} "
    + (f"Prices through {format_long_date(_price_date)}" if _price_date
       else "The latest stored prices")
    + " are shown on the Performance page. Standard errors are Newey-West HAC.")

col = st.container()
with col:
    if _why_no_years:
        st.warning(unavailable_note(inception, _why_no_years))

    # Committed factor-data staleness surface: the tracked Ken French files are
    # inputs refreshed only by tools/refresh_market_data.py; when a refresh
    # cycle is missed, every regression on this page quietly ends at the data
    # frontier — say so where the regressions are read, not in a changelog.
    from src.asof import MARKET_DATA_STALE_DAYS_FACTORS, staleness_note
    _frontiers = [f for f in (factor_frontier("us"), factor_frontier("developed_exus"),
                              umd_frontier()) if f is not None]
    _ff_note = staleness_note(
        "Fama-French factor",
        min(_frontiers) if _frontiers else None,
        MARKET_DATA_STALE_DAYS_FACTORS,
    )
    if _ff_note:
        st.warning(f"{_ff_note} Regressions below end at the factor-data frontier.")

    with _how.expander("How to read this page", expanded=False):
        st.markdown(
            "Each regressed sleeve uses its **region-appropriate Fama-French factor "
            "set**: US factors (Ken French Data Library) for the US equity sleeves: VOO, SPHQ, "
            "VTV, and AVUV. Developed ex-US factors cover every developed-international sleeve: "
            "the cap-weighted core (VEA) and, in the tilted book, the quality, value, and "
            "small-value tilt sleeves and their passive controls. "
            "Per-sleeve regressions avoid the model misspecification that arises when non-US "
            "returns flow into a single US-factor model.\n\n"
            "**Residual (labelled α in the academic model):** the return left unexplained by the "
            "factor loadings. It is **not** the amount by which the holding beat a portfolio you "
            "could have bought: the Fama-French factors are long-short, gross of costs, and "
            "rebalanced for free, and **no investable passive portfolio matches them**. So a "
            "non-zero residual is expected before skill is in question. Weigh one in this "
            "order: sampling noise, then a mismatch between the fund's countries and the "
            "factors', then construction differences (fees, dividend withholding, long-only "
            "holdings, a microcap tail), and skill last.\n\n"
            "At this sample length the β loadings are more stable and easier to interpret than "
            "the residual.\n\n"
            "All standard errors are Newey-West HAC-corrected for heteroskedasticity and "
            "serial correlation (lag = ⌊4 × (T/100)^(2/9)⌋)."
        )

    end_date  = today_et().isoformat()

    @st.cache_data(ttl=3600)
    def _get_factor_results(inception_date: str, end: str) -> dict:
        return run_sleeve_regressions(inception_date, end)

    # Each wrapper catches only a read's own failure, and says it as the regression's
    # reason; a code error raises (#651).
    @st.cache_data(ttl=3600)
    def _get_fi_result(inception_date: str, end: str):
        try:
            return regress_fi_sleeve(inception_date, end)
        except Exception as exc:                                 # noqa: BLE001
            return fi_read_failed(exc)

    @st.cache_data(ttl=3600)
    def _get_mom_results(inception_date: str, end: str) -> dict:
        try:
            return run_sleeve_regressions_mom(inception_date, end)
        except Exception as exc:                                 # noqa: BLE001
            return sleeves_read_failed(exc)

    @st.cache_data(ttl=3600)
    def _get_tilt_results(inception_date: str, end: str) -> dict:
        try:
            return run_intl_tilt_regressions(inception_date, end)
        except Exception as exc:                                 # noqa: BLE001
            if read_cause(exc) is None:
                raise
            # Each fund's and control's read failure comes back from the regressions as
            # a result that says why. One that reaches here stopped them before any
            # tilt regression was named, so there is none to say it of.
            return {}

    try:
        results      = _get_factor_results(_start, end_date)
        fi_result    = _get_fi_result(_start, end_date)
        results_mom  = _get_mom_results(_start, end_date)
        tilt_results = _get_tilt_results(_start, end_date)
    except Exception:
        logging.exception("Factor regression failed")
        st.error("Factor regression unavailable. Please try again later.")
        st.stop()

    _FACTORS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA"]

    _SLEEVE_ORDER = ["us", "developed_exus"]
    any_result = any(results.get(k) is not None for k in _SLEEVE_ORDER)

    if not any_result:
        st.info(
            "Insufficient data for the regression: it needs at least 30 aligned trading days. "
            "The section populates as the portfolio's history grows."
        )
        st.stop()

    def _render_factor_table(res: dict, factor_list: list[str], key: str,
                             label: str = "") -> None:
        """A regression's loadings, with its fit and its window under them."""
        if label:
            st.markdown(f"**{label}**")
        rows = []
        p_a = res["p_alpha"]
        rows.append({
            "Factor":       "Residual",
            "Loading (β)":  alpha_ci_str(res),
            "t-stat":       f"{res['t_alpha']:.2f}",
            "p-value":      fmt_p(p_a),
            "Significance": sig_marker(p_a),
        })
        for f in factor_list:
            p = res["p_values"][f]
            rows.append({
                "Factor":       f,
                "Loading (β)":  f"{res['betas'][f]:.3f}",
                "t-stat":       f"{res['t_stats'][f]:.2f}",
                "p-value":      fmt_p(p),
                "Significance": sig_marker(p),
            })
        figures_table(pd.DataFrame(rows).set_index("Factor"),
                      f"factor-{heading_anchor(key)}", strong=("Loading (β)",),
                      widths=(24, 34, 14, 14, 14))
        st.caption(f"R² = {res['r_squared']:.3f}, T = {res['T']:,} obs. "
                   f"Sample window: {_window(res)}.")

    def _window(r: dict) -> str:
        return (f"{format_long_date(date.fromisoformat(r['sample_start']))} to "
                f"{format_long_date(date.fromisoformat(r['sample_end']))}")

    def _render_pair_table(entry: dict, fund: dict, control: dict) -> None:
        """A tilt fund and its control in one table, a factor to a row: they were two
        tables apart, and the comparison is what the section is for."""
        names = [(entry["fund"], fund), (entry["control"], control)]
        rows = []
        for factor in ["Residual", *_FACTORS]:
            row = {"Factor": factor}
            for name, r in names:
                alpha = factor == "Residual"
                p = r["p_alpha"] if alpha else r["p_values"][factor]
                row[name] = (f"{signed(r['alpha_annual_bps'])} bps" if alpha
                             else f"{r['betas'][factor]:.3f}")
                row[f"{name} t"] = (f"{r['t_alpha'] if alpha else r['t_stats'][factor]:.2f}"
                                    f"{sig_marker(p)}")
            rows.append(row)
        figures_table(pd.DataFrame(rows).set_index("Factor"),
                      f"factor-tilt-{entry['fund'].lower()}", strong=(entry["fund"],))
        fits = ", ".join(f"{name} R² {r['r_squared']:.3f}, T {r['T']:,}" for name, r in names)
        windows = ([_window(fund)] if _window(fund) == _window(control) else
                   [f"{name} {_window(r)}" for name, r in names])
        st.caption(
            f"Residuals a year, with 95% intervals: {names[0][0]} {alpha_ci_str(fund)}, "
            f"{names[1][0]} {alpha_ci_str(control)}. {fits}. Sample window: {'; '.join(windows)}. "
            f"{entry['control']} is the control: it tracks the {entry['control_index']} index.")
        ours, theirs = fund["alpha_annual_bps"], control["alpha_annual_bps"]
        dp = places_that_add([ours, -theirs], ours - theirs)
        st.caption(
            f"**Fund-minus-control residual: {ours - theirs:+.{dp}f} bps/yr** "
            f"({entry['fund']} {ours:+.{dp}f} − "
            f"{entry['control']} {theirs:+.{dp}f}). Both residuals carry wide "
            "confidence intervals at this sample length. The control's own non-zero residual "
            "shows what construction against the academic factors costs a passive, "
            "Canada-matched fund."
        )

    # ── Every equity regression in one table ─────────────────────────────────
    _regressed = [(r["sleeve_label"].removesuffix(" Sleeve"), r)
                  for r in (results.get(k) for k in _SLEEVE_ORDER) if r is not None]
    _regressed += [(f"{e['sleeve']} ({e['fund']})", e["fund_result"])
                   for e in (tilt_results or {}).values() if e.get("fund_result") is not None]
    _regressed = [(name, r) for name, r in _regressed if not r.get("not_computed")]
    _glance, _factors = panels("lead", "factor-glance", "loadings", "factors")
    with _factors:
        panel_head("The Factors")
        figures_table(pd.DataFrame({
            "Mkt-RF": ("The broad market less the risk-free rate",
                       "Market exposure; above 1, more risk than the market"),
            "SMB": ("Small less big companies", "A small-cap tilt"),
            "HML": ("High less low book-to-market", "A value tilt"),
            "RMW": ("Robust less weak profitability", "A profitability tilt"),
            "CMA": ("Conservative less aggressive investment", "A tilt to firms that invest less"),
        }, index=["Return it measures", "A positive loading"]).T.rename_axis("Factor"),
            "factor-factors", left=("Return it measures", "A positive loading"),
            widths=(16, 42, 42), wrap=True)
    with _glance:
        panel_head("Loadings at a Glance")
        figures_table(pd.DataFrame([{
            "Sleeve": name,
            **{f: f"{signed(r['betas'][f], 2)}{sig_marker(r['p_values'][f])}" for f in _FACTORS},
            "Residual, bps a year": f"{signed(r['alpha_annual_bps'])}{sig_marker(r['p_alpha'])}",
            "R²": f"{r['r_squared']:.2f}",
        } for name, r in _regressed]).set_index("Sleeve"), "factor-loadings")
        st.caption(f"{SIG_LEGEND}. The US sleeve is read against the US factors and the others "
                   "against the Developed ex-US factors, so a loading compares across rows of "
                   "the same region. Every t-statistic and interval is below.")

    _sleeve_panels = panels("thirds", "factor-sleeves",
                            *(k for k in _SLEEVE_ORDER if results.get(k) is not None), "fi")
    _fi_panel = _sleeve_panels[-1]
    for key, _panel in zip([k for k in _SLEEVE_ORDER if results.get(k) is not None],
                           _sleeve_panels):
        res = results[key]
        with _panel:
            panel_head(res["sleeve_label"])
            st.caption(f"Tickers: {', '.join(res['tickers'])}"
                       + (". FF5: Developed ex-US factors" if key == "developed_exus" else
                          ". FF5: US factors"))

            if res.get("not_computed"):
                # Not computed (#647, #651): why, in place of the loadings.
                st.info(not_computed_sentence(
                    f"The {res['sleeve_label']} factor regression", None,
                    "no loadings or fit statistics are shown for it",
                    reason=res["not_computed"], where="this page"))
                continue

            _render_factor_table(res, _FACTORS, key)
            st.write(build_factor_prose({"us": None, "developed_exus": res}
                                        if key == "developed_exus" else {"us": res})[0])
            res_mom = results_mom.get(key)
            if res_mom is not None:
                with st.expander("Carhart Momentum Supplement (FF5 + UMD)", expanded=False):
                    if res_mom.get("not_computed"):
                        st.info(not_computed_sentence(
                            "The momentum supplement's regression", None,
                            "no loadings are shown for it",
                            reason=res_mom["not_computed"], where="this page"))
                    else:
                        _render_factor_table(res_mom, _FACTORS + ["Mom"], f"{key}-momentum",
                                             label="FF5 + Momentum")
                        # Read by the significance label's cut-offs (#551), and nothing
                        # more: no fund, no cause (#584).
                        st.caption(momentum_caption(res_mom["betas"]["Mom"],
                                                    res_mom["t_stats"]["Mom"]))

    # ── FI sleeve — TERM / CREDIT regression ─────────────────────────────────
    with _fi_panel:
        panel_head(_FI_HEADING)
        if fi_result.get("not_computed"):
            # Not computed, and why (#651), in place of the warning that named every input
            # whatever had happened.
            st.info(not_computed_sentence(
                "The fixed-income sleeve's factor regression", None,
                "no TERM or CREDIT loadings are shown",
                reason=fi_result["not_computed"], where="this page"))
            if st.button("Retry", key="retry_fi"):
                _get_fi_result.clear()
                st.rerun()
        else:
            # The regression's weights: the book's SAA targets (#525).
            _fi_w = fi_weights()
            _fi_pcts = " / ".join(
                f"{round(_fi_w.get(t, 0) * 100):.0f}%"
                for t in fi_result["tickers"]
            )
            st.caption(
                f"Tickers: {', '.join(fi_result['tickers'])} ({_fi_pcts}, proportional to SAA). "
                "TERM = IEF − BIL, CREDIT = HYG − IEF"
            )
            fi_rows = []
            p_a_fi = fi_result["p_alpha"]
            fi_rows.append({
                "Factor":       "Residual",
                "Loading (β)":  alpha_ci_str(fi_result),
                "t-stat":       f"{fi_result['t_alpha']:.2f}",
                "p-value":      fmt_p(p_a_fi),
                "Significance": sig_marker(p_a_fi),
            })
            for f in ["TERM", "CREDIT"]:
                p = fi_result["p_values"][f]
                fi_rows.append({
                    "Factor":       f,
                    "Loading (β)":  f"{fi_result['betas'][f]:.3f}",
                    "t-stat":       f"{fi_result['t_stats'][f]:.2f}",
                    "p-value":      fmt_p(p),
                    "Significance": sig_marker(p),
                })

            figures_table(pd.DataFrame(fi_rows).set_index("Factor"), "factor-fi",
                          strong=("Loading (β)",), widths=(24, 34, 14, 14, 14))
            st.caption(f"R² = {fi_result['r_squared']:.3f}, T = {fi_result['T']:,} obs. "
                       f"Sample window: {_window(fi_result)}.")
            st.write(build_factor_prose({}, fi_result=fi_result)[0])
            st.caption("The momentum supplement does not apply to a duration-driven sleeve.")

    # ── International tilt sleeves — fund vs Canada-matched control ───────────
    # Tilted (demo) book only: run_intl_tilt_regressions returns {} on the
    # untilted personal book, so this whole section is absent there.
    _tilt_renderable = {
        k: v for k, v in (tilt_results or {}).items()
        if v.get("fund_result") is not None
    }
    if _tilt_renderable:
        panel_head(_TILT_HEADING)
        _tilt_scope, _tilt_controls, _tilt_sources = panels(
            "thirds", "factor-tilts-notes", "scope", "controls", "sources")
        _tilt_scope.caption(
            "Each developed-international tilt sleeve is regressed against the same "
            "Developed ex-US FF5 factors as VEA, and shown beside a passive control "
            "fund. The controls are Canada-matched (IQLT, IVLU, ISVL), and deliberately "
            "not the SAA attribution benchmarks (EFV, SCZ), which track MSCI EAFE and "
            "exclude Canada."
        )
        with _tilt_controls.expander("Why EFV and SCZ are not the controls", expanded=False):
            st.markdown(intl_controls_note())
        with _tilt_sources.expander("Sources for the numbered claims", expanded=False):
            st.markdown(intl_sources_list())

        _tilt_panels = panels("thirds", "factor-tilts",
                              *(e["fund"].lower() for e in _tilt_renderable.values()))
        _avantis_read = None        # the first Avantis fund whose paragraphs were printed
        for _entry, _panel in zip(_tilt_renderable.values(), _tilt_panels):
            with _panel:
                _fr = _entry["fund_result"]
                _cr = _entry["control_result"]
                panel_head(f"{_entry['sleeve']}: {_entry['fund']}")
                st.caption(f"{_entry['fund_name']}, against {_entry['control']}")
                # A fund's or control's regression that is not computed says why (#651), and
                # the other keeps its own table.
                if not _fr.get("not_computed") and not _cr.get("not_computed"):
                    _render_pair_table(_entry, _fr, _cr)
                else:
                    for _res, _who, _label in (
                            (_fr, f"The {_entry['fund']} fund's", f"FF5: {_entry['fund']} (fund)"),
                            (_cr, f"The {_entry['control']} control's",
                             f"FF5: {_entry['control']} control ({_entry['control_index']}, "
                             "Canada-matched)")):
                        if _res.get("not_computed"):
                            st.info(not_computed_sentence(
                                f"{_who} factor regression", None, "no loadings are shown for it",
                                reason=_res["not_computed"], where="this page"))
                        else:
                            _render_factor_table(
                                _res, _FACTORS,
                                f"tilt-{_entry['fund'].lower()}-{'fund' if _res is _fr else 'control'}",
                                label=_label)

                for _para in build_intl_tilt_disclosure(
                        _entry, same_as=_avantis_read,
                        ledger_from=demo_inception_month() if _years else None):
                    st.write(_para)
                if _entry["disclosure"] == "avantis":
                    _avantis_read = _avantis_read or _entry["fund"]

    # ── Emerging Markets and the method ───────────────────────────────────────
    _em, _residual, _method = panels("thirds", "factor-end", "em", "residual", "method")
    with _residual:
        panel_head("Reading a Residual")
        st.markdown(intl_residual_reading_order())
    with _em:
        panel_head("Emerging Markets")
        st.markdown(f"**IEMG:** {em_disclosure()}")
    with _method:
        panel_head("Method")
        _methodology = st.expander("Methodology & Disclosure", expanded=False)
    with _methodology:
        for note in build_factor_methodology_notes(results, fi_result=fi_result):
            st.markdown(f"- {note}")
        st.markdown(
            "- **Residual (α) confidence intervals**: 95% CI = residual_bps ± 1.96 × SE_bps, "
            "where SE_bps = HAC standard error of the intercept × 252 × 10,000. "
            "CIs apply to the residual (regression intercept) only. Wide CIs show that the "
            "residual estimate is not yet stable; they reflect the sample length, not a "
            "methodological weakness."
        )
        st.caption(factor_data_caption())
    render_footer()
