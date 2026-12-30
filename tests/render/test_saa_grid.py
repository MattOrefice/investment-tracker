"""SAA's sections two to a row from 2,200px (December 2026).

The thesis, then the policy bar and its legend, sit beside Sleeve Allocation. The page
gave each section its own container: the thesis and the bar now share one panel of the
grid, as Asset Evaluation's sections 8 and 9 do, and the table is the other. Both panels
end in a divider. The Rationale expanders sit two to a row in a list, each as tall as
itself.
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


def test_the_thesis_then_the_policy_bar_beside_the_sleeve_table(page):
    assert rendered_grids(page) == {"endow-grid-saa-policy": [f"{P}policy", f"{P}allocation"]}
    elements = rendered(page)
    assert first_heading(elements, f"{P}policy") == "Investment Thesis"
    policy = [e.type for e, inside in elements if inside == ("endow-grid-saa-policy", f"{P}policy")]
    assert policy.count("subheader") == 1 and policy.count("plotly_chart") == 1
    # The thesis ends in its divider, and the bar and its legend end the panel in one.
    bar = policy.index("plotly_chart")
    assert policy[bar - 1] == "divider" and policy[bar:] == ["plotly_chart", "markdown", "divider"]
    assert policy.count("divider") == 2
    assert first_heading(elements, f"{P}allocation") == "Sleeve Allocation"
    allocation = [e.type for e, inside in elements if inside and inside[-1] == f"{P}allocation"]
    assert allocation[-1] == "divider" and allocation.count("divider") == 1
    assert allocation.count("dataframe") == 1


def test_the_grid_opens_the_page_and_the_rationale_follows_it(page):
    """Above the grid, the title, its captions and their divider keep the full width."""
    elements = rendered(page)
    held = [i for i, (_e, inside) in enumerate(elements) if "endow-grid-saa-policy" in inside]
    assert held == list(range(held[0], held[-1] + 1))
    assert elements[held[0] - 1][0].type == "divider"
    assert heading(elements[held[-1] + 1][0]) == "Rationale"
    assert [e.type for e, _inside in elements[:held[0]] if e.type == "subheader"] == []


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
