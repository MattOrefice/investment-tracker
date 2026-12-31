"""Sector Leadership's best and worst sectors are figures whose value is a sector's name, and
the longest name fits (December 2026).

Streamlit keeps a figure on one line and cuts it off, so on a phone "Consumer Discretionary"
read "Consumer Discr…". A figure is never cut now, and these two are set smaller than a
number, which leaves the longest name inside its column in every window. Measured in a browser
at 14 widths: "Communication Services" takes 410px at 2.6rem, 7px more than its column in a
1,700px window, and 339px at this size.
"""
from __future__ import annotations

from tests.page_layout import within
from tests.render.test_macro_accuracy import macro_page  # noqa: F401  (fixture)
from tests.stylesheets import px, rules, stylesheet

BOX = "fs-figure-sector-extremes"
RULES = rules(stylesheet())


def test_a_figure_is_never_cut_and_a_name_is_smaller_than_a_number():
    figure = '[class*="st-key-fs-figure"] [data-testid="stMetricValue"]'
    assert RULES["", f"{figure} :is(div, p)"]["overflow"] == "visible"
    name = RULES["", f'.st-key-{BOX} [data-testid="stMetricValue"]']["font-size"]
    assert px(name) / px(RULES["", figure]["font-size"]) * 410 < 403


def test_the_two_sectors_and_nothing_else_are_in_that_box(macro_page):
    at, _ = macro_page
    held = [element for element in within(at, BOX) if element.type != "caption"]
    assert [element.type for element in held] == ["metric", "metric"]
    assert [element.label.split(" (")[0] for element in held] == ["Best", "Worst"]
