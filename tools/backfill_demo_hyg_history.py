"""Give HYG the history the demo's other funds have: closes and dividends from 2020-01-02.

The Factor Profile and Risk pages read HYG as their credit factor. demo.db held it from
2025-05-01, the ledger's first day, which was as far back as either page looked. Their
regressions now start with the simulated years (src/simulated_history.py), so HYG has to.

The closes come from data/cache/prices_hyg.parquet as it stood at 33a86fb, the file #386
retired: the same provider's daily closes from 2020-01-02 to 2026-05-05, with its adjusted
closes beside them. The adjustment steps on each ex-date by the dividend over the prior
close, so the two columns give the dividends back.

Both are checked against what the book already holds before anything is written: every
close the file and the book share must agree to half a cent, and every dividend in those
months to a thousandth of a dollar. The file's own last day is left out, because it was
read before that session closed. Refuses, and writes nothing, otherwise.

Targets data/demo.db by path; the frozen test book takes its rows from there
(tools/build_frozen_book.py --extend). Offline. Idempotent: a book whose HYG already starts
there is left alone. main() only, so bootstrap never runs it.

Usage:  python tools/backfill_demo_hyg_history.py
"""
from __future__ import annotations

import io
import sqlite3
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DEMO_DB = ROOT / "data" / "demo.db"
SOURCE = "33a86fb:data/cache/prices_hyg.parquet"
TICKER = "HYG"
REFERENCE = "VGIT"        # a fund the bond regression reads beside HYG: history starts with its


def source_history() -> "tuple[pd.Series, pd.Series]":
    """HYG's daily closes, and its dividends by ex-date, from the retired file."""
    blob = subprocess.run(["git", "show", SOURCE], cwd=ROOT, capture_output=True, check=True)
    frame = pd.read_parquet(io.BytesIO(blob.stdout)).iloc[:-1]
    frame.index = [d.date().isoformat() for d in pd.to_datetime(frame.index)]
    ratio = frame["adj_close"] / frame["close"]
    paid = frame["close"].shift(1) * (1 - ratio.shift(1) / ratio)
    return frame["close"], paid[paid > 0.01].round(3)


def disagreement(con: sqlite3.Connection, closes: pd.Series, dividends: pd.Series) -> "str | None":
    """Where the file and the book differ on what both hold, or None."""
    book = dict(con.execute("SELECT price_date, close FROM prices WHERE ticker = ?", (TICKER,)))
    shared = [d for d in closes.index if d in book]
    if not shared:
        return "they share no close to check"
    for d in shared:
        if abs(closes[d] - book[d]) > 0.005:
            return f"the close on {d}: {closes[d]:.4f} in the file, {book[d]:.4f} in the book"
    paid = dict(con.execute("SELECT ex_date, amount FROM dividends WHERE ticker = ? "
                            "AND ex_date BETWEEN ? AND ?", (TICKER, shared[0], shared[-1])))
    ours = {d: a for d, a in dividends.items() if shared[0] <= d <= shared[-1]}
    if set(paid) != set(ours) or any(abs(paid[d] - ours[d]) > 0.001 for d in paid):
        return "the dividends in the months they share"
    return None


def backfill(book: Path) -> "tuple[int, int]":
    """(closes, dividends) added to ``book``."""
    closes, dividends = source_history()
    con = sqlite3.connect(book)
    try:
        first = con.execute("SELECT MIN(price_date) FROM prices WHERE ticker = ?",
                            (TICKER,)).fetchone()[0]
        start = con.execute("SELECT MIN(price_date) FROM prices WHERE ticker = ?",
                            (REFERENCE,)).fetchone()[0]
        if first <= start:
            return 0, 0
        why = disagreement(con, closes, dividends)
        if why:
            raise SystemExit(f"{book.name}: refused, nothing written. The file and the book "
                             f"differ on {why}.")
        new = [(TICKER, d, float(c)) for d, c in closes.items() if start <= d < first]
        sessions = [r[0] for r in con.execute(
            "SELECT price_date FROM prices WHERE ticker = ? AND price_date >= ? "
            "AND price_date < ? ORDER BY price_date", (REFERENCE, start, first))]
        if [d for _t, d, _c in new] != sessions:
            raise SystemExit(f"{book.name}: refused, nothing written. The file does not hold "
                             f"exactly the days {REFERENCE} traded from {start} to {first}.")
        paid = [(TICKER, d, float(a)) for d, a in dividends.items() if start <= d < first]
        with con:
            con.executemany("INSERT INTO prices (ticker, price_date, close, adj_close) "
                            "VALUES (?, ?, ?, NULL)", new)
            con.executemany("INSERT INTO dividends (ticker, ex_date, amount) "
                            "VALUES (?, ?, ?)", paid)
        return len(new), len(paid)
    finally:
        con.close()


def main() -> int:
    closes, dividends = backfill(DEMO_DB)
    print(f"{DEMO_DB.name}: {closes} closes and {dividends} dividends added"
          if closes else f"{DEMO_DB.name}: {TICKER} already starts with {REFERENCE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
