"""How a page is laid out, read from its render: the containers src/ui_helpers.py's layout
helpers make, by the keys assets/site.css sets out (December 2026).

fs-head is a page's name and how current it is, fs-figures-* its key figures, fs-row-<kind>-*
a row of sections, fs-panel-* one of them, fs-panel-head-* a section's rule, name and
controls, fs-chart-* a chart's box and fs-table-* a table of figures.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def block_key(node) -> str:
    """The key a rendered block was given (st.container(key=...)), or ""."""
    from streamlit.runtime.state.common import user_key_from_element_id
    from streamlit.testing.v1.element_tree import Block

    return isinstance(node, Block) and user_key_from_element_id(
        getattr(node.proto, "id", "") or "") or ""


def rendered(at) -> "list[tuple[object, tuple[str, ...]]]":
    """Every element of a render, and every expander, in the page's order, with the layout
    containers it is in, outermost first."""
    from streamlit.testing.v1.element_tree import Block

    def walk(node, inside):
        key = block_key(node)
        if key.startswith("fs-"):
            inside = (*inside, key)
        if isinstance(node, Block):
            if node.type == "expander":
                yield node, inside
            for child in node.children.values():
                yield from walk(child, inside)
        else:
            yield node, inside

    return list(walk(at.main, ()))


def heading(element) -> "str | None":
    """A rendered heading's text: st.title's, st.header's and st.subheader's, or a markdown
    line of number signs'."""
    if element.type in ("title", "header", "subheader"):
        return element.value
    if element.type == "markdown" and str(element.value).startswith("#"):
        return str(element.value).splitlines()[0].lstrip("#").strip()
    return None


def rows(at) -> "dict[str, list[str]]":
    """Each rendered row's panels, in order."""
    from streamlit.testing.v1.element_tree import Block

    found: "dict[str, list[str]]" = {}

    def walk(node):
        if not isinstance(node, Block):
            return
        if block_key(node).startswith("fs-row-"):
            found[block_key(node)] = [block_key(child) for child in node.children.values()]
        for child in node.children.values():
            walk(child)

    walk(at.main)
    return found


def within(at, key: str) -> list:
    """The elements inside the container keyed ``key``, in order."""
    return [element for element, inside in rendered(at) if key in inside]


def sections(at) -> "list[str]":
    """The page's sections, in order: the name on each navy rule."""
    return [heading(element) for element, inside in rendered(at)
            if element.type == "subheader" and inside and inside[-1].startswith("fs-panel-head-")]


def tables(at) -> "dict[str, object]":
    """The page's tables of figures (ui_helpers.figures_table) as frames, by the key each was
    given."""
    return {key.removeprefix("fs-table-").removeprefix("words-"): element.value
            for element, inside in rendered(at) if element.type == "table"
            for key in inside[-1:] if key.startswith("fs-table-")}


def frames(at) -> list:
    """Every table on the page as a frame: the tables of figures and the scrolling ones. What
    looks for a word or a figure anywhere on a page reads both."""
    return [t.value for t in at.table] + [d.value for d in at.dataframe]


def figures(at) -> "dict[str, str]":
    """The page's key figures, each value by its label."""
    return {element.label: element.value for element, inside in rendered(at)
            if element.type == "metric" and any(key.startswith("fs-figures-") for key in inside)}


def legend(element) -> "dict[str, str | None]":
    """What a chart's key says (ui_helpers.chart_legend): each name's color, or None."""
    import html
    import re
    return {html.unescape(name): color or None for color, name in re.findall(
        r'<span>(?:<i style="background:([^"]+)"></i>)?([^<]*)</span>', element.value)}
