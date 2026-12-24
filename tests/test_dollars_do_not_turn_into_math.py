"""No text on a page holds a pair of bare dollar signs (December 2026).

Streamlit reads "$...$" in Markdown as math. Three sentences printed two or three dollar
amounts unescaped: the Tax Lots sell instruction, its roll-up warning, and Capital
Deployment's "cash exhausted" note, which lost their dollar signs and set the words between
the amounts in math type. Each shows only for a book in that state, so the scan reads the
pages' code: every literal a text call prints, with its f-string gaps left empty.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_TEXT_CALLS = {"markdown", "caption", "info", "warning", "success", "error", "write",
               "title", "header", "subheader", "metric", "expander", "toast"}
_BARE = re.compile(r"(?<!\\)\$")


def _escaped(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "escape_md")


def _literals(node: ast.AST) -> str:
    """The text ``node`` is written with, leaving out what escape_md receives."""
    if _escaped(node):
        return ""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else ""
    return "".join(_literals(child) for child in ast.iter_child_nodes(node))


def _offenders(source: str) -> "list[int]":
    return [n.lineno for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr in _TEXT_CALLS and n.args
            and len(_BARE.findall(_literals(n.args[0]))) >= 2]


@pytest.mark.parametrize("path", sorted(ROOT.glob("pages/*.py")) + [ROOT / "app.py"],
                         ids=lambda p: p.name)
def test_no_text_call_prints_two_bare_dollar_signs(path):
    assert _offenders(path.read_text(encoding="utf-8")) == []


def test_the_scan_sees_what_it_is_for():
    assert _offenders('st.caption(f"this ${a:,.2f} covers ${b:,.2f}")') == [1]
    assert _offenders('st.caption(escape_md(f"this ${a:,.2f} covers ${b:,.2f}"))') == []
    assert _offenders(r'st.caption("from \\$1 to \\$2")') == []
    assert _offenders('st.caption(f"one amount, ${a:,.2f}")') == []


def test_the_helper_escapes_every_sign():
    from src.prose_helpers import escape_md
    assert escape_md("$10,000 to $20,000") == r"\$10,000 to \$20,000"
