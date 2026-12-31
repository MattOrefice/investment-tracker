"""Sleeve Correlation Matrix — rolling pairwise correlations across asset classes."""
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="Correlations", layout="wide")

from src import asset_evaluation as ae
from src.asof import as_of_banner, today_et
from src.charts import GRAY, NAVY, OCHRE, house_style
from src.factors import interpret_correlations
from src.prices import get_prices
from src.prose_helpers import signed
from src.ui_helpers import (figures_table, key_figures, page_head, panel_head, panels,
                            render_footer, render_page_header, show_chart, show_legend)
render_page_header()


TODAY = today_et().isoformat()

# Canonical sleeve→benchmark mapping (single source of truth in asset_evaluation;
# excludes Cash — near-zero variance distorts correlations). Resolved per page
# run — a page executes top-to-bottom on every rerun, so this stays current.
_SLEEVES: dict[str, list[tuple[str, float]]] = ae.sleeve_benchmarks()

_LONG_HISTORY_START = "2007-01-01"   # DBC inception 2006; gives ~15-year overlap

# Sleeves whose benchmark series starts after this date constrain the common
# window well short of 2008; the Extended-history option drops them. On the
# personal book that is US Large Quality (QUAL, 2013); on the demo book also
# Intl Quality (IQLT, 2015). Derived at render time — never a hardcoded list.
_RECENT_CUTOFF = "2010-01-01"


@st.cache_data(ttl=3600, show_spinner=False)
def _load_daily_returns(start_date: str) -> pd.DataFrame:
    """
    Return a DataFrame of daily returns for each sleeve benchmark.
    Blended sleeves (Real Assets) use weighted-average returns.
    Returns only rows where ALL sleeves have data (trading-day intersection).
    Used by the heatmap view; the pair view uses _load_sleeve_returns instead.
    """
    end = TODAY
    ret_dict: dict[str, pd.Series] = {}

    for sleeve_name, components in _SLEEVES.items():
        blended: pd.Series | None = None
        for ticker, weight in components:
            try:
                p = get_prices(ticker, start_date, end)
                p.index = pd.to_datetime(p.index)
                prices = p["adj_close"].ffill()
                daily_ret = prices.pct_change().dropna()
                if blended is None:
                    blended = daily_ret * weight
                else:
                    blended = blended.add(daily_ret * weight, fill_value=0.0)
            except Exception:
                blended = None
                break
        if blended is not None:
            ret_dict[sleeve_name] = blended

    if not ret_dict:
        return pd.DataFrame()

    df = pd.DataFrame(ret_dict)
    # Keep only rows with data for all sleeves, then filter to business days
    # (zero-return rows on both sides indicate non-trading days)
    df = df.dropna()
    non_zero = (df.abs().sum(axis=1) > 0)
    return df[non_zero]


@st.cache_data(ttl=3600, show_spinner=False)
def _load_sleeve_returns(sleeve_name: str) -> pd.Series:
    """
    Load full-history daily returns for a single sleeve's benchmark.

    Fetches from the ticker's earliest available date (requesting from 1990-01-01
    so get_prices returns data from the ticker's actual inception). Used by the
    pair time-series view so each pair uses its own date intersection, not the
    all-sleeve common intersection that _load_daily_returns produces.
    """
    _PAIR_HISTORY_START = "1990-01-01"
    end = TODAY
    components = _SLEEVES.get(sleeve_name, [])
    # Dated though empty: the callers cut it by date, and an undated one stopped the page.
    none = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    blended: pd.Series | None = None
    for ticker, weight in components:
        try:
            p = get_prices(ticker, _PAIR_HISTORY_START, end)
            p.index = pd.to_datetime(p.index)
            prices = p["adj_close"].ffill()
            dr = prices.pct_change().dropna()
            blended = dr * weight if blended is None else blended.add(dr * weight, fill_value=0.0)
        except Exception:
            return none
    if blended is None:
        return none
    # Filter out non-trading-day zeros (ffill artefacts)
    return blended[blended != 0]


@st.cache_data(ttl=3600, show_spinner=False)
def _sleeve_first_dates() -> dict[str, str]:
    """{sleeve -> ISO first date of its benchmark return series}.

    The empirical inception of each sleeve's benchmark, from the same
    full-history loader the pair view uses. Drives the derived history prose:
    which sleeve constrains the common window, and how far the window reaches
    once the late-inception sleeves are dropped. Sleeves whose series fails to
    load are omitted rather than guessed.
    """
    out: dict[str, str] = {}
    for s in _SLEEVES:
        r = _load_sleeve_returns(s)
        if not r.empty:
            out[s] = r.index.min().date().isoformat()
    return out


def _rolling_corr_matrix(returns: pd.DataFrame, window: int) -> pd.DataFrame:
    """Correlation matrix computed on the trailing `window` trading-day returns."""
    tail = returns.tail(window)
    if len(tail) < max(10, window // 4):
        return pd.DataFrame()
    return tail.corr()


def _down(name: str) -> str:
    """A sleeve's name as a narrow column's heading, a word to a line: "Int'l", "Small",
    "Value"."""
    return "<br>".join(name.replace("International", "Int'l").split())


def _corr_heatmap(corr: pd.DataFrame) -> go.Figure:
    labels = list(corr.columns)
    fig = go.Figure(go.Heatmap(
        z=corr.values.tolist(),
        x=[_down(name) for name in labels],
        y=labels,
        text=[[f"{v:.2f}" for v in row] for row in corr.values],
        texttemplate="%{text}",   # sized by Plotly, so a phone's narrow cells still fit
        # White is zero. The scale ran from -0.3 to 1, which put zero in the reds and
        # white at 0.35, so an uncorrelated pair was drawn as an offsetting one.
        colorscale=[[0.0, OCHRE], [0.5, "#ffffff"], [1.0, NAVY]],
        zmin=-1.0,
        zmax=1.0,
        xgap=2, ygap=2,
        showscale=False,          # every cell prints its number
        customdata=[[name for name in labels] for _ in labels],
        hovertemplate="%{y} × %{customdata}<br>ρ = %{z:.3f}<extra></extra>",
    ))
    house_style(fig)
    fig.update_layout(
        xaxis=dict(side="bottom", dtick=1, showgrid=False),     # every sleeve labeled, a phone's too
        yaxis=dict(autorange="reversed", showgrid=False, tickfont=dict(color="#1f2937")),
    )
    return fig


def _corr_lines(fig: go.Figure) -> go.Figure:
    """The look the three charts over time share: -1 to 1, with a line at zero."""
    house_style(fig)
    fig.add_hline(y=0, line_dash="dash", line_color=GRAY, line_width=1)
    fig.update_layout(showlegend=False, hovermode="x unified", margin_t=8)
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(range=[-1.05, 1.05], zeroline=False)
    return fig


# ── page ──────────────────────────────────────────────────────────────────────

_status = page_head("Sleeve Correlations",
                    "How closely the SAA sleeves' benchmarks have moved together. The lower a "
                    "pair's correlation, the more the two diversify each other.")
_status.caption(as_of_banner())
_figures = st.container()
_choice, _how, _method = panels("thirds", "correlations-notes", "window", "how", "method")
with _choice:
    window = st.radio(
        "Rolling window (trading days)",
        options=[30, 60, 120, 252],
        index=1,
        format_func=lambda x: {30: "30d (~1 mo)", 60: "60d (~3 mo)",
                                120: "120d (~6 mo)", 252: "252d (~1 yr)"}[x],
        horizontal=True,
        key="corr_window",
    )
wlabel = f"{window}-day"

col = st.container()
with col:
    with _how.expander("How to read this page", expanded=False):
        st.markdown(
            "- **Heatmap:** the Pearson correlation (ρ) of each pair of sleeve benchmarks "
            "over the window. Near +1 the two move together, near 0 they move "
            "independently, and below 0 they offset each other.\n"
            "- **Average over time:** the mean of every pair's rolling correlation, and the "
            "equity and bond-equity averages apart.\n"
            "- **One pair over time:** how one pair's rolling correlation has changed.\n"
            "- **Rolling window:** the trading days each estimate uses. At 30 days one "
            "volatile week can dominate; at 252 days the estimate lags a change by up to a "
            "year. The 60-day default sits between them."
        )

    # ── Load data ─────────────────────────────────────────────────────────────

    with st.spinner("Loading benchmark prices…"):
        # Start far enough back to support the longest window + time-series
        load_start = (date.fromisoformat(TODAY) - timedelta(days=365 * 15)).isoformat()
        load_start = max(load_start, _LONG_HISTORY_START)
        returns_df = _load_daily_returns(load_start)

    if returns_df.empty:
        st.error("Price data unavailable. Check the internet connection or API limits.")
        render_footer()
        st.stop()

    available_sleeves = list(returns_df.columns)
    if _left_out := ae.sleeves_left_out(available_sleeves, weighted=False):
        st.warning(_left_out)

    # ── Every pair, on the trailing window ────────────────────────────────────
    _matrix, _notable = panels("lead", "correlations-matrix", "heatmap", "pairs")
    corr = _rolling_corr_matrix(returns_df, window)
    with _matrix:
        panel_head(f"Trailing {wlabel} Correlations")
        if corr.empty:
            st.warning(f"Insufficient data for a {window}-day window. Try a shorter window.")
        else:
            show_chart(_corr_heatmap(corr), "correlations-heatmap")
            st.caption(
                # The date the matrix's data actually ends on, not the calendar's.
                f"Matrix computed on the trailing {window} trading days ending "
                f"{pd.Timestamp(returns_df.tail(window).index[-1]).date().isoformat()}. "
                "The columns run in the rows' order. "
                "Navy pairs move together, ochre pairs offset each other, and white is zero. "
                "Rolling correlations are not stationary: in equity drawdowns, pairs that "
                "look unrelated in calm markets tend to move together, so diversification "
                "shrinks when it matters most."
            )

    with _notable:
        panel_head("Notable Pairs")
        if not corr.empty:
            cols = list(corr.columns)
            pairs_df = pd.DataFrame([
                {"Pair": f"{cols[i]} × {cols[j]}", "Correlation": float(corr.iloc[i, j])}
                for i in range(len(cols)) for j in range(i + 1, len(cols))
            ]).sort_values("Correlation").set_index("Pair")
            lowest  = pairs_df.head(3)
            highest = pairs_df.tail(3).iloc[::-1]
            for _title, _pairs, _key in (("Most diversifying, lowest ρ", lowest, "lowest"),
                                         ("Most correlated, highest ρ", highest, "highest")):
                show_legend({_title: None})
                figures_table(_pairs.map(lambda v: f"{v:.3f}"), f"correlations-{_key}",
                              widths=(78, 22))

            _corr_interp = interpret_correlations(corr, set(ae.equity_sleeve_names()))
            if _corr_interp:
                st.markdown(_corr_interp)

            # ── Bond-equity correlation regime block ──────────────────────────
            # Equity sleeve names DERIVED from ae.sleeve_names() (DB-derived at
            # call time), so this resolves to the sleeves THIS book actually has —
            # six on the personal book (one developed-international sleeve), eleven
            # on demo (the four-sleeve split) — instead of hardcoding demo's names,
            # which _load_sleeve_returns cannot resolve against a personal DB.
            _CORE_FI  = "Core Fixed Income"
            _NON_EQUITY = {_CORE_FI, "TIPS", "Real Assets"}
            _EQ_NAMES = [s for s in ae.sleeve_names() if s not in _NON_EQUITY]
            if _CORE_FI in corr.columns:
                _be_curr_pairs = [
                    float(corr.loc[_CORE_FI, eq])
                    for eq in _EQ_NAMES if eq in corr.columns
                ]
                avg_be = sum(_be_curr_pairs) / len(_be_curr_pairs) if _be_curr_pairs else None

                # Pre-2020 baseline: per-pair max histories via _load_sleeve_returns
                # so IEF × SPY extends to ~2002 rather than being capped at QUAL's 2013
                # inception (the heatmap common-intersection constraint).
                _fi_ret = _load_sleeve_returns(_CORE_FI)
                _fi_pre = _fi_ret[_fi_ret.index < pd.Timestamp("2020-01-01")]
                _be_pre_pairs: list[float] = []
                for _eq in _EQ_NAMES:
                    _eq_ret = _load_sleeve_returns(_eq)
                    _eq_pre = _eq_ret[_eq_ret.index < pd.Timestamp("2020-01-01")]
                    _pair_pre = pd.concat([_fi_pre, _eq_pre], axis=1, sort=False).dropna()
                    _pair_pre = _pair_pre[_pair_pre.abs().sum(axis=1) > 0]
                    if len(_pair_pre) >= 30:
                        _be_pre_pairs.append(float(_pair_pre.iloc[:, 0].corr(_pair_pre.iloc[:, 1])))
                pre2020_be = (
                    sum(_be_pre_pairs) / len(_be_pre_pairs)
                    if _be_pre_pairs else None
                )

                if avg_be is not None and pre2020_be is not None:
                    # The two figures and no reading of them (#427).
                    st.markdown(ae.bond_equity_paragraph(pre2020_be, avg_be, window))
                    st.caption(
                        "The same rolling-window methodology underlies the rolling BTC–SPY "
                        "correlation on the Asset Evaluation page."
                    )

    # ── The same correlations over time: every pair, the two families, one pair ─
    _average, _families, _one_pair = panels(
        "thirds", "correlations-over-time", "average", "families", "pair")
    with _average:
        panel_head("Average Over Time")
        # History structure is a property of THIS book's benchmarks — the
        # personal book's window is pinned by QUAL (2013), the demo book's by
        # IQLT (2015) — so the constraining sleeves, the counts, and the
        # reachable start dates are all derived from the price data.
        _firsts       = _sleeve_first_dates()
        _n_total      = len(_firsts)
        _recent       = sorted(
            (s for s, d in _firsts.items() if d > _RECENT_CUTOFF),
            key=lambda s: _firsts[s],
        )
        _constraining = max(_firsts, key=_firsts.get) if _firsts else None
        _full_start   = _firsts.get(_constraining, "")
        _kept_starts  = [d for s, d in _firsts.items() if s not in set(_recent)]
        _ext_start    = max(max(_kept_starts), _LONG_HISTORY_START) if _kept_starts else _LONG_HISTORY_START
        _excl_names   = ", ".join(_recent)

        _over_time_box = st.container()
        _extend = st.container()
        if _recent:
            extended = _extend.checkbox(
                f"Extended history ({_n_total - len(_recent)} sleeves, excludes "
                f"{_excl_names} → returns from ~{_ext_start[:4]})",
                value=False, key="corr_avg_extended",
                help=(
                    f"Drops {_excl_names} (benchmark series starting "
                    f"{', '.join(_firsts[s] for s in _recent)}) so the common "
                    f"return history starts {_ext_start}. The plotted line starts "
                    f"one {window}-day window after the returns begin, so its first "
                    "point is later than that."
                ),
            )
        else:
            extended = False
        _exclude   = list(_recent) if extended else None
        _set_label = (
            f"{_n_total - len(_recent)} sleeves (excludes {_excl_names})"
            if extended else f"{_n_total} sleeves"
        )

        with _over_time_box, st.spinner("Computing average pairwise correlation…"):
            avg_df = ae.average_pairwise_rolling_correlation(
                window=window, start_date="2007-01-01", exclude=_exclude,
            )
            sleeve_ret = ae.get_sleeve_returns(start_date="2007-01-01", exclude=_exclude)
            decomp     = ae.rolling_equity_vs_bondequity(sleeve_ret, window)

        with _over_time_box:
            if avg_df.empty or "mean" not in avg_df.columns or avg_df["mean"].dropna().empty:
                st.warning(
                    f"Insufficient data for a {window}-day window. Try a shorter window."
                )
            else:
                mean_s      = avg_df["mean"].dropna()
                current_avg = float(mean_s.iloc[-1])
                x_min       = mean_s.index.min().isoformat()[:10]
                x_max       = mean_s.index.max().isoformat()[:10]
                show_legend({f"Average {signed(current_avg, 2)}": NAVY, "Range of the pairs": "#d3dae3"})
                fig_avg = go.Figure()
                # min–max dispersion band (drawn first, behind the mean line)
                if {"min", "max"}.issubset(avg_df.columns):
                    _band = avg_df.dropna(subset=["min", "max"])
                    fig_avg.add_trace(go.Scatter(
                        x=_band.index, y=_band["max"], mode="lines",
                        line=dict(width=0), hoverinfo="skip", showlegend=False,
                    ))
                    fig_avg.add_trace(go.Scatter(
                        x=_band.index, y=_band["min"], mode="lines",
                        line=dict(width=0), fill="tonexty",
                        fillcolor="rgba(30,58,95,0.12)",
                        name="Pairwise min–max range", hoverinfo="skip",
                    ))
                fig_avg.add_trace(go.Scatter(
                    x=mean_s.index, y=mean_s.values, mode="lines",
                    name="Average pairwise ρ",
                    line=dict(color=NAVY, width=2),
                ))
                _corr_lines(fig_avg)
                fig_avg.update_xaxes(range=[x_min, x_max])
                show_chart(fig_avg, "correlations-average", short=True)

                st.caption(
                    f"Mean of all pairwise rolling {wlabel} correlations across the "
                    f"{_set_label} · {x_min} to {x_max}. Current average ρ = "
                    f"**{signed(current_avg, 2)}**. Shaded band = min–max of the pairwise "
                    "correlations at each date (the dispersion the average hides)."
                )

                st.caption(ae.interpret_rolling_correlation(current_avg, mean_s))

                if _firsts and _recent:
                    st.caption(
                        f"**History constraint:** the full {_n_total}-sleeve common window "
                        f"starts {_full_start} ({_constraining} benchmark series start), so the "
                        "default view covers the 2020 and 2022 stress episodes but not 2008. "
                        f"*Extended history* drops {_excl_names}; its returns "
                        # The first plotted point, not the first return (#258).
                        f"start {_ext_start}. The line above starts **{x_min}**, one "
                        f"{window}-day window after its returns begin."
                    )

    # Equity vs bond-equity decomposition (separate chart for legibility)
    with _families:
        panel_head("Equity and Bond–Equity")
        _latest = {}
        if not decomp.empty:
            _latest = {name: float(decomp[name].dropna().iloc[-1])
                       for name in ("intra_equity", "bond_equity")
                       if name in decomp.columns and not decomp[name].dropna().empty}
            show_legend({f"{label} {signed(_latest[name], 2)}": color for name, label, color in (
                ("intra_equity", "Among equities", NAVY),
                ("bond_equity", "Bonds with equities", OCHRE)) if name in _latest})
            fig_dec = go.Figure()
            if "intra_equity" in decomp.columns:
                _ie = decomp["intra_equity"].dropna()
                fig_dec.add_trace(go.Scatter(
                    x=_ie.index, y=_ie.values, mode="lines",
                    name="Avg intra-equity ρ",
                    line=dict(color=NAVY, width=2),
                ))
            if "bond_equity" in decomp.columns:
                _be = decomp["bond_equity"].dropna()
                fig_dec.add_trace(go.Scatter(
                    x=_be.index, y=_be.values, mode="lines",
                    name="Avg bond–equity ρ",
                    line=dict(color=OCHRE, width=2),
                ))
            show_chart(_corr_lines(fig_dec), "correlations-families", short=True)
            _n_eq_dec = len([c for c in sleeve_ret.columns if c in ae.equity_sleeve_names()])
            st.caption(
                f"Intra-equity ρ = average correlation among the {_n_eq_dec} equity "
                "sleeves; bond–equity ρ = average correlation between the bond sleeves "
                "(Core Fixed Income, TIPS) and the equity sleeves. Where the bond–equity "
                "line is below zero, bonds tended to rise as equities fell; above zero, "
                "the two moved the same way, as when both fell in 2022."
            )

    with _one_pair:
        with panel_head("One Pair Over Time"), st.container(
                horizontal=True, horizontal_alignment="right", width="content", gap="small"):
            sleeve_a = st.selectbox(
                "Sleeve A", available_sleeves, index=0, key="pair_a",
                label_visibility="collapsed", width=220,
            )
            # Stocks against bonds, by name: the seventh sleeve is Core Fixed Income on a
            # book with six equity sleeves and International Large Value on the demo's.
            default_b = (available_sleeves.index("Core Fixed Income")
                         if "Core Fixed Income" in available_sleeves else 1)
            sleeve_b = st.selectbox(
                "Sleeve B", available_sleeves, index=default_b, key="pair_b",
                label_visibility="collapsed", width=220,
            )

        if sleeve_a == sleeve_b:
            st.info("Select two different sleeves to compare.")
        else:
            # Load each sleeve independently to use their pair-specific date
            # intersection (not the all-sleeve common intersection from
            # returns_df, which is constrained by the youngest benchmark).
            with st.spinner("Loading pair history…"):
                ret_a = _load_sleeve_returns(sleeve_a)
                ret_b = _load_sleeve_returns(sleeve_b)

            pair_df   = pd.DataFrame({"A": ret_a, "B": ret_b}).dropna()
            pair_df   = pair_df[(pair_df.abs().sum(axis=1) > 0)]
            roll_corr = pair_df["A"].rolling(window).corr(pair_df["B"]).dropna()

            if roll_corr.empty or len(roll_corr) < 5:
                st.warning(
                    f"Not enough overlapping history for a {window}-day window. "
                    "Try a shorter window or different sleeves."
                )
            else:
                current_rho = float(roll_corr.iloc[-1])
                x_min = roll_corr.index.min().isoformat()[:10]
                x_max = roll_corr.index.max().isoformat()[:10]

                show_legend({f"Now {signed(current_rho, 2)}": NAVY})
                fig_pair = go.Figure(go.Scatter(
                    x=roll_corr.index, y=roll_corr.values, mode="lines",
                    name=f"ρ ({sleeve_a} × {sleeve_b})", line=dict(color=NAVY, width=2)))
                _corr_lines(fig_pair)
                fig_pair.update_xaxes(range=[x_min, x_max])
                show_chart(fig_pair, "correlations-pair", short=True)

                # Pre-2020 context: rolling average prior to 2020-01-01
                _pre2020_roll = roll_corr[roll_corr.index < pd.Timestamp("2020-01-01")]
                if len(_pre2020_roll) >= 5:
                    _pre2020_rho = float(_pre2020_roll.mean())
                    _diff = current_rho - _pre2020_rho
                    _be_label = (
                        "elevated relative to" if _diff > 0.10
                        else "below" if _diff < -0.10
                        else "near"
                    )
                    _context = (
                        f" The pre-2020 average for this pair was ρ ≈ {_pre2020_rho:.2f}; "
                        f"the current reading of {signed(current_rho, 2)} is {_be_label} "
                        f"the pre-2020 baseline."
                    )
                else:
                    _context = ""

                st.caption(
                    f"Rolling {wlabel} correlation between **{sleeve_a}** and "
                    f"**{sleeve_b}** benchmarks · {x_min} to {x_max}. "
                    f"Current ρ = **{signed(current_rho, 2)}**."
                    + _context
                    + " Dashed line at ρ = 0: values above zero co-move, values below "
                    "offset."
                )

    # ── The page's figures, from the matrix and the two families above ────────
    if not corr.empty:
        _off = [float(corr.iloc[i, j]) for i in range(len(corr)) for j in range(i + 1, len(corr))]
        with _figures:
            key_figures("correlations", [
                ("Average of all pairs", signed(sum(_off) / len(_off), 2), f"The {wlabel} window"),
                ("Among equities", signed(_latest['intra_equity'], 2) if "intra_equity" in _latest
                 else "—", "Average of the equity pairs"),
                ("Bonds with equities", signed(_latest['bond_equity'], 2)
                 if "bond_equity" in _latest else "—", "Core Fixed Income and TIPS"),
                ("Lowest pair", signed(lowest['Correlation'].iloc[0], 2), lowest.index[0]),
                ("Highest pair", signed(highest['Correlation'].iloc[0], 2), highest.index[0]),
                ("Pairs below zero", f"{sum(v < 0 for v in _off)} of {len(_off)}",
                 "They offset each other"),
            ])

    with _method.expander("Methodology", expanded=False):
        # Benchmark enumeration derived from the same DB-derived map the page
        # computes on, so the list names whatever book this is — the old
        # hardcoded nine-ticker list omitted the demo book's IQLT/EFV/SCZ.
        _bare_legs  = [legs[0][0] for legs in _SLEEVES.values() if len(legs) == 1]
        _blend_legs = [
            " + ".join(f"{int(round(w * 100))}% {t}" for t, w in legs)
            + f" blend for {name}"
            for name, legs in _SLEEVES.items() if len(legs) > 1
        ]
        _bench_enum = ", ".join(_bare_legs) + (
            ", and a " + "; a ".join(_blend_legs) if _blend_legs else ""
        )
        st.markdown(
            "- **Series:** each sleeve is measured by its SAA benchmark "
            f"({_bench_enum}). Cash is left out: it barely moves from day to day, so its "
            "correlations are unstable.\n"
            "- **Returns:** the daily percentage change of the adjusted close, which counts "
            "dividends. Days on which no series moved (weekends and holidays) are dropped.\n"
            "- **Estimate:** the Pearson correlation of those returns over the trailing "
            "window. The heatmap and the averages use the days every sleeve has; a single "
            "pair uses all the days its two sleeves share."
        )

    render_footer()
