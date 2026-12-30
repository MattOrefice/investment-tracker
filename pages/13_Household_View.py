"""Household View — personal-mode only.

Aggregates all household accounts against the SAA framework with
look-through decomposition of target-date and allocation funds.
"""
import logging
import streamlit as st

st.set_page_config(page_title="Household View", layout="wide")

import pandas as pd
import plotly.graph_objects as go

from src.config import IS_DEMO
from src.ui_helpers import WHOLE_DOLLARS, figures_right, render_page_header, wide_page

render_page_header()

# ── Demo-mode gate ─────────────────────────────────────────────────────────────
# app.py leaves this page out of the demo's menu. This stops it when its address is
# opened all the same, before any household data is read.
if IS_DEMO:
    st.title("Household View")
    st.info("Household aggregation is available in personal mode only.")
    st.stop()

wide_page()

# ── Personal-mode imports ──────────────────────────────────────────────────────
from src import household
from src.db import get_connection
from src.household_data import load_latest_positions
from src.household import (
    advisor_fixed_income_tickers,
    compute_household_allocation,
    exclude_non_household_positions,
    household_summary,
    build_drift_table,
    build_account_breakdown,
    build_strategic_comparison,
    build_top_holdings,
    build_issuer_concentration,
    build_single_stock_summary,
    funds_of_funds_sentence,
    looked_through_funds,
    looked_through_share,
    methodology_note_markdown,
    load_household_performance,
    build_performance_table,
    load_household_benchmarks,
    build_benchmark_table,
    household_benchmark_sentence,
    accounts_without_returns,
    ReturnsFileError,
    TAX_TREATMENT_LABEL,
    manager_label,
)
from src.location_config import is_directable
from src.prose_helpers import and_list
from src.reconciliation import check_ledger_against_export
# render_prose / escape_md reused from the Asset Location module so page 13 follows
# the SAME rule: figures are templated from the live CSV and an unresolvable
# placeholder raises; escape_md guards Streamlit's "$" math-mode swallow.
from src.location_actions import render_prose, escape_md

# ── Load data ──────────────────────────────────────────────────────────────────
# Newest Portfolio_Positions_<Mon>-DD-YYYY>.csv in data/uploads/, chosen by the
# date in the filename (see src/household_data). The dated filename is no longer
# hardcoded here.
_PERF_CSV  = household.RETURNS_DIR / "household_performance.csv"
_BENCH_CSV = household.RETURNS_DIR / "household_benchmarks.csv"

try:
    positions_df, _csv_path, _as_of_date = load_latest_positions()
except FileNotFoundError:
    st.warning(
        "No Fidelity positions file found in `data/uploads/`. "
        "Upload a `Portfolio_Positions_<Mon>-DD-YYYY>.csv` export to "
        "`data/uploads/` to use this page."
    )
    st.stop()
except Exception:
    logging.exception("Error loading holdings file")
    st.error("Error loading holdings file — check the logs for details.")
    st.stop()

with get_connection() as conn:
    # Explicit column list — account_number is intentionally never selected
    # (raw account numbers must not reach this page or its DataFrames).
    accounts_df     = pd.read_sql_query(
        "SELECT account_id, name, type, custodian, is_active, created_at, "
        "tax_treatment, pseudonym, display_name, managed_by, included_in_household "
        "FROM accounts",
        conn,
    )
    securities_df   = pd.read_sql_query("SELECT * FROM securities", conn)
    compositions_df = pd.read_sql_query("SELECT * FROM fund_compositions", conn)
    saa_targets_df  = pd.read_sql_query(
        "SELECT asset_class_id, name, target_weight "
        "FROM asset_classes WHERE parent_id IS NOT NULL AND target_weight > 0",
        conn,
    )

# Single source of truth: accounts holding money that isn't a household asset
# (e.g. unvested/forfeitable employer contributions) are dropped here, once,
# so every calc below — totals, allocation, per-account tables — agrees.
positions_df = exclude_non_household_positions(positions_df, accounts_df)

summary = household_summary(positions_df, accounts_df, as_of_date=_as_of_date.isoformat())

# Directability — same source of truth as the Asset Location page (is_directable /
# DIRECTABLE_PSEUDONYMS), so the two pages can never disagree on what is actionable.
_present_accts = accounts_df[accounts_df["pseudonym"].isin(positions_df["pseudonym"])]
_directable_names   = [n for p, n in zip(_present_accts["pseudonym"], _present_accts["display_name"]) if is_directable(p)]
_coordination_names = [n for p, n in zip(_present_accts["pseudonym"], _present_accts["display_name"]) if not is_directable(p)]
# Counted, since the household gains and loses accounts: the page typed "six of seven".
# Only the accounts manager_label calls the advisor's: it counted every account not
# managed by self, workplace plans included (December 2026).
_advisor_accts = _present_accts[[
    manager_label(m, t) == "Advisor"
    for m, t in zip(_present_accts["managed_by"], _present_accts["tax_treatment"])]]
_advisor_count = f"{len(_advisor_accts)} of {len(_present_accts)} accounts"
_advisor_aum = float(positions_df.loc[positions_df["pseudonym"].isin(_advisor_accts["pseudonym"]),
                                      "current_value"].sum())
# The funds this page looks through, read from the file, largest first (December 2026):
# the text typed them, and named GAOSX after it had left the household.
_funds = looked_through_funds(positions_df, compositions_df, securities_df)
_held = set(positions_df["symbol"])
_multi_asset = sorted(securities_df.loc[
    (securities_df["sleeve_category"] == "multi_asset") & securities_df["ticker"].isin(_held),
    "ticker"])
# The advisor synthesis's last clauses: a multi-asset fund and RFUTX are named only while
# the file holds them.
_synthesis_tail = (
    ["a series of small thematic and sector satellite positions",
     "token-sized real-asset diversifiers"]
    + ([("one actively-managed multi-asset allocation fund" if len(_multi_asset) == 1
         else "actively-managed multi-asset allocation funds")
        + f" ({', '.join(_multi_asset)})"] if _multi_asset else [])
    + (["a workplace-default target-date fund (RFUTX) that drives a large share of the "
        "equity exposure on auto-pilot"] if "RFUTX" in _held else []))

_BLUE     = "#3D5A80"
_BLUE_LT  = "rgba(61, 90, 128, 0.30)"
_GRAY_DK  = "#6B6B6B"

# ── Title ──────────────────────────────────────────────────────────────────────
col = st.container()
with col:
    st.title("Household View")
    st.caption("All accounts aggregated against the Strategic Asset Allocation")

    with st.expander("How to read this page", expanded=False):
        st.markdown(
            "**Scope.** This page aggregates every household account — self-directed "
            "and externally-managed — against the SAA framework. "
            # Actionability is the directability split (is_directable), stated exactly
            # as the Asset Location page states it — never a raw account identifier.
            f"{len(_directable_names)} of the household's accounts are directable jointly "
            f"today — {', '.join(_directable_names)} — and can be traded now. The others "
            f"({', '.join(_coordination_names)}) are externally managed and shown as "
            "observed context; changes there require coordination with the manager.\n\n"
            "**Look Through vs As Held.** Look Through decomposes target-date and "
            + (f"allocation funds ({escape_md(', '.join(f['label'] for f in _funds))}) into "
               "their underlying sleeve exposures. " if _funds else
               "allocation funds into their underlying sleeve exposures; the positions file "
               "holds none. ")
            + "As Held treats every fund by its own sleeve label (target\\_date, "
            "multi\\_asset).\n\n"
            "**Off-SAA Exposure.** Sleeves that do not map to any SAA target are reported "
            "honestly as off-SAA — they are held, real exposures, but are not counted as "
            "drift against a sleeve. This is by design: the external manager's holdings "
            "include broad-market and alternative sleeves that do not align to the "
            "factor-tilted SAA.\n\n"
            "**Drift** is meaningful only for SAA sleeves. Off-SAA entries show no drift "
            "and no target.\n\n"
            "**Basis.** Household weights are a share of the *entire* household — cash and "
            "off-SAA holdings included — by design, because this view reports observed "
            "whole-household allocation, where drift is informational rather than actionable. "
            "The demo SAA page, by contrast, measures the invested portfolio *ex-cash* "
            "(operational SPAXX float excluded), where cash is operational liquidity rather "
            "than a strategic holding. Here, household cash is real and material, so it is "
            "shown as an off-SAA line at its actual dollar value rather than stripped out.\n\n"
            "**Asset location.** Tax-location cleanup and where to deploy new tax-advantaged "
            "cash are on the **Asset Location** page."
        )
    st.divider()

# ── KPI header ─────────────────────────────────────────────────────────────────
col = st.container()
with col:
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total AUM",     f"${summary['total_aum']:,.0f}")
    k2.metric("Accounts",       summary["account_count"])
    k3.metric("Self-Directed", f"${summary['self_aum']:,.0f}")
    k4.metric("Ext. Managed",  f"${summary['external_aum']:,.0f}")
    st.caption(f"As of {summary['as_of_date']} · source: {_csv_path.name}")
    st.divider()

# ── Strategic Comparison ───────────────────────────────────────────────────────
col = st.container()
with col:
    st.subheader("Strategic Comparison — SAA vs Advisor Book")
    st.caption(
        "Side-by-side framing of the SAA framework against the positioning of the "
        f"advisor-managed accounts ({_advisor_count}, \\${_advisor_aum:,.0f}). "
        "The advisor book runs a coherent strategy of its own. This comparison is editorial; "
        "the computed drift and exposures follow."
    )

    # The fixed-income book's tickers are read from the book (#706): a typed list named
    # funds the manager had since swapped out.
    _fi = advisor_fixed_income_tickers(positions_df, accounts_df, securities_df)
    _fi_list = (" (" + ", ".join(_fi) + ")") if _fi else ""
    # From 2,200px the synthesis beside the table by dimension (app.py's stylesheet).
    _grid_strategy = st.container(key="endow-grid-household-strategy")
    with _grid_strategy.container(key="endow-panel-household-synthesis"):
        with st.expander("Advisor portfolio — strategic synthesis", expanded=True):
            st.markdown(
                "The advisor-managed portion of the household reads as a risk-aware, "
                "income-focused, diversified portfolio with an explicit downside-protection "
                "philosophy and a credit-tilted fixed income book. The structure is "
                "recognizable: a broad-market equity core (ITOT, VONE, IXUS, VXUS, IEFA, "
                "IJH, IJR) overlaid with active hedged-equity strategies (JHEQX, JEPI, "
                "JEPQ, HELO) that participate in upside while explicitly pricing left-tail "
                f"risk; a multi-sector fixed income book{_fi_list} built around yield "
                "generation through credit and "
                "floating-rate exposure rather than duration ballast; "
                + "; ".join(_synthesis_tail[:-1]) + "; and " + _synthesis_tail[-1] + "."
            )
            st.markdown(
                "This is a thoughtful diversifier, the kind of book a careful manager builds "
                "when optimizing for 'won't blow up, won't underperform by much, generates "
                "income, sleeps well at night.' The SAA framework is a different philosophy: "
                "factor tilts (Quality, Value, Small Value) rather than market-cap broad "
                "exposure; Treasury and TIPS for duration ballast rather than credit risk for "
                "yield; commodities and REITs at a strategic 10% rather than token positions; "
                "no active hedging overlay; no thematic satellites. Neither approach is wrong; "
                "they are different philosophies for different reasons. Understanding the "
                "gap is more useful than trying to eliminate it."
            )

    with _grid_strategy.container(key="endow-panel-household-dimensions"):
        st.caption("Strategic positioning by dimension.")
        st.dataframe(build_strategic_comparison(), height="content", width="stretch", hide_index=True)
    st.divider()

# ── Toggles ────────────────────────────────────────────────────────────────────
col = st.container()
with col:
    tc1, tc2 = st.columns(2)
    with tc1:
        scope_label = st.radio(
            "View scope",
            ["Total Household", "Self-Directed Only", "Externally Managed Only"],
            horizontal=True,
        )
    with tc2:
        mode_label = st.radio(
            "Fund treatment",
            ["Look Through", "As Held"],
            horizontal=True,
        )
    st.divider()

_SCOPE = {"Total Household": "total", "Self-Directed Only": "self_only", "Externally Managed Only": "external_only"}
_MODE  = {"Look Through": "look_through", "As Held": "as_held"}
scope  = _SCOPE[scope_label]
mode   = _MODE[mode_label]

# ── Compute allocation ─────────────────────────────────────────────────────────
alloc_df = compute_household_allocation(
    positions_df, accounts_df, securities_df, compositions_df, saa_targets_df,
    mode=mode, scope=scope,
)

# From 2,200px the sections below sit two to a row, each ending in its divider (app.py's
# stylesheet): the chart beside the drift of the SAA sleeves, the off-SAA exposure beside
# the accounts, their performance beside the concentration. Below that they stack.
_grid_household = st.container(key="endow-grid-household")

# ── SAA Drift Chart ────────────────────────────────────────────────────────────
with _grid_household.container(key="endow-panel-household-chart"):
    st.subheader("Actual vs. Target — SAA Sleeves")

    saa_chart = (
        alloc_df[~alloc_df["is_off_saa"] & (alloc_df["target_weight"] > 0)]
        .sort_values("percent_weight", ascending=True)
    )

    fig_saa = go.Figure()
    fig_saa.add_trace(go.Bar(
        name="Actual",
        y=saa_chart["sleeve"],
        x=saa_chart["percent_weight"].round(1),
        orientation="h",
        marker_color=_BLUE,
        text=[f"{v:.1f}%" for v in saa_chart["percent_weight"]],
        textposition="outside",
        cliponaxis=False,            # the longest bar's label ran off a phone's chart
    ))
    fig_saa.add_trace(go.Bar(
        name="Target",
        y=saa_chart["sleeve"],
        x=(saa_chart["target_weight"] * 100).round(1),
        orientation="h",
        marker_color=_BLUE_LT,
        marker_line=dict(color=_BLUE, width=1),
        text=[f"{v:.1f}%" for v in saa_chart["target_weight"] * 100],
        textposition="outside",
        cliponaxis=False,
        textfont=dict(color=_GRAY_DK),
    ))
    fig_saa.update_layout(
        barmode="group",
        height=max(320, len(saa_chart) * 44),
        paper_bgcolor="white",
        plot_bgcolor="white",
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(l=0, r=80, t=40, b=4),
        xaxis=dict(
            ticksuffix="%",
            gridcolor="#EBEBEB",
            showgrid=True,
            zeroline=False,
        ),
        yaxis=dict(showgrid=False),
    )
    st.plotly_chart(fig_saa, width="stretch", height="stretch",    # as tall as its row
                    config={"displayModeBar": False})

    st.divider()

# ── Drift Table ────────────────────────────────────────────────────────────────
with _grid_household.container(key="endow-panel-household-drift"):
    st.subheader("Drift Detail")

    # Actionable vs observed framing (Item D)
    if scope == "total":
        pct_self = summary["self_aum"] / summary["total_aum"] * 100 if summary["total_aum"] else 0
        pct_ext  = summary["external_aum"] / summary["total_aum"] * 100 if summary["total_aum"] else 0
        st.info(escape_md(
            f"Drift is computed against the full household aggregate. "
            f"Of the ${summary['total_aum']:,.0f} household, "
            f"${summary['self_aum']:,.0f} ({pct_self:.1f}%) is self-directed and actionable; "
            f"${summary['external_aum']:,.0f} ({pct_ext:.1f}%) is externally-managed and observed. "
            "Aligning to SAA targets primarily requires manager coordination, not unilateral trades."
        ))
    elif scope == "self_only":
        st.info(
            "Showing self-directed account only. Drift here is directly actionable "
            "via the Capital Deployment page."
        )
    else:
        st.info(
            "Showing externally-managed accounts only. Drift is observed context, "
            "not actionable without manager coordination."
        )

    saa_tbl, off_tbl = build_drift_table(alloc_df)

    st.markdown("**SAA Sleeves** — drift vs. target")
    st.dataframe(
        saa_tbl.round({"Actual ($)": 0}),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "Actual (%)": st.column_config.NumberColumn(format="%.1f"),
            "Actual ($)": st.column_config.NumberColumn(**WHOLE_DOLLARS),
            "Target (%)": st.column_config.NumberColumn(format="%.1f"),
            "Drift (pp)": st.column_config.NumberColumn(format="%.1f"),
        },
    )

    st.divider()

# ── Off-SAA Exposure ───────────────────────────────────────────────────────────
with _grid_household.container(key="endow-panel-household-off-saa"):
    st.subheader("Off-SAA Exposure")
    st.caption(
        "Held exposure that maps to no SAA target — not counted as drift."
    )
    st.dataframe(
        off_tbl.round({"Actual ($)": 0}),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "Actual (%)": st.column_config.NumberColumn(format="%.1f"),
            "Actual ($)": st.column_config.NumberColumn(**WHOLE_DOLLARS),
        },
    )
    st.divider()

# ── By-Account Breakdown ───────────────────────────────────────────────────────
with _grid_household.container(key="endow-panel-household-accounts"):
    st.subheader("By-Account Breakdown")
    st.caption(f"Advisor-managed: {_advisor_count}.")

    breakdown_df = build_account_breakdown(positions_df, accounts_df, securities_df)
    breakdown_df = breakdown_df.assign(**{
        "Managed By": [manager_label(m, t) for m, t in
                       zip(breakdown_df["Managed By"], breakdown_df["Tax Treatment"])],
        "Tax Treatment": breakdown_df["Tax Treatment"].replace(TAX_TREATMENT_LABEL)})

    st.dataframe(
        breakdown_df.round({"Total AUM ($)": 0}),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "Total AUM ($)": st.column_config.NumberColumn(**WHOLE_DOLLARS),
        },
    )

    # Every figure on the ledger's own pages rests on its share counts, and the export is
    # the broker's word on them.
    _shares = check_ledger_against_export(positions_df, accounts_df, _as_of_date.isoformat())
    if _shares.mismatches.empty:
        st.caption(_shares.sentence)
    else:
        st.warning(_shares.sentence)
        st.dataframe(
            _shares.mismatches.rename(columns={
                "ticker": "Ticker", "trade_shares": "Trade Ledger",
                "position_qty": "Export", "diff": "Difference"}),
            height="content",
            width="stretch",
            hide_index=True,
            column_config={c: st.column_config.NumberColumn(format="%.3f")
                           for c in ("Trade Ledger", "Export", "Difference")},
        )
    st.divider()

# ── Account Performance ────────────────────────────────────────────────────────
with _grid_household.container(key="endow-panel-household-performance"):
    st.subheader("Account Performance")

    def _returns(load, path):
        """(The file's returns, why they cannot be used or None.)"""
        try:
            return load(path), None
        except ReturnsFileError as exc:
            return pd.DataFrame(), str(exc)

    _perf_df, _perf_problem = _returns(load_household_performance, _PERF_CSV)
    if _perf_problem:
        st.warning(escape_md(_perf_problem))
    elif _perf_df.empty:
        st.info(
            "No returns are on file. To fill this section, copy "
            "`data/seed/household_performance.csv` and `data/seed/household_benchmarks.csv` "
            "to `private/`, and replace their made-up figures with the ones on Fidelity's "
            "Performance tab."
        )
    else:
        _return_type_label = st.radio(
            "Return type",
            ["Time-Weighted (TWR)", "Money-Weighted (MWR)"],
            horizontal=True,
        )
        _return_type = "TWR" if "TWR" in _return_type_label else "MWR"
        st.caption(
            "Time-weighted strips out the effect of deposit/withdrawal timing "
            "(the standard for comparing managers); money-weighted reflects the "
            "actual dollar experience including cash-flow timing."
        )
        _perf_tbl = build_performance_table(_perf_df, _present_accts, return_type=_return_type)
        st.dataframe(_perf_tbl, height="content", width="stretch", hide_index=True,
                     column_config=figures_right(_perf_tbl))
        _no_returns = accounts_without_returns(_perf_tbl)
        st.caption(
            "Returns as Fidelity reported them, typed in by hand and not computed here."
            + (f" None on file for {and_list(_no_returns)}." if _no_returns else "")
        )

        _bench_df, _bench_problem = _returns(load_household_benchmarks, _BENCH_CSV)
        if _bench_problem:
            st.warning(escape_md(_bench_problem))
        elif not _bench_df.empty:
            _spans = " and ".join(_bench_df["as_of_range"].dropna().astype(str).unique())
            st.markdown(f"**Household vs. benchmarks, one year ({_spans})**")
            _bench_tbl = build_benchmark_table(_bench_df)
            st.dataframe(_bench_tbl, height="content", width="stretch", hide_index=True,
                         column_config=figures_right(_bench_tbl))
            # Every figure, and which side of each index the household landed on, is read
            # from the file: no return is typed in a tracked one.
            _bench_read = household_benchmark_sentence(
                dict(zip(_bench_df["benchmark_name"], _bench_df["return_pct"])))
            if _bench_read:
                st.markdown(_bench_read)
    st.divider()

# ── Concentration ──────────────────────────────────────────────────────────────
with _grid_household.container(key="endow-panel-household-concentration"):
    st.subheader("Concentration")

    st.markdown("**Top 5 Holdings by Value**")
    top5_df = build_top_holdings(positions_df, accounts_df, securities_df, n=5)
    st.dataframe(
        top5_df.round({"$ Value": 0}),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "$ Value":         st.column_config.NumberColumn(**WHOLE_DOLLARS),
            "% of Household":  st.column_config.NumberColumn(format="%.1f"),
        },
    )

    st.markdown("**Top 3 Issuers**")
    issuers_df = build_issuer_concentration(positions_df, n=3)
    st.dataframe(
        issuers_df.round({"$ Total": 0}),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "$ Total":         st.column_config.NumberColumn(**WHOLE_DOLLARS),
            "% of Household":  st.column_config.NumberColumn(format="%.1f"),
        },
    )

    st.markdown("**Single-Stock Exposure**")
    st.markdown(build_single_stock_summary(positions_df, securities_df))
    st.divider()

# ── Methodology Note ───────────────────────────────────────────────────────────
col = st.container()
with col:
    with st.expander("Methodology note — household asset location", expanded=False):
        # Resolve the note's figures from the live CSV (never hardcoded). off-SAA is
        # the household-wide look-through total, independent of the page's toggles.
        _note_alloc = compute_household_allocation(
            positions_df, accounts_df, securities_df, compositions_df, saa_targets_df,
            mode="look_through", scope="total",
        )
        _off_saa_value = float(_note_alloc[_note_alloc["is_off_saa"]]["dollar_value"].sum())
        _ext_pct = (summary["external_aum"] / summary["total_aum"] * 100) if summary["total_aum"] else None
        _methodology_vars = {
            "total_aum":     f"${summary['total_aum']:,.0f}",
            "self_aum":      f"${summary['self_aum']:,.0f}",
            "external_pct":  f"{_ext_pct:.1f}%" if _ext_pct is not None else None,
            "account_count": str(summary["account_count"]),
            "funds_of_funds": funds_of_funds_sentence(_funds, positions_df),
            "looked_through_share": looked_through_share(_funds, summary["total_aum"]),
            "off_saa_value": f"${_off_saa_value:,.0f}" if _off_saa_value else None,
        }
        # render_prose raises on any unresolvable figure; escape_md guards the "$" swallow.
        # Decision 1 says why the funds are looked through only while the file holds one.
        st.markdown(escape_md(render_prose(methodology_note_markdown(looks_through=bool(_funds)),
                                           _methodology_vars)))
