"""Thirteen claims in the sleeve and fund prose that had gone out of date, that nothing cited,
or that the book did not bear out (December 2026), held out of the committed books and the
seeds.

The demo's Research page said no fund company but Vanguard had relief to offer ETF share
classes, a year after the SEC began granting it, and gave its reader's age as 27. The SAA
page put the value spread at its widest since 2000, beside a Macro page whose own series
has 2021 wider. The Trade Log called AVUV the highest-conviction factor pick beside its three
stars, and AVDV the highest-conviction position beside four that four other funds have.

tools/migrate_outdated_claims.py took them out of the committed books, sentence by sentence.
It was removed when tools/sync_personal_prose.py came to give the personal book the seed's
texts whole (December 2026). OLD below is every spelling of the thirteen that a seed gave.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOOKS = {"demo.db": ROOT / "data" / "demo.db",
         "frozen book": ROOT / "tests" / "fixtures" / "frozen_book.db"}

_RELIEF_HEAD = ("the SEC grants ETF share-class relief to competing issuers and a materially "
                "cheaper or more tax-efficient S&P 500 vehicle results. Vanguard's patent "
                "expired in May 2023, but no competitor has launched under the structure "
                "because no relief has been granted")
_RELIEF_TAIL = ("he edge is intact until that changes, and it is a regulatory question rather "
                "than a permanent moat.")
OLD = (
    f"{_RELIEF_HEAD}. T{_RELIEF_TAIL}", f"{_RELIEF_HEAD} — t{_RELIEF_TAIL}",
    " with the best tax efficiency of any large-cap passive fund.",
    "creating cash drag and incremental tax events that accumulate over decades.",
    "inflation thesis: at 27, the risk being hedged",
    "is the only factor that has strengthened since academic publication.",
    "The Russell 1000 Value versus Growth spread is at its deepest valuation gap since 2000.",
    ", especially with valuation discounts to large caps at multi-decade lows, without "
    "anchoring",
    "sized for a young investor's actual risk. At 27, the biggest fixed-income risk",
    "of the fixed-income sleeve, heavier than typical institutional allocations (usually "
    "20-30%), because the horizon",
    "At 27 with a 30+ year horizon, holding meaningful cash",
    "No equivalent daily series exists for emerging markets, and the monthly history is too "
    "short to regress against this portfolio's inception. A tilt here could be asserted but "
    "not shown: with no factor series to price it,",
    "AVUV is the highest-conviction factor pick in the portfolio.",
    "AVUV is the highest-conviction factor pick in the US book.",
    "costliest positions and its highest-conviction one;",
    "costliest positions, and its highest-conviction one —",
)
# Every prose column the seeds write: (table, key column, prose columns).
CELLS = (
    ("securities", "ticker", ("holding_rationale",)),
    ("asset_classes", "asset_class_id", ("rationale",)),
    ("theses", "thesis_id", ("macro_view", "vehicle_rationale", "view_summary")),
)


def _prose(db: Path) -> "dict[tuple, str]":
    out = {}
    with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as c:
        for table, key, columns in CELLS:
            held = {r[1] for r in c.execute(f'PRAGMA table_info("{table}")')}
            for column in columns:
                if column in held:
                    for k, text in c.execute(f'SELECT "{key}", "{column}" FROM "{table}"'):
                        out[(table, column, k)] = text or ""
    return out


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


@pytest.mark.parametrize("name", list(BOOKS))
def test_a_fund_called_the_highest_conviction_has_the_most_stars_of_any_fund(name) -> None:
    """The Trade Log prints each fund's stars beside its text. Cash is no fund: its five
    stars are for never holding none."""
    with closing(sqlite3.connect(f"file:{BOOKS[name].as_posix()}?mode=ro", uri=True)) as c:
        theses = {i: (title.split(" — ")[-1], stars) for i, title, stars in c.execute(
            "SELECT thesis_id, title, conviction FROM theses WHERE level = 'position'")}
    stars = {ticker: n for ticker, n in theses.values() if ticker != "SPAXX"}
    assert len(stars) >= 13, "premise: every fund has a rated position thesis"
    called = {theses[key][0] if table == "theses" else key
              for (table, _column, key), text in _prose(BOOKS[name]).items()
              if "highest-conviction" in text}
    assert called == {"AVDV"}
    assert stars["AVDV"] == max(stars.values())
    assert sorted(t for t, n in stars.items() if n == max(stars.values())) == [
        "AVDV", "AVIV", "IDHQ", "VEA", "VOO"], "so the text says 'ones'"


def test_the_seeds_and_the_sweeps_carry_no_outdated_claim() -> None:
    from src.seed_saa import SUB_CLASSES
    from src.seed_securities import HOLDINGS

    rows = [r.get("holding_rationale") or "" for r in HOLDINGS]
    rows += [r.get("rationale") or "" for r in SUB_CLASSES]
    assert not [old for text in rows for old in OLD if old in text]
    sweep = (ROOT / "tools" / "migrate_operations_copy.py").read_text(encoding="utf-8")
    assert not [old for old in OLD if old in sweep], "a re-run would bring the old text back"
