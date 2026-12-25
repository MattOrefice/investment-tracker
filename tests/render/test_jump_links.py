"""Every "Jump to" link on a page leads to a heading that page prints."""
from __future__ import annotations

import pathlib
import re

import pytest
from streamlit.testing.v1 import AppTest

from src.ui_helpers import heading_anchor

ROOT = pathlib.Path(__file__).resolve().parents[2]
PAGES = sorted(p.name for p in (ROOT / "pages").glob("*.py")
               if "jump_links(" in p.read_text(encoding="utf-8"))


def _headings(at: AppTest) -> "set[str]":
    typed = {h.value for kind in ("title", "header", "subheader") for h in at.get(kind)}
    inline = {line.lstrip("#").strip() for m in at.markdown for line in m.value.splitlines()
              if re.match(r"#{1,6} ", line)}
    return {heading_anchor(h) for h in typed | inline}


def test_some_page_has_the_links():
    assert PAGES, "no page calls jump_links, so the test below checks nothing"


@pytest.mark.parametrize("page", PAGES)
def test_every_link_has_its_heading(page):
    at = AppTest.from_file(str(ROOT / "pages" / page), default_timeout=300).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    line = next(c.value for c in at.caption if c.value.startswith("Jump to: "))
    targets = re.findall(r"\]\(#([^)]+)\)", line)
    assert targets and set(targets) <= _headings(at), set(targets) - _headings(at)
