"""Factor Profile's sections two to a row from 2,200px (December 2026).

The US and International Core regressions sit side by side, and the three tilt funds
two to a row, the third across both columns (the stylesheet's odd one out). Each panel
ends in the divider its section ended in. Loadings at a Glance, the tilt section's own
introduction, Fixed Income and the method keep the full width.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, first_heading, heading, rendered, rendered_grids, stretched_charts

PAGE = ROOT / "pages" / "4_Factor_Profile.py"
P = "endow-panel-factor-"
G = "endow-grid-factor-"
TILT = "International Tilt Sleeves: Fund vs Canada-Matched Control"
FI = "Fixed Income Sleeve: TERM / CREDIT"
MOMENTUM = "Carhart Momentum Supplement (FF5 + UMD)"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def page(frozen_book_module):
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def test_two_sleeves_side_by_side_and_three_tilt_funds_the_third_across_both(page):
    """Three panels in a grid: the stylesheet gives the last both columns."""
    assert rendered_grids(page) == {
        f"{G}sleeves": [f"{P}us", f"{P}developed_exus"],
        f"{G}tilts": [f"{P}tilt-idhq", f"{P}tilt-aviv", f"{P}tilt-avdv"],
    }


def test_each_panel_opens_with_its_heading_and_ends_in_its_divider(page):
    elements = rendered(page)
    panels = [p for g in rendered_grids(page).values() for p in g]
    opened = {p: first_heading(elements, p) for p in panels}
    assert {p: opened.pop(p) for p in (f"{P}us", f"{P}developed_exus")} == {
        f"{P}us": "US Equity Sleeve", f"{P}developed_exus": "International Core Sleeve"}
    assert {p: h.split(" <span")[0] for p, h in opened.items()} == {
        f"{P}tilt-idhq": "International Quality: IDHQ",
        f"{P}tilt-aviv": "International Large Value: AVIV",
        f"{P}tilt-avdv": "International Small Value: AVDV"}
    for panel in panels:
        types = [e.type for e, inside in elements if inside and inside[-1] == panel]
        assert types[-1] == "divider" and types.count("divider") == 1, (panel, types)


def test_each_sleeve_keeps_its_momentum_supplement_and_the_rest_keep_the_width(page):
    elements = rendered(page)
    assert [(e.label, inside[-1]) for e, inside in elements
            if e.type == "expander" and inside] == [
        (MOMENTUM, f"{P}us"), (MOMENTUM, f"{P}developed_exus")]
    assert [e.label for e, inside in elements if e.type == "expander" and not inside] == [
        "How to read this page", "Why EFV and SCZ are not the controls",
        "Sources for the numbered claims", "Methodology & Disclosure"]
    assert [heading(e) for e, inside in elements if e.type == "subheader" and not inside] == [
        "Loadings at a Glance", TILT, FI]
    assert [heading(e) for e, _inside in elements if e.type == "subheader"] == [
        "Loadings at a Glance", "US Equity Sleeve", "International Core Sleeve", TILT, FI]


def test_no_chart_on_the_page_grows():
    assert stretched_charts(PAGE) == []


def test_a_divider_comes_before_each_grid_and_the_next_section_right_after_it(page):
    """A grid is a container in the page's flow: an element written outside its panels
    lands after it, between the grid and the next section, across the full width."""
    elements = rendered(page)

    def edges(grid):
        held = [i for i, (_e, inside) in enumerate(elements) if grid in inside]
        assert held == list(range(held[0], held[-1] + 1)), grid
        return elements[held[0] - 1][0].type, heading(elements[held[-1] + 1][0])

    assert edges(f"{G}sleeves") == ("divider", TILT)
    assert edges(f"{G}tilts") == ("divider", FI)
