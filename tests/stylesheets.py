"""app.py's stylesheets, read as rules, and CSS lengths worked out in px.

The tests that hold the page's layout read the rules here rather than search the
source, so a rule is found by its selector and the @media it sits in, wherever the
source wraps it.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

APP = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def rules(css: str, media: str = "") -> "dict[tuple[str, str], dict[str, str]]":
    """Each rule's declarations, by (the @media it sits in, its selector)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found, i = {}, 0
    while (start := css.find("{", i)) != -1:
        prelude, depth, end = " ".join(css[i:start].split()), 1, start + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        body = css[start + 1:end - 1]
        if prelude.startswith("@media"):
            found.update(rules(body, prelude))
        else:
            found[media, prelude] = {k.strip(): v.strip() for k, v in
                                     (d.split(":", 1) for d in body.split(";") if ":" in d)}
        i = end
    return found


def stylesheet(function: str) -> str:
    """The stylesheet the named function of app.py writes."""
    fn = next(n for n in ast.parse(APP).body
              if isinstance(n, ast.FunctionDef) and n.name == function)
    text = next(c.value for c in ast.walk(fn)
                if isinstance(c, ast.Constant) and isinstance(c.value, str) and "<style>" in c.value)
    return text.split("<style>", 1)[1].split("</style>", 1)[0]


def px(value: str, *, rem: float = 16, of: float = 0, vw: float = 0) -> float:
    """A CSS length in px: rem, px, % of `of`, vw of `vw`, and min, max, clamp of them."""
    unit = {"rem": rem, "px": 1, "%": of / 100, "vw": vw / 100}
    expression = re.sub(r"(\d+(?:\.\d+)?)(rem|px|%|vw)", lambda m: f"({m[1]} * {unit[m[2]]})",
                        value.removesuffix("!important"))
    return eval(expression, {"__builtins__": {}},
                {"min": min, "max": max, "clamp": lambda lo, v, hi: max(lo, min(v, hi))})
