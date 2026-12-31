"""Capital deployment page — contribution allocation and band-breach rebalancing."""
import streamlit as st

st.set_page_config(page_title="Capital Deployment", layout="wide")

import logging

import pandas as pd
from src.asof import as_of_banner, format_long_date, today_et
from src.config import get_demo_banner_text, IS_DEMO, is_write_enabled
from src.db import get_connection
from src.holdings import (get_holdings_on_date, get_portfolio_account, get_portfolio_account_id,
                          look_back_start, sleeve_weights_with_coverage)
from src.coverage import (unresolved_marker, empty_book_note, empty_book_state, EMPTY_UNPRICED,
                          cash_at_nav, unresolved_in_weights)
from src.prices import get_prices
from src.prose_helpers import escape_md
from src.rebalance import (
    compute_drift,
    interpret_rebalance_status,
    rebalance_action_text,
    suggest_buys,
    suggest_contributions,
    unfunded_target_sleeves,
    unfunded_warning,
    SUM_INVARIANT_TOLERANCE,
)
from src.trade_writer import build_thesis_lookup, write_trades_batch
from src.ui_helpers import (demo_portfolio_phrase, render_footer, render_page_header,
                            require_portfolio_account, wide_page)
render_page_header()
wide_page()
require_portfolio_account("Capital Deployment")



@st.cache_data(ttl=3600, show_spinner=False)
def _load_data(as_of: str) -> dict:
    sleeve_df, sleeve_cov = sleeve_weights_with_coverage(as_of)

    with get_connection() as conn:
        band_rows = conn.execute(
            "SELECT name, tolerance_band FROM asset_classes WHERE parent_id IS NOT NULL"
        ).fetchall()
        saa_bands = {r["name"]: float(r["tolerance_band"]) for r in band_rows}

        target_rows = conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NOT NULL"
        ).fetchall()
        saa_targets_full = {r["name"]: float(r["target_weight"]) for r in target_rows}

        sec_rows = conn.execute(
            """SELECT s.ticker, ac.name AS sleeve
               FROM securities s
               JOIN asset_classes ac ON s.asset_class_id = ac.asset_class_id"""
        ).fetchall()
        ticker_to_sleeve = {r["ticker"]: r["sleeve"] for r in sec_rows}

        # SAA carrier ticker(s) per sleeve (is_in_saa=1) — used to name what to buy
        # when a targeted sleeve has no holdings yet. Derived from the DB so a
        # sleeve/ticker change can never stale the message.
        carrier_by_sleeve: dict[str, list[str]] = {}
        for r in conn.execute(
            "SELECT ac.name AS sleeve, s.ticker FROM securities s "
            "JOIN asset_classes ac ON s.asset_class_id = ac.asset_class_id "
            "WHERE s.is_in_saa = 1 ORDER BY s.ticker"
        ).fetchall():
            carrier_by_sleeve.setdefault(r["sleeve"], []).append(r["ticker"])

        pos_theses = [dict(r) for r in conn.execute("""
            SELECT pt.thesis_id, pt.title, pt.conviction, pt.status,
                   it.title AS parent_title
            FROM theses pt
            LEFT JOIN theses it ON pt.parent_thesis_id = it.thesis_id
            WHERE pt.level = 'position'
            ORDER BY pt.title
        """).fetchall()]

    if sleeve_df.empty:
        return {
            "sleeve_df": sleeve_df,
            "saa_bands": saa_bands,
            "saa_targets_full": saa_targets_full,
            "ticker_to_sleeve": ticker_to_sleeve,
            "carrier_by_sleeve": carrier_by_sleeve,
            "pos_theses": pos_theses,
            "gap_note": unresolved_marker(sleeve_cov),
            "coverage": sleeve_cov,
            "prices": {},
            "portfolio_value": 0.0,
            "invested_value": 0.0,
            "spaxx_value": 0.0,
        }

    holdings = get_holdings_on_date(as_of, account_id=get_portfolio_account_id())

    # Each holding at the close its sleeve weight is measured at: the latest stored one,
    # however old. This read the last seven days alone, so when no close had been stored
    # for a week the page weighted every holding and then said none had a price.
    prices: dict[str, float] = {}
    for ticker in holdings.index:
        if ticker == "SPAXX":
            prices[ticker] = 1.0
            continue
        try:
            p = get_prices(ticker, look_back_start(ticker, as_of), as_of)
            if not p.empty:
                prices[ticker] = float(p["close"].ffill().iloc[-1])
        except Exception:
            logging.exception("no price for %s", ticker)     # the page says it has none

    # Phase 38a — strategic weights are ex-cash; the operational-cash figures
    # live on sleeve_df.attrs. invested_value (total − cash) is the base for all
    # weight×value and deployment-dollar math; spaxx_value is the funding float.
    portfolio_value = float(sleeve_df.attrs.get("total_value", sleeve_df["Market Value"].sum()))
    invested_value  = float(sleeve_df.attrs.get("invested_value", portfolio_value))
    spaxx_value     = float(sleeve_df.attrs.get("cash_mv", 0.0))

    return {
        "gap_note": unresolved_marker(sleeve_cov),
        "coverage": sleeve_cov,
        "sleeve_df": sleeve_df,
        "saa_bands": saa_bands,
        "saa_targets_full": saa_targets_full,
        "ticker_to_sleeve": ticker_to_sleeve,
        "carrier_by_sleeve": carrier_by_sleeve,
        "pos_theses": pos_theses,
        "prices": prices,
        "portfolio_value": portfolio_value,
        "invested_value": invested_value,
        "spaxx_value": spaxx_value,
    }


# ── Page ─────────────────────────────────────────────────────────────────────

if IS_DEMO:
    st.info(get_demo_banner_text())

st.title("Capital Deployment")
st.caption(
    "How to split new cash across the sleeves so the book moves toward its SAA targets, and "
    "which sleeves have drifted outside their bands. Trades are placed at the broker."
)
st.caption(
    # Scope, not existence (#268): this renders before the data load, so it cannot
    # know whether figures follow. "Are the X book" read as a promise that the
    # empty-book states below then withdrew.
    f"Allocation and drift figures on this page, when shown, are for the "
    f"{demo_portfolio_phrase()}."
    if IS_DEMO else
    f"Allocation and drift figures on this page, when shown, are for the "
    f"**{get_portfolio_account()['display_name']}** self-directed taxable book. The "
    "account each deployment is *logged to* is chosen in the Deploy section below and "
    "may differ."
)
# The drift below is priced like every other page's figures, so it names the same
# price date. A slot, filled once the coverage record is known (as on the SAA page).
_asof_slot = st.empty()
_asof_slot.caption(as_of_banner())

with st.expander("How to read this page", expanded=False):
    st.markdown(
        "- **Deploy New Cash**: enter a contribution and see how to split it across "
        "sleeves: close drift first, then distribute the remainder by SAA target weight. "
        "The Suggested \\$ column is editable, so amounts can match actual broker fills; "
        "the share counts follow it.\n"
        "- **Rebalancing Check**: detects when any sleeve has drifted outside its "
        "tolerance band (the Methodology below lists each sleeve's) and suggests the "
        "buys that would correct it. The table is read-only; trades are placed at the "
        "broker.\n"
        "- **Rationale tags**: 'close drift' means the sleeve is below target and the "
        "cash does not cover every shortfall, so it gets a share in proportion to its "
        "shortfall; 'mixed' means the sleeve is below target, its shortfall is filled, "
        "and it also gets a share of the cash left over; 'maintain target' and 'above "
        "target' mean the sleeve is at or above its target and gets only its share of "
        "the cash left over.\n"
        "- **Execute and Log**: shows the final trades for confirmation, then writes them "
        "to the Trade Log. In the public demo nothing is written."
    )

today = today_et().isoformat()
data = _load_data(today)
sleeve_df = data["sleeve_df"]
# The record itself, not just its rendered marker: the sizing functions need to
# tell "not held" from "held but unpriced", which the price dict alone cannot.
_coverage = data["coverage"]
# Defined here, immediately after the load, because BOTH suggestion paths
# below (contribution sizing and the band-breach buys) gate on
# it, and they run before the band verdict does. Only an unresolved holding the
# ex-cash weights include sets it (#660): SPAXX is the funding float, outside their
# denominator, so alone it leaves the bands and the suggestions standing, and only
# the float is at its NAV (_cash_nav).
_gap_note = data.get("gap_note") if unresolved_in_weights(_coverage) else None
_cash_nav = cash_at_nav(_coverage)
_asof_slot.caption(as_of_banner(coverage=_coverage))

if sleeve_df.empty:
    # Three different conditions land here and the old single sentence ("No
    # holdings found. Seed the database first.") was false in all three — see
    # empty_book_note. The record needed to tell them apart is _coverage, bound
    # two lines above and, until this change, never read on this path.
    #
    # Still st.stop(): everything below is sized from weights that do not exist,
    # and rendering holdings under a failure banner invites reading them as a
    # partial answer. Stop, having said what happened.
    if empty_book_state(_coverage) == EMPTY_UNPRICED:
        st.warning(empty_book_note(_coverage))   # a failure to measure
    else:
        st.info(empty_book_note(_coverage))      # a fact about the book
    render_footer()
    st.stop()

sleeve_weights   = dict(zip(sleeve_df.index, sleeve_df["Actual Weight"].values))
saa_targets      = data["saa_targets_full"]
saa_bands        = data["saa_bands"]
ticker_to_sleeve = data["ticker_to_sleeve"]
carrier_by_sleeve = data["carrier_by_sleeve"]
portfolio_value  = data["portfolio_value"]
invested_value   = data["invested_value"]
spaxx_value      = data["spaxx_value"]
prices           = data["prices"]
pos_theses       = data["pos_theses"]

# Ticker → thesis_id (for writing) and ticker → (pos_title, inv_title) (for display)
_thesis_id_lookup: dict[str, int | None] = build_thesis_lookup(pos_theses)
_thesis_title_lookup: dict[str, tuple[str, str]] = {}
for _pt in pos_theses:
    if _pt.get("status") != "active":
        continue
    _parts = (_pt.get("title") or "").rsplit(" — ", 1)
    if len(_parts) == 2:
        _sym = _parts[-1].strip()
        _thesis_title_lookup[_sym] = (_pt["title"], _pt.get("parent_title") or "—")


# ── Confirmation modal ────────────────────────────────────────────────────────

@st.dialog("Confirm trade log entries")
def _execute_confirm_dialog(
    trades_for_confirm: list[dict],
    expected_total: float,
    today_str: str,
    account_id: int,
    account_name: str,
) -> None:
    st.caption(
        f"These trades will be written to your Trade Log dated **{today_str}**, "
        f"in account **{account_name}**. "
        "Edit prices or shares above before confirming if your actual fills differ "
        "from suggestions."
    )

    confirm_rows = []
    for t in trades_for_confirm:
        pos_title, inv_title = _thesis_title_lookup.get(
            t["ticker"], ("—", "—")
        )
        confirm_rows.append({
            "Ticker":            t["ticker"],
            "Sleeve":            ticker_to_sleeve.get(t["ticker"], "—"),
            "Shares":            round(t["shares"], 4),
            "Price":             round(t["price"], 2),
            "Total":             round(t["total_value"], 2),
            "Position Thesis":   pos_title,
            "Investment Thesis": inv_title,
        })
    confirm_df = pd.DataFrame(confirm_rows)
    total_row = pd.DataFrame([{
        "Ticker": "TOTAL", "Sleeve": "", "Shares": None,
        "Price": None,
        "Total": round(sum(t["total_value"] for t in trades_for_confirm), 2),
        "Position Thesis": "", "Investment Thesis": "",
    }])
    st.dataframe(
        pd.concat([confirm_df, total_row], ignore_index=True),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn(format="dollar"),
            "Total": st.column_config.NumberColumn(format="dollar"),
            "Shares": st.column_config.NumberColumn(format="%.4f"),
        },
    )

    col_ok, col_cancel = st.columns(2)
    with col_ok:
        if st.button("Confirm and log", type="primary", width="stretch"):
            ok = write_trades_batch(trades_for_confirm, expected_total, account_id)
            if ok:
                n = len(trades_for_confirm)
                st.session_state["exec_success"] = (
                    f"{n} trade{'s' if n != 1 else ''} logged to Trade Log dated {today_str}"
                )
                st.session_state["contrib_cash"] = 0.0
            else:
                st.session_state["exec_error"] = (
                    "The trades were not logged. Nothing was written, and the app's log has "
                    "the reason."
                )
            st.rerun()
    with col_cancel:
        if st.button("Cancel", width="stretch"):
            st.rerun()


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — Deploy New Cash
# ══════════════════════════════════════════════════════════════════════════════

# From 2,200px Deploy New Cash, the suggested shares and the Rebalancing Check sit two
# to a row, each ending in its divider (app.py's stylesheet). With an amount entered
# the shares sit beside the amounts and the check takes both columns; with none, the
# check sits beside the cash. Below 2,200px they stack in the page's order.
_grid = st.container(key="endow-grid-deployment")
with _grid.container(key="endow-panel-deployment-cash"):
    st.subheader("Deploy New Cash")
    st.caption(
        "The split closes any drift below target first, then spreads the rest by target weight."
        + (" The amount below is an example; any amount works." if IS_DEMO else "")
    )

    if msg := st.session_state.pop("exec_success", None):
        st.success(msg)
    if msg := st.session_state.pop("exec_error", None):
        st.error(msg)

    contrib_cash = st.number_input(
        "New cash to deploy ($)",
        min_value=0.0,
        # The demo opens on an example, so a visitor sees the split and not an empty form.
        value=100.0 if IS_DEMO else 0.0,
        step=100.0,
        key="contrib_cash",
        help="New money being added to the portfolio. Does not include existing SPAXX balance.",
    )

    # Which account these deployment trades are logged to. write_trades_batch no
    # longer guesses — the account is chosen here (visibly), defaulting to the book
    # that currently holds the trades so the common taxable-rebalance flow is one
    # click, but shown and changeable so a deployment is never silently mis-filed.
    # Labelled by display_name, as every other page labels an account (the demo's
    # reads "Paper-trade portfolio"); trades are written by account_id, never by label.
    with get_connection() as _conn:
        _dep_accounts = [dict(r) for r in _conn.execute(
            "SELECT account_id, COALESCE(display_name, name) AS name FROM accounts "
            "WHERE is_active=1 ORDER BY name"
        ).fetchall()]
        _trades_acct_row = _conn.execute(
            "SELECT account_id FROM trades GROUP BY account_id ORDER BY COUNT(*) DESC LIMIT 1"
        ).fetchone()
    _default_acct_id = _trades_acct_row["account_id"] if _trades_acct_row else (
        _dep_accounts[0]["account_id"] if _dep_accounts else None
    )
    _default_idx = next(
        (i for i, a in enumerate(_dep_accounts) if a["account_id"] == _default_acct_id), 0
    )
    _dep_acct_name = st.selectbox(
        "Deploy into account",
        [a["name"] for a in _dep_accounts],
        index=_default_idx,
        key="deploy_account",
        help="The account these trades are logged to. Defaults to the book that holds "
             "your existing trades; change it to deploy into a different account.",
    ) if _dep_accounts else None
    _dep_acct = next((a for a in _dep_accounts if a["name"] == _dep_acct_name), None)

    # A sleeve carrying an SAA target but no priced-held ticker in the self-directed
    # book would have its cash allocation skipped by suggest_contributions, and the
    # function's Suggested-$ invariant would fire. Detect that HERE, before
    # calling it, and name what to buy — the invariant stays armed exactly
    # as-is; we simply stop handing it an impossible input. Mirrors the sleeve_df.empty
    # guard above. Sleeve names and carrier tickers are both derived from the DB, so
    # neither can go stale. What the warning says reads the coverage record (#662): a
    # held holding with no price is named as unpriced, never as "no holdings yet".
    _unfunded = unfunded_target_sleeves(saa_targets, ticker_to_sleeve, prices)

    if contrib_cash > 0 and not _unfunded and not _gap_note:
        orig_suggestions = suggest_contributions(
            portfolio_value=invested_value,
            cash_to_deploy=float(contrib_cash),
            sleeve_weights=sleeve_weights,
            saa_targets=saa_targets,
            ticker_to_sleeve=ticker_to_sleeve,
            prices=prices,
            coverage=_coverage,
        )

        if orig_suggestions.empty:
            st.info("No investable sleeves with known prices. Check the securities table.")
        else:
            # Editable table: user adjusts Suggested $ per ticker
            # The amount second: a phone shows two or three columns before it scrolls.
            editor_cols = ["Ticker", "Suggested $", "Sleeve", "Rationale"]
            edited_df = st.data_editor(
                orig_suggestions[editor_cols],
                column_config={
                    "Ticker":    st.column_config.TextColumn(disabled=True),
                    "Sleeve":    st.column_config.TextColumn(disabled=True),
                    "Rationale": st.column_config.TextColumn(disabled=True),
                    "Suggested $": st.column_config.NumberColumn(
                        "Suggested $",
                        format="dollar",
                        min_value=0.0,
                        step=0.01,
                    ),
                },
                height="content",
                width="stretch",
                hide_index=True,
                key="contrib_editor",
            )

            # Recompute shares from edited $ using original prices
            ticker_prices = dict(zip(orig_suggestions["Ticker"], orig_suggestions["Price"]))
            edited_df = edited_df.copy()
            edited_df["Price"] = edited_df["Ticker"].map(ticker_prices)
            edited_df["Suggested Shares"] = (
                edited_df["Suggested $"] / edited_df["Price"].replace(0, float("nan"))
            ).round(4)

            # ── Reconciliation panel ─────────────────────────────────────────────
            total_alloc = float(edited_df["Suggested $"].sum())
            diff = total_alloc - float(contrib_cash)

            c1, c2, c3 = st.columns(3)
            c1.metric("Total allocated",  f"${total_alloc:,.2f}")
            c2.metric("Cash to deploy",   f"${contrib_cash:,.2f}")

            if abs(diff) < 0.01:
                c3.metric("Difference", "$0.00")
            elif diff > 0:
                c3.metric("Difference", f"${diff:,.2f} overallocated",
                          delta=f"+${diff:,.2f}", delta_color="inverse")
            else:
                c3.metric("Difference", f"${abs(diff):,.2f} unallocated",
                          delta=f"-${abs(diff):,.2f}", delta_color="off")

            # ── Execute and Log ──────────────────────────────────────────────────
            if not is_write_enabled():
                st.info(
                    "Public demo: Execute and Log is illustrative only; "
                    "trades are not written to the store."
                )

            shares_valid = bool((edited_df["Suggested Shares"].fillna(0) > 0).all())
            btn_disabled = (abs(diff) > SUM_INVARIANT_TOLERANCE) or not shares_valid
            if btn_disabled:
                if abs(diff) > SUM_INVARIANT_TOLERANCE:
                    _btn_help = (
                        f"{'Overallocated' if diff > 0 else 'Underallocated'} by "
                        f"${abs(diff):,.2f}: the reconciliation difference exceeds ${SUM_INVARIANT_TOLERANCE:.2f}. "
                        "Adjust amounts above to match cash to deploy."
                    )
                else:
                    _btn_help = "One or more rows have zero or negative shares."
            else:
                _btn_help = (
                    "Writes these trades to the Trade Log dated today. "
                    "Edit amounts above to match your actual broker fills first."
                )

            st.caption(
                "Edit the Suggested \\$ column to match actual broker fills before logging: "
                "the share counts recompute automatically from the edited amounts. "
                "Trades are dated today."
            )

            if st.button(
                "Execute and Log",
                disabled=btn_disabled,
                help=_btn_help,
                type="primary",
            ):
                _today = today_et()
                _trades_for_confirm = []
                for _, _row in edited_df.iterrows():
                    _ticker = _row["Ticker"]
                    _dollars = float(_row["Suggested $"])
                    _shares  = float(_row["Suggested Shares"]) if float(_row["Suggested Shares"]) > 0 else 0.0
                    _price   = (_dollars / _shares) if _shares > 0 else 0.0
                    _trades_for_confirm.append({
                        "ticker":      _ticker,
                        "trade_date":  _today.isoformat(),
                        "action":      "Buy",
                        "shares":      _shares,
                        "price":       round(_price, 4),
                        "total_value": _dollars,
                        "thesis_id":   _thesis_id_lookup.get(_ticker),
                        "lot_source":  "Manual",
                    })
                if _dep_acct is None:
                    st.warning("No active account available to log trades into.")
                else:
                    _execute_confirm_dialog(
                        _trades_for_confirm,
                        float(contrib_cash),
                        format_long_date(_today),
                        int(_dep_acct["account_id"]),
                        _dep_acct["name"],
                    )

            # From 2,200px the shares and the drift preview sit beside the amounts, in a
            # panel of the grid made here (app.py's stylesheet).
            with _grid.container(key="endow-panel-deployment-shares"):
                # ── Updated shares display ───────────────────────────────────────────
                with st.expander("Suggested Shares (recomputed from edited amounts)", expanded=True):
                    shares_display = edited_df[["Ticker", "Suggested Shares", "Price", "Suggested $", "Sleeve"]].copy()
                    st.dataframe(
                        shares_display,
                        height="content",
                        width="stretch",
                        hide_index=True,
                        column_config={
                            "Suggested $":      st.column_config.NumberColumn("Suggested $",      format="dollar"),
                            "Price":            st.column_config.NumberColumn("Price",            format="dollar"),
                            "Suggested Shares": st.column_config.NumberColumn("Suggested Shares", format="%.4f"),
                        },
                    )

                # ── Post-deployment drift preview ────────────────────────────────────
                # Open, as the shares are. At 3,408 it fills the room under the shares,
                # beside the taller amounts (#809); below 2,200px the page is longer by it.
                with st.expander("Post-deployment drift preview", expanded=True):
                    # Map edited ticker allocations back to sleeve level
                    sleeve_alloc_edited: dict[str, float] = {}
                    for _, row in edited_df.iterrows():
                        sleeve = ticker_to_sleeve.get(row["Ticker"], "")
                        sleeve_alloc_edited[sleeve] = sleeve_alloc_edited.get(sleeve, 0.0) + float(row["Suggested $"])

                    new_total = invested_value + total_alloc
                    proj_rows = []
                    for sleeve in sorted(saa_targets):
                        if saa_targets.get(sleeve, 0.0) == 0:
                            continue
                        current_mv = invested_value * sleeve_weights.get(sleeve, 0.0)
                        added = sleeve_alloc_edited.get(sleeve, 0.0)
                        projected_weight = (current_mv + added) / new_total if new_total > 0 else 0.0
                        target = saa_targets[sleeve]
                        proj_rows.append({
                            "Sleeve":    sleeve,
                            "Current":   sleeve_weights.get(sleeve, 0.0) * 100,
                            "Projected": projected_weight * 100,
                            "Target":    target * 100,
                            "Change":    (projected_weight - sleeve_weights.get(sleeve, 0.0)) * 100,
                        })
                    st.dataframe(
                        pd.DataFrame(proj_rows),
                        height="content",
                        width="stretch",
                        hide_index=True,
                        column_config={
                            "Current":   st.column_config.NumberColumn("Current",   format="%.1f%%"),
                            "Projected": st.column_config.NumberColumn("Projected", format="%.1f%%"),
                            "Target":    st.column_config.NumberColumn("Target",    format="%.1f%%"),
                            "Change":    st.column_config.NumberColumn("Change",    format="%+.1f%%"),
                        },
                    )

                st.caption(
                    "To overweight a sleeve persistently, revise SAA targets on the SAA page. "
                    "Per-contribution overrides are appropriate for one-off tactical views; "
                    "document rationale in the Trade Log."
                )
                st.divider()
    elif contrib_cash > 0:
        st.warning(unfunded_warning(_unfunded, ticker_to_sleeve, carrier_by_sleeve, _coverage,
                                    weights_gap=unresolved_in_weights(_coverage)))
    else:
        st.info("Enter a cash amount above to see contribution suggestions.")

    st.divider()


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — Rebalancing Check (band-breach correction)
# ══════════════════════════════════════════════════════════════════════════════

with _grid.container(key="endow-panel-deployment-check"):
    st.subheader("Rebalancing Check")
    st.caption(
        "Each sleeve's weight against its target and its band. A sleeve outside its band is "
        "corrected with new cash."
    )

    with st.expander("Why this rebalancer is buy-only (tax-aware)", expanded=False):
        st.markdown(
            "In a taxable account, selling an overweight sleeve realizes its gains: a certain "
            "tax bill now, to correct a drift that may close by itself. So this page suggests "
            "only buys. New cash and dividends go to the underweight sleeves, which closes an "
            "overweight over time. Trimming is better done inside an IRA or a 401(k), where a "
            "sale is not taxed."
        )

    drift_df = compute_drift(sleeve_weights, saa_targets, saa_bands)

    # ── Drift table ──────────────────────────────────────────────────────────────

    def _status(row: pd.Series) -> str:
        if row["In Band"]:
            return "✓ In band"
        return "▼ Under" if row["Drift"] < 0 else "▲ Over"

    display = drift_df.reset_index().copy()
    display["Status"]        = drift_df.reset_index().apply(_status, axis=1)
    display["Band"]          = display["Band"].map("±{:.0%}".format)
    display["Actual Weight"] = display["Actual Weight"] * 100
    display["Target Weight"] = display["Target Weight"] * 100
    display["Drift"]         = display["Drift"] * 100
    display = display[["Sleeve", "Actual Weight", "Target Weight", "Band", "Drift", "Status"]]

    st.dataframe(
        display,
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "Actual Weight": st.column_config.NumberColumn("Actual Weight", format="%.1f%%"),
            "Target Weight": st.column_config.NumberColumn("Target Weight", format="%.1f%%"),
            "Drift":         st.column_config.NumberColumn("Drift",         format="%+.1f%%"),
        },
    )

    n_outside    = int((~drift_df["In Band"]).sum())
    _status_line = interpret_rebalance_status(drift_df)

    if _gap_note:
        # A third branch beside in-band / out-of-band, because with part of the book
        # unpriced BOTH are claims the data cannot support: the unpriced sleeves show
        # as underweight when they may not be, and the priced ones are overstated
        # against a shrunken ex-cash denominator. This is the #188 render — two failed
        # fetches produced a warning prescribing new contributions to two sleeves whose
        # prices merely did not resolve. It follows the page's own precedent at
        # unfunded_target_sleeves: block the suggestion and name what is missing.
        st.warning(
            f"⚠ **Bands cannot be assessed.** {_gap_note} The sleeves holding them "
            "appear underweight when they may not be, and because weights are measured "
            "ex-cash against a denominator that shrank with them, the priced sleeves "
            "are overstated too. No buy suggestions while the book is incomplete."
        )
    elif n_outside == 0:
        # Calm state — interpret_rebalance_status names the closest-to-breach sleeve
        # and its remaining headroom, so "all in band" is still informative.
        st.success(_status_line)
    else:
        st.warning(_status_line)
        # Per-sleeve tax-aware corrective action for each out-of-band sleeve.
        for _sleeve, _row in drift_df[~drift_df["In Band"]].iterrows():
            st.caption(f"**{_sleeve}** · {rebalance_action_text(_row)}")
    if _cash_nav:
        st.caption(f"The SPAXX balance, the funding float (${spaxx_value:,.2f}), is {_cash_nav}. "
                   "The sleeve weights and bands exclude cash.")
    else:
        st.caption(f"Cash on hand is ${spaxx_value:,.2f}, in SPAXX. The sleeve weights and bands "
                   "exclude it.")

    # ── Band-breach buy suggestions ───────────────────────────────────────────────
    # Asked for only when a sleeve is outside its band. With every sleeve inside, the page
    # asked for an amount and then said there was nothing to spend it on.

    if n_outside:
        rebal_cash = st.number_input(
            "Cash for corrective rebalancing ($)",
            min_value=0.0,
            value=0.0,
            step=100.0,
            key="rebal_cash",
            help=(
                f"Current SPAXX balance: ${spaxx_value:,.2f}"
                f"{f', {_cash_nav}' if _cash_nav else ''}. "
                "Routine contributions go in Deploy New Cash."
            ),
        )

        if rebal_cash > 0 and not _gap_note:
            buy_df, _shortfall, _fully_filled = suggest_buys(
                drift_df=drift_df,
                portfolio_value=invested_value,
                cash_to_deploy=float(rebal_cash),
                ticker_to_sleeve=ticker_to_sleeve,
                prices=prices,
                coverage=_coverage,
            )

            if buy_df.empty:
                st.info("All sleeves within tolerance bands. No rebalancing required.")
            else:
                total_suggested = float(buy_df["Suggested $"].sum())
                leftover        = float(rebal_cash) - total_suggested

                st.dataframe(
                    buy_df,
                    height="content",
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "Price":            st.column_config.NumberColumn("Price",            format="dollar"),
                        "Suggested $":      st.column_config.NumberColumn("Suggested $",      format="dollar"),
                        "Suggested Shares": st.column_config.NumberColumn("Suggested Shares", format="%.4f"),
                    },
                )

                c1, c2, c3 = st.columns(3)
                c1.metric("Total suggested", f"${total_suggested:,.2f}")
                c2.metric("Cash input",       f"${rebal_cash:,.2f}")
                c3.metric("Undeployed",       f"${leftover:,.2f}")

                # What suggest_buys reports decides the sentence, never the amount left over:
                # a caption read off the amount said "all band-breach shortfalls fully filled"
                # over runs where the cash had run out. (The split adds to the cash to the
                # cent, so nothing is left over in those runs.)

                if _fully_filled and leftover > 0.01:
                    st.caption(
                        f"${leftover:,.2f} undeployed: all band-breach shortfalls are fully filled. "
                        "Hold remaining cash or add it to the most underweight sleeve manually."
                    )
                elif _fully_filled is False:
                    # Always disclosed: in this branch the metrics row shows Undeployed $0.00,
                    # which on its own implies the job is done.
                    _unfilled = max(_shortfall - total_suggested, 0.0)
                    st.caption(escape_md(
                        f"Cash exhausted before the breaches closed: this ${total_suggested:,.2f} "
                        f"covers part of ${_shortfall:,.2f} in band-breach shortfalls, leaving "
                        f"${_unfilled:,.2f} unfilled at this cash level. Suggestions above are "
                        f"sized proportionally to each sleeve's shortfall."
                    ))
                st.caption(
                    "Prices based on most recent close. Execute via your broker. "
                    "Shares may need to be rounded to whole numbers depending on your broker."
                )
        else:
            st.info("Enter a cash amount above to see band-breach buy suggestions.")
    st.divider()

with st.expander("Methodology", expanded=False):
    # Bands are RENDERED from asset_classes rather than described in prose. A
    # hand-written rule ("±3% at or above 10%") was false for Real Assets and
    # Income, which sit at 10.2% with a deliberate ±2% band, and any restatement
    # re-stales the moment a sleeve crosses the threshold. This table reads the
    # same column compute_drift applies, so the two cannot disagree.
    st.markdown(
        "**Tiered SAA bands**: larger sleeves carry wider tolerance bands. Each band "
        "below is read from the database alongside its target, so this table cannot "
        "drift from the bands the rebalancing check actually applies. Tighter bands on "
        "smaller sleeves prevent small absolute drift from compounding into meaningful "
        "tracking error against the SAA."
    )
    _band_tbl = pd.DataFrame(
        [
            {
                "Sleeve":         _s,
                "SAA target":     saa_targets[_s] * 100,
                "Tolerance band": saa_bands[_s] * 100,
            }
            for _s in sorted(saa_targets, key=lambda n: -saa_targets[n])
            if saa_targets.get(_s, 0.0) > 0 and _s in saa_bands
        ]
    )
    st.dataframe(
        _band_tbl,
        hide_index=True,
        height="content",
        width="stretch",
        column_config={
            "SAA target":     st.column_config.NumberColumn(format="%.2f%%"),
            "Tolerance band": st.column_config.NumberColumn(format="±%.0f%%"),
        },
    )
    st.markdown(
        "**Contribution priority**: cash first fills each sleeve's shortfall to its SAA "
        "target, in proportion to the shortfalls when the cash does not cover them all. "
        "Cash left over once every shortfall is filled is spread across every sleeve by "
        "target weight, including sleeves above target.\n\n"
        "**Band-breach detection**: a sleeve is in breach if |actual weight − target "
        "weight| > tolerance band. Rebalancing buy suggestions in the Rebalancing Check "
        "section are sized to return the sleeve to its target weight, not to its band "
        "edge.\n\n"
        "**Editable suggestions**: after an edit in Deploy New Cash, Total allocated and "
        "Difference show any mismatch with the cash entered, and the share counts recompute "
        "at the latest close.\n\n"
        "**Execute and Log**: writes the suggested or edited trades to the Trade Log as "
        "manual entries, kept apart there from reinvested dividends and the opening "
        "positions."
    )

render_footer()
