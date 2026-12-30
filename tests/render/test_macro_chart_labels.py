"""Every reference line on the Macro page carries a label a reader can see.

The medians, the ±1σ lines and the 2% targets were labelled to the right of plots whose
right margin was zero, so all ten labels were drawn past the figure's edge, and the page
showed grey lines that said nothing (December 2026). A margin counted in pixels was then
made for them, and the page's type outgrew it on a big monitor: each label beside a plot is
now a tick of a right-hand axis, which makes its own room (charts.labels_beside).

Where a reference line's label and the current reading's share the lines' left ends, each
sits on the outer side of its own line, so the two never share a row. The reading's stayed
above its line at first, and a reading just under the reference still printed over it: the
excess CAPE yield, at -0.25% under "0 = bonds match equities". Seven charts carry such a
pair: core CPI and the breakeven against 2%; the real 10-year, the 10-year less the 2-year,
the NFCI and the excess CAPE yield against zero; and US less international.
"""
from __future__ import annotations

import json
import os
import shutil

import numpy as np
import pandas as pd
import pytest

from tests.render.test_macro_accuracy import ROOT, macro_page  # noqa: F401  (fixture)


def _labels(at):
    """(figure layout, annotation) for each line label on the page's charts."""
    for chart in at.get("plotly_chart"):
        layout = json.loads(chart.proto.spec)["layout"]
        for a in layout.get("annotations", []):
            if a.get("xref") == "x domain":
                yield layout, a


def _beside(at):
    """(figure layout, label) for each label beside a plot: a tick of its right-hand axis."""
    for chart in at.get("plotly_chart"):
        layout = json.loads(chart.proto.spec)["layout"]
        axis = layout.get("yaxis2", {})
        for y, text in zip(axis.get("tickvals", []), axis.get("ticktext", [])):
            yield layout, y, text


def test_each_label_beside_a_plot_is_on_a_right_hand_axis_with_automargin(macro_page):
    at, _ = macro_page
    beside = list(_beside(at))
    assert len(beside) >= 8, [t for _, _, t in beside]
    assert not [a["text"] for _, a in _labels(at) if a["x"] == 1 and a["xanchor"] == "left"]
    for layout, y, text in beside:
        axis = layout["yaxis2"]
        assert (axis["overlaying"], axis["side"], axis["matches"]) == ("y", "right", "y"), text
        assert axis["automargin"] is True and axis["range"] == layout["yaxis"]["range"], text
        assert (axis["showgrid"], axis["zeroline"], layout["margin"]["r"]) == (False, False, 0)
        # In the grey every reference label on the page is written in, and on the axis with
        # its line: plotly draws an axis once something is drawn on it.
        assert text.startswith('<span style="color:#6B6B6B">') and text.endswith("</span>")
        assert [s["y1"] for s in layout["shapes"] if s.get("yref") == "y2" and s["y0"] == y] \
            == [y], text


def test_a_label_on_the_plot_has_the_plots_background_behind_it(macro_page):
    at, _ = macro_page
    on_plot = [a for _, a in _labels(at) if a["x"] == 0]
    assert len(on_plot) >= 12
    assert all(a.get("bgcolor") for a in on_plot), [a["text"] for a in on_plot if not a.get("bgcolor")]


def _pairs(at) -> "dict[str, tuple[dict, dict]]":
    """{reference label: (reading's label, reference's label)} for each chart that labels
    both at its lines' left ends. Core CPI and the breakeven draw the same 2% label, and
    the later chart's pair is kept."""
    out = {}
    for chart in at.get("plotly_chart"):
        left = [a for a in json.loads(chart.proto.spec)["layout"].get("annotations", [])
                if a.get("xref") == "x domain" and a["x"] == 0]
        now = [a for a in left if a["text"].startswith("Current")]
        ref = [a for a in left if not a["text"].startswith("Current")]
        if now and ref:
            assert len(now) == len(ref) == 1, left
            out[ref[0]["text"]] = (now[0], ref[0])
    return out


def _assert_apart(pairs):
    for text, (now, ref) in pairs.items():
        higher, lower = (now, ref) if now["y"] >= ref["y"] else (ref, now)
        # plotly's "top left" anchors a label's bottom to its line, "bottom left" its top.
        assert (higher["yanchor"], lower["yanchor"]) == ("bottom", "top"), (text, now, ref)


def test_the_zero_line_and_the_current_reading_never_label_the_same_row(macro_page):
    """Two labels at the line's left end, one above each line, collided when the lines
    were close: the 2/10 curve at +17 bps printed over '0 = flat'."""
    pairs = _pairs(macro_page[0])
    assert len(pairs) >= 5
    _assert_apart(pairs)


def _fred(side: int, ecy: bool = False):
    """FRED with each paired series' last reading a little under (-1) or over (+1) its
    reference line. ``ecy`` sets the real 10-year where the excess CAPE yield is there."""
    from src.shiller import current_cape

    real = 100 / current_cape() - side * 0.05 if ecy else side * 0.05
    ends = {"T10YIE": 2.0 + side * 0.05, "DFII10": real, "T10Y2Y": side * 0.03,
            "NFCI": side * 0.04}

    def fetch(series_id, start_date, end_date=None):
        if series_id == "CPILFESL":
            months = pd.date_range("1990-01-01", "2026-09-01", freq="MS")
            return pd.Series((1.02 + side * 0.0005) ** (np.arange(len(months)) / 12) * 100,
                             index=months)
        days = pd.bdate_range(max(pd.Timestamp(start_date), pd.Timestamp("2000-01-03")),
                              "2026-09-30")
        return pd.Series(ends.get(series_id, 3.0), index=days, dtype=float)
    return fetch


def _render(tmp_path, monkeypatch, fred):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    import src.config as config
    import src.db as db
    import src.macro as macro
    import src.prices as prices
    copy = tmp_path / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    monkeypatch.setattr(db, "DB_PATH", copy)
    monkeypatch.setattr(db, "_migrated_paths", set())
    monkeypatch.setattr(db, "_RUNTIME_CACHE", None)
    monkeypatch.setattr(prices._SESSION, "get",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(macro, "get_series", fred)      # over the shared fixture's
    monkeypatch.setattr(config, "IS_DEMO", True)
    st.cache_data.clear()
    try:
        at = AppTest.from_file(str(ROOT / "pages" / "3_Macro.py"), default_timeout=600).run()
    finally:
        st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.mark.parametrize("side", [-1, 1], ids=["reading under the line", "reading over it"])
def test_a_reading_close_to_its_line_keeps_the_labels_apart(tmp_path, monkeypatch, side):
    pairs = _pairs(_render(tmp_path, monkeypatch, _fred(side)))
    moved = {"0 = zero real yield", "0 = flat  |  above: normal  |  below: inverted",
             "0 = average  |  above: tighter  |  below: looser",
             "2% (the Fed's target is set for PCE inflation)"}
    assert moved <= set(pairs), sorted(pairs)
    for text in moved:
        now, ref = pairs[text]
        assert (now["y"] < ref["y"]) is (side < 0), f"premise: {text}"
    _assert_apart(pairs)


def test_an_excess_cape_yield_just_under_zero_clears_the_zero_lines_label(tmp_path, monkeypatch):
    """The chart this was found on, with the excess at -0.05%."""
    pairs = _pairs(_render(tmp_path, monkeypatch, _fred(-1, ecy=True)))
    now, ref = pairs["0 = bonds match equities"]
    assert now["text"].startswith("Current -0.05%") and now["y"] < ref["y"] == 0
    _assert_apart(pairs)


def test_the_two_axis_titles_that_ran_past_the_chart_read_short(macro_page):
    """At 3,408px, in the page's type, two y-axis titles ran past the top of their charts
    (December 2026): the US less international spread's and the value spread's."""
    at, _ = macro_page
    titles = set()
    for chart in at.get("plotly_chart"):
        title = json.loads(chart.proto.spec)["layout"].get("yaxis", {}).get("title", {})
        titles.add(title.get("text") if isinstance(title, dict) else title)
    assert {"US less international (%)", "Log B/M ratio, value ÷ growth"} <= titles
    assert not titles & {"12M return spread (%, US minus Intl)",
                         "Value spread: log(B/M value ÷ growth)"}


def test_no_chart_keeps_a_right_margin_counted_in_pixels(macro_page):
    """_apply_style summed a right margin for its labels; the labels make their own room."""
    at, _ = macro_page
    margins = [json.loads(c.proto.spec)["layout"].get("margin", {}).get("r")
               for c in at.get("plotly_chart")]
    assert len(margins) >= 20 and set(margins) == {0}, margins

