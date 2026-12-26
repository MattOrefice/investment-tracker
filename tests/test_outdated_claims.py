"""tools/migrate_outdated_claims.py: eleven claims in the sleeve and fund prose that had gone
out of date, or that nothing cited (December 2026).

The demo's Research page said no fund company but Vanguard had relief to offer ETF share
classes, a year after the SEC began granting it, and gave its reader's age as 27. The SAA
page put the value spread at its widest since 2000, beside a Macro page whose own series
has 2021 wider.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import tools.migrate_outdated_claims as m
import tools.sync_personal_prose as runner

ROOT = Path(__file__).resolve().parent.parent
TRACKER_DB = ROOT / "data" / "tracker.db"
BOOKS = {"demo.db": ROOT / "data" / "demo.db",
         "frozen book": ROOT / "tests" / "fixtures" / "frozen_book.db"}
HISTORY = json.loads((ROOT / "tests" / "fixtures" / "rationale_history.json")
                     .read_text(encoding="utf-8"))
SCHP = ("The choice of broad TIPS reflects the long-horizon inflation thesis: at 27, the risk "
        "being hedged is not near-term inflation volatility.")
OLD = [old for s in m.SWAPS for old in s.old]


def _prose(db: Path) -> "dict[tuple, str]":
    out = {}
    with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as c:
        for table, key, columns in m.CELLS:
            held = {r[1] for r in c.execute(f'PRAGMA table_info("{table}")')}
            for column in columns:
                if column in held:
                    for k, text in c.execute(f'SELECT "{key}", "{column}" FROM "{table}"'):
                        out[(table, column, k)] = text or ""
    return out


def _book(tmp_path: Path, voo: str, schp: str = SCHP) -> Path:
    p = tmp_path / "book.db"
    with closing(sqlite3.connect(p)) as c:
        c.execute("CREATE TABLE securities (ticker TEXT PRIMARY KEY, holding_rationale TEXT)")
        c.executemany("INSERT INTO securities VALUES (?, ?)",
                      [("VOO", voo), ("SCHP", schp), ("OTHER", "prose of its own")])
        c.commit()
    return p


# ── the committed books, and what their pages read ───────────────────────────

@pytest.mark.parametrize("name", list(BOOKS))
def test_no_committed_book_carries_an_outdated_claim(name) -> None:
    prose = _prose(BOOKS[name])
    assert len(prose) > 60, "premise: the scan read the book's prose"
    stale = [(cell, old) for cell, text in prose.items() for old in OLD if old in text]
    assert not stale
    aged = [cell for cell, text in prose.items() if re.search(r"\b[Aa]t \d\d\b", text)]
    assert not aged, f"{aged} give the reader's age, true for one year of the book's life"
    voo = prose[("securities", "holding_rationale", "VOO")]
    assert "the SEC has granted other fund companies the same relief" in voo
    assert "91 FR 27475" in voo


def test_the_seeds_and_the_sweeps_carry_no_outdated_claim() -> None:
    from src.seed_saa import SUB_CLASSES
    from src.seed_securities import HOLDINGS

    rows = [r.get("holding_rationale") or "" for r in HOLDINGS]
    rows += [r.get("rationale") or "" for r in SUB_CLASSES]
    assert not [old for text in rows for old in OLD if old in text]
    sweep = (ROOT / "tools" / "migrate_operations_copy.py").read_text(encoding="utf-8")
    assert not [old for old in OLD if old in sweep], "a re-run would bring the old text back"


# ── the tool ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entry", HISTORY["VOO"], ids=lambda e: e["commit"])
def test_every_text_the_seed_gave_voo_ends_without_a_stale_claim(tmp_path, entry) -> None:
    """The first of them has no revisit clause until step 4 adds it, so the relief sentence
    is neither old nor new there and the tool refuses: the runner runs step 4 first."""
    book = _book(tmp_path, entry["text"])
    if "**Would revisit if**" not in entry["text"]:
        with pytest.raises(m.MigrationRefused, match="VOO relief"):
            m.migrate(book)
        return
    m.migrate(book)
    text = _prose(book)[("securities", "holding_rationale", "VOO")]
    assert not [old for old in OLD if old in text]
    assert m.migrate(book) == {}, "a second run writes nothing"


def test_only_the_sentences_named_change(tmp_path) -> None:
    before = HISTORY["VOO"][-2]["text"]
    book = _book(tmp_path, before)
    assert set(m.migrate(book)) == {"securities.holding_rationale VOO",
                                    "securities.holding_rationale SCHP"}
    after = _prose(book)
    assert after[("securities", "holding_rationale", "VOO")] == HISTORY["VOO"][-1]["text"]
    assert after[("securities", "holding_rationale", "SCHP")] == SCHP.replace("at 27, ", "")
    assert after[("securities", "holding_rationale", "OTHER")] == "prose of its own"


@pytest.mark.parametrize("voo, schp, named", [
    ("prose someone rewrote by hand", SCHP, "VOO relief"),
    (HISTORY["VOO"][-1]["text"], "prose someone rewrote by hand", "SCHP age"),
])
def test_text_it_cannot_reason_about_refuses_and_writes_nothing(tmp_path, voo, schp, named):
    book = _book(tmp_path, voo, schp)
    sha = hashlib.sha256(book.read_bytes()).hexdigest()
    with pytest.raises(m.MigrationRefused, match=named):
        m.migrate(book)
    assert m.main([str(book)]) == 1
    assert hashlib.sha256(book.read_bytes()).hexdigest() == sha


def test_the_book_is_named_on_the_command_line_and_never_defaulted(capsys) -> None:
    assert m.main([]) == 2
    assert "usage" in capsys.readouterr().out


# ── the runner ───────────────────────────────────────────────────────────────

def test_the_runner_runs_and_documents_it_last() -> None:
    assert runner._MIGRATIONS[-1] == "migrate_outdated_claims"
    assert "migrate_outdated_claims" in runner._TAKES_THE_BOOK
    assert "7. migrate_outdated_claims" in (runner.__doc__ or "")


def test_the_runner_leaves_the_personal_book_without_a_stale_claim(tmp_path, capsys) -> None:
    """Personal mode only: on a copy of tracker.db, end to end, twice."""
    if not TRACKER_DB.exists() or TRACKER_DB.stat().st_size == 0:
        pytest.skip("no personal book (personal-mode only)")
    sha = hashlib.sha256(TRACKER_DB.read_bytes()).hexdigest()
    copy = tmp_path / "tracker.db"
    shutil.copyfile(TRACKER_DB, copy)
    copy.chmod(0o644)
    assert runner.run(copy) == 0, capsys.readouterr().out
    held = {k: t for k, t in _prose(copy).items() if k[0] == "securities"}
    assert not [(k, old) for k, text in held.items() for old in OLD if old in text]
    once = copy.read_bytes()
    assert runner.run(copy) == 0
    assert copy.read_bytes() == once
    assert hashlib.sha256(TRACKER_DB.read_bytes()).hexdigest() == sha
