"""Sections two to a row: the containers a page puts them in, read from its source and
from a render (December 2026).

A page puts each section that sits beside another in a panel, a container keyed
endow-panel-*, and the panels of a row in a grid, keyed endow-grid-*. Expanders in a list
are in a container keyed endow-list-*, and long text in one keyed endow-columns-*.
app.py's stylesheet lays them out from 2,200px; below that they stack in the page's order.
A chart that grows to the height of its row takes height="stretch".
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GRID, PANEL, LIST, COLUMNS = "endow-grid-", "endow-panel-", "endow-list-", "endow-columns-"


def _key_text(value: ast.AST) -> "str | None":
    """A key as the source writes it: a literal, or an f-string with {} for each value it
    puts in, so a panel made in a loop reads as "endow-panel-factor-{}"."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    if isinstance(value, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in value.values)
    return None


def _container_key(call: ast.AST) -> "str | None":
    """The key of `<anything>.container(key="endow-...")`, or of one keyed by an f-string."""
    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "container"):
        return next((text for k in call.keywords if k.arg == "key"
                     for text in [_key_text(k.value)] if text and text.startswith("endow-")), None)
    return None


def source_keys(path: Path) -> "list[tuple[ast.AST, tuple[str, ...]]]":
    """Every node of the page with the endow- containers it is written in, outermost
    first: `with st.container(key=...)`, `with grid.container(key=...)`, and `with name:`
    for a name the page bound to such a container. A container made from a grid's is in
    that grid. A name bound again follows its new value: to another such name, its
    containers; to anything else, none (a page writes `col = st.container()` after a panel
    was `col`)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bound: "dict[str, tuple[str, ...]]" = {}
    found = []

    def made_in(call, inside):
        """The keys of a container made by this call: the grid it was made from, then its own."""
        own = _container_key(call)
        base = call.func.value
        parent = bound.get(base.id, inside) if isinstance(base, ast.Name) and base.id != "st" else inside
        return (*parent, own)

    def visit(node, inside):
        found.append((node, inside))
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if not isinstance(target, ast.Name):
                    continue
                if _container_key(node.value):
                    bound[target.id] = made_in(node.value, inside)
                elif isinstance(node.value, ast.Name) and node.value.id in bound:
                    bound[target.id] = bound[node.value.id]
                else:
                    bound.pop(target.id, None)
        if isinstance(node, ast.With) and len(node.items) == 1:
            context = node.items[0].context_expr
            keys = (made_in(context, inside) if _container_key(context) else
                    bound.get(context.id) if isinstance(context, ast.Name) else None)
            if keys:
                for child in node.body:
                    visit(child, keys)
                return
        for child in ast.iter_child_nodes(node):
            visit(child, inside)

    visit(tree, ())
    return found


def stretched_charts(path: Path) -> "list[tuple[str, ...]]":
    """The containers of each chart that takes height="stretch", in source order."""
    return [keys for node, keys in source_keys(path)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "plotly_chart"
            and any(k.arg == "height" and isinstance(k.value, ast.Constant)
                    and k.value.value == "stretch" for k in node.keywords)]


def block_key(node) -> str:
    """The key a rendered block was given (st.container(key=...)), or ""."""
    from streamlit.runtime.state.common import user_key_from_element_id
    from streamlit.testing.v1.element_tree import Block

    return isinstance(node, Block) and user_key_from_element_id(
        getattr(node.proto, "id", "") or "") or ""


def rendered(at) -> "list[tuple[object, tuple[str, ...]]]":
    """Every element of a render, and every expander, with the endow- containers it is
    in, outermost first."""
    from streamlit.testing.v1.element_tree import Block

    def walk(node, inside):
        key = block_key(node)
        if key.startswith("endow-"):
            inside = (*inside, key)
        if isinstance(node, Block):
            if node.type == "expander":
                yield node, inside
            for child in node.children.values():
                yield from walk(child, inside)
        else:
            yield node, inside

    return list(walk(at.main, ()))


def rendered_grids(at) -> "dict[str, list[str]]":
    """Each rendered grid's panels, in order."""
    from streamlit.testing.v1.element_tree import Block

    grids: "dict[str, list[str]]" = {}

    def walk(node):
        if not isinstance(node, Block):
            return
        if block_key(node).startswith(GRID):
            grids[block_key(node)] = [block_key(c) for c in node.children.values()]
        for child in node.children.values():
            walk(child)

    walk(at.main)
    return grids


def heading(element) -> "str | None":
    """A rendered heading's text: a "### " markdown, or st.header's and st.subheader's."""
    if element.type == "markdown" and str(element.value).startswith("#"):
        return str(element.value).lstrip("#").strip()
    if element.type in ("header", "subheader"):
        return element.value
    return None


def first_heading(elements, panel: str) -> "str | None":
    """The first heading in a panel."""
    return next((heading(e) for e, inside in elements if panel in inside and heading(e)), None)
