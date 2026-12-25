"""Every reference line on the Macro page carries a label a reader can see.

The medians, the ±1σ lines and the 2% targets were labelled to the right of plots whose
right margin was zero, so all ten labels were drawn past the figure's edge, and the page
showed grey lines that said nothing (December 2026).
"""
from __future__ import annotations

import json

from tests.render.test_macro_accuracy import macro_page  # noqa: F401  (fixture)


def _labels(at):
    """(figure layout, annotation) for each line label on the page's charts."""
    for chart in at.get("plotly_chart"):
        layout = json.loads(chart.proto.spec)["layout"]
        for a in layout.get("annotations", []):
            if a.get("xref") == "x domain":
                yield layout, a


def test_a_label_beside_the_plot_has_a_margin_to_sit_in(macro_page):
    at, _ = macro_page
    beside = [(lay, a) for lay, a in _labels(at) if a["x"] == 1 and a["xanchor"] == "left"]
    assert len(beside) >= 8, [a["text"] for _, a in beside]
    for layout, a in beside:
        assert layout["margin"]["r"] >= 5 * len(a["text"]), a["text"]


def test_a_label_on_the_plot_has_the_plots_background_behind_it(macro_page):
    at, _ = macro_page
    on_plot = [a for _, a in _labels(at) if a["x"] == 0]
    assert len(on_plot) >= 12
    assert all(a.get("bgcolor") for a in on_plot), [a["text"] for a in on_plot if not a.get("bgcolor")]


def test_the_zero_line_and_the_current_reading_never_label_the_same_row(macro_page):
    """Two labels at the line's left end, one above each line, collided when the lines
    were close: the 2/10 curve at +17 bps printed over '0 = flat'."""
    at, _ = macro_page
    checked = 0
    for chart in at.get("plotly_chart"):
        layout = json.loads(chart.proto.spec)["layout"]
        left = [a for a in layout.get("annotations", [])
                if a.get("xref") == "x domain" and a["x"] == 0]
        current = [a for a in left if a["text"].startswith("Current")]
        others = [a for a in left if not a["text"].startswith("Current")]
        if not (current and others):
            continue
        checked += 1
        y, side = current[0]["y"], current[0]["yanchor"]
        assert side == "bottom", "the current reading's label is above its line"
        for a in others:
            assert a["yanchor"] == ("top" if y >= a["y"] else "bottom"), a["text"]
    assert checked >= 5
