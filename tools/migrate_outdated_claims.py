"""Thirteen claims in the sleeve and fund prose that had gone out of date, that nothing
cited, or that the book itself did not bear out (December 2026).

    VOO, relief     "no competitor has launched under the structure because no relief has
                    been granted". The SEC has granted ETF share-class relief to other fund
                    companies since late 2025: about 100 had asked for it by March 17, 2026,
                    and funds "are now introducing" the classes (Federal Register, May 14,
                    2026, 91 FR 27475, read December 24, 2026).
    VOO, tax        "the best tax efficiency of any large-cap passive fund": a ranking with
                    no source.
    VOO, SPY        SPY's cash drag was said to come with "incremental tax events", which a
                    trust holding its dividends in cash does not cause.
    SCHP, age       "at 27": an age, true for one year of the book's life.
    US Large Quality  "the only factor that has strengthened since academic publication".
    US Large Value  "at its deepest valuation gap since 2000". The Macro page's own series
                    (Ken French's BE/ME breakpoints) had 2021 wider than 2026.
    US Small Cap    "valuation discounts to large caps at multi-decade lows", beside a Macro
                    page that says no clean series measures the size discount.
    TIPS, reader    "sized for a young investor's actual risk. At 27": the thesis still gave
                    the age the sleeve's own rationale had dropped.
    TIPS, share     "heavier than typical institutional allocations (usually 20-30%)": a
                    range with no source.
    Cash, age       "At 27 with a 30+ year horizon".
    Emerging Markets  "the monthly history is too short to regress against this portfolio's
                    inception". The demo's history is five years since December 25, 2026
                    (src/simulated_history.py). What keeps the sleeve out of the regressions
                    is that Ken French's emerging-market factors are monthly.
    AVUV, title     "the highest-conviction factor pick" in the portfolio, or in the US book.
                    The Trade Log gives it three stars, as it gives the other US factor
                    funds, and AVDV's text claimed the same title.
    AVDV, title     "its highest-conviction one". Four stars are the most any fund has, and
                    VOO, VEA, IDHQ and AVIV have them too.

THE CELLS. Every prose column the seeds write: securities.holding_rationale,
asset_classes.rationale, and a thesis's macro_view, vehicle_rationale and view_summary,
which repeat them. Each swap replaces its sentence wherever a cell carries it, and nothing
else in the cell. VOO's and SCHP's holding_rationale are in every book, so each must hold
the old sentence or the new one; any other cell with neither is that book's own prose and
is left alone.

THE #283 SHAPE. A targeted substring swap; every UPDATE must match exactly one row, or the
run rolls back with nothing written; idempotent. The book is named on the command line and
never defaulted:

    python tools/migrate_outdated_claims.py data/demo.db

The personal book takes it as step 7 of tools/sync_personal_prose.py.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from typing import NamedTuple


class Swap(NamedTuple):
    name: str
    old: tuple[str, ...]          # every spelling a seed has given the sentence
    new: str
    required: "str | None" = None  # the ticker whose holding_rationale must hold one of them


_RELIEF_HEAD = ("the SEC grants ETF share-class relief to competing issuers and a materially "
                "cheaper or more tax-efficient S&P 500 vehicle results. Vanguard's patent "
                "expired in May 2023, but no competitor has launched under the structure "
                "because no relief has been granted")
_RELIEF_TAIL = ("he edge is intact until that changes, and it is a regulatory question rather "
                "than a permanent moat.")

SWAPS: tuple[Swap, ...] = (
    Swap("VOO relief",
         (f"{_RELIEF_HEAD}. T{_RELIEF_TAIL}", f"{_RELIEF_HEAD} — t{_RELIEF_TAIL}"),
         "a competing S&P 500 fund proved materially cheaper or more tax-efficient. Vanguard's "
         "edge was offering an ETF as a share class of a larger fund. Its patent on that "
         "structure expired in 2023, and since late 2025 the SEC has granted other fund "
         "companies the same relief: about 100 had asked for it by March 17, 2026 (Federal "
         "Register, May 14, 2026, 91 FR 27475). The structure is no longer Vanguard's alone.",
         required="VOO"),
    Swap("VOO tax",
         (" with the best tax efficiency of any large-cap passive fund.",),
         " and is highly tax-efficient.", required="VOO"),
    Swap("VOO SPY",
         ("creating cash drag and incremental tax events that accumulate over decades.",),
         "creating a small cash drag that adds up over decades.", required="VOO"),
    Swap("SCHP age",
         ("inflation thesis: at 27, the risk being hedged",),
         "inflation thesis: the risk being hedged", required="SCHP"),
    Swap("US Large Quality",
         ("is the only factor that has strengthened since academic publication.",),
         "is a factor whose premium has held up since academic publication."),
    Swap("US Large Value",
         ("The Russell 1000 Value versus Growth spread is at its deepest valuation gap since "
          "2000.",),
         "Value stocks have been cheap against growth stocks in recent years by the standards "
         "of a century of data; the Macro page's value-spread panel has the current reading."),
    Swap("US Small Cap",
         (", especially with valuation discounts to large caps at multi-decade lows, without "
          "anchoring",),
         ", without anchoring"),
    Swap("TIPS reader",
         ("sized for a young investor's actual risk. At 27, the biggest fixed-income risk",),
         "sized for a long-horizon investor's actual risk. Over a multi-decade horizon, the "
         "biggest fixed-income risk"),
    Swap("TIPS share",
         ("of the fixed-income sleeve, heavier than typical institutional allocations (usually "
          "20-30%), because the horizon",),
         "of the fixed-income sleeve, a heavy share, because the horizon"),
    Swap("Cash age",
         ("At 27 with a 30+ year horizon, holding meaningful cash",),
         "With a 30+ year horizon, holding meaningful cash"),
    Swap("Emerging Markets",
         ("No equivalent daily series exists for emerging markets, and the monthly history is "
          "too short to regress against this portfolio's inception. A tilt here could be "
          "asserted but not shown: with no factor series to price it,",),
         "No equivalent daily series exists for emerging markets, where his factors are "
         "monthly, and every regression on this site is daily. A tilt here could be asserted "
         "but not shown: with no daily factor series to price it,"),
    Swap("AVUV title",
         ("AVUV is the highest-conviction factor pick in the portfolio.",
          "AVUV is the highest-conviction factor pick in the US book."),
         "AVUV is the US book's small-cap value pick."),
    Swap("AVDV title",
         ("costliest positions and its highest-conviction one;",
          "costliest positions, and its highest-conviction one —"),
         "costliest positions and its highest-conviction ones;"),
)

# (table, key column, prose columns)
CELLS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("securities", "ticker", ("holding_rationale",)),
    ("asset_classes", "asset_class_id", ("rationale",)),
    ("theses", "thesis_id", ("macro_view", "vehicle_rationale", "view_summary")),
)


class MigrationRefused(Exception):
    """A book this tool cannot reason about; nothing was written."""


def swapped(text: str) -> str:
    """``text`` with every outdated sentence it carries replaced."""
    for s in SWAPS:
        for old in s.old:
            text = text.replace(old, s.new)
    return text


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def migrate(db_path: Path) -> dict[str, str]:
    """Rewrite the cells in ``db_path``. Returns {"table.column key": "updated"} for each
    cell written. Raises MigrationRefused, with nothing written, when VOO's or SCHP's
    rationale holds neither the old sentence nor the new one, or when an UPDATE does not
    match exactly one row."""
    db_path = Path(db_path)
    if not db_path.is_file():
        raise MigrationRefused(f"{db_path} is not a file")
    conn = sqlite3.connect(db_path)
    try:
        for s in SWAPS:
            if s.required is None:
                continue
            row = conn.execute("SELECT holding_rationale FROM securities WHERE ticker = ?",
                               (s.required,)).fetchone()
            text = (row[0] if row else None) or ""
            if s.new not in text and not any(old in text for old in s.old):
                raise MigrationRefused(
                    f"securities.holding_rationale for {s.required} holds neither the old nor "
                    f"the new {s.name!r} sentence; inspect it first")
        outcomes: dict[str, str] = {}
        for table, key_col, columns in CELLS:
            held = _columns(conn, table)
            if key_col not in held:
                continue
            for column in columns:
                if column not in held:
                    continue
                for key, text in conn.execute(
                        f'SELECT "{key_col}", "{column}" FROM "{table}"').fetchall():
                    if text is None or swapped(text) == text:
                        continue
                    cur = conn.execute(
                        f'UPDATE "{table}" SET "{column}" = ? WHERE "{key_col}" = ?',
                        (swapped(text), key))
                    if cur.rowcount != 1:
                        raise MigrationRefused(
                            f"UPDATE of {table}.{column} for {key} matched {cur.rowcount} rows, "
                            "expected exactly 1; rolled back")
                    outcomes[f"{table}.{column} {key}"] = "updated"
        conn.commit()
        return outcomes
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def main(argv: "list[str] | None" = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python tools/migrate_outdated_claims.py <db>")
        return 2
    try:
        outcomes = migrate(Path(args[0]))
    except MigrationRefused as e:
        print(f"ABORT, nothing written: {e}")
        return 1
    for name, outcome in outcomes.items():
        print(f"{name}: {outcome}")
    if not outcomes:
        print("already-applied: nothing to write")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
