"""Research page accuracy (2026-09-25 audit, item 8), rendered on the demo book.

The audit found: a PDBC card calling it the only broad commodity ETF without a K-1 and
a C-corp, against DJP, an ETN that issues no K-1 either; IEMG called "identical EM
exposure" to EEM, when IEMG's index adds small caps; VNQ shown saving 73 bps against
DBC's expense ratio, while VNQ is itself the REIT benchmark and PDBC had no comparison;
SPAXX shown saving 14 bps against BIL with its 0.42% expense ratio read as zero; and
"13 sleeves" where every other page says 12. The fund facts are from PDBC's and IEMG's
prospectuses and SPAXX's prospectus dated 2026-06-26.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

import src.db as db
import src.prices as prices
from tests.page_layout import figures, frames, tables, within

ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(scope="module")
def research(tmp_path_factory):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import src.config as config
    mp = pytest.MonkeyPatch()
    copy = tmp_path_factory.mktemp("research") / "demo.db"
    shutil.copyfile(ROOT / "data" / "demo.db", copy)
    os.chmod(copy, 0o644)
    mp.setattr(db, "DB_PATH", copy)
    mp.setattr(db, "_migrated_paths", set())
    mp.setattr(db, "_RUNTIME_CACHE", None)
    mp.setattr(prices._SESSION, "get", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    mp.setattr(config, "IS_DEMO", True)
    st.cache_data.clear()
    at = AppTest.from_file(str(ROOT / "pages" / "8_Research.py"), default_timeout=600).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    yield at
    st.cache_data.clear()
    mp.undo()


def _texts(at):
    return [str(e.value) for e in list(at.caption) + list(at.markdown)]


def _er(ticker):
    con = sqlite3.connect(f"file:{(ROOT / 'data' / 'demo.db').as_posix()}?mode=ro", uri=True)
    (er,) = con.execute("SELECT expense_ratio FROM securities WHERE ticker = ?", (ticker,)).fetchone()
    con.close()
    return er


def test_the_sleeve_count_keeps_cash_apart(research):
    shown = figures(research)
    assert (shown["Sleeves"], shown["Holdings"]) == ("12", "14")
    under = [e.value for e in within(research, "fs-figures-research") if e.type == "caption"]
    assert under[0] == "Plus cash", under


def test_the_pdbc_card_states_what_its_prospectus_says(research):
    text = " ".join(_texts(research))
    card = next(t for t in _texts(research) if t.startswith("The index DBC tracks"))
    assert "regulated investment company" in card and "Form 1099 instead of DBC's K-1" in card
    assert f"at {_er('PDBC') * 100:.2f}% against {_er('DBC') * 100:.2f}%" in card, card
    assert "#### PDBC instead of DBC" in text
    for wrong in ("C-corp", "DJP", "Only broad commodity ETF", "iPath"):
        assert wrong not in text, wrong


def test_iemg_is_not_called_identical_to_eem(research):
    # Every text about IEMG or EEM. (SCHP's "identical exposure" to TIP was #406 item
    # 11's, corrected in tests/test_copy_corrections.py.)
    about = [t for t in _texts(research) if "IEMG" in t or "EEM" in t]
    assert len(about) >= 3, about
    assert not [t for t in about if "identical" in t.lower() or "same-index" in t]
    card = next(t for t in _texts(research) if t.startswith("Broader EM exposure"))
    assert "MSCI Emerging Markets IMI adds the small caps" in card
    assert f"at {_er('IEMG') * 100:.2f}% against EEM's {_er('EEM') * 100:.2f}%" in card


def _fund(at, ticker) -> "tuple[pd.Series, str]":
    """A fund's row in the table of every fund, and the line that opens its rationale
    (December 2026: each fund had a three-row table of its own and a caption under it)."""
    row = tables(at)["research-funds"].reset_index().set_index("Fund").loc[ticker]
    line = next(str(c.value) for c in at.caption if str(c.value).startswith(f"**{ticker}** ("))
    return row, line


def test_the_table_has_one_row_a_fund_and_its_targets_add_to_the_book(research):
    table = tables(research)["research-funds"]
    assert len(table) == 14 and table["Fund"].is_unique, table
    # Printed to one decimal, so the fourteen add to 100% within their rounding.
    assert table["Target"].str.rstrip("%").astype(float).sum() == pytest.approx(100.0, abs=0.5)
    rationales = [e.label.split(":")[0] for e in within(research, "fs-list-research")
                  if e.type == "expander"]
    assert rationales == list(table["Fund"]), "a rationale for each fund, in the table's order"


def test_vnq_is_its_own_benchmark_and_pdbc_is_compared_with_dbc(research):
    vnq, line = _fund(research, "VNQ")
    assert vnq["Benchmark"] == "VNQ" and vnq["Saves, bps"] == "0"
    assert vnq["Sleeve"] == "Real Assets: REITs"
    assert line == "**VNQ** (Vanguard Real Estate ETF, 0.12%) is its own benchmark.", line
    pdbc, line = _fund(research, "PDBC")
    bps = round((_er("DBC") - _er("PDBC")) * 10_000)
    assert pdbc["Benchmark"] == "DBC" and pdbc["Saves, bps"] == str(bps)
    assert (f"against **DBC** (Invesco DB Commodity Index Tracking Fund, "
            f"{_er('DBC') * 100:.2f}%): saves {bps} bps a year.") in line, line


def test_spaxx_carries_its_expense_ratio(research):
    spaxx, line = _fund(research, "SPAXX")
    bps = round((0.0042 - _er("BIL")) * 10_000)
    assert spaxx["Fee"] == "0.42%" and spaxx["Saves, bps"] == str(-bps)
    assert line.endswith(f"costs {bps} bps more a year."), line


def test_the_seed_source_and_both_committed_books_agree():
    """demo.db, the frozen book built from it, and src/seed_securities.py carry the same
    three corrected rows, so a reseed or a rebuild cannot bring the old text back."""
    from src.seed_securities import BENCHMARKS, HOLDINGS
    want = {("DBC", "name"): next(b["name"] for b in BENCHMARKS if b["ticker"] == "DBC")}
    for tk in ("IEMG", "PDBC"):
        want[(tk, "holding_rationale")] = next(h["holding_rationale"] for h in HOLDINGS
                                               if h["ticker"] == tk)
    for book in (ROOT / "data" / "demo.db", ROOT / "tests" / "fixtures" / "frozen_book.db"):
        con = sqlite3.connect(f"file:{book.as_posix()}?mode=ro", uri=True)
        for (tk, col), text in want.items():
            (got,) = con.execute(f"SELECT {col} FROM securities WHERE ticker = ?", (tk,)).fetchone()
            assert got == text, (book.name, tk, col)
        con.close()
    assert not re.search(r"C-corp|identical exposure|DJP \(the", " ".join(want.values()))


# ── labels and claims, December 2026 ─────────────────────────────────────────

def test_a_sleeve_of_two_funds_names_each_fund_and_not_its_place_in_the_list():
    """"REITs" and "Commodities" were printed by position, so a second sleeve holding two
    funds was headed with Real Assets' labels."""
    import ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "pages" / "8_Research.py").read_text(encoding="utf-8")
    wanted = {"_FUND_KIND", "_sleeve_label"}
    body = [n for n in ast.parse(src).body
            if (isinstance(n, ast.FunctionDef) and n.name in wanted)
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in wanted)]
    ns: dict = {}
    exec(compile(ast.Module(body, type_ignores=[]), "page8", "exec"), ns)
    label = ns["_sleeve_label"]
    assert label("Real Assets", "VNQ", 2) == "Real Assets: REITs"
    assert label("Real Assets", "PDBC", 2) == "Real Assets: Commodities"
    assert label("International Core", "VEA", 2) == "International Core: VEA"
    assert label("Real Assets", "VNQ", 1) == "Real Assets"


def test_research_says_what_sphq_adds_and_types_no_benchmark():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("pages/8_Research.py", default_timeout=120).run()
    assert not at.exception, at.exception
    text = " ".join([c.value for c in at.caption] + [m.value for m in at.markdown])
    assert "Adds an accruals screen, a check on earnings quality" in text
    assert "manipulation that QUAL misses" not in text and "AUM from Morningstar" not in text
    assert not [t for t in frames(at) if "Type" in t.index or "Type" in t.columns], (
        "BIL's type read 'benchmark'")
