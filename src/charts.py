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
        yaxis=dict(tickfont_size=11),
    )
    return fig
