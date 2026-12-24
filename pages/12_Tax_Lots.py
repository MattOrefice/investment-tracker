"""Tax Lot Inventory — per-lot cost basis, holding period, and unrealized G/L."""
import math
from datetime import date, timedelta

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Tax Lot Inventory", layout="wide")

from src.asof import as_of_banner, format_long_date, today_et
from src.prose_figures import render
from src.tax_lots import (
    HARVEST_MATERIALITY_THRESHOLD,
    apply_sleeve_filter,
    compute_harvest_pool,
    get_lot_inventory,
    get_sleeve_rollup,
    lot_count_label,
    not_valued_note,
    summary_metrics,
    taxable_accounts,
    unledgered_taxable_notice,
)
from src.harvest import (
    HARVEST_ACTION_THRESHOLD,
    HARVEST_PCT_THRESHOLD,
    compute_harvest_candidates,
    harvest_rates,
)
from src.personal_profile import load_federal_tax, load_tax_residence
from src.holdings import dividend_income, spaxx_modeled_income
from src.prices import get_prices, total_return_series
from src.prose_helpers import escape_md
from src.config import get_demo_banner_text, IS_DEMO
from src.ui_helpers import (demo_portfolio_phrase, render_footer, render_page_header,
                            table_height, to_cents, wide_page)
render_page_header()
wide_page()


TODAY = today_et().isoformat()   # New York's date, as every rendered date is (#443)


# ── Cached data loader ────────────────────────────────────────────────────────

@st.cache_data(ttl=3600, show_spinner=False)
def _load_lots(as_of: str) -> pd.DataFrame:
    # Every taxable account (#362); relief inside is per account.
    return get_lot_inventory(
        as_of, account_ids=[a["account_id"] for a in taxable_accounts()])


@st.cache_data(ttl=3600, show_spinner=False)
def _get_replacement_price(ticker: str, as_of: str) -> float | None:
    """Fetch the most recent close for a replacement ticker. Returns None if unavailable."""
    look_back = (date.fromisoformat(as_of) - timedelta(days=7)).isoformat()
    try:
        p = get_prices(ticker, look_back, as_of)
        if not p.empty:
            series = total_return_series(p).dropna()
            return float(series.iloc[-1]) if not series.empty else None
    except Exception:
        pass
    return None


# ── Formatting helpers ────────────────────────────────────────────────────────

def _fmt_dollar(v: float) -> str:
    return f"${v:,.2f}"


def _fmt_pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _fmt_signed_dollar(v: float) -> str:
    sign = "+" if v >= 0 else ""
    return f"{sign}${v:,.2f}" if v >= 0 else f"-${abs(v):,.2f}"


def _fmt_signed_pct(v: float) -> str:
    sign = "+" if v >= 0 else ""
    return f"{sign}{v * 100:.1f}%"


# ── Page ──────────────────────────────────────────────────────────────────────

if IS_DEMO:
    st.info(get_demo_banner_text())

st.title("Tax Lot Inventory")
st.caption(
    "Per-lot cost basis and unrealized gains, with tax-loss harvest "
    "candidate detection and short-term vs long-term gain composition by sleeve."
)
st.caption(as_of_banner())

with st.expander("How to read this page", expanded=False):
    st.markdown(
        "- **Top metrics**: what the lots cost, what they are worth, and the unrealized "
        "gain or loss, split into short-term (held a year or less, taxed at ordinary "
        "income rates) and long-term (held longer, taxed at the lower capital-gains "
        "rates).\n"
        "- **Harvest Candidate Pool**: the total unrealized loss on lots whose loss is "
        f"more than \\${HARVEST_MATERIALITY_THRESHOLD:.0f} each, the floor below which "
        "round-trip transaction costs typically exceed the benefit. \\$0.00 means no "
        "lot's loss is above it.\n"
        "- **DRIP reinvestments**: each reinvested dividend is a lot of its own, with the "
        "payment-date closing price as cost basis, as Fidelity executes it. The filter "
        "leaves these lots in or out of every figure on the page.\n"
        "- **Days until long-term**: finds short-term lots about to qualify. Selling one "
        "two days early is taxed at ordinary rates; three days later it is not.\n"
        "- **Sleeve Summary**: the same lots by sleeve, which shows where the largest "
        "unrealized gains, and so the most expensive sales, are."
    )

# Scope (#362): every taxable account. A lot in an IRA, a workplace plan or an HSA
# carries no capital-gains consequence, so tax-advantaged accounts are not shown. A
# taxable account whose lots are not in the ledger is DISCLOSED, before the empty
# state, because an empty section would read as "no lots".
_taxable = taxable_accounts()
_account_names = {a["account_id"]: a["name"] for a in _taxable}
st.caption(
    f"Scope: {demo_portfolio_phrase()}." if IS_DEMO else
    "Scope: every taxable account"
    + (f" ({', '.join(a['name'] for a in _taxable)})" if _taxable else "")
    + ". IRAs, workplace plans, and HSAs are not shown: a lot there carries no "
    "capital-gains consequence."
)
_unledgered = unledgered_taxable_notice([a["name"] for a in _taxable if not a["trades"]])
if _unledgered:
    st.warning(_unledgered)

lots = _load_lots(TODAY)

if lots.empty:
    st.info(
        "No lots yet. Record a trade on the Trade Log page and its lot appears here."
    )
    render_footer()
    st.stop()

_not_valued = not_valued_note(lots)
if _not_valued:
    st.warning(_not_valued)

_DRIP_TOGGLE_HELP = (
    "DRIP reinvestments are mechanical reinvestments of distributions, not "
    "discretionary trades. They inherit the position thesis of the parent holding."
)

# ── DRIP visibility toggle ────────────────────────────────────────────────────
# Above the tiles, since it changes every figure on the page.

show_drip = st.toggle(
    "Show DRIP reinvestments",
    value=True,
    key="tl_show_drip",
    help=_DRIP_TOGGLE_HELP,
)

# Single source of truth: all downstream computations use display_lots
display_lots = lots if show_drip else lots[lots["lot_source"] != "drip"].copy()

# ── Summary metric cards ──────────────────────────────────────────────────────

metrics = summary_metrics(display_lots)
harvest_pool, harvest_n = compute_harvest_pool(display_lots)

c1, c2, c3 = st.columns(3)
c4, c5, c6 = st.columns(3)

with c1:
    st.metric("Total Cost Basis", _fmt_dollar(metrics["cost_basis_total"]))
with c2:
    st.metric("Total Market Value", _fmt_dollar(metrics["market_value_total"]))
with c3:
    gl = metrics["unrealized_gl_total"]
    gl_pct = metrics["unrealized_gl_pct"]
    st.metric(
        "Total Unrealized G/L",
        _fmt_signed_dollar(gl),
        delta=_fmt_signed_pct(gl_pct),
        delta_color="normal",
    )
# Net by character, so the two tiles sum to the total: they were gross gains, with
# the losses nowhere on the tiles. LT is the total less ST in whole cents, so the
# figures a reader adds up agree to the cent.
_gl_cents = round(metrics["unrealized_gl_total"] * 100)
_st_cents = round(metrics["unrealized_st_net"] * 100)
with c4:
    st.metric("Short-Term G/L", _fmt_signed_dollar(_st_cents / 100))
with c5:
    st.metric("Long-Term G/L", _fmt_signed_dollar((_gl_cents - _st_cents) / 100))
with c6:
    if harvest_n == 0:
        st.metric("Harvest Candidate Pool", "$0.00")
        st.caption(f"No lot with a loss above ${HARVEST_MATERIALITY_THRESHOLD:.0f}")
    else:
        st.metric("Harvest Candidate Pool", _fmt_dollar(abs(harvest_pool)))
        st.caption(
            f"{lot_count_label(harvest_n)} with a loss above "
            f"${HARVEST_MATERIALITY_THRESHOLD:.0f}"
        )

# The Performance page's current value adds two lines this page's lots do not hold
# (#369): SPAXX's money-market income above its $1.00 NAV, and dividend income from each
# ex-date. Each clause is said only when its figure rounds to a cent or more.
# On New York's date, as the page's figures are (#443).
_spaxx_income = round(spaxx_modeled_income(TODAY), 2) + 0.0
_div_income = round(dividend_income(TODAY), 2) + 0.0
_adds = []
if _spaxx_income:
    _adds.append(f"\\${_spaxx_income:,.2f} of money-market income on SPAXX, modeled at "
                 f"BIL's total return, which the ledger does not record as shares (SPAXX "
                 f"is valued here at its \\$1.00 NAV, as its lots are recorded)")
if _div_income:
    _adds.append(f"\\${_div_income:,.2f} of dividend income, counted from each ex-date "
                 f"until a DRIP lot reinvests it or, where none does, held in SPAXX")
if _adds:
    st.caption(
        f"The Performance page's current value is "
        f"\\${_spaxx_income + _div_income:,.2f} higher: it adds "
        f"{' and '.join(_adds)}. Unrealized G/L is the same on both pages."
    )

# ── Lots: the filters, then the table ─────────────────────────────────────────

st.subheader("Lots")
fc1, fc2, fc3, fc4 = st.columns(4)

all_sleeves = sorted(display_lots["sleeve"].unique().tolist())
st_lot_count = int((display_lots["tax_status"] == "ST").sum())

with fc1:
    selected_sleeves = st.multiselect(
        "Sleeve",
        options=all_sleeves,
        default=[],
        placeholder="All sleeves",
        label_visibility="visible",
    )

with fc2:
    tax_status_filter = st.selectbox(
        "Tax Status",
        options=["All", "ST only", "LT only"],
        index=0,
    )

with fc3:
    gl_filter = st.selectbox(
        "G/L Sign",
        options=["All", "Gains only", "Losses only"],
        index=0,
    )

with fc4:
    if st_lot_count == 0:
        st.number_input(
            "Days until long-term, at most",
            min_value=0,
            max_value=366,
            value=366,
            step=5,
            disabled=True,
            help="Every lot is long-term, so there is nothing to filter.",
        )
        days_to_lt_max = 366
    else:
        days_to_lt_max = st.number_input(
            "Days until long-term, at most",
            min_value=0,
            max_value=366,
            value=366,
            step=5,
            help="Shows the short-term lots within this many days of qualifying as long-term. 366 shows all.",
        )

# Apply filters — sleeve filter starts from display_lots (respects DRIP toggle)
filtered = apply_sleeve_filter(display_lots, selected_sleeves)

if tax_status_filter == "ST only":
    filtered = filtered[filtered["tax_status"] == "ST"]
elif tax_status_filter == "LT only":
    filtered = filtered[filtered["tax_status"] == "LT"]

if gl_filter == "Gains only":
    filtered = filtered[filtered["unrealized_gl"] > 0]
elif gl_filter == "Losses only":
    filtered = filtered[filtered["unrealized_gl"] < 0]

if days_to_lt_max < 366:
    # Only apply this filter to ST lots; LT lots pass through regardless
    st_mask = filtered["tax_status"] == "ST"
    filtered = filtered[~st_mask | (filtered["days_to_lt"] <= days_to_lt_max)]

# ── Lot detail table ──────────────────────────────────────────────────────────

if filtered.empty:
    st.info("No lots match the current filter combination.")
else:
    st.caption((f"All {lot_count_label(len(lots))}" if len(filtered) == len(lots) else
                f"{len(filtered)} of {lot_count_label(len(lots))}")
               + ("" if show_drip else ", with DRIP reinvestments left out") + ".")
    # Build display DataFrame sorted by ticker → purchase date
    display = filtered.sort_values(["ticker", "trade_date"]).copy()

    # Format Days to LT: blank for LT lots
    display["days_to_lt_display"] = display.apply(
        lambda r: "" if r["tax_status"] == "LT" else str(int(r["days_to_lt"])),
        axis=1,
    )

    # Lot source: title-case for display
    display["lot_source_display"] = display["lot_source"].str.title()
    # A fraction in the data; the column prints a percentage.
    display["unrealized_gl_pct"] = display["unrealized_gl_pct"] * 100
    display["account_display"] = display["account_id"].map(_account_names)

    display_cols = {
        "account_display":       "Account",
        "ticker":                "Ticker",
        "sleeve":                "Sleeve",
        "trade_date":            "Purchase Date",
        "days_held":             "Days Held",
        "shares":                "Shares",
        "cost_basis_per_share":  "Cost Basis/Share",
        "cost_basis_total":      "Cost Basis",
        "current_price":         "Current Price",
        "market_value":          "Market Value",
        "unrealized_gl":         "Unrealized G/L",
        "unrealized_gl_pct":     "Unrealized G/L %",
        "tax_status":            "Tax Status",
        "days_to_lt_display":    "Days to LT",
        "lot_source_display":    "Lot Source",
    }

    table = display[list(display_cols.keys())].rename(columns=display_cols)

    st.dataframe(
        table,
        height=table_height(len(table)),
        width="stretch",
        hide_index=True,
        # One account's name on every row says nothing the line at the top does not.
        column_order=[c for c in table.columns
                      if c != "Account" or display["account_id"].nunique() > 1],
        column_config={
            "Purchase Date":    st.column_config.DateColumn("Purchase Date"),
            "Days Held":        st.column_config.NumberColumn("Days Held", format="%d"),
            "Shares":           st.column_config.NumberColumn("Shares", format="%.6f"),
            "Cost Basis/Share": st.column_config.NumberColumn(
                "Cost Basis/Share", format="dollar"
            ),
            "Cost Basis":       st.column_config.NumberColumn("Cost Basis", format="dollar"),
            "Current Price":    st.column_config.NumberColumn("Current Price", format="dollar"),
            "Market Value":     st.column_config.NumberColumn("Market Value", format="dollar"),
            "Unrealized G/L":   st.column_config.NumberColumn(
                "Unrealized G/L", format="dollar"
            ),
            "Unrealized G/L %": st.column_config.NumberColumn(
                "Unrealized G/L %", format="%.1f%%"
            ),
            "Days to LT":       st.column_config.TextColumn("Days to LT", alignment="right"),
            "Tax Status":       st.column_config.TextColumn("Tax Status"),
            "Lot Source":       st.column_config.TextColumn("Lot Source"),
        },
    )

st.divider()

# ── Tax-Loss Harvest Candidates ───────────────────────────────────────────────

# The estimate prices with the federal profile (#727) and the tax residence's state and
# local rates, the profile Liquidity and Asset Location price with: the owner's from
# private/personal_profile.json in personal mode, the synthetic demo profiles in demo.
_federal = load_federal_tax(IS_DEMO)
_residence = load_tax_residence(IS_DEMO)
_rates = harvest_rates(_federal, _residence)


if _rates["problem"]:
    _rates_phrase = f"estimated tax benefit not priced: {_rates['problem']}"
else:
    _included = [f"the {_rates['niit']:.1%} net investment income tax"] if _rates["niit"] else []
    if _rates["where"]:
        _included.append(f"{_rates['where']}'s state and local rates")
    _rates_phrase = (
        f"estimated tax benefit at tax year {_rates['tax_year']}'s "
        + ("synthetic demo " if IS_DEMO else "")
        + f"rates, {_rates['st_rate']:.1%} short-term and {_rates['lt_rate']:.1%} long-term"
        + (f", each including {' and '.join(_included)}" if _included else "")
        + ("" if _rates["where"] else
           f"; no state or local tax is included: {_rates['residence_problem']}")
    )
_candidates = compute_harvest_candidates(display_lots, st_tax_rate=_rates["st_rate"],
                                         lt_tax_rate=_rates["lt_rate"])
_has_candidates = len(_candidates) > 0

with st.expander("Tax-Loss Harvest Candidates", expanded=_has_candidates):
    if not _has_candidates:
        st.info(
            f"No material harvest candidates at the action threshold "
            f"(${HARVEST_ACTION_THRESHOLD:.0f} minimum loss, "
            f"{HARVEST_PCT_THRESHOLD * 100:.0f}% minimum loss percentage)."
        )
    else:
        n_cands = len(_candidates)
        plural  = "s" if n_cands != 1 else ""
        st.markdown(
            f"**{n_cands} material harvest candidate{plural} identified** "
            f"(≥ ${HARVEST_ACTION_THRESHOLD:.0f} loss and "
            f"≥ {HARVEST_PCT_THRESHOLD * 100:.0f}% loss percentage; "
            f"{_rates_phrase})."
        )

        # Candidate summary table
        rows = []
        for c in _candidates:
            ws = (
                f"{format_long_date(c['wash_sale_start_date'])} – "
                f"{format_long_date(c['wash_sale_end_date'])}"
            )
            rows.append(
                {
                    "Account":              _account_names.get(c["account_id"], "—"),
                    "Ticker":               c["ticker"],
                    "Sleeve":               c["sleeve"],
                    "Tax Status":           c["tax_status"],
                    "Shares":               c["shares"],
                    "Unrealized Loss":      c["unrealized_loss"],
                    "Unrealized Loss %":    c["unrealized_loss_pct"] * 100,
                    "Est. Tax Benefit":     c["estimated_tax_benefit"],
                    "Suggested Replacement": c["replacement_ticker"] or "—",
                    "Wash Sale Window":     ws,
                }
            )

        st.dataframe(
            pd.DataFrame(rows),
            height=table_height(len(rows)),
            width="stretch",
            hide_index=True,
            column_config={
                "Account":               st.column_config.TextColumn("Account"),
                "Ticker":                st.column_config.TextColumn("Ticker"),
                "Sleeve":                st.column_config.TextColumn("Sleeve"),
                "Tax Status":            st.column_config.TextColumn("Tax Status"),
                "Shares":                st.column_config.NumberColumn("Shares", format="%.6f"),
                "Unrealized Loss":       st.column_config.NumberColumn("Unrealized Loss", format="dollar"),
                "Unrealized Loss %":     st.column_config.NumberColumn("Unrealized Loss %", format="%.1f%%"),
                "Est. Tax Benefit":      st.column_config.NumberColumn("Est. Tax Benefit", format="dollar"),
                "Suggested Replacement": st.column_config.TextColumn("Suggested Replacement"),
                "Wash Sale Window":      st.column_config.TextColumn("Wash Sale Window"),
            },
        )

        # Per-candidate action blocks
        for c in _candidates:
            ticker  = c["ticker"]
            shares  = c["shares"]
            price   = c["current_price"]
            loss    = c["unrealized_loss"]
            sleeve  = c["sleeve"]
            repl    = c["replacement_ticker"]
            note    = render(c["replacement_rationale"])   # SCHP's sleeve weight
            ws_s    = format_long_date(c["wash_sale_start_date"])
            ws_e    = format_long_date(c["wash_sale_end_date"])

            st.markdown("---")

            if repl is not None:
                repl_price = _get_replacement_price(repl, TODAY)
                if repl_price and repl_price > 0:
                    repl_shares = math.floor((shares * price) / repl_price)
                    repl_clause = (
                        f"Replace with approximately **{repl_shares:,} shares of {repl}** "
                        f"(at ~${repl_price:.2f}/share) to maintain {sleeve} exposure. "
                        f"*{note}*"
                    )
                else:
                    repl_clause = (
                        f"Replace with **{repl}** to maintain {sleeve} exposure. "
                        f"*{note}*"
                    )
                st.markdown(escape_md(
                    f"**{ticker}:** Sell **{shares:,.6f} shares** at **${price:.2f}/share** "
                    f"to realize a **${loss:,.2f}** capital loss. "
                    + repl_clause
                    + f" Do not repurchase {ticker} or substantially identical securities "
                    f"between **{ws_s}** and **{ws_e}**."
                ))
            else:
                st.markdown(escape_md(
                    f"**{ticker}:** Sell **{shares:,.6f} shares** at **${price:.2f}/share** "
                    f"to realize a **${loss:,.2f}** capital loss. "
                    f"No clean replacement available. {note} "
                    f"Do not repurchase {ticker} within 30 days before or after the sale."
                ))

st.divider()

# ── Sleeve summary roll-up ────────────────────────────────────────────────────

st.subheader("Sleeve Summary")
st.caption(
    "The lots above by SAA sleeve: their cost, their value, and the gain or loss in them."
)

rollup = get_sleeve_rollup(filtered)

if rollup.empty:
    st.info("No sleeve data to aggregate.")
else:
    st.dataframe(
        # A fraction in the data; the column prints a percentage.
        to_cents(rollup.assign(**{"Unrealized G/L %": rollup["Unrealized G/L %"] * 100}),
                 "ST Gain", "LT Gain", "Unrealized Loss"),
        height="content",
        width="stretch",
        hide_index=True,
        column_config={
            "Sleeve":           st.column_config.TextColumn("Sleeve"),
            "Lot Count":        st.column_config.NumberColumn(
                "Lots", format="%d",
                help=(
                    "Number of tax lots in this sleeve. Each purchase date and "
                    "DRIP reinvestment creates a separate lot for cost-basis tracking."
                ),
            ),
            "Cost Basis":       st.column_config.NumberColumn("Cost Basis", format="dollar"),
            "Market Value":     st.column_config.NumberColumn("Market Value", format="dollar"),
            "Unrealized G/L":   st.column_config.NumberColumn("Unrealized G/L", format="dollar"),
            "Unrealized G/L %": st.column_config.NumberColumn("Unrealized G/L %", format="%.1f%%"),
            "ST Gain":          st.column_config.NumberColumn("Short-Term Gains", format="dollar"),
            "LT Gain":          st.column_config.NumberColumn("Long-Term Gains", format="dollar"),
            "Unrealized Loss":  st.column_config.NumberColumn("Losses", format="dollar"),
        },
    )

    # Reconciliation note
    total_mv_rollup = rollup["Market Value"].sum()
    total_mv_lots = filtered["market_value"].sum()
    if abs(total_mv_rollup - total_mv_lots) > 0.01:
        st.warning(escape_md(
            f"Sleeve roll-up total (${total_mv_rollup:,.2f}) differs from "
            f"lot-level total (${total_mv_lots:,.2f}) by more than $0.01. "
            "Check for data integrity issues."
        ))

if _rates["problem"]:
    _rates_method = (
        f"**Tax rates**: the estimated tax benefit is not priced — "
        f"{escape_md(_rates['problem'])}. Add a `federal_tax` to "
        "`private/personal_profile.json` to price it.\n\n"
    )
else:
    _plus = " plus the net investment income tax" if _rates["niit"] else ""
    if _rates["where"]:
        _st_local = f" plus {escape_md(_rates['where'])}'s state and local ordinary rates"
        _lt_local = f" plus {escape_md(_rates['where'])}'s state and local gains rates"
        _local = (
            "The state and local rates are the tax residence's, read from the same "
            "profile as Liquidity and Asset Location: "
            + "; ".join(f"{escape_md(j['name'])} {j['ordinary_rate'] * 100:g}% ordinary and "
                        f"{j['gains_rate'] * 100:g}% on gains ({escape_md(j['source'])}, "
                        f"{escape_md(j['source_date'])})"
                        for j in _residence["jurisdictions"]) + ". ")
    else:
        _st_local = _lt_local = ""
        _local = ("No state or local tax is included: "
                  f"{escape_md(_rates['residence_problem'])}. Add a `tax_residence` to "
                  "`private/personal_profile.json` to include it. ")
    _rates_method = (
        f"**Tax rates** (tax year {_rates['tax_year']}): a short-term loss is priced at "
        f"the federal ordinary rate{_plus}{_st_local}, **{_rates['st_rate']:.1%}**, and a "
        f"long-term loss at the federal long-term capital-gains rate{_plus}{_lt_local}, "
        f"**{_rates['lt_rate']:.1%}**. "
        + ("" if _rates["niit"] else "The net investment income tax does not apply. ")
        + _local
        + ("These are the demo's synthetic rates, not a rate read for anyone."
           if IS_DEMO else
           "Federal sources: " + "; ".join(f"{escape_md(s)}, {escape_md(d)}"
                                           for s, d in _federal["sources"].values()) + ".")
        + "\n\n"
    )

with st.expander("Methodology", expanded=False):
    st.markdown(
        _rates_method +
        "**Capital loss offset hierarchy**: capital losses offset capital gains first "
        "(ST losses against ST gains, LT against LT, then cross-character), then up to "
        "$3,000 of ordinary income per year, with excess carried forward indefinitely.\n\n"
        "**Wash sale rule**: a loss is disallowed when the same security, or a "
        "substantially identical one, is bought within 30 days before or after the loss sale "
        "(IRC § 1091). The loss is added to the cost of the shares bought.\n\n"
        "**Cost basis convention for DRIP lots**: DRIP reinvestments are persisted as "
        "separate lot rows using the payment-date closing price as cost basis, matching "
        "Fidelity DRIP execution.\n\n"
        "**Holding period**: it starts the day after a lot is bought, or after a DRIP lot's "
        "payment date, and the lot is long-term once it has been held for more than one "
        "calendar year (IRC § 1222).\n\n"
        "**Replacement suggestions** are educational only; consult a tax advisor before "
        "trading on them."
    )

render_footer()
