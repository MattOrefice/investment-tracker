"""Reads the Performance page's reconciliation table: {row label: dollars}."""
from __future__ import annotations

import re

_ROW = re.compile(r"^\| (?P<label>.+?) \| \**(?P<sign>[+-]?)\\\$(?P<dollars>[\d,]+\.\d\d)\** \|$",
                  re.MULTILINE)


def rows(markdowns) -> "dict[str, float]":
    """The table among a page's markdown texts, or a node's."""
    text = next(t for t in map(str, markdowns) if "| Cost basis of the lots still held" in t)
    out = {m["label"].strip("*"): float(m["dollars"].replace(",", "")) * (-1 if m["sign"] == "-" else 1)
           for m in _ROW.finditer(text)}
    assert len(out) == 5, text
    return out


COST = "Cost basis of the lots still held, reinvested dividends included"
UNREALIZED = "Unrealized gain or loss on those lots"
SPAXX = "Money-market income on SPAXX"
DIVIDENDS = "Dividend income no lot has been bought with"
VALUE = "Current value"
