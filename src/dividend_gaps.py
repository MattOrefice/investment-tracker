"""Dividends the provider left out or got wrong: the check, the ones filed by hand, and the
re-ask.

THE HOLE. An answer can hold every close of a window and leave out a dividend paid in it, or
give a wrong amount, and nothing in it says so. On January 1, 2027 the provider held no
dividend for eight funds the demo prices that had each paid one between December 16 and 21,
2026 (VEA, VGIT, AVUV, AVIV, AVDV, TIP, DBC and UUP), and the wrong amount for two more
(IDHQ and EFV). VEA's last month read 1.8 points too low and IDHQ's 5 points too high, and a
Q4 2026 lock would have frozen both. It was found by comparing a book with its broker's own
activity list.

THE CHECK (questions). A fund's payments are matched with its own a year earlier, MATCH_DAYS
either side of the anniversary and one for one, because a bond fund pays twice in December:
as many as can be are matched, then the nearest. It asks about:
  * MISSING: a payment a year earlier with none to match it now, where the book's closes
    reach. It can also be one the fund did not pay: a TIPS fund skips a month after
    deflation, and a special distribution is not repeated;
  * UNUSUAL: a payment whose share of the fund's price is more than UNUSUAL_SHARE from its
    match's, or from nothing when it has no match. It can also be right: a fund pays a large
    gain once. Over the five years to 2026 this named 18 of the demo's payments;
  * TWICE: the same amount again within SAME_DAYS, as when a payment filed by hand is posted
    late under another day;
  * NOT_AS_FILED: a payment filed by hand that the book lacks or holds with another amount.
Only the fund company's own table answers the first two.

FILED BY HAND. data/filed_dividends.json holds the answers, each with its source: the amount
a share as it was paid, or 0 where the fund paid nothing. bring() is the one thing that
changes a book by it, and it makes two changes only. A payment the book lacks is stored, once
its prices reach the ex-date. An amount the provider got wrong is replaced, when the book
holds exactly what the entry says it held (``instead_of``). It runs in the transaction that
stores a provider's answer (prices.fetch_prices), so no read sees one uncorrected, and at a
personal start (bootstrap), for an entry filed after its closes were stored. The committed
demo book is held to every entry by tests/test_dividend_gaps.py.

THE RE-ASK (reask). The provider can also post a dividend late, and every later fetch starts
after the ticker's newest stored close (the same hole #501 found for closes). So after a
refresh it is asked again for each payment missing in the last LOOK_BACK_DAYS, where
price_gaps' own re-ask runs.

THE LOCK. From Q4 2026 on, no quarter is locked while a question is open for a fund the
report's figures read (cache._open_dividends). tools/check_dividends.py runs the check by
hand, which the quarterly close-out does.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Iterable, Iterator, NamedTuple, Optional

FILED_PATH = Path(__file__).resolve().parent.parent / "data" / "filed_dividends.json"

# How far from last year's date this year's payment may fall. The widest move by a fund
# this book holds is 15 days (Avantis, June and September 2026), and a monthly payer's
# payments are a month apart.
MATCH_DAYS = 21
# How far a payment's share of the fund's price may be from its match's.
UNUSUAL_SHARE = 0.01
# A filed payment and a stored one this close are the same payment.
SAME_DAYS = 5
# How far a stored amount may be from a filed one: the provider rounds to three places.
SAME_AMOUNT = 0.005
# How far back a refresh asks again: the quarter a lock could still be waiting for.
LOOK_BACK_DAYS = 120

MISSING = "missing"
UNUSUAL = "unusual"
TWICE = "twice"
NOT_AS_FILED = "not as filed"
_WORDS = {
    MISSING: "{0.ticker} around {0.day}, none on file",
    UNUSUAL: "{0.ticker} on {0.day}, unlike a year earlier",
    TWICE: "{0.ticker} on {0.day}, the same amount as on {0.before}",
    NOT_AS_FILED: "{0.ticker} on {0.day}, not as filed by hand",
}


class Filed(NamedTuple):
    """One entry of data/filed_dividends.json."""

    ticker: str
    ex_date: date
    amount: float                        # dollars a share as paid; 0 when nothing was
    source: str
    instead_of: Optional[float] = None   # the provider's amount, where it was wrong


class Question(NamedTuple):
    """A payment the book cannot answer for by itself."""

    ticker: str
    day: date               # when it was due (MISSING), or its ex-date
    what: str               # MISSING, UNUSUAL, TWICE or NOT_AS_FILED
    before: Optional[date]  # the payment it was compared with, or None

    def words(self) -> str:
        return _WORDS[self.what].format(self)


def filed(path: "Path | None" = None) -> "list[Filed]":
    """Every filed entry. Raises ValueError on one that cannot be used: a filed figure is
    typed by hand, and a slip in one must not pass as no entry at all."""
    raw = json.loads((path or FILED_PATH).read_text(encoding="utf-8"))
    out, seen = [], set()
    for n, e in enumerate(raw["dividends"], 1):
        where = f"data/filed_dividends.json, entry {n}"
        try:
            wrong = e.get("instead_of")
            f = Filed(str(e["ticker"]), date.fromisoformat(e["ex_date"]), float(e["amount"]),
                      str(e["source"]).strip(), None if wrong is None else float(wrong))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{where}: {type(exc).__name__}: {exc}") from exc
        if not 0 <= f.amount < float("inf"):
            raise ValueError(f"{where}: {f.ticker}'s amount is {f.amount}, not zero or more")
        if not f.source:
            raise ValueError(f"{where}: {f.ticker} has no source")
        if (f.ticker, f.ex_date) in seen:
            raise ValueError(f"{where}: {f.ticker} {f.ex_date} is filed twice")
        seen.add((f.ticker, f.ex_date))
        out.append(f)
    return out


def _anniversary(day: date) -> date:
    try:
        return day.replace(year=day.year + 1)
    except ValueError:                                           # February 29
        return day.replace(year=day.year + 1, day=28)


def _same_amount(a: float, b: float) -> bool:
    return abs(a - b) <= SAME_AMOUNT * max(abs(a), abs(b))


def _same_day(a: date, b: date) -> bool:
    return abs((a - b).days) <= SAME_DAYS


def _match(due: "list[date]", paid: "list[date]") -> "dict[int, int]":
    """{position in ``due``: position in ``paid``}, one for one and in order: as many as can
    be matched within MATCH_DAYS, then with the fewest days between them. Both ascend."""
    best = [[(0, 0, ())] * (len(paid) + 1)]
    for i, want in enumerate(due):
        row = []
        for j in range(len(paid) + 1):
            alone, days, pairs = best[i][j]
            options = [(alone + 1, days, pairs)]                 # nothing matches it
            if j:
                options.append(row[j - 1])                       # this payment is unused
                apart = abs((paid[j - 1] - want).days)
                if apart <= MATCH_DAYS:
                    alone, days, pairs = best[i][j - 1]
                    options.append((alone, days + apart, pairs + ((i, j - 1),)))
            row.append(min(options))
        best.append(row)
    return dict(best[-1][-1][2])


def _rows(conn, sql: str, args=()) -> list:
    """What ``sql`` selects, or [] in a book without its table: it has recorded none."""
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return []


def _on_the_books_scale(conn, f: Filed) -> Filed:
    """An entry is as the fund paid it, and a split after its ex-date put the book's history
    on a new scale (prices._apply_split)."""
    scale = 1.0
    for (ratio,) in _rows(conn, "SELECT ratio FROM splits WHERE ticker = ? AND ex_date > ?",
                          (f.ticker, f.ex_date.isoformat())):
        scale *= float(ratio)
    return f._replace(amount=f.amount / scale,
                      instead_of=None if f.instead_of is None else f.instead_of / scale)


def _reach(conn) -> "Callable[[str, date], bool]":
    """A test of (fund, day): whether the book's closes of the fund begin before the day and
    run through the last session on or before it. Nothing is missing on a day they do not
    reach yet, and a dividend there has no close to be reinvested at."""
    from src.cache import last_session_on_or_before
    spans: "dict[str, tuple]" = {}

    def reaches(ticker: str, day: date) -> bool:
        if ticker not in spans:
            spans[ticker] = (_rows(conn, "SELECT MIN(price_date), MAX(price_date) FROM prices "
                                         "WHERE ticker = ?", (ticker,)) or [(None, None)])[0]
        first, last = spans[ticker]
        return (first is not None and first < day.isoformat()
                and last >= last_session_on_or_before(day).isoformat())
    return reaches


def bring(conn, ticker: "str | None" = None) -> "list[Filed]":
    """Bring the book ``conn`` writes to what is filed for ``ticker``, or for every fund, and
    return the entries that changed it. Two things change it, and nothing else does:
      * it holds no dividend of the fund within SAME_DAYS of the ex-date, and its prices
        reach it: the filed payment is stored;
      * it holds, on the ex-date itself, the amount the entry says the provider got wrong:
        the filed one replaces it.
    INSERT OR REPLACE, because in the demo ``dividends`` is a view whose insert trigger
    replaces (src.db). The caller's transaction commits it."""
    done, near, reaches = [], timedelta(days=SAME_DAYS), _reach(conn)
    for entry in filed():
        if ticker not in (None, entry.ticker) or not reaches(entry.ticker, entry.ex_date):
            continue
        f, day = _on_the_books_scale(conn, entry), entry.ex_date.isoformat()
        held = {row[0]: row[1] for row in _rows(
            conn, "SELECT ex_date, amount FROM dividends WHERE ticker = ? AND ex_date "
                  "BETWEEN ? AND ?", (f.ticker, (f.ex_date - near).isoformat(),
                                      (f.ex_date + near).isoformat()))}
        wrong = f.instead_of is not None and day in held and _same_amount(held[day], f.instead_of)
        if wrong or (f.amount and not held):
            conn.execute("INSERT OR REPLACE INTO dividends (ticker, ex_date, amount) "
                         "VALUES (?, ?, ?)", (f.ticker, day, f.amount))
            done.append(f)
    return done


def _paid(conn, since: date, until: date) -> "dict[str, dict[date, tuple[float, float | None]]]":
    """{ticker: {ex-date: (amount, its share of the last close before it)}} as stored."""
    out: "dict[str, dict[date, tuple[float, float | None]]]" = {}
    for ticker, day, amount, close in _rows(conn, """
            SELECT d.ticker, d.ex_date, d.amount,
                   (SELECT p.close FROM prices p
                     WHERE p.ticker = d.ticker AND p.price_date < d.ex_date
                     ORDER BY p.price_date DESC LIMIT 1)
              FROM dividends d WHERE d.amount > 0 AND d.ex_date BETWEEN ? AND ?""",
                                            (since.isoformat(), until.isoformat())):
        out.setdefault(ticker, {})[date.fromisoformat(day)] = (
            float(amount), float(amount) / close if close else None)
    return out


def _about(ticker: str, stored: "dict[date, tuple[float, float | None]]",
           answers: "list[Filed]", reaches: "Callable[[str, date], bool]",
           start: date, end: date) -> "Iterator[Question]":
    """The questions open about one fund in [start, end]: what it has ``stored``, and what is
    filed for it (``answers``)."""
    # A filed payment the book lacks is one question, and counts as paid in the match, so
    # it is not asked about a second time as missing.
    lacking = [f for f in answers if not any(_same_day(f.ex_date, d) for d in stored)]
    for f in lacking:
        if f.amount and start <= f.ex_date <= end and reaches(ticker, f.ex_date):
            yield Question(ticker, f.ex_date, NOT_AS_FILED, None)
    # A date on which a fund paid nothing answers this year's question and asks none of the
    # next year's.
    pad = timedelta(days=MATCH_DAYS)
    days = sorted(set(stored) | {f.ex_date for f in lacking})
    nothing = {f.ex_date for f in lacking if not f.amount}
    last = [d for d in days if d not in nothing and start - pad <= _anniversary(d) <= end + pad]
    here = [d for d in days if start - 2 * pad <= d <= end + 2 * pad]
    match = _match([_anniversary(d) for d in last], here)
    for i, before in enumerate(last):
        due = _anniversary(before)
        if i not in match and start <= due <= end and reaches(ticker, due):
            yield Question(ticker, due, MISSING, before)
    a_year_before = {here[j]: last[i] for i, j in match.items()}
    by_hand = {f.ex_date: f for f in answers}
    for day in (d for d in here if d in stored and start <= d <= end):
        amount, share = stored[day]
        again = next((d for d in here if d in stored and d < day and _same_day(d, day)
                      and _same_amount(stored[d][0], amount)), None)
        before = a_year_before.get(day)
        was = stored.get(before, (0.0, None))[1] if before else 0.0
        if again is not None:
            yield Question(ticker, day, TWICE, again)
        elif day in by_hand:
            if not _same_amount(amount, by_hand[day].amount):
                yield Question(ticker, day, NOT_AS_FILED, None)
        elif share is not None and was is not None and abs(share - was) > UNUSUAL_SHARE:
            yield Question(ticker, day, UNUSUAL, before)


def questions(conn, tickers: "Iterable[str] | None", start: date, end: date,
              known: "list[Filed] | None" = None) -> "list[Question]":
    """Every question open in [start, end] in the book ``conn`` reads, for ``tickers`` or for
    every fund with a stored or filed dividend. ``known`` is the filed entries, the file's by
    default. Reads only."""
    pad = timedelta(days=MATCH_DAYS)
    paid, reaches = _paid(conn, start - timedelta(days=366) - pad, end + 2 * pad), _reach(conn)
    answers: "dict[str, list[Filed]]" = {}
    for f in filed() if known is None else known:
        answers.setdefault(f.ticker, []).append(_on_the_books_scale(conn, f))
    return sorted((q for t in (set(paid) | set(answers) if tickers is None else set(tickers))
                   for q in _about(t, paid.get(t, {}), answers.get(t, []), reaches, start, end)),
                  key=lambda q: (q.ticker, q.day, q.what))


class Asked(NamedTuple):
    """One re-ask, and what came of it."""

    named: tuple = ()                    # Question: the payments missing before it
    left: tuple = ()                     # Question: those the provider still lacks
    failed: tuple = ()                   # (ticker, reason) for each request that raised
    unchecked: Optional[str] = None      # why the check could not run, or None


def _missing(today: date) -> "tuple[Question, ...]":
    from src.db import get_connection
    with get_connection() as conn:
        found = questions(conn, None, today - timedelta(days=LOOK_BACK_DAYS), today)
    return tuple(q for q in found if q.what == MISSING)


def reask(today: "date | None" = None) -> Asked:
    """Ask the provider again for every missing payment, one request each, for the days its
    match could fall on. It stores a dividend only where the book holds none, and no close.
    Never raises."""
    from src import prices
    from src.asof import today_et
    today = today or today_et()
    try:
        named = _missing(today)
    except Exception as exc:                                     # noqa: BLE001
        return Asked(unchecked=f"{type(exc).__name__}: {exc}"[:160])
    pad, failed = timedelta(days=MATCH_DAYS), []
    for q in named:
        try:
            prices.fetch_prices(q.ticker, (q.day - pad).isoformat(),
                                min(q.day + pad, today).isoformat(), only_missing=())
        except Exception as exc:                                 # noqa: BLE001
            failed.append((q.ticker, f"{type(exc).__name__}: {exc}"[:160]))
    return Asked(named, _missing(today) if named else (), tuple(failed))
