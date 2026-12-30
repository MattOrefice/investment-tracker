"""Research's expanders two to a row from 2,200px (December 2026).

Under Why Each Fund each group of expanders, the funds of one asset class, is a list:
two to a row from 2,200px, each as tall as itself. The group's heading sits above its
list; How to read this page and Methodology keep the full width.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, block_key, heading, rendered, rendered_grids

PAGE = ROOT / "pages" / "8_Research.py"
LIST = "endow-list-research-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


@pytest.fixture(scope="module")
def page(frozen_book_module):
    at = AppTest.from_file(str(PAGE), default_timeout=300).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _lists(node):
    """Each list block in the render, in order."""
    from streamlit.testing.v1.element_tree import Block
    if not isinstance(node, Block):
        return []
    if block_key(node).startswith(LIST):
        return [node]
    return [found for child in node.children.values() for found in _lists(child)]


def test_each_group_under_why_each_fund_is_a_list_of_its_expanders(page):
    lists = _lists(page.main)
    assert len(lists) >= 3, "premise: the book has several asset classes"
    for block in lists:
        assert {child.type for child in block.children.values()} == {"expander"}, block_key(block)
    elements = rendered(page)
    start = next(i for i, (e, _inside) in enumerate(elements) if heading(e) == "Why Each Fund")
    end = next(i for i, (e, _inside) in enumerate(elements) if i > start and e.type == "divider")
    groups = [heading(e) for e, _inside in elements[start + 1:end]
              if e.type == "markdown" and str(e.value).startswith("#### ")]
    assert len(groups) == len(lists), groups
    funds = [e.label for e, inside in elements[start + 1:end] if e.type == "expander"]
    assert funds == [child.label for block in lists for child in block.children.values()]
    assert all(": " in label for label in funds)


def test_each_list_follows_its_groups_heading(page):
    elements = rendered(page)
    for block in _lists(page.main):
        key = block_key(block)
        first = next(i for i, (_e, inside) in enumerate(elements) if key in inside)
        before = elements[first - 1][0]
        assert before.type == "markdown" and str(before.value).startswith("#### "), key


def test_the_rest_keeps_the_full_width(page):
    elements = rendered(page)
    assert rendered_grids(page) == {}
    assert [e.label for e, inside in elements if e.type == "expander" and not inside] == [
        "How to read this page", "Methodology"]
