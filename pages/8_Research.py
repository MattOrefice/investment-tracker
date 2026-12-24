"""Research page — Security Research."""
import streamlit as st

st.set_page_config(page_title="Research", layout="wide")

import pandas as pd
from collections import defaultdict
from src.asof import as_of_banner
from src.config import get_demo_banner_text, IS_DEMO
from src.db import get_connection
from src.prose_helpers import escape_md
from src.sleeve_config import parent_display
from src.ui_helpers import render_footer, render_page_header, require_portfolio_account
render_page_header()
require_portfolio_account("Security Research")


SPAXX_RATIONALE = (
    "SPAXX is Fidelity's default money market fund and the natural cash vehicle: no transaction "
    "cost and immediate liquidity. It earns roughly the Treasury bill rate less its fee; the Macro "
    "page shows the live rate. BIL exists only for attribution comparison. "
    # Cash has no SAA target, so its share is the operational balance, derived when the
    # text renders ({{cash}}, src/prose_figures.py). It read "The 3% cash weight" (#406
    # item 7).
    "The operational cash balance, {{cash}}, is untargeted liquidity: it funds rebalancing "
    "trades, covers small drawdowns without forced selling, and buffers position friction. It "
    "would be reduced if short rates fell materially below 2%."
)

SPAXX_HOLDING = {
    "ticker": "SPAXX",
    "name": "Fidelity Government Money Market Fund",
    # 0.42% gross and net, per the fund's prospectus dated 2026-06-26. It read "n/a"
    # and counted as zero, so the page said SPAXX "saves 14 bps" against BIL's 0.14%
    # when it costs 28 bps more (2026-09-25 audit, item 8).
    "expense_ratio": 0.0042,
    "security_type": "Money Market Fund",
    "holding_rationale": SPAXX_RATIONALE,
}


def load_research_data():
    with get_connection() as conn:
        sleeves = [dict(r) for r in conn.execute("""
            SELECT ac.asset_class_id, ac.name, ac.target_weight, ac.benchmark_ticker,
                   p.name AS parent_name, p.target_weight AS parent_weight
            FROM asset_classes ac
            JOIN asset_classes p ON ac.parent_id = p.asset_class_id
            ORDER BY p.target_weight DESC, COALESCE(ac.sort_order, 999) ASC
        """).fetchall()]
        secs = [dict(r) for r in conn.execute("""
            SELECT ticker, name, expense_ratio, security_type, holding_rationale, asset_class_id
            FROM securities
        """).fetchall()]
    return sleeves, secs


def _safe_md(text):
    if text:
        st.markdown(escape_md(text))


def _er_str(er, display_override=None):
    if display_override is not None:
        return display_override
    return f"{er * 100:.2f}%" if er is not None else "—"


def _savings_caption(bm_er, h_er):
    if bm_er is None:
        return None
    h_val = h_er if h_er is not None else 0.0
    bps = round((bm_er - h_val) * 10_000)
    unit = "bp" if abs(bps) == 1 else "bps"      # "saves 1 bps" (audit item 9)
    if bps == 0:
        return "Holding matches benchmark"
    elif bps > 0:
        return f"Holding saves {bps} {unit} annually vs. benchmark"
    else:
        return f"Holding costs {abs(bps)} {unit} more than benchmark"


def _pair_benchmarks_holdings(holdings, benchmarks, bm_ticker_str):
    """
    Pair each holding with its benchmark.
    A holding whose ticker is in the sleeve's benchmark_ticker string, with no separate
    benchmark row, is its own benchmark (VNQ is both).
    """
    # "VNQ (60%) + DBC (40%)": the tickers, without the weights. Split on "+" alone,
    # "VNQ (60%) " never matched "VNQ", so VNQ was paired with DBC and shown saving
    # 73 bps against a commodity fund, while PDBC had no comparison at all.
    sleeve_bm_tickers = {part.split("(")[0].strip() for part in (bm_ticker_str or "").split("+")}
    bm_by_ticker = {b["ticker"]: b for b in benchmarks}
    used = set()
    pairs = []

    for h in holdings:
        if h["ticker"] in sleeve_bm_tickers and h["ticker"] not in bm_by_ticker:
            pairs.append({"benchmark": h, "holding": h})
        else:
            explicit = next(
                (b for b in benchmarks if b["ticker"] not in used),
                None,
            )
            if explicit:
                used.add(explicit["ticker"])
            pairs.append({"benchmark": explicit, "holding": h})

    return pairs


# What a sleeve of several funds calls each of them; any other fund goes by its ticker.
_FUND_KIND = {"VNQ": "REITs", "PDBC": "Commodities"}


def _pair_label(ticker: str, n: int) -> str:
    """'REITs (50% of sleeve)' above each fund of a sleeve that holds ``n`` of them. The
    two labels were typed for Real Assets and printed by position, so any other sleeve
    with two funds was headed REITs and Commodities."""
    return f"{_FUND_KIND.get(ticker, ticker)} ({100 / n:.0f}% of sleeve)"


def _comparison_df(bm, h):
    bm_ticker = bm["ticker"] if bm else "—"
    bm_name   = bm["name"] if bm else "—"
    bm_er     = _er_str(bm.get("expense_ratio") if bm else None)

    h_er_display = h.get("_er_display")
    cols = {
        "Benchmark":        [bm_ticker, bm_name, bm_er],
        "Selected Holding": [h["ticker"], h["name"], _er_str(h.get("expense_ratio"), h_er_display)],
    }
    return pd.DataFrame(cols, index=["Ticker", "Name", "Expense Ratio"])


sleeves, secs = load_research_data()
# Seeded prose carries tokens for figures that derive from the data (#406 items 5, 7).
from src.prose_figures import render as _render_figures
for _s in secs:
    _s["holding_rationale"] = _render_figures(_s["holding_rationale"])
SPAXX_HOLDING["holding_rationale"] = _render_figures(SPAXX_RATIONALE)


def _er_of(ticker: str) -> str:
    """A security's expense ratio as the tables show it, from the securities table."""
    er = next((s["expense_ratio"] for s in secs if s["ticker"] == ticker), None)
    if er is None:
        raise ValueError(f"no expense ratio for {ticker!r}: the Featured Selections "
                         "prose quotes it")
    return f"{er * 100:.2f}%"

holdings_by_class   = defaultdict(list)
benchmarks_by_class = defaultdict(list)
for s in secs:
    if s["security_type"] == "ETF":
        holdings_by_class[s["asset_class_id"]].append(s)
    else:
        benchmarks_by_class[s["asset_class_id"]].append(s)

# Pre-compute all sleeve/pair data (Cash uses synthetic SPAXX_HOLDING)
sleeve_data = []
for sleeve in sleeves:
    sid = sleeve["asset_class_id"]
    if sleeve["name"] == "Cash / SPAXX":
        bm = benchmarks_by_class[sid][0] if benchmarks_by_class[sid] else None
        pairs = [{"benchmark": bm, "holding": SPAXX_HOLDING}]
    else:
        pairs = _pair_benchmarks_holdings(
            holdings_by_class[sid],
            benchmarks_by_class[sid],
            sleeve["benchmark_ticker"] or "",
        )
    sleeve_data.append({"sleeve": sleeve, "pairs": pairs})

# Summary stats
n_holdings = sum(len(d["pairs"]) for d in sleeve_data)
# The strategic sleeves, and cash apart: "13 sleeves" counted the 0%-target cash line
# with the twelve every other page names.
n_strategic = sum(1 for s in sleeves if (s["target_weight"] or 0) > 0)
has_cash = any(s["name"] == "Cash / SPAXX" for s in sleeves)
weighted_er = 0.0
portfolio_savings_bps = 0.0
for d in sleeve_data:
    n = len(d["pairs"])
    w_per = d["sleeve"]["target_weight"] / n
    for p in d["pairs"]:
        h_er  = p["holding"].get("expense_ratio")
        bm_er = p["benchmark"].get("expense_ratio") if p["benchmark"] else None
        if h_er is not None:
            weighted_er += w_per * h_er
        if bm_er is not None:
            portfolio_savings_bps += w_per * (bm_er - (h_er or 0.0)) * 10_000

if IS_DEMO:
    st.info(get_demo_banner_text())

# ── Header ─────────────────────────────────────────────────────────────────────
_, col, _ = st.columns([1, 8, 1])
with col:
    st.title("Security Research")
    st.caption("Candidate ETFs by asset class: holdings vs. benchmarks")
    st.caption(as_of_banner())
    er_pct = weighted_er * 100
    _savings_250k = round(portfolio_savings_bps / 10_000 * 250_000)
    st.caption(
        f"{n_strategic} sleeves{' plus cash' if has_cash else ''}  ·  {n_holdings} holdings  ·  "
        f"{er_pct:.2f}% blended ER  ·  {portfolio_savings_bps:.0f} bps savings vs. benchmarks  ·  "
        f"~\\${_savings_250k:,}/yr in ER savings at \\$250k"
    )
    st.divider()

    with st.expander("How to read this page", expanded=False):
        st.markdown(
            "- **Benchmarks**: each sleeve benchmark is the SAA rationale's "
            "attribution target, not always the cheapest passive option. SPY is the "
            "US Large Core benchmark because it's the institutional standard for US "
            "equity, even though VOO is the actual holding at one-third the fee. "
            "Each benchmark is style-matched rather than the cap-weighted core, so "
            "a factor tilt can read as *cheaper* than its benchmark here "
            "(IDHQ vs IQLT, AVIV vs EFV, AVDV vs SCZ). The SAA rationales note that "
            f"the same tilt costs *more* than plain cap-weighted exposure (VEA at {_er_of('VEA')}). "
            "Both are true: a tilt costs more than a plain index fund and less than "
            "the standard fund for the same style. This page compares to the latter, "
            "so selection measures implementation, not the premium.\n"
            # What the loop above computes (#427): it said "sleeve-weighted to reflect
            # actual portfolio allocations", and the weights are the SAA targets.
            "- **ER savings**: calculated as "
            "`Σ(holding_weight × (benchmark_ER − holding_ER)) × portfolio_size`, where "
            "each holding's weight is its sleeve's SAA target split equally across the "
            "sleeve's holdings, not the portfolio's actual allocation. "
            # Derived from the same live values as the headline above, so the
            # example can never restale (it used to hardcode $436/yr / 17 bps).
            f"The \\${_savings_250k:,}/yr figure at \\$250k uses full float precision; "
            f"the {portfolio_savings_bps:.0f} bps display is rounded.\n"
            "- **Featured Selections**: three holdings selected for analytical "
            "differentiation, not performance. SPHQ is a deliberate methodology "
            "bet (accruals screen). IEMG is a cost choice on a broader "
            f"index ({_er_of('IEMG')} vs EEM's {_er_of('EEM')}, with the small caps EEM "
            "leaves out). PDBC is a tax-structure decision: a regulated investment "
            "company reporting on Form 1099, where DBC, on the same index, issues a K-1.\n"
            "- **Comparison tables**: ticker, name, and expense ratio only. "
            "Tracking difference, index methodology differences, and manager "
            "rationale are in the rationale expanders below each holding."
        )

    # ── Featured Selections ──────────────────────────────────────────────────────
    st.subheader("Featured Selections")
    st.caption("How and why this portfolio differs from low-cost index defaults")

    _featured_meta = {
        "SPHQ": {
            "bench":    "QUAL",
            "headline": ("Adds an accruals screen, a check on earnings quality that QUAL's "
                         "index does not make."),
        },
        # IEMG tracks MSCI Emerging Markets IMI (large, mid and small caps); EEM tracks
        # MSCI Emerging Markets (large and mid). The headline said "identical".
        "IEMG": {
            "bench":    "EEM",
            "headline": (f"Broader EM exposure at {_er_of('IEMG')} against EEM's "
                         f"{_er_of('EEM')}: IEMG's MSCI Emerging Markets IMI adds the small "
                         "caps EEM's index leaves out."),
        },
        # From PDBC's prospectus: a regulated investment company, holding its futures
        # through a wholly-owned Cayman Islands subsidiary, reporting on Form 1099, and
        # benchmarked to the DBIQ Optimum Yield Diversified Commodity Index, the index DBC
        # tracks as a commodity pool that issues a K-1. The card compared it with DJP, an
        # ETN that issues no K-1 either, and called PDBC a C-corp and the only no-K-1 fund.
        "PDBC": {
            "bench":    "DBC",
            "headline": (f"The index DBC tracks, held as a regulated investment company: a Form "
                         f"1099 instead of DBC's K-1, at {_er_of('PDBC')} against "
                         f"{_er_of('DBC')}."),
        },
    }
    _sec_by_ticker = {s["ticker"]: s for s in secs}

    _fc1, _fc2, _fc3 = st.columns(3)
    for _col, _ticker in zip([_fc1, _fc2, _fc3], ["SPHQ", "IEMG", "PDBC"]):
        _meta  = _featured_meta[_ticker]
        _sec   = _sec_by_ticker.get(_ticker, {})
        _er    = _sec.get("expense_ratio")
        _er_s  = f"{_er * 100:.2f}%" if _er is not None else "—"
        with _col:
            st.markdown(
                f"**{_ticker}** <span style='color:#666;font-size:0.85rem'>vs {_meta['bench']}</span>",
                unsafe_allow_html=True,
            )
            if _ticker == "PDBC":
                st.caption("Most distinctive rationale")
            st.caption(f"ER: {_er_s}")
            st.caption(_meta["headline"])
            if _sec.get("holding_rationale"):
                with st.expander("Full rationale"):
                    _safe_md(_sec["holding_rationale"])

    st.divider()

# ── Sleeve sections ─────────────────────────────────────────────────────────────
_, col, _ = st.columns([1, 8, 1])
with col:
    current_parent = None

    for d in sleeve_data:
        sleeve = d["sleeve"]
        pairs  = d["pairs"]
        pct    = round(sleeve["target_weight"] * 100, 1)
        bm_str = sleeve["benchmark_ticker"] or "—"

        if sleeve["parent_name"] != current_parent:
            if current_parent is not None:
                st.divider()
            st.subheader(parent_display(sleeve["parent_name"]))
            current_parent = sleeve["parent_name"]

        st.markdown(
            f"##### {sleeve['name']} &nbsp;"
            f"<span style='font-weight:400; font-size:0.875rem; color:#666'>"
            f"{pct}% target &nbsp;·&nbsp; benchmark: {bm_str}</span>",
            unsafe_allow_html=True,
        )

        for p in pairs:
            bm, h = p["benchmark"], p["holding"]
            if len(pairs) > 1:
                st.caption(_pair_label(h["ticker"], len(pairs)))
            df = _comparison_df(bm, h)
            st.dataframe(df, height="content", width='stretch')

            caption = _savings_caption(
                bm.get("expense_ratio") if bm else None,
                h.get("expense_ratio"),
            )
            if caption:
                st.caption(f"· {caption}")

            if h.get("holding_rationale"):
                with st.expander(f"{h['ticker']} rationale"):
                    _safe_md(h["holding_rationale"])

        st.markdown("")

    st.divider()
    with st.expander("Methodology", expanded=False):
        st.markdown(
            "**Data sources**: expense ratios from fund issuer prospectuses "
            "(Vanguard, iShares, Avantis, Invesco, Schwab, Fidelity); "
            # It said "Sleeve target weights locked at portfolio inception (May 2025)":
            # the targets were renormalized since, and nothing locked them (#608). A lock
            # taken before locks held the policy (#525) was given it on the day it was
            # recorded, and its cover says so (cache.policy_recorded_note).
            "a fund's net assets, where a rationale gives them, from its N-PORT filing "
            "with the SEC. Sleeve target weights are the book's current SAA "
            "targets. Each quarter's lock holds the policy as it stood when that lock "
            "was taken, or, for a lock taken before locks held it, as it stood on the "
            "day it was recorded, which that lock's cover states.\n\n"
            "**ER savings**: calculated as "
            "`Σ(holding_weight × (benchmark_ER − holding_ER)) × portfolio_size`, where "
            "each holding's weight is its sleeve's SAA target split equally across the "
            "sleeve's holdings, not the portfolio's actual exposure. "
            # Derived live (see the identical note in the 'How to read this page'
            # expander) — was hardcoded $436/yr / 17 bps, stale after reseeding.
            f"The \\${_savings_250k:,}/yr figure at \\$250k uses full float precision; "
            f"the {portfolio_savings_bps:.0f} bps summary is rounded.\n\n"
            "**Benchmark selection**: each sleeve benchmark is the SAA "
            "rationale's attribution target rather than the cheapest passive option "
            "available. SPY benchmarks US Large Core because it's the institutional "
            "standard for that exposure."
        )
    render_footer()
