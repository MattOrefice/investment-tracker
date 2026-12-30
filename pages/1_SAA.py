"""SAA page — Strategic Asset Allocation."""
import logging

import streamlit as st

st.set_page_config(page_title="SAA", layout="wide")


import pandas as pd
import plotly.graph_objects as go
from src.asof import as_of_banner, today_et
from src.config import demo_inception_month, get_demo_banner_text, IS_DEMO
from src.db import get_connection
from src.endowment_benchmarks import (CATEGORIES, PRINCETON, YALE, alternatives_share,
                                      entities, source_line)
from src.holdings import blend_split, get_portfolio_account, sleeve_weights_with_coverage
from src.coverage import cash_at_nav, unresolved_in_weights, unresolved_marker
from src.macro import percentile as macro_percentile
from src.macro import series_without_waiting
from src.prose_helpers import (and_list, blend_split_sentence, cape_valuation_sentence,
                               escape_md, real_yield_condition_note)
from src.rebalance import compute_drift, interpret_rebalance_status
from src.sleeve_config import international_sleeves, parent_display as _dn, sleeve_holdings
from src.shiller import (earlier_years_at_or_above, get_cape_series, latest_reading,
                         read_clause)
from src.simulated_history import start_month
from src.ui_helpers import (demo_portfolio_phrase, render_footer, render_page_header,
                            require_portfolio_account)
render_page_header()
require_portfolio_account("Strategic Asset Allocation")


PARENT_COLORS = {
    "Equity":        "#3D5A80",
    "Fixed Income":  "#4A7C59",
    "Real Assets":   "#8B7355",
    "Cash":          "#AEAEAE",
}


def _safe_md(text):
    if text:
        st.markdown(escape_md(text))


@st.cache_data(ttl=86400, show_spinner=False)
def _load_cape_sentence() -> "tuple[str, float | None]":
    """The thesis's valuation sentence, from the committed CAPE series, and the reading it
    gives (None when the series did not load).

    The reading always carries its month, so a stale series never reads as a current
    stance. That replaces the "(CAPE data through …)" suffix, which nested inside the
    sentence's own parenthesis. A failed read no longer falls back to "elevated
    historically", a label nothing measured. It carries the date it was read and its
    source too (#478 I06).
    """
    try:
        s = get_cape_series().dropna()
        cv = float(s.iloc[-1])
        pct = macro_percentile(s, cv)
        if pct is None:
            raise ValueError("empty CAPE series")
        return cape_valuation_sentence(cv, s.index[-1].strftime("%B %Y"), pct,
                                       earlier_years_at_or_above(s, cv),
                                       read=read_clause(latest_reading())), cv
    except Exception:
        return ("US equity valuations could not be read: the CAPE series did not load "
                "for this render."), None


# The lowest CAPE the thesis's "readings this high" evidence reaches. In Shiller's December
# 4, 2026 file, 34 months had a CAPE of 35 or more and ten years of data after them, all in
# 1998 to 2001, and their real returns ran from -5.9% to 1.1% a year, against an average of
# 6.7% over every month (each month from 1881 to 2016, over the ten years after it). The
# sentence named 40 while CAPE stood at 38.3, and claimed the same with no reading at all
# when the series did not load (December 2026).
CAPE_EVIDENCE_FLOOR = 35.0


def _valuation_timing_sentence(equity_pct: int, cape: "float | None") -> str:
    """The thesis's sentence on timing valuation. It says what readings this high have been
    followed by only when CAPE was read and is CAPE_EVIDENCE_FLOOR or more."""
    if cape is not None and cape >= CAPE_EVIDENCE_FLOOR:
        return (f"The allocation sustains {equity_pct}% in equity rather than timing valuation: "
                "readings this high have been followed by low or negative real returns over the "
                "next 10 years, but valuation alone has been a poor market-timing signal.")
    return (f"The allocation sustains {equity_pct}% in equity rather than timing valuation, "
            "which alone has been a poor market-timing signal.")


def load_saa_data():
    with get_connection() as conn:
        parents = [
            dict(r) for r in conn.execute("""
                SELECT name, target_weight, rationale, benchmark_ticker
                FROM asset_classes
                WHERE parent_id IS NULL AND target_weight > 0
                ORDER BY target_weight DESC
            """).fetchall()
        ]
        sub_classes = [
            dict(r) for r in conn.execute("""
                SELECT ac.name, ac.target_weight, ac.tolerance_band,
                       ac.rationale, ac.benchmark_ticker, p.name AS parent_name
                FROM asset_classes ac
                JOIN asset_classes p ON ac.parent_id = p.asset_class_id
                WHERE ac.target_weight > 0
                ORDER BY p.target_weight DESC, COALESCE(ac.sort_order, 999) ASC
            """).fetchall()
        ]
    # The rationales carry tokens for the weights they quote, filled from the targets
    # (#406 item 5): typed, they went stale when the targets moved.
    from src.prose_figures import render
    for row in parents + sub_classes:
        row["rationale"] = render(row["rationale"])
    return parents, sub_classes


parents, sub_classes = load_saa_data()


def _require_weight(rows, name: str, *, kind: str = "sleeve") -> float:
    """Target weight for a sleeve/parent, or raise. Deliberately NO default.

    Every lookup here previously carried a hardcoded fallback (0.78/0.98,
    0.20/0.98, 0.09/0.98, …) that was EXACTLY the live DB target — bit-identical,
    not merely close. So a renamed, split, or removed row would have templated the
    stale weight into the investment-thesis prose with no error and nothing
    visibly different: the fallback was indistinguishable from a correct lookup by
    value alone, and only membership told them apart. An unresolvable name must
    raise rather than render a plausible wrong number.
    """
    for r in rows:
        if r["name"] == name:
            return float(r["target_weight"])
    raise ValueError(
        f"SAA {kind} {name!r} is absent from asset_classes, but this page templates "
        f"its target weight into the investment-thesis prose below. Present: "
        f"{sorted(r['name'] for r in rows)}. If it was split or renamed, rewrite the "
        f"prose to name the new {kind}s — do not restore a default: the old one was "
        f"bit-identical to the live target and rendered a stale weight silently."
    )

# ── Header ─────────────────────────────────────────────────────────────────────
if IS_DEMO:
    st.info(get_demo_banner_text())

col = st.container()
with col:
    st.title("Strategic Asset Allocation")
    st.caption("Target weights, tolerance bands, and rationale")
    # Deferred into a slot: the banner reports coverage, which is not known until
    # the sleeve weights load further down. The slot holds its position so the
    # rendered order is unchanged. The Performance page does the same.
    _asof_slot = st.empty()
    _asof_slot.caption(as_of_banner())
    st.divider()

# ── Investment thesis ──────────────────────────────────────────────────────────
# From 2,200px the thesis, then the policy bar and its legend, sit beside the sleeve
# table (app.py's stylesheet): the two sections share one panel, and both panels end
# in a divider.
_grid_policy = st.container(key="endow-grid-saa-policy")
_policy = _grid_policy.container(key="endow-panel-saa-policy")
col = _policy
with col:
    st.subheader("Investment Thesis")
    _equity_wt   = _require_weight(parents, "Equity", kind="parent")
    # Summed over the developed-international sleeves PRESENT IN THIS BOOK, read
    # from the DB — one sleeve on the personal book, four on the demo book. The
    # combined figure is identical either way (the split is weight-neutral); the
    # derivation survives both taxonomies instead of hardcoding a sleeve set.
    _intl_sleeve_names = international_sleeves()
    _intl_dev_wt = sum(_require_weight(sub_classes, _s) for _s in _intl_sleeve_names)
    _em_wt       = _require_weight(sub_classes, "Emerging Markets")
    _real_wt     = _require_weight(sub_classes, "Real Assets")
    _tips_wt     = _require_weight(sub_classes, "TIPS")
    _core_fi_wt  = _require_weight(sub_classes, "Core Fixed Income")
    # Both sentences are derived: the reading, and what readings this high have been followed
    # by, said only from CAPE_EVIDENCE_FLOOR up.
    _cape_sentence, _cape = _load_cape_sentence()
    st.markdown(
        # It went on that the allocation "balances them against a normalized 2/10 yield
        # curve and HY credit spreads that do not yet signal stress": two readings typed
        # here, beside a Macro page that had the curve flat at +17 bps and the HY spread in
        # the 94th percentile of its history (December 2026).
        f"{_cape_sentence} {_valuation_timing_sentence(round(_equity_wt * 100), _cape)}"
    )
    # Factor-tilt prose is derived from the sleeves PRESENT IN THIS BOOK, so it
    # describes what is actually held rather than a frozen taxonomy. On the demo
    # book the international tilt sleeves (quality/value/small-value) exist and
    # are named; on the personal book developed international is a single
    # cap-weighted sleeve, so the prose says exactly that instead of claiming
    # tilt holdings the household does not own.
    _holds = sleeve_holdings()
    _us_tilts = [t for _s in ("US Large Quality", "US Large Value", "US Small Cap")
                 for t in _holds.get(_s, [])]
    _intl_core_names = {"International Core", "International Developed"}
    _intl_tilt_tickers = [t for _s in _intl_sleeve_names if _s not in _intl_core_names
                          for t in _holds.get(_s, [])]

    if _intl_tilt_tickers:
        st.markdown(
            "The framework seeks returns from factor and geographic diversification rather than "
            "market-timing calls. Its style tilts target three factors with positive long-run premia: "
            "quality, value, and small-cap value. They are held in the same proportions on both sides "
            f"of the book: {and_list(_us_tilts)} in the US; {and_list(_intl_tilt_tickers)} "
            "internationally. "
            "International data documents these premia on the same terms as domestic data, so holding "
            "them only at home would be home bias."
        )
    else:
        _intl_core_tickers = [t for _s in _intl_sleeve_names for t in _holds.get(_s, [])]
        st.markdown(
            "The framework seeks returns from factor and geographic diversification rather than "
            "market-timing calls. Its style tilts target three factors with positive long-run premia: "
            "quality, value, and small-cap value. The US book holds them through "
            f"{and_list(_us_tilts)}. Developed "
            f"international is a single cap-weighted sleeve ({and_list(_intl_core_tickers)}), and the "
            "tilts are domestic. International data documents these premia on the same terms as "
            "domestic data."
        )
    st.markdown(
        "The tilts are structural: none of them depends on today's valuations."
    )
    # The sleeves as the split defines them: four on the demo book, one on the
    # personal book. "International Developed (20%)" named a sleeve the demo does not have.
    if len(_intl_sleeve_names) > 1:
        _intl_phrase = "The developed-international sleeves (" + ", ".join(
            f"{_s} {round(_require_weight(sub_classes, _s) * 100)}%"
            for _s in _intl_sleeve_names) + ")"
    else:
        _intl_phrase = f"{_intl_sleeve_names[0]} ({round(_intl_dev_wt * 100)}%)"
    st.markdown(
        f"{_intl_phrase} and Emerging Markets "
        f"({round(_em_wt * 100)}%) diversify valuation, at CAPE levels meaningfully below the US. Real "
        f"Assets ({round(_real_wt * 100)}%) adds inflation-correlated diversification with risk "
        f"drivers unlike equity's or duration's. Core Fixed Income ({round(_core_fi_wt * 100)}%) "
        f"holds duration as recession ballast and a source of rebalancing; TIPS "
        f"({round(_tips_wt * 100)}%) adds real-yield exposure against the inflation tail nothing "
        f"else hedges."
    )
    st.divider()

# ── Top-level allocation chart ──────────────────────────────────────────────────
col = _policy
with col:
    fig = go.Figure()
    for p in parents:
        pct   = round(p["target_weight"] * 100)
        dname = _dn(p["name"])
        color = PARENT_COLORS.get(dname, "#888888")
        # Suppress in-bar text on segments under 12%: narrow slices render
        # illegible (vertical letter-stacks on mobile, cramped on desktop). The
        # legend directly below carries the exact value for every segment.
        if pct < 12:
            label = ""
        elif pct >= 14:
            label = f"<b>{dname}</b>  {pct}%"
        else:  # 12–13%
            label = f"<b>{dname}</b>"
        fig.add_trace(go.Bar(
            name=dname,
            x=[pct],
            y=[""],
            orientation="h",
            marker_color=color,
            marker_line_width=0,
            text=label,
            textposition="inside",
            insidetextanchor="middle",
            textfont=dict(color="white", size=13, family="Arial"),
        ))
    fig.update_layout(
        barmode="stack",
        height=90,
        paper_bgcolor="white",
        plot_bgcolor="white",
        showlegend=False,
        margin=dict(l=0, r=0, t=4, b=4),
        xaxis=dict(range=[0, 100], showticklabels=False, showgrid=False,
                   zeroline=False, fixedrange=True),
        yaxis=dict(showticklabels=False, showgrid=False,
                   zeroline=False, fixedrange=True),
    )
    st.plotly_chart(fig, width='stretch', config={"displayModeBar": False})
    # Legend row anchors small-segment labels that can't fit inside the bar
    legend_parts = []
    for p in parents:
        dname = _dn(p["name"])
        c     = PARENT_COLORS.get(dname, "#888")
        pct   = round(p["target_weight"] * 100)
        legend_parts.append(
            f'<span style="color:{c}">■</span>'
            f'&nbsp;<span style="color:#555; font-size:0.85rem">{dname} {pct}%</span>'
        )
    st.markdown("&emsp;".join(legend_parts), unsafe_allow_html=True)
    st.divider()

# ── Sub-class table ────────────────────────────────────────────────────────────
col = _grid_policy.container(key="endow-panel-saa-allocation")
with col:
    st.subheader("Sleeve Allocation")
    st.caption(
        f"Actual weights are for the {demo_portfolio_phrase()}; targets are SAA policy."
        if IS_DEMO else
        f"Actual weights are the **{get_portfolio_account()['display_name']}** "
        "self-directed taxable book (traded ledger); targets are SAA policy. "
        "Retirement and externally-managed accounts are on the Household View."
    )

    _band_line = ""
    _cash_note = ""
    _gap_note = None
    _cash_nav = None
    _weights = None
    try:
        _sw, _sw_cov = sleeve_weights_with_coverage(today_et().isoformat())
        # Only an unresolved holding the ex-cash weights include distorts them (#660).
        # SPAXX is cash, outside their denominator: alone, it leaves the weights and the
        # band status exact, and only the operational cash is at its NAV (_cash_nav).
        _gap_note = unresolved_marker(_sw_cov) if unresolved_in_weights(_sw_cov) else None
        _cash_nav = cash_at_nav(_sw_cov)
        # Rewrite the banner now that coverage is known. Until this point it has
        # the frontier only, which is honest but says nothing about completeness.
        _asof_slot.caption(as_of_banner(coverage=_sw_cov))
        if not _sw.empty:
            _weights = dict(zip(_sw.index, _sw["Actual Weight"].values))
            _targets = {sc["name"]: sc["target_weight"] for sc in sub_classes}
            _bands   = {sc["name"]: sc["tolerance_band"] for sc in sub_classes}
            _band_line = interpret_rebalance_status(compute_drift(_weights, _targets, _bands))
            _cash_mv  = _sw.attrs.get("cash_mv", 0.0)
            _cash_pct = _sw.attrs.get("cash_weight_of_total", 0.0) * 100
            if _cash_mv > 0:
                # Sleeve count from the book itself (12 demo / 9 personal) —
                # the hardcoded "9" was stale on the demo render.
                _n_strategic = sum(1 for sc in sub_classes if sc["target_weight"] > 0)
                _cash_note = (
                    f"Operational cash: **${_cash_mv:,.0f}**, {_cash_pct:.1f}% of total, held in "
                    f"SPAXX with no target. The {_n_strategic} sleeves' weights are shares of "
                    "what is invested."
                )
                if _cash_nav:
                    _cash_note += f" The operational cash is {_cash_nav}."
    except Exception:
        _band_line = ""

    if _gap_note:
        # A holding that could not be priced counted as zero, so the weights below
        # are measured against a smaller book than is actually held — and because
        # they are a share of an ex-cash denominator that shrank with it, the
        # PRICED sleeves are overstated too, not just the unpriced ones. That
        # second half is the non-obvious one and the reason this is a warning
        # rather than a footnote.
        st.warning(
            f"⚠ **Weights exclude part of the book.** {_gap_note} Every sleeve "
            "weight and drift figure below is measured against a smaller book "
            "than you hold — the priced sleeves are overstated, not just the "
            "unpriced ones."
        )
        # The band verdict is computed from those same weights, so neither "in
        # band" nor "out of band" is a claim the data supports. Withdraw it rather
        # than qualify it: a qualified verdict is still read as a verdict.
        st.caption(
            "**Band status:** unavailable — the book could not be fully priced. "
            "Full drift detail and corrective contributions are on the Capital "
            "Deployment page."
        )
    elif _band_line:
        _icon = "✓" if "within their tolerance" in _band_line else "⚠"
        st.caption(
            f"**Band status:** {_icon} {_band_line} "
            "Full drift detail and corrective contributions are on the Capital Deployment page."
        )
    else:
        st.caption(
            "Targets shown. Current drift relative to targets and band-breach status "
            "are on the Capital Deployment page."
        )
    if _cash_note:
        st.caption(_cash_note)
    # Actual and Drift are the columns the caption above describes. A targeted
    # sleeve with no holding reads 0.0 actual. Without weights (nothing held, or the
    # read failed) the columns are left out rather than shown empty.
    rows = []
    for sc in sub_classes:
        row = {
            "Sleeve":      sc["name"],
            "Category":    _dn(sc["parent_name"]),
            "Target (%)":  round(sc["target_weight"] * 100, 1),
        }
        if _weights is not None:
            _a = float(_weights.get(sc["name"], 0.0))
            row["Actual (%)"] = round(_a * 100, 1)
            # "+ 0.0" turns a rounded -0.0 into 0.0.
            row["Drift (pp)"] = round((_a - sc["target_weight"]) * 100, 1) + 0.0
        row["Band (±%)"] = round(sc["tolerance_band"] * 100, 1)
        row["Benchmark"] = sc["benchmark_ticker"] or "—"
        rows.append(row)
    df = pd.DataFrame(rows)
    st.dataframe(
        df,
        width='stretch',
        hide_index=True,
        # Every sleeve without scrolling. A height in pixels counted 35 a row, and from
        # 2,200px the type and the rows grow, so it hid the last of twelve sleeves.
        height="content",
        column_config={
            # Numeric columns right-align by default; whole-percent bands drop the
            # trailing ".0" and both columns are tightened so the figures line up
            # cleanly. Display only — the underlying target and band values are
            # unchanged (targets keep their ex-cash decimal; bands stay ±0.03/±0.02).
            "Target (%)": st.column_config.NumberColumn(format="%.1f", width="small"),
            "Actual (%)": st.column_config.NumberColumn(format="%.1f", width="small"),
            "Drift (pp)": st.column_config.NumberColumn(
                format="%+.1f", width="small",
                help="Actual minus target in percentage points, computed before rounding, "
                     "so it can differ by 0.1 from the rounded columns."),
            "Band (±%)":  st.column_config.NumberColumn(format="%.0f", width="small"),
            "Benchmark": st.column_config.TextColumn(width="medium"),
        },
    )
    # Sum the UNROUNDED policy weights, not the display-rounded column: twelve
    # 1dp-rounded values summed to exactly 99.9 and sat on the tolerance
    # boundary, flagging a book whose true targets sum to 100.0000%. Red now
    # means genuinely mis-seeded, not an unlucky sleeve count.
    total = sum(sc["target_weight"] for sc in sub_classes) * 100
    if abs(total - 100) < 0.1:
        st.markdown(
            f'<span style="color:#2d6a4f; font-size:0.875rem">✓ Allocated: <b>{total:.1f}%</b></span>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f'<span style="color:#c0392b; font-size:0.875rem">'
            f'⚠ Allocated: <b>{total:.1f}%</b> — does not sum to 100%</span>',
            unsafe_allow_html=True,
        )
    # The demo only: the note calls the book a paper trade and its sizing paper, which the
    # personal book is not.
    if IS_DEMO:
        with st.expander("Implementation note", expanded=False):
            st.caption(
                f"The SAA is applied to a paper-trade portfolio from {demo_inception_month()}"
                + (f", and simulated by its own rules from {start_month()} to then"
                   if start_month() else "") + ". The "
                "author's brokerage account holds a partial implementation; this site treats the "
                "SAA as fully implemented at target weights, with the listed ETFs and blended "
                "benchmarks. The methodology (Brinson-Fachler attribution, factor regressions, "
                "macro regime monitoring) is real; the position sizing is paper."
            )
    st.divider()

# ── Rationale expanders ────────────────────────────────────────────────────────
col = st.container()
with col:
    st.subheader("Rationale")
    # From 2,200px the expanders sit two to a row, each as tall as itself (app.py's
    # stylesheet).
    with st.container(key="endow-list-saa-rationale"):
        for sc in sub_classes:
            pct = round(sc["target_weight"] * 100, 1)
            bm  = sc["benchmark_ticker"] or "—"
            with st.expander(f"{sc['name']} — {pct}% (benchmark: {bm})"):
                _safe_md(sc["rationale"])
                # A target that would rise with real yields: whether it is there yet. Left out
                # when the series cannot be read.
                try:
                    _met = real_yield_condition_note(
                        sc["rationale"], lambda: series_without_waiting("DFII10", "2003-01-01"))
                except Exception:
                    logging.exception("the real yield could not be read for %s's condition", sc["name"])
                    _met = None
                if _met:
                    st.caption(_met)
                # A sleeve benchmarked to a blend: its holdings' split against the blend's
                # legs, derived from the trades and prices (audit item 15c).
                try:
                    _legs = blend_split(sc["name"], today_et().isoformat())
                except Exception:
                    _legs = None
                if _legs:
                    st.caption(blend_split_sentence(_legs))
    st.divider()

# ── Endowment comparison panel ─────────────────────────────────────────────────
col = st.container()
with col:
    st.subheader("Endowment Context")
    st.markdown(
        f"This portfolio holds public markets only. At June 30, 2024, Yale had "
        f"{alternatives_share(YALE):.0f}% of its investments in private equity, hedge funds, "
        f"and real assets, and Princeton {alternatives_share(PRINCETON):.0f}%."
    )

    _endo_colors = {
        "Public Equity":          "#2E4057",
        "Private Equity / VC":    "#8C3B3B",
        "Absolute Return / HF":   "#A67B5B",
        "Real Assets":            "#6B7F4A",
        "Fixed Income":           "#4A7C59",
        "Cash and Other":         "#AEAEAE",
    }

    _entities = entities()
    _entity_names = list(_entities.keys())
    _fig_endo = go.Figure()
    for cat in CATEGORIES:
        weights = [_entities[e].get(cat, 0.0) for e in _entity_names]
        _fig_endo.add_trace(go.Bar(
            name=cat,
            y=_entity_names,
            x=weights,
            orientation="h",
            marker_color=_endo_colors[cat],
            text=[f"{w:.0f}%" if w >= 6 else "" for w in weights],
            textposition="inside",
            insidetextanchor="middle",
            textangle=0,
            textfont=dict(color="white", size=11),
            hovertemplate=f"%{{y}}<br>{cat}: %{{x:.1f}}%<extra></extra>",
        ))
    _fig_endo.update_layout(
        barmode="stack",
        height=170,
        paper_bgcolor="white",
        plot_bgcolor="white",
        margin=dict(l=0, r=0, t=4, b=4),
        showlegend=False,
        # A figure that does not fit its segment is left to the hover: on a phone the small
        # ones were turned on their sides.
        uniformtext=dict(minsize=10, mode="hide"),
        xaxis=dict(range=[0, 100], ticksuffix="%", gridcolor="#EBEBEB", showgrid=True),
        yaxis=dict(showgrid=False, ticksuffix="  "),
    )
    st.plotly_chart(_fig_endo, width='stretch', config={"displayModeBar": False})
    # The legend is a line of text under the chart, as the allocation bar's is: Plotly's
    # own did not fit a phone, where it scrolled over the bars.
    st.markdown(
        "&emsp;".join(
            f'<span style="white-space:nowrap"><span style="color:{_endo_colors[c]}">■</span>'
            f'&nbsp;<span style="color:#555; font-size:0.85rem">{c}</span></span>'
            for c in CATEGORIES),
        unsafe_allow_html=True,
    )

    st.markdown(
        "Those allocations rest on manager relationships built over decades, proprietary deal "
        "flow, and capital that can stay locked up for years, none of which a retail brokerage "
        "account offers. This portfolio goes after related risk premia in public markets with "
        "liquid factor ETFs: AVUV for small-cap value, SPHQ for quality, and VEA and IEMG "
        "for international and EM. It gives up the illiquidity premium. The comparison is context: "
        "the portfolio applies the same allocation framework at retail scale, without trying to "
        "replicate endowment returns."
    )
    st.caption(source_line())
    render_footer()

