"""Check a quarter's dividends before it is locked: none missing, and none unlike the year
before's that nobody has confirmed.

The provider can leave a dividend out of an answer that is otherwise complete, or give a
wrong amount, and nothing in the answer says so (src.dividend_gaps). On January 1, 2027 it
lacked eight funds' December 2026 dividends and had two more wrong. From Q4 2026 on no lock
is taken while such a question is open for a fund the report's figures read
(cache._open_dividends), and tools/advance_demo_prices.py writes nothing while one is open
for any fund the demo prices. This lists the questions open in a book as it stands.

Each line it prints is a question for the fund company's own distribution table. Enter the
answer in data/filed_dividends.json with its source: the amount a share, 0 where the table
shows none or a zero, and the provider's amount as instead_of where it was wrong.

Demo mode reads data/demo.db, read-only, and checks every fund it prices. Personal mode
first brings the book to what is filed and asks the provider again, then checks the funds
the report's figures read. Exits 1 unless no question is open.

Usage:  python tools/check_dividends.py 2026Q4
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_DB = ROOT / "data" / "demo.db"
sys.path.insert(0, str(ROOT))


def main(argv: "list[str]") -> int:
    from src import config
    from src.cache import (_parse_quarter_end, _quarter_first_day, _report_tickers,
                           last_session_on_or_before)
    from src.db import get_connection
    from src.dividend_gaps import MISSING, bring, questions, reask
    end = _parse_quarter_end(argv[1]) if len(argv) == 2 else None
    if end is None:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    start = _quarter_first_day(end)
    if config.IS_DEMO:
        print(f"Demo mode, {DEMO_DB.name}: every fund it prices, {start} to {end}.")
        funds = None
        con = sqlite3.connect(f"file:{DEMO_DB.resolve().as_posix()}?mode=ro", uri=True)
    else:
        print(f"Personal mode: the funds the report's figures read, {start} to {end}.")
        with get_connection() as con:
            for f in bring(con):
                print(f"  stored    {f.ticker:<8} {f.ex_date}  {f.amount:g}"
                      + (f", not {f.instead_of:g}" if f.instead_of is not None else ""))
        asked = reask()
        if asked.unchecked:
            print(f"  could not ask again: {asked.unchecked}")
        for ticker, why in asked.failed:
            print(f"  not asked {ticker:<8} {why}")
        funds, con = _report_tickers(start, end), get_connection()
    try:
        ends = {r[0]: r[1] for r in con.execute(
            "SELECT ticker, MAX(price_date) FROM prices GROUP BY ticker")}
        found = questions(con, funds, start, end)
    finally:
        con.close()
    # A payment due past a fund's last close is not asked about, so a book that stops short
    # of the quarter's end would pass for want of questions.
    last = last_session_on_or_before(end).isoformat()
    short = sorted(t for t in (ends if funds is None else funds) if ends.get(t, "") < last)
    if short:
        print(f"  prices end before {last}, so bring them there first: {', '.join(short)}")
    for q in found:
        print(f"  {q.what.upper():<12} {q.words()}"
              + (f" (it paid on {q.before})" if q.what == MISSING else ""))
    if not found and not short:
        print("No dividend is missing, and every unlike one is confirmed.")
    return 1 if found or short else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
