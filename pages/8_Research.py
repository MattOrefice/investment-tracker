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


def _er_str(er) -> str:
    return f"{er * 100:.2f}%" if er is not None else "—"


def _savings_bps(bm_er, h_er) -> "int | None":
    """What the fund's fee saves a year against its benchmark's, in basis points; below
    zero when it costs more, and None when either fee is not on file."""
    return None if bm_er is None or h_er is None else round((bm_er - h_er) * 10_000)


def _against_benchmark(bm, h) -> str:
    """"VOO (Vanguard S&P 500 ETF, 0.03%) against SPY (...): saves 6 bps a year."""
    fund = f"**{h['ticker']}** ({h['name']}, {_er_str(h.get('expense_ratio'))})"
    if bm is None:
        return f"{fund}. No benchmark is set for it."
    if bm["ticker"] == h["ticker"]:
        return f"{fund} is its own benchmark."
    bps = _savings_bps(bm.get("expense_ratio"), h.get("expense_ratio"))
    unit = "bp" if bps in (1, -1) else "bps"      # "saves 1 bps" (audit item 9)
    verdict = ("" if bps is None else ": the same fee" if bps == 0 else
               f": saves {bps} {unit} a year" if bps > 0 else
               f": costs {-bps} {unit} more a year")
    return (f"{fund} against **{bm['ticker']}** ({bm['name']}, "
            f"{_er_str(bm.get('expense_ratio'))}){verdict}.")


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


def _sleeve_label(sleeve: str, ticker: str, n: int) -> str:
    """'Real Assets: REITs' for a fund of a sleeve that holds ``n`` of them, and the
    sleeve's name alone when it holds one. The two kinds were typed for Real Assets and
    printed by position, so any other sleeve with two funds was headed with them."""
    return f"{sleeve}: {_FUND_KIND.get(ticker, ticker)}" if n > 1 else sleeve


def _fund_table(sleeve_data) -> pd.DataFrame:
    """One row a fund: its sleeve and share of the SAA target, its fee, its benchmark's,
    and what the difference saves."""
    rows = []
    for d in sleeve_data:
        sleeve, pairs = d["sleeve"], d["pairs"]
        for p in pairs:
            bm, h = p["benchmark"], p["holding"]
            bm_er = bm.get("expense_ratio") if bm else None
            rows.append({
                "Sleeve": _sleeve_label(sleeve["name"], h["ticker"], len(pairs)),
                "Target": sleeve["target_weight"] / len(pairs) * 100,
                "Fund": h["ticker"],
                "Name": h["name"],
                "Fee": h["expense_ratio"] * 100 if h.get("expense_ratio") is not None else None,
                "Benchmark": bm["ticker"] if bm else "—",
                "Its fee": bm_er * 100 if bm_er is not None else None,
                "Saves (bps)": _savings_bps(bm_er, h.get("expense_ratio")),
            })
    return pd.DataFrame(rows)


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
        if h_er is not None and bm_er is not None:
            portfolio_savings_bps += w_per * (bm_er - h_er) * 10_000

if IS_DEMO:
    st.info(get_demo_banner_text())

# ── Header ─────────────────────────────────────────────────────────────────────
col = st.container()
with col:
    st.title("Security Research")
    st.caption("The fund held in each sleeve, the benchmark it is measured against, and why "
               "it was chosen.")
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
            "- **Benchmarks**: each is the fund the sleeve's return is measured against, not "
            "always the cheapest one. SPY is US Large Core's because it is the institutional "
            "standard for US equity, though VOO is held at one-third the fee.\n"
            "- **Tilts**: a tilt's benchmark has the same style, so a tilt can cost *less* "
            "than its benchmark here (IDHQ against IQLT, AVIV against EFV, AVDV against SCZ) "
            f"and *more* than a plain index fund (VEA at {_er_of('VEA')}), as the SAA "
            "rationales say. Selection then measures the fund chosen, not the tilt.\n"
            # What the loop above computes (#427): it said "sleeve-weighted to reflect
            # actual portfolio allocations", and the weights are the SAA targets.
            "- **ER savings**: calculated as "
            "`Σ(holding_weight × (benchmark_ER − holding_ER)) × portfolio_size`, where "
            "each holding's weight is its sleeve's SAA target split equally across the "
            "sleeve's holdings, not the portfolio's actual allocation. "
            # Derived from the same live values as the headline above, so the
            # example can never restale (it used to hardcode $436/yr / 17 bps).
            f"The \\${_savings_250k:,}/yr figure at \\$250k is computed before the "
            f"{portfolio_savings_bps:.0f} bps is rounded.\n"
            "- **Featured Selections**: three funds that each show a different kind of "
            "decision, not the best performers: a bet on method (SPHQ), a lower cost on a "
            "broader index (IEMG), and a tax structure (PDBC).\n"
            "- **Funds and Benchmarks**: the table compares fees. Differences in index, "
            "method, and tracking are in each fund's rationale below it."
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
    for _col, (_ticker, _meta) in zip(st.columns(3), _featured_meta.items()):
        with _col.container(border=True, height="stretch"):
            st.markdown(f"**{_ticker}** instead of {_meta['bench']}")
            st.write(_meta["headline"])

    # ── Every fund ──────────────────────────────────────────────────────────────
    st.subheader("Funds and Benchmarks")
    st.dataframe(
        _fund_table(sleeve_data), hide_index=True, width="stretch", height="content",
        column_config={
            "Target": st.column_config.NumberColumn(
                format="%.1f%%", help="The fund's share of the book: its sleeve's SAA target, "
                                      "split equally when the sleeve holds more than one."),
            "Fee": st.column_config.NumberColumn(format="%.2f%%", help="Expense ratio"),
            "Its fee": st.column_config.NumberColumn(format="%.2f%%",
                                                     help="The benchmark's expense ratio"),
            "Saves (bps)": st.column_config.NumberColumn(
                format="%d", help="Below zero, the fund costs more than its benchmark."),
        })

    # ── Why each fund ───────────────────────────────────────────────────────────
    st.subheader("Why Each Fund")
    current_parent = None
    for d in sleeve_data:
        sleeve, pairs = d["sleeve"], d["pairs"]
        if sleeve["parent_name"] != current_parent:
            current_parent = sleeve["parent_name"]
            st.markdown(f"#### {parent_display(current_parent)}")
            # From 2,200px a group's expanders sit two to a row, each as tall as itself
            # (app.py's stylesheet). Keyed by the group's first sleeve, which no other
            # group shares.
            _group = st.container(key=f"endow-list-research-{sleeve['asset_class_id']}")
        with _group:
            for p in pairs:
                bm, h = p["benchmark"], p["holding"]
                where = _sleeve_label(sleeve["name"], h["ticker"], len(pairs)).replace(": ", ", ")
                with st.expander(f"{h['ticker']}: {where}"):
                    st.caption(escape_md(_against_benchmark(bm, h)))
                    _safe_md(h.get("holding_rationale"))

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
            "day it was recorded, which that lock's cover states."
        )
    render_footer()
