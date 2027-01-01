"""One wording for the market-data gap, and no maintainer commands for visitors
(2026-09-25 audit, item 4).

The factor-data gap was worded three ways: "a publication lag", "~1-month
publication lag" and "a refresh cycle has been missed". The first two were false
while French had published two months the committed copy lacked. Now every surface
states the data's end date and that the end is this app's last refresh.

A visitor to the public demo also saw "Run tools/refresh_market_data.py and commit
the result" and the Forward P/E panel's full data-entry procedure. In demo mode
the vintage is stated without the command, and the Forward P/E panel is hidden
while no estimate is on file. Trailing P/E showed two dates for one reading.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest

import src.config as config
import src.db as db
import src.prices as prices

ROOT = Path(__file__).resolve().parent.parent.parent
BANNED = ("publication lag", "refresh cycle", "tools/refresh_market_data", "forward_eps.json",
          "sp-500-eps-est")


@pytest.fixture
def render(tmp_path, monkeypatch):
    """Demo mode on a demo.db copy, offline, FRED down, every staleness warning forced
    to fire, so the warning text itself is rendered and checked."""
    import streamlit as st
    import src.asof as asof
    import src.macro as macro
    copy = tmp_path / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    monkeypatch.setattr(db, "DB_PATH", copy)
    monkeypatch.setattr(db, "_migrated_paths", set())
    monkeypatch.setattr(db, "_RUNTIME_CACHE", None)
    monkeypatch.setattr(prices._SESSION, "get",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(macro, "fetch_fred_series",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("FRED down")))
    monkeypatch.setattr(asof, "MARKET_DATA_STALE_DAYS_FACTORS", -1)
    monkeypatch.setattr(asof, "MARKET_DATA_STALE_DAYS_VALUATION", -1)

    def _render(page, demo=True, app=False):
        from streamlit.testing.v1 import AppTest
        monkeypatch.setattr(config, "IS_DEMO", demo)
        st.cache_data.clear()
        at = AppTest.from_file(str(ROOT / "pages" / page), default_timeout=600).run()
        assert not at.exception, [str(e.value) for e in at.exception]
        texts = []
        for kind in ("warning", "info", "error", "caption", "markdown", "subheader"):
            texts += [str(e.value) for e in getattr(at, kind)]
        return (texts, at) if app else texts

    yield _render
    st.cache_data.clear()


@pytest.mark.parametrize("page", ["4_Factor_Profile.py", "6_Benchmark_Attribution.py",
                                  "3_Macro.py"])
def test_the_demo_states_vintages_in_one_wording_with_no_commands(render, page, tmp_path,
                                                                 monkeypatch):
    if page == "6_Benchmark_Attribution.py":
        # Its regression needs a blended benchmark priced near today, so it renders
        # on the frozen book with today pinned, as its own render test does.
        from tests.conftest import pin_today, point_at_frozen_book
        pin_today(monkeypatch)
        (tmp_path / "book").mkdir()
        point_at_frozen_book(monkeypatch, tmp_path / "book")
    texts = render(page)
    hits = [(b, t[:140]) for t in texts for b in BANNED if b in t]
    assert not hits, hits
    vintages = [t for t in texts if "as of this app's last refresh" in t]
    assert vintages, "no factor or valuation vintage stated"
    assert any("Fama-French factor data ends " in t for t in vintages)


def test_the_forward_pe_panel_is_hidden_in_demo_while_no_estimate_is_on_file(render):
    demo = render("3_Macro.py")
    assert not any("Forward P/E" in t for t in demo)
    personal = render("3_Macro.py", demo=False)
    # Since December 2026 the owner's book says so in a note under Valuation's row, with no
    # panel of its own (the test below).
    assert any(t.startswith("**No forward EPS estimate on file.**") for t in personal), (
        "the owner still sees it")
    assert any("sp-500-eps-est" in t for t in personal), "with the procedure to fill it"


VALUATION = "fs-row-thirds-macro-valuation"
FORWARD = "fs-panel-macro-forward-pe"


@pytest.mark.parametrize("on_file", ["none", "unusable", "estimate"])
def test_without_an_estimate_the_note_is_under_valuations_row(render, tmp_path, monkeypatch,
                                                            on_file):
    """With no forward EPS estimate on file the owner's book printed the note that says so in
    Valuation's row of three, where it took a reading's place and left Excess CAPE Yield on a
    row alone (December 2026). The note, and the error for a file it cannot use, go under the
    row; with an estimate on file the panel stays in it."""
    import json
    from datetime import date

    import src.forward_pe as forward_pe
    from tests.page_layout import heading, rendered

    eps = tmp_path / "forward_eps.json"
    eps.write_text(json.dumps({
        "none": {"forward_eps": None, "as_of": None},
        "unusable": {"forward_eps": 305.0, "as_of": None},
        "estimate": {"forward_eps": 305.0, "as_of": date.today().isoformat(), "source": "test"},
    }[on_file]), encoding="utf-8")
    monkeypatch.setattr(forward_pe, "_EPS_JSON", eps)
    _, at = render("3_Macro.py", demo=False, app=True)
    order = rendered(at)
    in_row = [i for i, (_, inside) in enumerate(order) if VALUATION in inside]
    assert in_row, "no Valuation row"
    panels = {inside[inside.index(VALUATION) + 1] for _, inside in order
              if VALUATION in inside and inside.index(VALUATION) + 1 < len(inside)}
    headed = [inside for element, inside in order
              if heading(element) == "S&P 500 Forward P/E (next-12-month consensus)"]
    if on_file == "estimate":
        assert FORWARD in panels and headed and VALUATION in headed[0], (panels, headed)
        return
    says = ("**No forward EPS estimate on file.**" if on_file == "none"
            else "`data/forward_eps.json` is present but unusable: ")
    [(note, inside)] = [(i, inside) for i, (element, inside) in enumerate(order)
                        if element.type in ("info", "error") and str(element.value).startswith(says)]
    assert VALUATION not in inside and note > max(in_row), (inside, note, max(in_row))
    assert FORWARD not in panels and not headed, (panels, headed)


def test_trailing_pe_has_one_date(render):
    """The warning read the month-start row (2026-08-01) beside a panel dated Aug 11.
    Both now read the reading's own observation date."""
    texts = render("3_Macro.py")
    warning = next(t for t in texts if t.startswith("Trailing P/E data ends "))
    caption = next(t for t in texts if "· data as of " in t and "percentile" in t)
    warned = re.search(r"Trailing P/E data ends (\w+) (\d+), (\d{4})", warning).groups()
    shown = re.search(r"data as of (\w+) (\d+), (\d{4})", caption).groups()
    # Since #488 both print the date as asof.format_long_date writes it ("October 2,
    # 2026"); the caption padded the day ("Oct 02"), so this compared them as dates.
    assert warned == shown, (warning, caption)
