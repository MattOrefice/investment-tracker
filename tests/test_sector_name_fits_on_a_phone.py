"""A sector's name fits on a phone (December 2026).

Sector Leadership's best and worst sectors are two st.metric figures whose value is the
sector's name. On a phone the stylesheet sets them two to a line at 1.4rem, and
Streamlit keeps a metric's value on one line and cuts it off, so at 390px "Consumer
Discretionary" read "Consumer Discr…" (226px of text in a 171px column). The two sit in
a container of their own now, and inside the 640px block the stylesheet lets that
container's values wrap, as it already let every metric's label. Nothing applies above
640px, and no other metric's value changes.
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests.stylesheets import rules, stylesheet
from tests.test_macro_panel_grid import block_key, macro_app  # noqa: F401  (the fixture)

ROOT = Path(__file__).resolve().parent.parent
MACRO = ROOT / "pages" / "3_Macro.py"
KEY = "endow-sector-extremes"
PHONE = "@media (max-width: 640px)"
RULES = rules(stylesheet("_inject_global_styles"))


def test_on_a_phone_a_sector_name_wraps_where_it_was_cut_off():
    assert RULES[PHONE, f'.st-key-{KEY} [data-testid="stMetricValue"] :is(div, p)'] == {
        "white-space": "normal !important",
        "overflow": "visible !important",
    }


def test_above_640px_nothing_applies_and_no_other_metric_value_wraps():
    assert [k for k in RULES if KEY in k[1] and k[0] != PHONE] == []
    values = [k for k in RULES if "stMetricValue" in k[1] and "white-space" in RULES[k]]
    assert values == [(PHONE, f'.st-key-{KEY} [data-testid="stMetricValue"] :is(div, p)')]


def _container(tree: ast.AST, key: str) -> "ast.With":
    found = [n for n in ast.walk(tree) if isinstance(n, ast.With) and len(n.items) == 1
             and ast.unparse(n.items[0].context_expr) == f"st.container(key={key!r})"]
    assert len(found) == 1, found
    return found[0]


def test_the_best_and_worst_sectors_are_the_containers_only_metrics():
    page = ast.parse(MACRO.read_text(encoding="utf-8"))
    box = _container(page, KEY)
    labels = [ast.unparse(c.args[0]) for c in ast.walk(box)
              if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
              and c.func.attr == "metric"]
    assert labels == ["f'Best ({_sec_win})'", "f'Worst ({_sec_win})'"]
    assert sum(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
               and c.func.attr == "metric" for c in ast.walk(page)
               if c not in set(ast.walk(box))) >= 1, "premise: the page has other metrics"


def test_on_the_page_both_sector_figures_are_in_the_container(macro_app):  # noqa: F811
    from streamlit.testing.v1.element_tree import Block

    def walk(node, keys=()):
        """Every element, with the keys of the blocks it is in."""
        keys = keys + ((block_key(node),) if block_key(node) else ())
        if isinstance(node, Block):
            for child in node.children.values():
                yield from walk(child, keys)
        else:
            yield node, keys

    metrics = [(e.label, KEY in keys) for e, keys in walk(macro_app.main) if e.type == "metric"]
    inside = [label for label, held in metrics if held]
    assert inside == ["Best (YTD)", "Worst (YTD)"], metrics
    assert len(metrics) > len(inside), "premise: the page has other metrics"
