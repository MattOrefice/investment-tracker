"""Charts drawn both on a page and in the PDF report, so the two show the same picture."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from src.asset_evaluation import fmt_corr
from src.prose_helpers import signed

# The site's chart colors. The stylesheet and the theme hold the same navy and grays.
NAVY = "#1e3a5f"             # the portfolio, or the one thing a chart is about
STEEL = "#5b8fb9"            # the policy it is held to
OCHRE = "#b8742a"            # the market, a target, the latest reading
SKY = "#7da2c3"              # a third line
SLATE = "#56647a"            # words on a chart
GRAY = "#9aa7b8"             # a zero line, and what the rest is read against
HAIR = "#e3e8ee"             # gridlines
BAND = "#d3dee9"             # a tolerance band, behind the weight in it


def correlation_bars(values: pd.Series, height: int = 320) -> go.Figure:
    """Each sleeve's correlation with one asset, highest first, with its value beside it.

    Asset Evaluation and the report drew it as a one-row heatmap: its labels were cut off,
    and its scale drew a high correlation, the thing a diversifier should not have, green.
    """
    v = values.dropna().sort_values()            # a horizontal bar chart draws upward
    fig = go.Figure(go.Bar(
        x=v.values, y=list(v.index), orientation="h", marker_color=NAVY,
        text=[fmt_corr(x, "+") for x in v.values], textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: ρ = %{x:.2f}<extra></extra>",
    ))
    low = float(v.min()) if len(v) else 0.0
    sleeve_bars(fig)
    fig.update_layout(height=height,
                      xaxis=dict(range=[min(-0.25, low - 0.2), 1.2]))
    return fig


def clear_of_the_line(values: "list[float]") -> "list[str]":
    """Where each point's own label goes (plotly's textposition, one to a point) so that the
    line through the points does not run through it.

    A label centered over a point of a rising line has the rest of the line through its right
    half. It goes above and to the left there, above and to the right where the line falls,
    and below at a low. The first and last labels stay on the plot's side of their points.
    """
    spots = []
    for i, here in enumerate(values):
        rises_to = values[i - 1] < here if i else None
        rises_from = here < values[i + 1] if i + 1 < len(values) else None
        if rises_to is None:
            spots.append("bottom right" if rises_from else "top right")
        elif rises_from is None:
            spots.append("top left" if rises_to else "bottom left")
        else:
            spots.append({(True, True): "top left", (False, False): "top right",
                          (True, False): "top center", (False, True): "bottom center"}
                         [rises_to, rises_from])
    return spots


def labels_beside(fig: go.Figure) -> go.Figure:
    """Each label at the plot's right edge, as a tick of a right-hand axis.

    A line's label beside the plot (an annotation with xref "x domain", x 1 and xanchor
    "left", which add_hline's annotation_position="right" makes) sits in the right margin,
    and a margin is counted in pixels. Streamlit's chart theme sizes chart text from the
    page's own type, 12px at 1,440 and 16.5px at 3,408, and a margin sized for the one ran
    the other past the chart's edge (December 2026). An axis's tick labels make their own
    room (automargin). So each such label leaves the annotations and becomes a tick of
    yaxis2, which overlays y on the right and matches it, in a span of the label's color,
    with no grid and no zero line. Its line moves onto yaxis2 too: plotly draws an axis
    only once something is drawn on it. Call it once the y range is set: yaxis2 takes the
    same one.
    """
    keep, beside = [], []
    for a in fig.layout.annotations:
        on_edge = a.xref == "x domain" and a.x == 1 and a.xanchor == "left"
        (beside if on_edge else keep).append(a)
    if not beside:
        return fig
    ys = [a.y for a in beside]
    for shape in fig.layout.shapes:
        if (shape.type == "line" and shape.xref == "x domain" and shape.yref in (None, "y")
                and shape.y0 == shape.y1 and shape.y0 in ys):
            shape.yref = "y2"
    fig.layout.annotations = keep
    fig.update_layout(
        margin_r=0,
        yaxis2=dict(overlaying="y", side="right", matches="y", range=fig.layout.yaxis.range,
                    tickmode="array", tickvals=ys,
                    ticktext=[f'<span style="color:{a.font.color}">{a.text}</span>'
                              if a.font.color else a.text for a in beside],
                    showgrid=False, zeroline=False, automargin=True),
    )
    return fig


# One color to a series wherever it is drawn.
SERIES_COLORS = {"Portfolio": NAVY, "Custom Blended": STEEL, "S&P 500": OCHRE}


def growth_chart(series: "dict[str, pd.Series]", years=None, policy_set=None) -> go.Figure:
    """The cumulative return of each series, in percent, on Home and Performance alike.

    The plot starts on its column's left edge and its scale ends on the right one, beside the
    latest values. Its key is on the heading's line (growth_key). ``years`` is the demo's
    simulated history (src/simulated_history.py), shaded, with the day the paper trades take
    over and, given as ``policy_set``, the day the policy was."""
    fig = go.Figure()
    first = min(x.index[0] for x in series.values())
    last = max(x.index[-1] for x in series.values())
    low, high = 0.0, 0.0
    for name, x in series.items():
        gain = (x / float(x.iloc[0]) - 1) * 100
        mine = name == "Portfolio"
        fig.add_trace(go.Scatter(
            x=gain.index, y=gain, name=name, showlegend=False,
            line=dict(color=SERIES_COLORS[name], width=2.75 if mine else 1.75),
            zorder=2 if mine else 1,
            hovertemplate=f"{name}: %{{y:+.1f}}%<extra></extra>"))
        low, high = min(low, float(gain.min())), max(high, float(gain.max()))
    if years is not None:
        fig.add_vrect(x0=first, x1=years.joins, fillcolor=NAVY, opacity=0.05,
                      line_width=0, layer="below")
        # "Policy set" stands at the foot: on a phone the two dates are too close for its name
        # to fit beside "Paper trades"
        for day, text, side, foot in ((years.joins, "Simulated", "right", False),
                                      (years.joins, "Paper trades", "left", False),
                                      (policy_set.isoformat(), "Policy set", "right", True)):
            if pd.Timestamp(day) > last:
                continue
            if text != "Simulated":
                fig.add_shape(type="line", x0=day, x1=day, xref="x", y0=0, y1=0.93 if foot else 1,
                              yref="paper", line=dict(color=SLATE, width=1))
            fig.add_annotation(x=day, xref="x", y=0 if foot else 1, yref="paper", text=text,
                               showarrow=False, xanchor=side, yanchor="bottom" if foot else "top",
                               xshift=6 if side == "left" else -6, font=dict(color=SLATE))
    fig.update_layout(
        margin=dict(l=0, r=0, t=0, b=0), hovermode="x unified",
        plot_bgcolor="white", paper_bgcolor="white", font=dict(color=SLATE),
        xaxis=dict(range=[first, last], showgrid=False, ticks="",
                   hoverformat="%B %-d, %Y"),
        yaxis=dict(side="right", ticksuffix="%", gridcolor=HAIR, automargin=True,
                   zeroline=True, zerolinecolor=GRAY, zerolinewidth=1,
                   # headroom for the names of the periods, above every line
                   range=[low - 0.06 * (high - low), high + 0.14 * (high - low)]),
    )
    return fig


def growth_key(series: "dict[str, pd.Series]") -> "dict[str, str]":
    """growth_chart's lines by name and return over the whole span, with their colors. A line
    with no value at an end of the span (a benchmark that could not be priced) has its name
    alone."""
    key = {}
    for name, x in series.items():
        gain = float(x.iloc[-1] / x.iloc[0]) - 1
        key[f"{name} {signed(gain * 100, 1)}%" if pd.notna(gain) else name] = SERIES_COLORS[name]
    return key


def sleeve_bars(fig: go.Figure) -> go.Figure:
    """The look every horizontal bar chart of the sleeves shares: names at the column's left
    edge, thin bars, a zero line, light gridlines, and no margin of its own."""
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0), bargap=0.45, showlegend=False,
                      plot_bgcolor="white", paper_bgcolor="white", font=dict(color=SLATE))
    fig.update_xaxes(gridcolor=HAIR, zeroline=True, zerolinecolor=GRAY, title=None)
    fig.update_yaxes(title=None, tickfont=dict(color="#1f2937"), showgrid=False, automargin=True)
    return fig


def drift_bars(drift: pd.DataFrame) -> go.Figure:
    """Each sleeve's weight as a bar inside its tolerance band, with its target as a line across
    both. ``drift`` is rebalance.compute_drift's frame, so the chart and a table of it read the
    same band and target; with no Band column (the household's weights have none) there is only
    the target to read the bar against. A target drawn as a bar behind the weight could not be
    seen on any overweight sleeve."""
    names = list(drift.index)
    target, actual = ([v * 100 for v in drift[column]] for column in ("Target Weight", "Actual Weight"))
    fig = go.Figure()
    if "Band" in drift:
        band = [v * 100 for v in drift["Band"]]
        fig.add_trace(go.Bar(
            name="Tolerance band", y=names, x=[2 * b for b in band],
            base=[t - b for t, b in zip(target, band)], orientation="h", width=0.78,
            customdata=[[t - b, t + b] for t, b in zip(target, band)],
            marker=dict(color=BAND, line=dict(width=0)),
            hovertemplate="Band: %{customdata[0]:.1f}% to %{customdata[1]:.1f}%<extra></extra>"))
    fig.add_trace(go.Bar(
        name="Actual", y=names, x=actual, orientation="h", width=0.42, marker_color=NAVY,
        hovertemplate="Actual: %{x:.1f}%<extra></extra>"))
    fig.add_trace(go.Scatter(
        name="Target", y=names, x=target, mode="markers",
        marker=dict(symbol="line-ns", size=17, line=dict(width=3, color=OCHRE)),
        hovertemplate="Target: %{x:.1f}%<extra></extra>"))
    sleeve_bars(fig)
    fig.update_layout(barmode="overlay", hovermode="y unified")
    fig.update_xaxes(rangemode="tozero", ticksuffix="%")
    fig.update_yaxes(autorange="reversed")
    return fig


# What drift_bars' marks are, for the line over the chart
DRIFT_KEY = {"Actual": NAVY, "Target": OCHRE, "Tolerance band": BAND}


def house_style(fig: go.Figure) -> go.Figure:
    """The look every chart shares: white paper, slate type, light gridlines and no margin of
    its own beyond what its labels need, so a chart starts and ends where its column does."""
    fig.update_layout(plot_bgcolor="white", paper_bgcolor="white", font=dict(color=SLATE),
                      margin=dict(l=0, r=0, t=0, b=0))
    fig.update_xaxes(gridcolor=HAIR, zerolinecolor=GRAY, automargin=True)
    fig.update_yaxes(gridcolor=HAIR, zerolinecolor=GRAY, automargin=True)
    return fig
