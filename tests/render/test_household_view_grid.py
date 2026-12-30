"""Household View two to a row from 2,200px (December 2026).

In the Strategic Comparison the advisor book's strategic synthesis sits beside the table by
dimension; the section's divider keeps the full width under them. The two toggles keep the
full width. Below them six panels, two to a row, each ending in a divider: Actual vs.
Target beside Drift Detail with the SAA sleeves' table, Off-SAA Exposure beside the
By-Account Breakdown, Account Performance beside Concentration. Off-SAA Exposure is a
subheader, level with Drift Detail's, where it was a bold line inside that section, and the
chart grows to its row. Below 2,200px the page stacks in the order it had.

Rendered on the synthetic personal book with tests/test_rollover_pages.py's household
file: no personal figure.
"""
from __future__ import annotations

import pytest

from tests.section_grids import ROOT, heading, rendered, rendered_grids, stretched_charts
from tests.test_rollover_pages import HOUSEHOLD, _render
from tests.test_sell_plan import bootstrapped_book  # noqa: F401  (fixture)

PAGE = ROOT / "pages" / "13_Household_View.py"
P = "endow-panel-household-"
G = "endow-grid-household"
PANELS = {"chart": "Actual vs. Target — SAA Sleeves", "drift": "Drift Detail",
          "off-saa": "Off-SAA Exposure", "accounts": "By-Account Breakdown",
          "performance": "Account Performance", "concentration": "Concentration"}


@pytest.fixture(scope="module")
def page(bootstrapped_book, tmp_path_factory):  # noqa: F811
    with pytest.MonkeyPatch.context() as mp:
        at = _render(mp, tmp_path_factory.mktemp("household_grid"), bootstrapped_book,
                     "13_Household_View", HOUSEHOLD)
        assert not at.exception, [str(e.value)[:300] for e in at.exception]
        yield at


def _in(elements, panel):
    return [e for e, inside in elements if inside and inside[-1] == panel]


def test_the_synthesis_beside_the_table_and_six_panels_two_to_a_row(page):
    assert rendered_grids(page) == {
        f"{G}-strategy": [f"{P}synthesis", f"{P}dimensions"],
        G: [P + k for k in PANELS],
    }


def test_the_synthesis_and_the_table_by_dimension_and_the_divider_under_both(page):
    elements = rendered(page)
    assert [(e.type, getattr(e, "label", None)) for e in _in(elements, f"{P}synthesis")][0] == (
        "expander", "Advisor portfolio — strategic synthesis")
    assert [e.type for e in _in(elements, f"{P}dimensions")] == ["caption", "dataframe"]
    last = max(i for i, (_, inside) in enumerate(elements) if f"{P}dimensions" in inside)
    after, inside = elements[last + 1]
    assert after.type == "divider" and not inside, "the section's divider, full width"


def test_the_toggles_and_the_methodology_keep_the_full_width(page):
    elements = rendered(page)
    radios = [(e.label, inside) for e, inside in elements if e.type == "radio"]
    assert [label for label, inside in radios if not inside] == ["View scope", "Fund treatment"]
    assert [e.label for e, inside in elements if e.type == "expander" and not inside] == [
        "How to read this page", "Methodology note — household asset location"]


def test_each_panel_begins_with_its_subheader_and_ends_in_its_divider(page):
    elements = rendered(page)
    for key, title in PANELS.items():
        shown = _in(elements, P + key)
        assert shown[0].type == "subheader" and heading(shown[0]) == title, key
        kinds = [e.type for e in shown]
        assert kinds[-1] == "divider" and kinds.count("divider") == 1, (key, kinds)
    drift = _in(elements, f"{P}drift")
    assert [str(e.value) for e in drift if e.type == "markdown"] == [
        "**SAA Sleeves** — drift vs. target"]
    assert [e.type for e in drift][-2:] == ["dataframe", "divider"]
    assert [e.type for e in _in(elements, f"{P}off-saa")] == [
        "subheader", "caption", "dataframe", "divider"]
    assert not [e for e, _ in elements if e.type == "markdown" and "Off-SAA Exposure**" in e.value]


def test_the_chart_grows_to_its_row():
    assert stretched_charts(PAGE) == [(G, f"{P}chart")]
