"""Audit item 14b, Operations: the Trade Log's thesis prose after the writing sweep.

The theses are seeded prose, written into demo.db once, so tools/migrate_operations_copy.py
carries the swept text into the committed book cell by cell. These tests hold every place
that carries a cell to one text: the tool's table, both committed books, and the seed
modules wherever they hold a cell verbatim (the system theses' exit conditions, and
SLEEVE_META's exit, invalidation and expected-return fields for the sleeve theses).

Thesis 19's macro_view, vehicle_rationale and view_summary hold one sentence that
tools/migrate_vgit_state_exemption.py (removed in December 2026) rewrote after this sweep,
so that the books name no state (#710). The sweep's table carries the rewritten text
(#720), so a re-run writes today's prose and changes nothing, the sentence included.
"""
import importlib.util
import shutil
import sqlite3
from pathlib import Path

import pytest

from tests.test_vgit_jurisdiction import NEW_SENTENCE, OLD_SENTENCE
from tests.us_states import codes_in_text, states_named

ROOT = Path(__file__).resolve().parent.parent
BOOKS = [ROOT / "data" / "demo.db", ROOT / "tests" / "fixtures" / "frozen_book.db"]
META_FIELDS = ("exit_conditions", "invalidation_conditions", "expected_return_scenario")

# The cells #710 rewrote after this sweep: (thesis id, column).
REWRITTEN_BY_710 = {("19", "macro_view"), ("19", "vehicle_rationale"), ("19", "view_summary")}


def _tool():
    spec = importlib.util.spec_from_file_location(
        "migrate_operations_copy", ROOT / "tools" / "migrate_operations_copy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cell(book, thesis_id, col):
    con = sqlite3.connect(f"file:{Path(book).as_posix()}?mode=ro", uri=True)
    try:
        return con.execute(f"SELECT {col} FROM theses WHERE thesis_id = ?",
                           (thesis_id,)).fetchone()[0]
    finally:
        con.close()


@pytest.mark.parametrize("book", BOOKS, ids=lambda p: p.name)
def test_both_books_carry_every_swept_cell(book):
    new = _tool().NEW
    # 52 swept cells, plus thesis 7's exit, invalidation and expected-return cells, which
    # #406 item 4's rewrite from International Core's rationale sets (two of them cleared),
    # plus #421's pass: theses 3's and 12's exit conditions, and thesis 20's three cells,
    # which this table carries now instead of tools/migrate_copy_corrections.py; plus
    # thesis 8's expected return, whose typed P/E figures were dropped (item 1, 09-28).
    assert sum(len(cols) for cols in new.values()) == 61
    assert REWRITTEN_BY_710 <= {(tid, col) for tid, cols in new.items() for col in cols}
    for tid, cols in new.items():
        for col, text in cols.items():
            assert _cell(book, int(tid), col) == text, (book.name, tid, col)


def test_the_seeds_hold_the_books_text_where_they_hold_a_cell():
    from src.seed_investment_theses import SLEEVE_META
    from src.seed_system_theses import SYSTEM_THESES
    book = BOOKS[0]
    con = sqlite3.connect(f"file:{book.as_posix()}?mode=ro", uri=True)
    try:
        ids = dict(con.execute("SELECT title, thesis_id FROM theses WHERE level = 'investment'"))
    finally:
        con.close()
    checked = 0
    for t in SYSTEM_THESES:
        assert _cell(book, ids[t["title"]], "exit_conditions") == t["exit_conditions"], t["title"]
        checked += 1
    for sleeve, meta in SLEEVE_META.items():
        if sleeve not in ids:  # the split sleeves have position theses only
            continue
        for col in META_FIELDS:
            if col in meta:
                assert _cell(book, ids[sleeve], col) == meta[col], (sleeve, col)
                checked += 1
    # Premise: the loops compared cells rather than walking empty mappings.
    assert checked >= 20, checked


def _run_on_copy(tmp_path, monkeypatch, capsys, drift=None):
    mod = _tool()
    copy = tmp_path / "demo.db"
    shutil.copyfile(BOOKS[0], copy)
    copy.chmod(0o644)
    if drift:
        con = sqlite3.connect(copy)
        with con:
            con.execute("UPDATE theses SET macro_view = ? WHERE thesis_id = ?", drift)
        con.close()
    monkeypatch.setattr(mod, "DEMO_DB", copy)
    assert mod.main() == 0
    return mod, copy, capsys.readouterr().out


def _all_cells(book) -> dict:
    con = sqlite3.connect(f"file:{Path(book).as_posix()}?mode=ro", uri=True)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(theses)")]
        return {(str(r[0]), c): v for r in con.execute("SELECT * FROM theses")
                for c, v in zip(cols, r)}
    finally:
        con.close()


def test_a_second_run_changes_nothing(tmp_path, monkeypatch, capsys):
    """On the committed book the sweep finds every cell at its text, thesis 19's three
    included, and writes nothing (#720); each of those three still holds #710's sentence
    once and the one it replaced not at all."""
    mod, copy, out = _run_on_copy(tmp_path, monkeypatch, capsys)
    assert "demo.db: 0 thesis cell(s) changed" in out, out
    assert _all_cells(copy) == _all_cells(BOOKS[0])
    cells = _all_cells(copy)
    for key in REWRITTEN_BY_710:
        assert cells[key].count(NEW_SENTENCE) == 1, key
        assert not OLD_SENTENCE.findall(cells[key]), key


def test_thesis_19_carries_the_710_sentence_and_names_no_state():
    """The three cells #710 rewrote hold its sentence once and the old one not at all,
    so the tool's constants need no exemption from the state census."""
    new = _tool().NEW
    for tid, col in REWRITTEN_BY_710:
        text = new[tid][col]
        assert text.count(NEW_SENTENCE) == 1, (tid, col)
        assert not OLD_SENTENCE.findall(text), (tid, col)
        assert states_named(text) == [] and codes_in_text(text) == [], (tid, col)


def test_the_tool_rewrites_a_cell_that_drifted(tmp_path, monkeypatch, capsys):
    """The positive control for the test above: a run that finds one more cell off
    changes that cell too, back to the table's text."""
    mod, copy, out = _run_on_copy(tmp_path, monkeypatch, capsys, drift=("drifted", 4))
    assert "demo.db: 1 thesis cell(s) changed" in out, out
    assert _cell(copy, 4, "macro_view") == mod.NEW["4"]["macro_view"]
