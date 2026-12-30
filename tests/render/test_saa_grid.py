"""SAA's sections two to a row from 2,200px (December 2026).

The thesis keeps the full width. Then the policy bar and its legend sit beside Sleeve
Allocation, each ending in its divider; the page gave each its own container, which is
now a panel of one grid. The Rationale expanders sit two to a row in a list, each as
tall as itself.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, block_key, first_heading, heading, rendered, rendered_grids

PAGE = ROOT / "pages" / "1_SAA.py"
P = "endow-panel-saa-"
LIST = "endow-list-saa-rationale"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def page(frozen_book_module):
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _block(node, key):
    from streamlit.testing.v1.element_tree import Block
    if isinstance(node, Block):
        if block_key(node) == key:
            return node
        for child in node.children.values():
            found = _block(child, key)
            if found is not None:
                return found
    return None


def test_the_policy_bar_beside_the_sleeve_table(page):
    assert rendered_grids(page) == {"endow-grid-saa-policy": [f"{P}policy", f"{P}allocation"]}
    elements = rendered(page)
    policy = [e.type for e, inside in elements if inside == ("endow-grid-saa-policy", f"{P}policy")]
    assert policy == ["plotly_chart", "markdown", "divider"]
    assert first_heading(elements, f"{P}allocation") == "Sleeve Allocation"
    allocation = [e.type for e, inside in elements if inside and inside[-1] == f"{P}allocation"]
    assert allocation[-1] == "divider" and allocation.count("divider") == 1
    assert allocation.count("dataframe") == 1


def test_the_thesis_before_the_grid_and_the_rationale_after_it(page):
    elements = rendered(page)
    held = [i for i, (_e, inside) in enumerate(elements) if "endow-grid-saa-policy" in inside]
    assert held == list(range(held[0], held[-1] + 1))
    assert elements[held[0] - 1][0].type == "divider"
    assert heading(elements[held[-1] + 1][0]) == "Rationale"
    before = [heading(e) for e, _inside in elements[:held[0]] if e.type == "subheader"]
    assert before == ["Investment Thesis"]


def test_the_rationale_list_holds_one_expander_a_sleeve_and_nothing_else(page):
    """The heading above the list and the divider below it keep the full width."""
    expanders = _block(page.main, LIST)
    assert expanders is not None
    labels = [child.label for child in expanders.children.values()]
    assert [child.type for child in expanders.children.values()] == ["expander"] * len(labels)
    assert len(labels) == 12 and all(" — " in label and "(benchmark: " in label for label in labels)
    elements = rendered(page)
    held = [i for i, (_e, inside) in enumerate(elements) if LIST in inside]
    assert heading(elements[held[0] - 1][0]) == "Rationale"
    assert elements[held[-1] + 1][0].type == "divider"
