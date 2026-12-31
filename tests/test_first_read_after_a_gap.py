"""The first read after the stored closes fall behind gives the figures every read after it
gives (December 2026).

A price fetch stores the closes it brings, the dividends that went ex among them, and any
split (prices.fetch_prices). Two reads in the value series came before that fetch:
  * the income line read the stored dividends first (get_dividends never fetches, #494), so
    the first read met the fetched closes, each lower by its dividend, without the
    dividends, and only the reads after it counted them. The landing page caches its
    figures for an hour, so it printed a lower return than Performance, read after it;
  * a holding's split was looked up before its prices were loaded, so the read whose fetch
    recorded a split valued the old share counts at the new-scale closes, and only the
    reads after it withheld the position.
Both now load the prices first (holdings._dividends_after_load, holdings._price_and_status).

On copies of the frozen book (closes through July 20, 2026), measured from the ledger as
the personal book is, with today on August 7 and Yahoo stubbed at the HTTP session, so
fetch_prices' own reading of the answer runs. After July 20 the stub holds every close flat
except where a dividend goes ex: VGIT's and SCHP's monthly ones of August 3, each close
from then lower by the amount, as the provider's raw close is. QUAL, the US Large Quality
benchmark, splits 4-for-1 on July 22, as it did in November; the book reads it and does not
hold it.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
import pytest

from tests.conftest import ledger_alone, pin_today, point_at_frozen_book

LAST = "2026-07-20"            # the frozen book's last close
SPLIT_EX = "2026-07-22"
DIVIDEND_EX = "2026-08-03"
TODAY = date(2026, 8, 7)
DIVIDENDS = {"VGIT": 0.19, "SCHP": 0.08}
UTC = timezone.utc


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _ts(day: str, hour: int = 13, minute: int = 30) -> int:
    d = date.fromisoformat(day)
    return int(datetime(d.year, d.month, d.day, hour, minute, tzinfo=UTC).timestamp())


def _rows(path, sql: str, *args) -> list:
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.OperationalError as exc:
        if str(exc) == "no such table: splits":
            return []
        raise
    finally:
        con.close()


def _yahoo(monkeypatch, book, splits: "dict[str, int]") -> None:
    """Stub the chart request for every ticker. Each NYSE session in the window gets a bar
    at 13:30 UTC: the stored close, or after the book's last close the last one held flat,
    less each DIVIDENDS amount from its ex-date on; divided by the ratio for a ticker in
    ``splits`` (ticker -> ratio), as the provider adjusts it. The answer carries each
    dividend and split event the window holds."""
    import src.prices as prices
    from src.demo_refresh import is_session
    stored: "dict[str, dict[str, float]]" = {}
    for ticker, day, close in _rows(book, "SELECT ticker, price_date, close FROM prices"):
        stored.setdefault(ticker, {})[day] = close

    def get(url, params=None, timeout=None):
        ticker = unquote(url.rsplit("/", 1)[-1])
        lo, hi = params["period1"], params["period2"]
        series = stored.get(ticker, {})
        last = series[max(series)] if series else 100.0
        ratio = splits.get(ticker, 1)
        stamps, closes = [], []
        day = datetime.fromtimestamp(lo, tz=UTC).date()
        while _ts(day.isoformat()) <= hi:
            iso = day.isoformat()
            if _ts(iso) >= lo and is_session(day):
                close = series.get(iso) if series and iso <= max(series) else last
                if close is not None:
                    if ticker in DIVIDENDS and iso >= DIVIDEND_EX:
                        close -= DIVIDENDS[ticker]
                    stamps.append(_ts(iso))
                    closes.append(close / ratio)
            day += timedelta(days=1)
        events: dict = {}
        if ticker in DIVIDENDS and lo <= _ts(DIVIDEND_EX) <= hi:
            events["dividends"] = {str(_ts(DIVIDEND_EX)): {
                "amount": DIVIDENDS[ticker] / ratio, "date": _ts(DIVIDEND_EX)}}
        if ticker in splits and lo <= _ts(SPLIT_EX) <= hi:
            events["splits"] = {str(_ts(SPLIT_EX)): {
                "date": _ts(SPLIT_EX), "numerator": ratio, "denominator": 1,
                "splitRatio": f"{ratio}:1"}}
        meta = {"currentTradingPeriod": {"regular": {"start": lo, "end": lo + 1}}}
        return _Resp({"chart": {"result": [{
            "meta": meta, "timestamp": stamps,
            "indicators": {"quote": [{"close": closes}], "adjclose": [{"adjclose": closes}]},
            "events": events}], "error": None}})

    monkeypatch.setattr(prices._SESSION, "get", get)


@pytest.fixture
def behind(tmp_path, monkeypatch):
    """A copy of the frozen book whose closes stop 18 days before today, gap fetches on."""
    import src.prices as prices
    book = point_at_frozen_book(monkeypatch, tmp_path)
    pin_today(monkeypatch, TODAY)
    monkeypatch.setattr(prices, "_GAP_FETCH", True)
    with ledger_alone():
        yield book


def _arrived(book) -> "tuple[list, list]":
    divs = _rows(book, "SELECT ticker, ex_date, amount FROM dividends WHERE ex_date > ? "
                       "ORDER BY ticker", LAST)
    return divs, _rows(book, "SELECT ticker, ex_date, ratio FROM splits")


def test_the_first_read_gives_the_return_every_later_read_gives(behind, monkeypatch):
    from src import headline
    _yahoo(monkeypatch, behind, {"QUAL": 4})
    assert _arrived(behind) == ([], []), "premise: nothing past July 20 is stored yet"

    first = headline.since_inception(TODAY.isoformat())

    # The first read is the one whose price load brought the dividends and the split.
    assert _arrived(behind) == ([("SCHP", DIVIDEND_EX, 0.08), ("VGIT", DIVIDEND_EX, 0.19)],
                                [("QUAL", SPLIT_EX, 4.0)])
    second = headline.since_inception(TODAY.isoformat())
    assert first is not None and first.through == "2026-08-07"
    # The figures, then each line of the chart, then the policy table.
    assert first[:-2] == second[:-2], "the first read after the gap must give the later reads' figures"
    assert list(first.growth) == list(second.growth) and first.growth
    for name, line in first.growth.items():
        pd.testing.assert_series_equal(line, second.growth[name])
    pd.testing.assert_frame_equal(first.policy, second.policy)


def test_the_value_does_not_fall_on_the_ex_date_in_the_first_read(behind, monkeypatch):
    """Every close is flat but the dividend payers', which fall by the dividend, and the
    dividend is income on its ex-date: the value is the same on both sides of it."""
    from src import holdings
    _yahoo(monkeypatch, behind, {"QUAL": 4})
    account = holdings.get_portfolio_account_id()
    since = holdings.get_inception_date(account_id=account)
    values = holdings.portfolio_value_series_with_coverage(
        since, TODAY.isoformat(), account_id=account).series
    assert values["2026-08-03"] == pytest.approx(values["2026-07-31"], abs=0.005)


def test_a_held_fund_whose_split_arrives_with_the_first_read_is_withheld_by_it(behind,
                                                                              monkeypatch):
    """VTV, held since May 2025, splits 2-for-1 on July 22. Its share counts are on the old
    scale, so it is withheld (tests/test_splits.py), and the read that records the split
    withholds it, as every read after it does."""
    from src import holdings
    _yahoo(monkeypatch, behind, {"VTV": 2, "QUAL": 4})
    account = holdings.get_portfolio_account_id()
    assert _arrived(behind)[1] == [], "premise: no split is recorded yet"
    for read in ("first", "second"):
        _frame, status = holdings._price_and_status("VTV", "2026-07-01", TODAY.isoformat(),
                                                    account_id=account)
        assert _arrived(behind)[1] == [("VTV", SPLIT_EX, 2.0)], "the first read recorded it"
        assert (status.resolved, status.reason) == (False, "split_unadjusted"), (
            f"the {read} read valued VTV")


def test_a_held_split_is_withheld_by_the_first_read_of_the_value_series(behind, monkeypatch):
    """The same through the value series every return is computed from, read from a book
    that has loaded nothing. Its first read used to value VTV's old share counts at the
    new-scale closes; the landing page's figures were withheld all the same, because the
    sleeve weights they read next found the split recorded."""
    from src import holdings
    _yahoo(monkeypatch, behind, {"VTV": 2, "QUAL": 4})
    account = holdings.get_portfolio_account_id()
    since = holdings.get_inception_date(account_id=account)
    for read in ("first", "second"):
        coverage = holdings.portfolio_value_series_with_coverage(
            since, TODAY.isoformat(), account_id=account).coverage
        assert "VTV" in coverage.unresolved_tickers(), f"the {read} read valued VTV"
    assert ("VTV", SPLIT_EX, 2.0) in _arrived(behind)[1]


def test_the_attribution_holdings_read_first_are_what_later_reads_give(behind, monkeypatch):
    """Brinson-Fachler's holdings over a window the stored closes start inside and end
    before (holdings.raw_window_holdings). The ledger holds a VGIT buy of July 28 and the
    DRIP lot of August 4 that VGIT's August 3 dividend paid for. The lot is scaled to the
    part of that dividend the start's holdings earned, which needs the August 3 ex-date."""
    from src import holdings
    _yahoo(monkeypatch, behind, {"QUAL": 4})
    con = sqlite3.connect(behind)
    with con:
        con.executemany(
            "INSERT INTO trades (account_id, ticker, trade_date, action, shares, price, fees, "
            "notes, lot_source) VALUES (1, 'VGIT', ?, 'Buy', ?, ?, 0.0, ?, ?)",
            [("2026-07-28", 1.0, 58.80, None, None),
             ("2026-08-04", 0.004, 58.61, "DRIP", "drip")])
    con.close()
    account = holdings.get_portfolio_account_id()
    first = holdings.raw_window_holdings("2026-07-10", TODAY.isoformat(), account_id=account)
    second = holdings.raw_window_holdings("2026-07-10", TODAY.isoformat(), account_id=account)
    assert first == second
