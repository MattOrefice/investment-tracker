"""Layer 3: a metric tile's arrow must agree with the sign of what it compares.

Streamlit draws a delta's arrow from its string: up unless it starts with "-". The
Performance page put benchmark returns and labels in the delta slot, so a Q2 that
trailed the S&P 500 by 290 bp showed a green up-arrow under "15.12% S&P 500", the YTD
tile a green arrow under the since-inception return, and the Stage 2 tile a grey
up-arrow under a negative figure (2026-09-25 audit, item 7). No figure on the page
carries a delta now: each benchmark's own return stands in words under the figure that
compares to it.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest

import src.db as db
import src.prices as prices

ROOT = Path(__file__).resolve().parent.parent



@pytest.fixture(scope="module")
def performance(tmp_path_factory):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import src.config as config
    mp = pytest.MonkeyPatch()
    copy = tmp_path_factory.mktemp("perf") / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    mp.setattr(db, "DB_PATH", copy)
    mp.setattr(db, "_migrated_paths", set())
    mp.setattr(db, "_RUNTIME_CACHE", None)
    mp.setattr(prices._SESSION, "get", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    mp.setattr(config, "IS_DEMO", True)
    st.cache_data.clear()
    at = AppTest.from_file(str(ROOT / "pages" / "2_Performance.py"), default_timeout=600).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    yield at
    st.cache_data.clear()
    mp.undo()


def test_no_figure_carries_a_delta(performance):
    assert len(performance.metric) >= 10, [m.label for m in performance.metric]
    assert not [(m.label, m.delta) for m in performance.metric if m.delta], \
        "a figure carries a delta, and its arrow reads as a verdict"


def test_each_benchmarks_return_is_under_the_figure_that_compares_to_it(performance):
    from tests.page_layout import within
    strip = within(performance, "fs-figures-performance")
    under = {a.label: str(b.value) for a, b in zip(strip, strip[1:])
             if a.type == "metric" and b.type == "caption"}
    assert len(under) == 6
    for label, said in under.items():
        if "vs. Custom Blended, a year" == label:
            assert said.startswith("Blended: ") and said.endswith("% a year"), said
        elif "vs. S&P 500, a year" == label:
            assert said.startswith("S&P 500: ") and said.endswith("% a year"), said
        elif label.endswith("to date") or label.endswith("return, locked"):
            assert re.fullmatch(r"Blended: -?[\d.]+%\. S&P 500: -?[\d.]+%", said), (label, said)
