"""Policy Backtest — the book's own SAA policy applied to history (#667), rebuilt for
readability and analysis as the owner decided on October 22, 2026.

Hypothetical everywhere: the disclosure comes first, above the title, and "hypothetical"
is in the page title, the line over every chart and once in every table caption, never in a
section heading. Every figure and date is read from src.policy_backtest.run() and
data/backtest/series.json; none is typed. Each paragraph is the engine's, and no sentence
compares the policy with the S&P 500 or the 60/40 except by stating both figures.

Each book runs its own policy (the owner's decision of October 18, 2026, recorded on
#667). The page fetches nothing, writes nothing and enters no quarter lock, and the
quarterly PDF does not include it (tests/render/test_policy_backtest_page.py).
"""
import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="Policy Backtest (hypothetical)", layout="wide")

from src import policy_backtest as pb
from src.benchmarks import naive_60_40_label, naive_60_40_legs
from src.config import IS_DEMO
from src.prose_helpers import and_list, escape_md, signed
from src.simulated_history import start_month
from src.charts import GRAY, NAVY, OCHRE, SLATE, house_style
from src.ui_helpers import (figures_table, jump_links, key_figures, page_head, page_notes,
                            panel_head, panels, render_footer, render_page_header, show_chart,
                            show_legend)
render_page_header()

# One color to a series, as Performance draws them; the three time charts share it, and one
# span of months, so a band sits at the same place on each.
_LINES = {
    pb.POLICY:      dict(color=NAVY, width=2.75),
    pb.SP500:       dict(color=OCHRE, width=1.75),
    pb.SIXTY_FORTY: dict(color=GRAY, width=1.75),
}
_SERIES_LABEL = {
    pb.POLICY: "Policy",
    pb.SP500: pb.SP500,
    pb.SIXTY_FORTY: f"{naive_60_40_label()} ({naive_60_40_legs()})",
}
# The calendar table's columns, short enough for every column to show; the difference
# columns name each comparison without its ticker.
_COLUMN = {pb.POLICY: "Policy", pb.SP500: pb.SP500, pb.SIXTY_FORTY: naive_60_40_label()}
_SHORT = {pb.SP500: "S&P 500", pb.SIXTY_FORTY: naive_60_40_label()}
# The growth chart's only ticks, as multiples of GROWTH_OF: $5,000 to $100,000.
_GROWTH_TICKS = (0.5, 1, 2, 5, 10)
# The stress episodes' bands, light and behind the lines.
_BAND = "rgba(30, 58, 95, 0.08)"
# The weights chart's families, each one hue from dark to light (the policy's order
# within a family runs dark to light). A sleeve outside the four is gray.
_FAMILIES = {
    "US equity":            ("#1e3a5f", "#a9c3da"),
    "International equity": ("#8a5418", "#edd3b0"),
    "Fixed income":         ("#6a4c6d", "#cbbbce"),
    "Real assets":          ("#2f7d5b", "#a9d2bf"),
    "Other":                ("#555555", "#cccccc"),
}


def _month_end(months) -> pd.DatetimeIndex:
    """'YYYY-MM' labels as each month's last day, for a chart's x axis."""
    return pd.PeriodIndex(list(months), freq="M").to_timestamp(how="end").normalize()


def _chart(paths: "dict[str, pd.Series]", span, *, log: bool = False,
           money: bool = False) -> go.Figure:
    """One of the three time charts: the three series over ``span`` (two month-ends). Its
    title and its key are the line above it (_key)."""
    fig = go.Figure()
    for name, path in paths.items():
        hover = "$%{y:,.0f}" if money else "%{y:.2f}%"
        fig.add_trace(go.Scatter(
            x=_month_end(path.index), y=path.values, name=_SERIES_LABEL[name],
            line=_LINES[name], mode="lines",
            hovertemplate=f"{_SERIES_LABEL[name]}: {hover}<extra></extra>",
        ))
    if log:
        # Every tick shows: the axis spans them all, and every value when one lies outside.
        ticks = [pb.GROWTH_OF * k for k in _GROWTH_TICKS]
        low = min([ticks[0], *(float(p.min()) for p in paths.values())])
        high = max([ticks[-1], *(float(p.max()) for p in paths.values())])
        yaxis = dict(type="log", tickmode="array", tickvals=ticks,
                     ticktext=[pb.money(t) for t in ticks],
                     range=[math.log10(low) - 0.03, math.log10(high) + 0.06])
    else:
        yaxis = dict(ticksuffix="%", zeroline=True)
    house_style(fig)
    # One right margin for the three, wide enough for "$100,000", so a month is at the same
    # place on each.
    fig.update_layout(
        showlegend=False, hovermode="x unified", margin_r=78,
        xaxis=dict(showgrid=False, range=list(span), hoverformat="%B %Y"),
        yaxis=dict(side="right", automargin=False, **yaxis),
    )
    return fig


def _key(title: str, *names: str) -> "dict[str, str | None]":
    """A chart's title and its lines, for the line above it."""
    return {title: None, **{_SHORT.get(n, _SERIES_LABEL[n]): _LINES[n]["color"]
                            for n in (names or _LINES)}}


def _bands(fig: go.Figure, bt: pb.Backtest) -> None:
    """The policy's stress episodes, each a band from its peak to its trough labeled
    with its year; one band labeled with both years when two years share a fall."""
    spans: "dict[tuple[str, str], list[str]]" = {}
    for year, e in bt.statistics[pb.POLICY].episodes.items():
        if e is not None:
            spans.setdefault((e.peak, e.trough), []).append(str(year))
    for (peak, trough), years in spans.items():
        x0, x1 = _month_end([peak, trough])
        fig.add_vrect(x0=x0, x1=x1, fillcolor=_BAND, line_width=0, layer="below",
                      annotation_text=", ".join(years), annotation_position="top left",
                      annotation_font=dict(color=SLATE))


def _family(name: str, parent: "str | None") -> str:
    """A sleeve's family, read from the book: its parent asset class, with the equity
    sleeves split as sleeve_config.international_sleeves splits them, by name."""
    if parent == "Equity":
        return "US equity" if name.startswith("US") else "International equity"
    return {"Income": "Fixed income", "Real Assets": "Real assets"}.get(parent, "Other")


def _shade(dark: str, light: str, t: float) -> str:
    a, b = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (dark, light))
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(a, b))


def _sleeve_colors(bt: pb.Backtest) -> "dict[str, str]":
    """Each sleeve's color: its family's hue, stepped from dark to light in the policy's
    order."""
    from src import policy
    rows = policy.asset_classes()
    names = {r["asset_class_id"]: r["name"] for r in rows}
    parent = {r["name"]: names.get(r["parent_id"]) for r in rows}
    members: "dict[str, list[str]]" = {}
    for s in bt.sleeves:
        members.setdefault(_family(s.name, parent.get(s.name)), []).append(s.name)
    out = {}
    for family, sleeves in members.items():
        dark, light = _FAMILIES[family]
        for i, name in enumerate(sleeves):
            out[name] = _shade(dark, light, 0.75 * i / max(len(sleeves) - 1, 1))
    return out


def _month(month: str) -> str:
    """'2009-02' as 'Feb 2009', for a table's cell."""
    return pd.Period(month, "M").strftime("%b %Y")


def _fall_rows(dd: pb.Drawdown, last: str) -> "dict[str, str]":
    """A series' deepest drawdown: its depth, its months, and its recovery."""
    if dd.depth >= 0:
        return {"Drawdown": "No fall", "Peak to trough": "—", "Recovered": "—"}
    return {"Drawdown": pb.pct(dd.depth),
            "Peak to trough": f"{_month(dd.peak)} to {_month(dd.trough)}",
            "Recovered": _month(dd.recovered) if dd.recovered else f"Not by {_month(last)}"}


spec = pb.load_spec()
try:
    bt = pb.run(spec=spec)
except pb.PolicyBacktestError as exc:
    # The disclosure still comes first: the page shows no result, and says why.
    st.info("This page shows **hypothetical, back-tested results** of this book's SAA "
            f"policy. They cannot be computed for this book ({exc}).")
    render_footer()
    st.stop()

FIRST, LAST = bt.returns.index[0], bt.returns.index[-1]
WINDOW = f"{pb.month_name(FIRST)} to {pb.month_name(LAST)}"
N = len(bt.returns)
BASE = pb.wealth(bt.returns[pb.POLICY]).index[0]
SPAN = (_month_end([BASE])[0], _month_end([LAST])[0])
POLICY_STATS = bt.statistics[pb.POLICY]

# ── The disclosure, above everything ─────────────────────────────────────────
st.info(pb.disclosure(bt, spec, IS_DEMO))

page_head("Policy Backtest (hypothetical)",
          f"This book's SAA policy beside the {_SERIES_LABEL[pb.SP500]} and the "
          f"{_SERIES_LABEL[pb.SIXTY_FORTY]}, {WINDOW}; the figures are the policy's.")

# ── The policy in six figures ────────────────────────────────────────────────
vol, sharpe = POLICY_STATS.annual_volatility, POLICY_STATS.sharpe
key_figures("backtest", [
    ("Annualized return", pb.pct(POLICY_STATS.annual_return)),
    (f"vs. {_SHORT[pb.SP500]}, a year",
     pb.pct(bt.comparisons[pb.SP500].active_return, signed=True)),
    ("Volatility", pb.pct(vol) if vol is not None else "—"),
    ("Sharpe ratio", f"{sharpe:.2f}" if sharpe is not None else "—"),
    ("Maximum drawdown", pb.pct(POLICY_STATS.drawdown.depth)),
    (f"\\${pb.GROWTH_OF:,} became", pb.money(POLICY_STATS.ending_value)),
])
_since = start_month() if IS_DEMO else None
_links = page_notes(
    "backtest",
    *([f"The other pages' history starts in {_since}, once every fund in the policy "
       "was trading, and is the paper portfolio's own from its first trade. This page "
       "goes back further with proxies standing in, so the two differ a little over "
       "the years they share."] if _since else []))
with _links:
    jump_links("Growth", "Calendar Years", "Return and Risk", "Against Each Comparison",
               f"Rolling {pb.rolling_label().title()} Returns", "Sleeve Weights Over Time",
               "Sleeves on Their Own", "Sleeves, Funds, and Proxies", "The Data")

col = st.container()
with col:
    def _ratio(x, as_pct: bool = False) -> str:
        if x is None:
            return "—"
        return pb.pct(x) if as_pct else f"{x:.2f}"

    # The history down one span of months, beside the same years as a table.
    _history, _calendar = panels("lead", "backtest-history", "charts", "calendar")
    with _history:
        # ── Growth ───────────────────────────────────────────────────────────────
        show_legend(_key(f"${pb.GROWTH_OF:,}, hypothetical, log scale"), into=panel_head("Growth"))
        growth = {n: pb.wealth(bt.returns[n]) * pb.GROWTH_OF for n in bt.returns.columns}
        fig = _chart(growth, SPAN, log=True, money=True)
        _bands(fig, bt)
        show_chart(fig, "backtest-growth")
        st.caption(escape_md(pb.growth_read(bt)))

        # ── Drawdowns ────────────────────────────────────────────────────────────
        show_legend(_key("From the last high, hypothetical"), into=panel_head("Drawdowns"))
        falls = {n: pb.drawdowns(bt.returns[n]) * 100 for n in bt.returns.columns}
        fig = _chart(falls, SPAN)
        _bands(fig, bt)
        deepest = POLICY_STATS.drawdown
        if deepest.depth < 0:
            fig.add_annotation(
                x=_month_end([deepest.trough])[0], y=deepest.depth * 100,
                text=f"Policy {pb.pct(deepest.depth)}, {pb.month_name(deepest.trough)}",
                showarrow=True, arrowhead=0, arrowcolor=SLATE, ax=70, ay=0,
                xanchor="left", font=dict(color="#1f2937"),
                bgcolor="rgba(255, 255, 255, 0.85)")
        show_chart(fig, "backtest-drawdowns")
        st.caption(escape_md(pb.drawdown_read(bt)))

    with _calendar:
        # ── Calendar years ───────────────────────────────────────────────────────
        panel_head("Calendar Years")
        years = list(POLICY_STATS.calendar_years)
        table = {}
        for y in years:
            mine = bt.statistics[pb.POLICY].calendar_years[y]
            row = {_SHORT.get(n, _COLUMN[n]): pb.pct(bt.statistics[n].calendar_years[y], signed=True)
                   for n in bt.returns.columns}
            row.update({f"vs. {_SHORT[n]}, pp":
                        signed((mine - bt.statistics[n].calendar_years[y]) * 100, 2)
                        for n in bt.comparisons})
            table[pb.year_label(y, bt)] = row
        figures_table(pd.DataFrame(table).T.rename_axis("Year"), "backtest-years",
                      strong=("Policy",), widths=(28, 14, 15, 14, 15, 14))
        st.caption(
            "Each calendar year's hypothetical return: the months the backtest holds in it, "
            f"compounded. The {naive_60_40_label()} is {naive_60_40_legs()}. The last two "
            "columns are the policy's return minus each comparison's, in percentage points. A "
            "partial year names its months. " + escape_md(pb.calendar_read(bt)))

    _return_risk, _against, _rolling = panels(
        "thirds", "backtest-statistics", "return-and-risk", "comparisons", "rolling")
    with _return_risk:
        # ── Return and risk ──────────────────────────────────────────────────────
        panel_head("Return and Risk")
        measures = {}
        for name, s in bt.statistics.items():
            measures[_SHORT.get(name, _SERIES_LABEL[name])] = {
                "Annualized return": pb.pct(s.annual_return),
                # With no volatility (#672): a dash and the engine's reason, in both cells.
                "Volatility": (f"— ({s.no_volatility})" if s.no_volatility
                               else pb.pct(s.annual_volatility)),
                "Sharpe ratio": (f"— ({s.no_volatility})" if s.no_volatility
                                 else f"{s.sharpe:.2f}"),
                **_fall_rows(s.drawdown, LAST),
                "Worst month": (f"{pb.pct(s.worst_month.value, signed=True)}, "
                                f"{_month(s.worst_month.month)}"),
                "Months above 0%": (f"{pb.pct(s.positive_share)}, "
                                    f"{round(s.positive_share * N)} of {N}"),
                "Ending value": pb.money(s.ending_value),
            }
        figures_table(pd.DataFrame(measures).rename_axis("Measure"), "backtest-return-and-risk",
                      strong=("Policy",), widths=(25, 25, 25, 25))
        st.caption(
            f"Each series' hypothetical figures, {WINDOW}, {pb.count(N, 'month')}. Volatility is "
            "the sample standard deviation of the monthly returns × √12. The Sharpe ratio is "
            f"measured against {spec['bill']['name']} (FRED {spec['bill']['series']}). A "
            "drawdown runs from a month-end high to the lowest month-end before the high is "
            "regained, and is recovered at the first month-end back at that high. "
            f"Ending value is what \\${pb.GROWTH_OF:,} placed at the "
            f"end of {pb.month_name(BASE)} became."
        )

    with _against:
        # ── Against each comparison ──────────────────────────────────────────────
        panel_head("Against Each Comparison")
        figures_table(pd.DataFrame({
            f"vs. {_SHORT[name]}": {
                "Active return": pb.pct(c.active_return, signed=True),
                "Tracking error": _ratio(c.tracking_error, as_pct=True),
                "Beta": _ratio(c.beta),
                "Correlation": _ratio(c.correlation),
                "Up-capture": _ratio(c.up_capture, as_pct=True),
                "Down-capture": _ratio(c.down_capture, as_pct=True),
            } for name, c in bt.comparisons.items()}).rename_axis("The policy's"),
            "backtest-comparisons")
        st.caption(
            f"The policy's hypothetical monthly returns beside each comparison's, {WINDOW}. "
            "Active return is the policy's annualized return minus the comparison's. Up- and "
            "down-capture are defined, with Morningstar's source, in the method note below. "
            "A dash marks a figure the months cannot give."
        )
        st.markdown(escape_md(pb.summary_read(bt)))

    with _rolling:
        # ── Rolling returns ──────────────────────────────────────────────────────
        label = pb.rolling_label()
        _head = panel_head(f"Rolling {label.title()} Returns")
        if bt.rolling.windows:
            show_legend(_key("Annualized, hypothetical"), into=_head)
            rolling = {n: pb.rolling_annual(bt.returns[n]) * 100 for n in bt.returns.columns}
            fig = _chart(rolling, SPAN)
            fig.add_hline(y=0, line_width=1, line_color=GRAY)
            _bands(fig, bt)
            show_chart(fig, "backtest-rolling")
        st.caption(escape_md(pb.rolling_read(bt)))

    years = list(POLICY_STATS.episodes)
    if years:
        # ── The stress episodes, the charts' shaded bands ────────────────────────
        panel_head("Stress Episodes")
        rows = []
        for y in years:
            for name in bt.returns.columns:
                e = bt.statistics[name].episodes[y]
                rows.append({
                    "Episode": str(y),
                    "Series": _SERIES_LABEL[name],
                    "Fall": pb.pct(e.depth) if e else "No fall reaches into it",
                    "Peak": pb.month_name(e.peak) if e else "—",
                    "Trough": pb.month_name(e.trough) if e else "—",
                    "Months to trough": str(e.months_to_trough) if e else "—",
                    "Recovered": ("—" if e is None else pb.month_name(e.recovered)
                                  if e.recovered else f"Not by {pb.month_name(LAST)}"),
                })
        figures_table(pd.DataFrame(rows).set_index("Episode"), "backtest-episodes",
                      left=("Series",), strong=("Fall",))
        st.caption(
            f"Each series' deepest hypothetical fall reaching into {and_list([str(y) for y in years])}: "
            "from a month-end high (the peak) to the lowest month-end before that high is "
            "regained (the trough), and the first month-end back at it (recovered). A fall "
            "reaches into a year when a month of that year lies between its peak and its "
            "trough, both included. The shaded bands are the policy's."
        )

    _weights, _resets = panels("lead", "backtest-weights", "chart", "rebalances")
    with _weights:
        # ── Sleeve weights over time ─────────────────────────────────────────────
        panel_head("Sleeve Weights Over Time")
        starts = bt.simulation.start_weights
        weights = pd.DataFrame({s.name: starts[[f"{s.name}/{f}" for f, _w in s.mix]].sum(axis=1)
                                for s in bt.sleeves})
        # Each month's start is the month-end before it.
        starts_at = (pd.PeriodIndex(list(weights.index), freq="M") - 1).to_timestamp(
            how="end").normalize()
        colors = _sleeve_colors(bt)
        show_legend({"Hypothetical, at each month's start; lines mark rebalances": None, **colors})
        fig = go.Figure()
        for s in bt.sleeves:
            fig.add_trace(go.Scatter(
                x=starts_at, y=weights[s.name] * 100, name=s.name, stackgroup="weights", mode="lines",
                line=dict(width=0.5, color="white"), fillcolor=colors[s.name],
                hovertemplate=f"{s.name}: %{{y:.1f}}%<extra></extra>",
            ))
        for r in bt.simulation.rebalances:
            fig.add_vline(x=_month_end([r.month])[0], line_width=1, line_color="#1f2937",
                          opacity=0.55)
        house_style(fig)
        fig.update_layout(
            showlegend=False, hovermode="x unified",
            xaxis=dict(showgrid=False, range=list(SPAN), hoverformat="%B %Y"),
            yaxis=dict(side="right", ticksuffix="%", range=[0, 100]),
        )
        show_chart(fig, "backtest-weights")

    with _resets:
        panel_head("Rebalances")
        if bt.simulation.rebalances:
            figures_table(pd.DataFrame([
                {"Month-end check": pb.month_name(r.month),
                 "Sleeves outside their bands": ", ".join(r.triggers),
                 "Turnover": pb.pct(r.turnover)}
                for r in bt.simulation.rebalances]).set_index("Month-end check"),
                "backtest-rebalances", left=("Sleeves outside their bands",),
                widths=(28, 54, 18), wrap=True)
            st.caption(
                "Each hypothetical rebalance: the month-end check that found a sleeve outside "
                "its band, the sleeves outside, and the turnover, half the sum of each sleeve's "
                "distance from its target just before the reset."
            )
        st.caption(escape_md(pb.rebalance_read(bt)))

    _alone, _stand_ins = panels("tail", "backtest-sleeves", "alone", "stand-ins")
    with _alone:
        # ── Sleeves on their own ─────────────────────────────────────────────────
        panel_head("Sleeves on Their Own")
        figures_table(pd.DataFrame({
            name: {
                "Return": pb.pct(s.annual_return),
                "Volatility": (f"— ({s.no_volatility})" if s.no_volatility
                               else pb.pct(s.annual_volatility)),
                **_fall_rows(s.drawdown, LAST),
                "Correlation": _ratio(s.correlation),
            } for name, s in bt.sleeve_statistics.items()}).T.rename_axis("Sleeve"),
            "backtest-alone", widths=(22, 9, 11, 11, 19, 15, 13))
        two_funds = any(len(s.mix) > 1 for s in bt.sleeves)
        st.caption(
            f"Each sleeve's hypothetical monthly returns as the backtest held it, {WINDOW}: its "
            "fund, with the series named in Sleeves, Funds, and Proxies standing in before it"
            + (", and a sleeve of two funds as they drifted between rebalances" if two_funds
               else "")
            + f". Return and volatility are annualized. Correlation is with the {pb.SP500}'s "
              "monthly returns over the same months."
        )

    # ── Sleeves, funds and proxies ───────────────────────────────────────────
    with _stand_ins:
        panel_head("Sleeves, Funds, and Proxies")
    sleeve_rows, splices = [], []
    for s in bt.sleeves:
        for fund, share in s.mix:
            t = bt.tracking.get(fund)
            since = pb.tracking_from(fund, spec)
            if t is not None and since is not None:
                splices.append(
                    f"{fund} {pb.month_name(t.first)} to {pb.month_name(t.last)}" if t.first
                    else f"{fund} from {pb.month_name(since)}, where the history holds no "
                         "month of both")
            sleeve_rows.append({
                "Sleeve": s.name,
                "Target": f"{s.target * 100:.1f}%",
                "Band": f"±{s.band * 100:.1f} pp",
                "Fund": fund if len(s.mix) == 1 else f"{fund} ({share * 100:.0f}%)",
                "Series used": pb.series_used(fund, bt, spec),
                "Measured over": (f"{_month(t.first)} to {_month(t.last)}"
                                  if t is not None and t.first else "—"),
                "Months": str(t.months) if t is not None else "—",
                "Difference": (pb.pct(t.difference, signed=True)
                                        if t is not None and t.difference is not None else "—"),
                "Error": (pb.pct(t.error)
                                   if t is not None and t.error is not None else "—"),
                "Correlation": (f"{t.correlation:.3f}"
                                if t is not None and t.correlation is not None else "—"),
            })
    with _stand_ins:
        figures_table(pd.DataFrame(sleeve_rows).set_index("Sleeve"), "backtest-stand-ins",
                      left=("Fund", "Series used"),
                      widths=(14, 6, 7, 8, 22, 14, 6, 8, 7, 8), wrap=True)
    _stand_ins.caption(
        "Hypothetical backtest inputs. Tracking statistics compare each fund with its "
        "proxy over the months the history file holds both; a dash marks a fund with no "
        "proxy, or a statistic the overlap cannot give."
        + (" A splice is measured from the month its fund began following a quality "
           f"index, against the strategy the sleeve holds: {and_list(splices)}."
           if splices else "")
    )
    _data, _method, _sources = panels("thirds", "backtest-end", "data", "method", "sources")
    with _sources:
        panel_head("Sources")
    with _sources.expander("Each issuer, with its date"):
        st.markdown("As each issuer printed them, with the source's date:")
        for line in pb.source_lines(bt, spec):
            st.markdown(f"- {line}")

    sleeves_with_mix = [s for s in bt.sleeves if len(s.mix) > 1]
    with _method:
        panel_head("Method")
    with _method.expander("How each figure is computed", expanded=False):
        notes = [
            f"The policy starts at its targets at the end of {pb.month_name(BASE)}. Each "
            "month, each holding earns its fund's total return for that month from the "
            "committed monthly history, and its proxy's before the fund's own record is "
            "used (the sleeve table names each).",
            "At each month-end check a sleeve is outside its band when its weight differs "
            "from its target by more than the band; a weight exactly at the band stays "
            "inside. When any sleeve is outside, every sleeve goes back to its target. The "
            "turnover at a rebalance is half the sum of the absolute differences between "
            "each sleeve's weight just before the reset and its target.",
        ]
        for s in sleeves_with_mix:
            split = " and ".join(f"{w * 100:.0f}% {f}" for f, w in s.mix)
            notes.append(f"{s.name} is held as {split}, reset to that split only when the "
                         "portfolio rebalances; between rebalances the funds drift.")
        notes += [
            "No contributions, trading costs or taxes.",
            f"The {_SERIES_LABEL[pb.SP500]} is SPY's total return. The "
            f"{_SERIES_LABEL[pb.SIXTY_FORTY]} is reset to those weights at each calendar "
            f"quarter's end, as the app's {naive_60_40_label()} is, and bought at the "
            "policy's start.",
            "Annualized return is the geometric average of the monthly returns. Volatility "
            "is their sample standard deviation × √12. The Sharpe ratio is the annualized "
            f"return minus the bill's ({spec['bill']['series']}) annualized return over the "
            "same months, divided by volatility; the bill's month is (1 + the month's "
            "average daily yield)^(1/12) − 1.",
            "A drawdown is a fall of month-end value from an earlier month-end high; the "
            "deepest is the maximum drawdown, and it is recovered at the first month-end at "
            "or above that high again. A year's stress episode is the deepest fall whose "
            "months from peak to trough, both included, include a month of that year. The "
            "bands on the charts are the policy's.",
            "Active return is the policy's annualized return minus the comparison's. Beta is "
            "the covariance of the two monthly series divided by the comparison's variance; "
            "correlation is of the two monthly series; tracking error is the sample standard "
            "deviation of the monthly difference × √12.",
            "Up-capture is the policy's annualized compound return over the months the "
            "comparison returned at or above 0%, divided by the comparison's own over those "
            "months; down-capture is the same over the months it returned below 0%. "
            f"{pb.CAPTURE_SOURCE['name']} ([{pb.CAPTURE_SOURCE['url'].split('/')[2]}]"
            f"({pb.CAPTURE_SOURCE['url']}), {pb.CAPTURE_SOURCE['date']}) defines the up "
            "capture ratio over “markets with returns at or above 0%” and the down capture "
            "ratio over the periods “in which the market return is less than 0”.",
            f"A rolling {label} return is the annualized return over the "
            f"{pb.ROLLING_MONTHS} months ending each month. A window counts as below a "
            "comparison's only when its return is strictly below it.",
            "A sleeve on its own is its holdings' value at each month's end divided by their "
            "value at its start, as the backtest held them, compounded over the same months.",
            "Tracking statistics are over the months the history holds both the fund and "
            "its proxy; for a fund spliced at an index change, from the month it began "
            "following a quality index. Tracking difference is the fund's annualized return "
            "minus the proxy's; tracking error is the sample standard deviation of the "
            "monthly difference × √12; correlation is of the two monthly series.",
        ]
        for note in notes:
            st.markdown(f"- {note}")

    # ── The data ─────────────────────────────────────────────────────────────
    with _data:
        panel_head("The Data")
    _files = "https://github.com/MattOrefice/investment-tracker/blob/main/data/backtest/"
    _data.caption(
        f"The results are computed from [monthly_returns.csv]({_files}monthly_returns.csv), "
        f"which runs through {pb.month_name(LAST)}; [series.json]({_files}series.json) names "
        "each proxy. Both are in the public repository, and the page shows the same results "
        "until they are refreshed."
        # How to refresh them is for the one who can.
        + ("" if IS_DEMO else
           f" To do that, run `{pb.REFRESH_COMMAND}` with the network up and FRED_API_KEY "
           "set, then review the diff and commit it.")
    )

    render_footer()
