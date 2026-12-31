"""What the lines on a Macro chart say, and where.

No label is printed on a plot (December 2026). The current reading's and the reference
lines' sat over the series they are read against, and where a reading came close to its
reference the two printed over each other. The reading stands over its chart now. A median,
a mean or a standard deviation is named beside the plot, as a tick of a right-hand axis,
which makes its own room (charts.labels_beside): in a margin counted in pixels, the page's
type outgrew it on a big monitor. A line whose meaning takes a sentence has it in the
caption under the chart.
"""
from __future__ import annotations

import json

import pytest

from src.charts import SLATE, clear_of_the_line
from tests.page_layout import rendered
from tests.render.test_macro_accuracy import macro_page  # noqa: F401  (fixture)


def _charts(at) -> "dict[str, dict]":
    """Each chart's spec by the panel it is in, or by its own box where it has no panel."""
    return {inside[-2]: json.loads(element.proto.spec) for element, inside in rendered(at)
            if element.type == "plotly_chart"}


def test_no_label_is_printed_on_a_plot(macro_page):
    at, _ = macro_page
    charts = _charts(at)
    assert len(charts) >= 20, sorted(charts)
    printed = {panel: [a["text"] for a in spec["layout"].get("annotations", [])]
               for panel, spec in charts.items()}
    # Sector Leadership's bars each carry their own figure at their ends.
    printed.pop("fs-panel-macro-sectors-chart")
    assert not any(printed.values()), {k: v for k, v in printed.items() if v}


def test_each_label_beside_a_plot_is_on_a_right_hand_axis_with_automargin(macro_page):
    at, _ = macro_page
    beside = [(spec["layout"], y, text) for spec in _charts(at).values()
              for axis in [spec["layout"].get("yaxis2", {})]
              for y, text in zip(axis.get("tickvals", []), axis.get("ticktext", []))]
    assert len(beside) >= 8, [t for _, _, t in beside]
    for layout, y, text in beside:
        axis = layout["yaxis2"]
        assert (axis["overlaying"], axis["side"], axis["matches"]) == ("y", "right", "y"), text
        assert axis["automargin"] is True and axis["range"] == layout["yaxis"]["range"], text
        assert (axis["showgrid"], axis["zeroline"], layout["margin"]["r"]) == (False, False, 0)
        # In the gray every reference label on the page is written in, and on the axis with
        # its line: plotly draws an axis once something is drawn on it.
        assert text.startswith(f'<span style="color:{SLATE}">') and text.endswith("</span>")
        assert [s["y1"] for s in layout["shapes"] if s.get("yref") == "y2" and s["y0"] == y] \
            == [y], text


def test_a_reference_line_with_no_label_is_named_in_a_caption(macro_page):
    """A gray line that says nothing was the page's first fault of this kind. One at zero has
    the axis to say so."""
    at, _ = macro_page
    captions: "dict[str, str]" = {}
    for element, inside in rendered(at):
        if element.type == "caption" and inside:
            captions[inside[-1]] = f"{captions.get(inside[-1], '')} {element.value}"
    unnamed = {}
    for panel, spec in _charts(at).items():
        beside = spec["layout"].get("yaxis2", {}).get("tickvals", [])
        silent = [s["y0"] for s in spec["layout"].get("shapes", [])
                  if s["type"] == "line" and s["y0"] == s["y1"] != 0 and s.get("yref", "y") == "y"
                  and s["line"].get("dash") in ("dash", "dot") and s["y0"] not in beside]
        if silent and "ashed: " not in captions.get(panel, "") \
                and "otted: " not in captions.get(panel, ""):
            unnamed[panel] = silent
    assert not unnamed, unnamed


def test_no_chart_keeps_a_right_margin_counted_in_pixels(macro_page):
    """_apply_style summed a right margin for its labels; the labels make their own room."""
    at, _ = macro_page
    margins = {panel: spec["layout"].get("margin", {}).get("r")
               for panel, spec in _charts(at).items()}
    margins.pop("fs-panel-macro-sectors-chart")      # room for the figure at a bar's end
    assert set(margins.values()) == {0}, margins


def test_a_sector_bars_figure_has_room_past_its_end(macro_page):
    """On a phone the plot beside the sectors' names is about 230px wide and a figure 40.
    Plotly leaves a bar's label out of the range it picks: the longest gain's ran off the
    chart, and a loss's sat on its sector's name (December 2026)."""
    at, _ = macro_page
    spec = _charts(at)["fs-panel-macro-sectors-chart"]
    low, high = spec["layout"]["xaxis"]["range"]
    printed = [float(text.rstrip("%")) for text in spec["data"][0]["text"]]
    assert min(printed) < 0 < max(printed), "premise: the fixture has a gain and a loss"
    for room in (high - max(printed), min(printed) - low):
        assert 230 * room / (high - low) > 42, (low, high, printed)


@pytest.mark.parametrize("values, spots", [
    ([4.45, 4.60, 4.85, 5.02], ["bottom right", "top left", "top left", "top left"]),
    ([5.02, 4.85, 4.60], ["top right", "top right", "bottom left"]),
    ([4.2, 4.0, 4.5], ["top right", "bottom center", "top left"]),
    ([4.0, 4.5, 4.2], ["bottom right", "top center", "bottom left"]),
], ids=["rising", "falling", "a low", "a high"])
def test_a_points_label_goes_where_its_line_does_not(values, spots):
    assert clear_of_the_line(values) == spots


def test_the_yield_curves_labels_are_placed_clear_of_its_line(macro_page):
    """Centered over its points, two of them had the rising curve drawn through them on a
    monitor and three on a phone (December 2026)."""
    at, _ = macro_page
    curve = next(spec["data"][0] for key, spec in _charts(at).items() if "treasury-curve" in key)
    yields = [float(text.rstrip("%")) for text in curve["text"]]
    assert len(yields) == 8 and curve["textposition"] == clear_of_the_line(yields)
