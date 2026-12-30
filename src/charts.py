"""Charts drawn both on a page and in the PDF report, so the two show the same picture."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from src.asset_evaluation import fmt_corr

_NAVY = "#2E4057"


def correlation_bars(values: pd.Series, height: int = 320) -> go.Figure:
    """Each sleeve's correlation with one asset, highest first, with its value beside it.

    Asset Evaluation and the report drew it as a one-row heatmap: its labels were cut off,
    and its scale drew a high correlation, the thing a diversifier should not have, green.
    """
    v = values.dropna().sort_values()            # a horizontal bar chart draws upward
    fig = go.Figure(go.Bar(
        x=v.values, y=list(v.index), orientation="h", marker_color=_NAVY,
        text=[fmt_corr(x, "+") for x in v.values], textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: ρ = %{x:.2f}<extra></extra>",
    ))
    fig.add_vline(x=0, line_color="#9E9E9E", line_width=1)
    low = float(v.min()) if len(v) else 0.0
    fig.update_layout(
        height=height, margin=dict(l=0, r=0, t=8, b=0),
        paper_bgcolor="white", plot_bgcolor="#FAFAFA",
        xaxis=dict(range=[min(-0.25, low - 0.2), 1.2], gridcolor="#EBEBEB",
                   title="Full-sample correlation (ρ)"),
    )
    return fig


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
