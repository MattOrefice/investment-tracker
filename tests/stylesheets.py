"""The site's stylesheet, assets/site.css, read as rules, and CSS lengths worked out in px.

The tests that hold the pages' layout read the rules here rather than search the file, so a
rule is found by its selector and the @media it sits in, wherever the file wraps it.
"""
from __future__ import annotations

import re
from pathlib import Path

SITE_CSS = Path(__file__).resolve().parent.parent / "assets" / "site.css"


def rules(css: str, media: str = "") -> "dict[tuple[str, str], dict[str, str]]":
    """Each rule's declarations, by (the @media it sits in, its selector). A selector written
    twice under one @media holds both rules' declarations, the later winning."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found, i = {}, 0
    while (start := css.find("{", i)) != -1:
        prelude, depth, end = " ".join(css[i:start].split()), 1, start + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        body = css[start + 1:end - 1]
        if prelude.startswith("@media"):
            for key, declared in rules(body, prelude).items():
                found.setdefault(key, {}).update(declared)
        else:
            found.setdefault((media, prelude), {}).update(
                {k.strip(): v.strip() for k, v in
                 (d.split(":", 1) for d in body.split(";") if ":" in d)})
        i = end
    return found


def stylesheet() -> str:
    """The rules app.py puts on every page."""
    return SITE_CSS.read_text(encoding="utf-8")


def px(value: str, *, rem: float = 16, of: float = 0, vw: float = 0) -> float:
    """A CSS length in px: rem, px, % of `of`, vw of `vw`, and min, max, clamp of them."""
    unit = {"rem": rem, "px": 1, "%": of / 100, "vw": vw / 100}
    expression = re.sub(r"(\d+(?:\.\d+)?)(rem|px|%|vw)", lambda m: f"({m[1]} * {unit[m[2]]})",
                        value.removesuffix("!important"))
    return eval(expression, {"__builtins__": {}},
                {"min": min, "max": max, "clamp": lambda lo, v, hi: max(lo, min(v, hi))})
