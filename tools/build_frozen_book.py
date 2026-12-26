"""Build tests/fixtures/frozen_book.db, the FROZEN TEST BOOK (#302, test half).

The personal-mode render tests used to copy data/tracker.db, the owner's real book,
and then depended on how stale its price cache was against today's date: 16 of them
went red when the cache fell more than a week behind (#302). They also skipped in CI,
where tracker.db does not exist. This book replaces it for them:

  * PUBLIC ORIGIN ONLY. Built from data/demo.db, the public paper-trade book, NEVER
    from tracker.db. It is committed, so nothing personal may reach it; the builder
    refuses any other source.
  * FROZEN. Built once and committed. A later demo.db refresh does not move it: to
    change it, re-run this builder deliberately and review the diff like any data PR.
  * #304's FORMAT. Raw closes with adj_close NULL, and the dividend record the
    adjustment is computed from on read. Checked, not assumed: the builder refuses a
    source that still stores adj_close.
  * NOTHING DATE-KEYED. macro_cache rows are keyed on the fetch date and would make a
    render depend on the day it runs, so they are dropped, with ONE exception: the
    newest stored 3-month Treasury bill series (DGS3MO). src.risk_free reads the
    newest stored row whatever day it was fetched when FRED is unavailable, as it is
    in every offline render, so that row does not depend on the day either. Without
    it the book's Sharpe and Sortino would have no risk-free rate (audit item 15a).

Trimmed to what the pages read: every ticker's prices and dividends from FROM. The
demo's simulated years start on the first day every fund in the policy has a close
(src/simulated_history.py), and the benchmark looks five days back from there. It was
2024-01-01 until the simulated years came in (December 25, 2026), and the rows since then
were added by ``--extend``: a rebuild copies the whole of demo.db, so it would have moved
the frozen book's trades, locks and last close as well.

Usage:  python tools/build_frozen_book.py            # writes tests/fixtures/frozen_book.db
        python tools/build_frozen_book.py --extend   # adds only the rows from FROM to its first
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "data" / "demo.db"
TARGET = ROOT / "tests" / "fixtures" / "frozen_book.db"
FROM = "2021-09-20"


def build(source: Path = SOURCE, target: Path = TARGET) -> Path:
    if source.resolve() != SOURCE.resolve():
        raise SystemExit(f"refusing to build the frozen book from {source}: only the "
                         "public demo.db may seed a committed fixture")
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    stored = src.execute("SELECT COUNT(adj_close) FROM prices").fetchone()[0]
    src.close()
    if stored:
        raise SystemExit(f"{source} still stores adj_close on {stored} rows: migrate it "
                         "to #304's format first (tools/migrate_unadjusted_prices_304.py)")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.chmod(0o644)
        target.unlink()
    shutil.copyfile(source, target)
    target.chmod(0o644)
    c = sqlite3.connect(target)
    with c:
        c.execute("DELETE FROM prices WHERE price_date < ?", (FROM,))
        c.execute("DELETE FROM dividends WHERE ex_date < ?", (FROM,))
        c.execute("DELETE FROM macro_cache WHERE NOT (series_id = 'DGS3MO' AND fetch_date = "
                  "(SELECT MAX(fetch_date) FROM macro_cache WHERE series_id = 'DGS3MO'))")
    c.execute("VACUUM")
    c.close()
    return target


def extend(source: Path = SOURCE, target: Path = TARGET) -> "tuple[int, int]":
    """Add each ticker's closes and dividends from FROM up to its first close in the frozen
    book, and change nothing else. Refuses, and writes nothing, when the two books differ on
    a close they share: the older rows would then be on another basis. (closes, dividends)
    added."""
    if source.resolve() != SOURCE.resolve():
        raise SystemExit(f"refusing to extend the frozen book from {source}: only the public "
                         "demo.db may seed a committed fixture")
    con = sqlite3.connect(target)
    try:
        con.execute("ATTACH DATABASE ? AS demo", (str(source),))
        differ = con.execute(
            "SELECT p.ticker, p.price_date FROM main.prices p LEFT JOIN demo.prices d "
            "ON d.ticker = p.ticker AND d.price_date = p.price_date "
            "WHERE d.close IS NULL OR ABS(d.close - p.close) > 1e-9 LIMIT 5").fetchall()
        if differ:
            raise SystemExit(f"{target.name}: refused, nothing written. It differs from "
                             f"{source.name} on {differ}")
        first = dict(con.execute("SELECT ticker, MIN(price_date) FROM main.prices GROUP BY ticker"))
        prices, dividends = [], []
        for ticker, day in first.items():
            prices += con.execute("SELECT ticker, price_date, close FROM demo.prices WHERE "
                                  "ticker = ? AND price_date >= ? AND price_date < ?",
                                  (ticker, FROM, day)).fetchall()
            dividends += con.execute("SELECT ticker, ex_date, amount FROM demo.dividends WHERE "
                                     "ticker = ? AND ex_date >= ? AND ex_date < ?",
                                     (ticker, FROM, day)).fetchall()
        with con:
            con.executemany("INSERT INTO main.prices (ticker, price_date, close, adj_close) "
                            "VALUES (?, ?, ?, NULL)", prices)
            con.executemany("INSERT INTO main.dividends (ticker, ex_date, amount) "
                            "VALUES (?, ?, ?)", dividends)
        return len(prices), len(dividends)
    finally:
        con.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--extend"]:
        print(f"{TARGET.name}: %d closes and %d dividends added" % extend())
        sys.exit(0)
    out = build()
    c = sqlite3.connect(f"file:{out.as_posix()}?mode=ro", uri=True)
    print(out, f"{out.stat().st_size:,} bytes;",
          "prices", c.execute("SELECT COUNT(*), MIN(price_date), MAX(price_date) FROM prices").fetchone(),
          "dividends", c.execute("SELECT COUNT(*) FROM dividends").fetchone()[0])
    sys.exit(0)
