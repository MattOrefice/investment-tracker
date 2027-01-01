"""A dividend the provider left out or got wrong is found, filed by hand, and never locked.

On January 1, 2027 the provider held no December 2026 dividend for eight funds the demo
prices, and the wrong amount for two more. Its answers looked complete, so the returns were
wrong and a Q4 2026 lock would have frozen them (src.dividend_gaps). Pinned here:
  * the check: what it asks about, and what answers it;
  * bring(): the two changes it makes to a book, and no other;
  * a fetched answer is stored as filed, so no read sees it uncorrected;
  * the re-ask after a refresh stores a late dividend and changes no stored row;
  * the lock, and the page's quarter, wait while a question is open;
  * the filed file itself, and the committed demo book held to it;
  * tools/check_dividends.py, which the quarterly close-out runs.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

import src.db as db
import src.dividend_gaps as gaps
import src.prices as prices
from src.dividend_gaps import MISSING, NOT_AS_FILED, TWICE, UNUSUAL, Filed
from tests.conftest import FROZEN_BOOK
from tests.test_cap_reads_the_held_rule import (  # noqa: F401  (unlocked_q2 is a fixture)
    INCEPTION, _locked, unlocked_q2)
from tests.test_refresh_asks_again import DAY_1, _page_reads, demo, personal  # noqa: F401
from tests.test_refresh_asks_again import provider as quiet_provider  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent
DEMO_DB = ROOT / "data" / "demo.db"
Q4 = (date(2026, 10, 1), date(2026, 12, 31))


def _filed(ticker, day, amount, instead_of=None):
    return Filed(ticker, date.fromisoformat(day), amount, "the fund's table", instead_of)


def _book(paid: "dict[str, float]", *, first="2025-01-02", last="2026-12-31", close=100.0,
          splits=()):
    """A book of one fund, F, in memory: a close of ``close`` on every weekday from ``first``
    to ``last``, and ``paid`` as {ex-date: dollars a share}."""
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE prices (ticker TEXT, price_date TEXT, close REAL, adj_close REAL,
                             PRIMARY KEY (ticker, price_date));
        CREATE TABLE dividends (ticker TEXT, ex_date TEXT, amount REAL,
                                PRIMARY KEY (ticker, ex_date));
        CREATE TABLE splits (ticker TEXT, ex_date TEXT, ratio REAL);""")
    day, stop = date.fromisoformat(first), date.fromisoformat(last)
    while day <= stop:
        if day.weekday() < 5:
            con.execute("INSERT INTO prices VALUES ('F', ?, ?, NULL)", (day.isoformat(), close))
        day += timedelta(days=1)
    con.executemany("INSERT INTO dividends VALUES ('F', ?, ?)", paid.items())
    con.executemany("INSERT INTO splits VALUES ('F', ?, ?)", splits)
    return con


def _asked(con, *known, window=Q4) -> "list[tuple[str, str]]":
    return [(q.what, q.day.isoformat()) for q in gaps.questions(con, None, *window, list(known))]


def _paid(con) -> "dict[str, float]":
    return dict(con.execute("SELECT ex_date, amount FROM dividends ORDER BY 1"))


@pytest.fixture
def file(monkeypatch, tmp_path):
    """Files the given entries, and no others, for the test."""
    def put(*entries: Filed) -> None:
        path = tmp_path / "filed_dividends.json"
        path.write_text(json.dumps({"dividends": [
            {"ticker": f.ticker, "ex_date": f.ex_date.isoformat(), "amount": f.amount,
             "source": f.source, "instead_of": f.instead_of} for f in entries]}), encoding="utf-8")
        monkeypatch.setattr(gaps, "FILED_PATH", path)
    put()
    return put


REASK = gaps.reask


@pytest.fixture
def provider(quiet_provider, monkeypatch):  # noqa: F811
    """tests/test_refresh_asks_again.py's stand-in, with the dividend re-ask it turns off."""
    monkeypatch.setattr(gaps, "reask", REASK)
    return quiet_provider


# ── the check ─────────────────────────────────────────────────────────────────

def test_a_payment_with_none_to_match_it_a_year_later_is_missing():
    """VEA's: paid December 19, 2025, and nothing stored for December 2026."""
    assert _asked(_book({"2025-12-19": 1.0})) == [(MISSING, "2026-12-19")]
    assert _asked(_book({"2025-12-19": 1.0, "2026-12-18": 1.1})) == []
    # Within MATCH_DAYS of the anniversary, and not outside it.
    assert _asked(_book({"2025-10-20": 1.0, "2026-11-10": 1.0})) == []
    assert _asked(_book({"2025-10-20": 1.0, "2026-11-11": 1.0})) == [
        (MISSING, "2026-10-20")]


def test_two_december_payments_are_matched_one_for_one():
    """VGIT's: its December 1 payment is within MATCH_DAYS of both of last December's, and
    answers for one of them."""
    last_year = {"2025-12-01": 0.19, "2025-12-18": 0.19}
    assert _asked(_book({**last_year, "2026-12-01": 0.19})) == [(MISSING, "2026-12-18")]
    assert _asked(_book({**last_year, "2026-12-17": 0.20})) == [(MISSING, "2026-12-01")]
    assert _asked(_book({**last_year, "2026-12-01": 0.19, "2026-12-17": 0.20})) == []


def test_nothing_is_missing_where_the_prices_do_not_reach():
    """A payment due after the fund's last close has not been left out of anything yet; one
    due on a Saturday is due by the Friday's close."""
    paid = {"2025-12-18": 1.0, "2025-12-26": 1.0}
    assert _asked(_book(paid, last="2026-12-17")) == []
    assert _asked(_book(paid, last="2026-12-18")) == [(MISSING, "2026-12-18")]
    assert date(2026, 12, 26).weekday() == 5 and date(2026, 12, 25).weekday() == 4
    assert _asked(_book(paid, last="2026-12-24")) == [(MISSING, "2026-12-18"),
                                                      (MISSING, "2026-12-26")]
    filed = _filed("F", "2026-12-18", 1.2)
    assert _asked(_book({}, last="2026-12-17"), filed) == []
    assert _asked(_book({}, last="2026-12-18"), filed) == [(NOT_AS_FILED, "2026-12-18")]


def test_a_filed_zero_answers_and_asks_nothing_the_next_year():
    """TIP's: it paid nothing on October 1, 2026, after deflation."""
    con = _book({"2025-10-01": 0.2}, last="2027-12-31")
    zero = _filed("F", "2026-10-01", 0)
    assert _asked(con) == [(MISSING, "2026-10-01")]
    assert _asked(con, zero) == []
    assert _asked(con, zero, window=(date(2027, 10, 1), date(2027, 12, 31))) == []


def test_a_filed_amount_answers_only_once_the_book_holds_it(file):
    """An entry that only silenced the question would let a lock through without the
    dividend, which is what this design first did."""
    con, entry = _book({"2025-12-19": 1.0}), _filed("F", "2026-12-18", 1.2)
    file(entry)
    assert _asked(con, entry) == [(NOT_AS_FILED, "2026-12-18")], "one question, not two"
    assert gaps.bring(con) == [entry]
    assert _asked(con, entry) == [] and _paid(con)["2026-12-18"] == 1.2


def test_a_payment_unlike_the_one_a_year_earlier_is_a_question_until_filed(file):
    """IDHQ's: 13% of its price by the provider's amount, 8% by the fund company's, and 0.6%
    a year before."""
    con = _book({"2025-12-22": 0.5, "2026-12-21": 7.0})
    assert _asked(con) == [(UNUSUAL, "2026-12-21")]
    assert _asked(con, _filed("F", "2026-12-21", 7.0)) == [], "confirmed"
    right = _filed("F", "2026-12-21", 4.0, instead_of=7.0)
    file(right)
    assert _asked(con, right) == [(NOT_AS_FILED, "2026-12-21")]
    assert gaps.bring(con) == [right] and _asked(con, right) == []
    # One point of the price is the line, from the payment a year before or from nothing.
    assert _asked(_book({"2025-12-22": 0.5, "2026-12-21": 1.49})) == []
    assert _asked(_book({"2025-12-22": 0.5, "2026-12-21": 1.51})) == [(UNUSUAL, "2026-12-21")]
    assert _asked(_book({"2026-12-21": 0.99})) == []
    assert _asked(_book({"2026-12-21": 1.01})) == [(UNUSUAL, "2026-12-21")]


def test_the_same_amount_again_within_days_is_a_question_and_a_zero_removes_it(file):
    """As when a payment filed by hand is posted late under another day."""
    con = _book({"2025-12-18": 0.2, "2026-12-17": 0.2032, "2026-12-18": 0.203},
                last="2027-12-31")
    assert _asked(con) == [(TWICE, "2026-12-18")]
    assert _asked(_book({"2025-12-18": 0.2, "2026-12-17": 0.2, "2026-12-18": 0.3})) == [], (
        "another amount is another payment")
    file(_filed("F", "2026-12-18", 0, instead_of=0.203))
    assert len(gaps.bring(con)) == 1 and _asked(con, *gaps.filed()) == []
    assert _asked(con, *gaps.filed(), window=(date(2027, 10, 1), date(2027, 12, 31))) == [
        (MISSING, "2027-12-17")], "a zero on file is no payment to match a year later"


def test_the_words_name_the_fund_the_day_and_what_is_wrong():
    con = _book({"2025-10-20": 1.0, "2025-12-22": 0.5, "2026-11-16": 0.2, "2026-11-18": 0.2,
                 "2026-12-21": 7.0})
    filed = [_filed("F", "2026-12-03", 1.0)]
    assert [q.words() for q in gaps.questions(con, None, *Q4, filed)] == [
        "F around 2026-10-20, none on file",
        "F on 2026-11-18, the same amount as on 2026-11-16",
        "F on 2026-12-03, not as filed by hand",
        "F on 2026-12-21, unlike a year earlier"]


# ── bring(): two changes, and no other ────────────────────────────────────────

@pytest.mark.parametrize("held, entry, after", [
    # A payment the book lacks.
    ({}, _filed("F", "2026-12-18", 1.2), {"2026-12-18": 1.2}),
    # An amount the provider got wrong, to the provider's own rounding.
    ({"2026-12-18": 5.629}, _filed("F", "2026-12-18", 3.46947, 5.6291), {"2026-12-18": 3.46947}),
    # Anything else the book holds stays: another amount, another day, no wrong amount named.
    ({"2026-12-18": 4.0}, _filed("F", "2026-12-18", 3.46947, 5.629), {"2026-12-18": 4.0}),
    ({"2026-12-16": 1.2}, _filed("F", "2026-12-18", 1.2), {"2026-12-16": 1.2}),
    ({"2026-12-18": 4.0}, _filed("F", "2026-12-18", 3.5), {"2026-12-18": 4.0}),
    # Nothing was paid: no row.
    ({}, _filed("F", "2026-12-18", 0), {}),
], ids=["lacking", "wrong", "another-amount", "another-day", "no-wrong-amount-named", "zero"])
def test_bring_makes_two_changes_and_no_other(file, held, entry, after):
    con = _book(held)
    file(entry)
    assert gaps.bring(con) == ([entry] if after != held else [])
    assert _paid(con) == after
    assert gaps.bring(con) == [], "and nothing the second time"


@pytest.mark.parametrize("first, last", [("2025-01-02", "2026-12-17"),
                                         ("2026-12-18", "2026-12-31")])
def test_bring_waits_for_the_books_prices(file, first, last):
    """A dividend past the last close, or with no close before it, has none to be reinvested
    at."""
    con = _book({}, first=first, last=last)
    file(_filed("F", "2026-12-18", 1.2))
    assert gaps.bring(con) == [] and _paid(con) == {}


def test_an_entry_is_put_on_the_books_scale_after_a_later_split(file):
    con = _book({"2026-12-10": 6.0}, splits=[("2026-12-28", 2.0), ("2026-12-01", 4.0)])
    file(_filed("F", "2026-12-18", 1.2), _filed("F", "2026-12-10", 8.0, instead_of=12.0))
    gaps.bring(con)
    assert _paid(con) == {"2026-12-10": 4.0, "2026-12-18": 0.6}, (
        "halved by the split after them, and not by the one before")


def test_bring_is_asked_for_one_fund_or_for_all(file):
    con = _book({})
    file(_filed("F", "2026-12-18", 1.2))
    assert gaps.bring(con, "G") == [] and _paid(con) == {}
    assert len(gaps.bring(con, "F")) == 1


# ── what is stored: a fetched answer, and a book already on file ──────────────

def _stored(ticker, since="2026-07-15") -> "dict[str, float]":
    with db.get_connection() as conn:
        return {d: a for d, a in conn.execute("SELECT ex_date, amount FROM dividends WHERE "
                                              "ticker = ? AND ex_date >= ?", (ticker, since))}


@pytest.mark.parametrize("book", ["demo", "personal"])
def test_a_fetched_answer_is_stored_as_filed(request, book, provider, file):  # noqa: F811
    """The provider leaves out VEA's dividend and sends every fund 5.0 on August 20, which is
    wrong for VTV alone. Each is stored as filed by the fetch itself, so the page that
    fetched never reads the answer uncorrected. In the demo dividends is a view."""
    request.getfixturevalue(book)
    file(_filed("VEA", "2026-08-10", 1.2198), _filed("VTV", "2026-08-20", 0.5, instead_of=5.0))
    provider.dividends = {"2026-08-20": 5.0}
    for ticker in ("VEA", "VTV", "VOO"):
        prices.fetch_prices(ticker, "2026-07-20", "2026-08-31")
    assert _stored("VEA") == {"2026-08-10": 1.2198, "2026-08-20": 5.0}
    assert _stored("VTV") == {"2026-08-20": 0.5}
    assert _stored("VOO") == {"2026-08-20": 5.0}
    # A later answer that still holds the wrong amount does not bring it back.
    prices.fetch_prices("VTV", "2026-08-01", "2026-09-10")
    assert _stored("VTV") == {"2026-08-20": 0.5}


def test_a_personal_start_brings_a_book_stored_before_the_entry(tmp_path, monkeypatch, file):
    import src.bootstrap as bootstrap
    path = tmp_path / "tracker.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(db, "_migrated_paths", set())
    monkeypatch.setattr(bootstrap, "_bootstrapped", set())
    db.initialize_db()
    with db.get_connection() as conn:
        conn.executemany("INSERT INTO prices (ticker, price_date, close) VALUES ('VEA', ?, 60.0)",
                         [("2026-12-17",), ("2026-12-18",)])
    file(_filed("VEA", "2026-12-18", 1.2198))
    bootstrap.bootstrap_personal_db()
    assert _stored("VEA") == {"2026-12-18": 1.2198}


# ── the re-ask ────────────────────────────────────────────────────────────────

def _drop(path, ticker, day) -> float:
    con = sqlite3.connect(path)
    try:
        with con:
            (amount,), = con.execute("SELECT amount FROM dividends WHERE ticker = ? AND "
                                     "ex_date = ?", (ticker, day)).fetchall()
            con.execute("DELETE FROM dividends WHERE ticker = ? AND ex_date = ?", (ticker, day))
    finally:
        con.close()
    return amount


def _everything(table) -> "dict[tuple[str, str], float]":
    with db.get_connection() as conn:
        return {(r[0], r[1]): r[2] for r in conn.execute(f"SELECT * FROM {table}")}


def test_the_re_ask_stores_a_late_dividend_and_changes_no_stored_row(
        personal, provider, file):  # noqa: F811
    """VTV's June 26 dividend is missing from a book whose prices run past it. The provider
    reports another close for every bar and another amount for VTV's stored March dividend."""
    amount = _drop(personal, "VTV", "2026-06-26")
    today = date(2026, 7, 20)
    closes, paid = _everything("prices"), _everything("dividends")
    found = gaps._missing(today)
    assert ("VTV", date(2026, 6, 30), MISSING, date(2025, 6, 30)) in found

    left = gaps.reask(today)
    assert left.named == left.left == found and left.failed == (), "the provider lacks it too"
    assert ("VTV", "2026-06-09", "2026-07-20") in provider.asked, "the days a match could fall on"
    assert len(provider.asked) == len(found), "one request for each, and none for the rest"

    provider.close, provider.dividends = 555.0, {"2026-06-26": amount}
    got = gaps.reask(today)
    assert "VTV" in {q.ticker for q in got.named} and "VTV" not in {q.ticker for q in got.left}
    after = _everything("dividends")
    assert after[("VTV", "2026-06-26")] == amount
    assert {k: v for k, v in after.items() if k in paid} == paid
    assert _everything("prices") == closes


def test_the_re_ask_never_raises(personal, provider, file, monkeypatch):  # noqa: F811
    _drop(personal, "VTV", "2026-06-26")
    def down(*_a, **_k):
        raise OSError("no network")
    monkeypatch.setattr(prices._SESSION, "get", down)
    got = gaps.reask(date(2026, 7, 20))
    assert ("VTV", "OSError: no network") in got.failed and got.left == got.named != ()
    gaps.FILED_PATH.write_text("{", encoding="utf-8")
    assert gaps.reask(date(2026, 7, 20)).unchecked.startswith("JSONDecodeError")


def test_both_refreshes_ask_again(request, provider, file, monkeypatch):  # noqa: F811
    """Where price_gaps' own re-ask runs: after the demo's daily fetch, and after a personal
    page load whose reads fetched."""
    import src.demo_refresh as refresh
    import src.price_gaps as price_gaps
    ran = []
    monkeypatch.setattr(gaps, "reask", lambda today=None: ran.append(1) or gaps.Asked())
    request.getfixturevalue("demo")
    assert refresh.refresh_if_due(DAY_1).status == "fetched" and ran == [1]
    request.getfixturevalue("personal")
    monkeypatch.setattr(price_gaps, "_SEEN", prices.fetch_count())
    price_gaps.reask_after_refresh()
    assert ran == [1], "a load that fetched nothing asks nothing"
    _page_reads("2026-10-12")
    price_gaps.reask_after_refresh()
    assert ran == [1, 1]


# ── the lock, and the page's quarter ──────────────────────────────────────────

TIP_ZERO = _filed("TIP", "2026-04-01", 0)


@pytest.fixture
def q2(unlocked_q2, monkeypatch, file):  # noqa: F811
    """The frozen book the day after Q2 2026, unlocked, with the rule in force for it and
    TIP's one true zero of the quarter filed."""
    from src import cache
    monkeypatch.setattr(cache, "DIVIDENDS_CHECKED_SINCE", date(2026, 6, 30))
    file(TIP_ZERO)
    return unlocked_q2


def test_a_quarter_is_locked_once_no_question_is_open(q2, file):
    from src.cache import LockCoverageError, capture_quarter_snapshot, quarter_lock_gaps
    file()
    clause = "TIP around 2026-04-01, none on file"
    assert quarter_lock_gaps("2026Q2") == [clause]
    with pytest.raises(LockCoverageError, match="missing or unconfirmed") as err:
        capture_quarter_snapshot("2026Q2")
    assert str(err.value).endswith(f"Nothing was locked. Open: {clause}.")
    assert "2026Q2" not in _locked(q2)
    file(TIP_ZERO)
    assert quarter_lock_gaps("2026Q2") == []
    capture_quarter_snapshot("2026Q2")
    assert "2026Q2" in _locked(q2)


def test_the_page_shows_the_quarter_before_and_says_why(q2, file):
    """VTV's June dividend is missing. Filing it is not enough: the quarter waits until the
    book holds it, and its lock then carries the amount."""
    from src.asof import most_recent_reportable_quarter, quarter_staleness_note
    from src.cache import capture_quarter_snapshot, quarter_lock_gaps
    amount = _drop(q2, "VTV", "2026-06-26")
    note = ("Reporting Q1 2026, not Q2 2026: a dividend Q2 2026 should hold is missing or "
            "unconfirmed, and a Q2 2026 lock would freeze returns on it. Open: {}. Q1 2026 does "
            "not read those dividends, so the figures in this report are complete.")
    assert most_recent_reportable_quarter(INCEPTION)[2] == "Q1 2026"
    assert quarter_staleness_note(INCEPTION) == note.format("VTV around 2026-06-30, none on file")
    file(TIP_ZERO, _filed("VTV", "2026-06-26", amount))
    assert quarter_staleness_note(INCEPTION) == note.format(
        "VTV on 2026-06-26, not as filed by hand")
    with db.get_connection() as conn:
        gaps.bring(conn)
    assert quarter_lock_gaps("2026Q2") == []
    assert most_recent_reportable_quarter(INCEPTION)[2] == "Q2 2026"
    snap, _ = capture_quarter_snapshot("2026Q2")
    before, on = (snap.adj_close["VTV"][date(2026, 6, d)] for d in (25, 26))
    raw = {d: snap.close["VTV"][date(2026, 6, d)] for d in (25, 26)}
    assert on / before == pytest.approx(raw[26] / raw[25] / (1 - amount / raw[25]), rel=1e-9)


def test_an_unpriced_holding_and_an_open_dividend_are_both_named(q2, file):
    from src.asof import quarter_staleness_note
    _drop(q2, "VTV", "2026-06-26")
    con = sqlite3.connect(q2)
    with con:
        con.execute("DELETE FROM prices WHERE ticker = 'VOO' AND price_date = '2026-05-15'")
    con.close()
    note = quarter_staleness_note(INCEPTION)
    assert "2026-05-15 for VOO" in note and "Open: VTV around 2026-06-30, none on file." in note
    assert "Q1 2026 does not read those closes or dividends, so" in note


def test_the_rule_starts_with_q4_2026_and_reads_only_the_reports_funds(
        unlocked_q2, file, monkeypatch):  # noqa: F811
    """Both books' earlier quarters were locked before it. A fund no figure reads does not
    hold a lock back."""
    from src import cache
    from src.cache import quarter_lock_gaps
    assert cache.DIVIDENDS_CHECKED_SINCE == date(2026, 12, 31)
    _drop(unlocked_q2, "VTV", "2026-06-26")
    assert quarter_lock_gaps("2026Q2") == []
    monkeypatch.setattr(cache, "DIVIDENDS_CHECKED_SINCE", date(2026, 6, 30))
    assert [g.split()[0] for g in quarter_lock_gaps("2026Q2")] == ["TIP", "VTV"]
    monkeypatch.setattr(cache, "_report_tickers", lambda start, end: {"VTV"})
    assert [g.split()[0] for g in quarter_lock_gaps("2026Q2")] == ["VTV"]


# ── the filed file ────────────────────────────────────────────────────────────

def test_every_filed_entry_loads_and_names_its_source():
    entries = gaps.filed()
    assert entries, "premise: some are filed"
    for f in entries:
        assert re.search(r"[Rr]ead \d{4}-\d{2}-\d{2}$", f.source), f"{f.ticker} {f.ex_date}"
        assert f.instead_of is None or not gaps._same_amount(f.instead_of, f.amount), (
            f"{f.ticker} {f.ex_date}: the wrong amount is the right one")


@pytest.mark.parametrize("change, said", [
    ({"amount": -1}, "not zero or more"), ({"amount": "x"}, "ValueError"),
    ({"amount": float("nan")}, "not zero or more"), ({"ex_date": "12/18/2026"}, "ValueError"),
    ({"source": " "}, "has no source"), ({"ticker": None, "drop": "amount"}, "KeyError")])
def test_an_entry_that_cannot_be_used_raises(tmp_path, change, said):
    """A slip in a typed figure must not pass as no entry."""
    good = {"ticker": "VEA", "ex_date": "2026-12-18", "amount": 1.2198, "source": "s"}
    bad = {**good, "ex_date": "2026-12-19", **{k: v for k, v in change.items() if k != "drop"}}
    bad.pop(change.get("drop"), None)
    path = tmp_path / "f.json"
    path.write_text(json.dumps({"dividends": [good, bad]}), encoding="utf-8")
    with pytest.raises(ValueError, match=f"entry 2: .*{said}"):
        gaps.filed(path)
    path.write_text(json.dumps({"dividends": [good, good]}), encoding="utf-8")
    with pytest.raises(ValueError, match="filed twice"):
        gaps.filed(path)


@pytest.fixture
def committed(tmp_path):
    """A writable copy of data/demo.db, on its own connection."""
    copy = tmp_path / "demo.db"
    shutil.copyfile(DEMO_DB, copy)
    os.chmod(copy, 0o644)
    con = sqlite3.connect(copy)
    yield con
    con.close()


def test_the_committed_book_holds_every_filed_dividend_its_prices_reach(committed):
    assert gaps.bring(committed) == []


def test_the_committed_book_has_no_open_question_for_a_quarter_locked_under_the_rule(committed):
    from src.cache import DIVIDENDS_CHECKED_SINCE, _parse_quarter_end, _quarter_first_day
    for (quarter,) in committed.execute("SELECT quarter_id FROM quarter_snapshots").fetchall():
        end = _parse_quarter_end(quarter)
        if end >= DIVIDENDS_CHECKED_SINCE:
            assert gaps.questions(committed, None, _quarter_first_day(end), end) == [], quarter


# ── the close-out's tool ──────────────────────────────────────────────────────

@pytest.fixture
def tool(monkeypatch, tmp_path, file):
    spec = importlib.util.spec_from_file_location("check_dividends",
                                                  ROOT / "tools" / "check_dividends.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    book = tmp_path / "book.db"
    shutil.copyfile(FROZEN_BOOK, book)
    os.chmod(book, 0o644)
    con = sqlite3.connect(book)
    with con:                                    # funds the frozen book stopped pricing in June
        con.execute("DELETE FROM prices WHERE ticker IN (SELECT ticker FROM prices "
                    "GROUP BY ticker HAVING MAX(price_date) < '2026-06-30')")
    con.close()
    monkeypatch.setattr(module, "DEMO_DB", book)
    return module


def test_the_tool_exits_0_only_when_nothing_is_open(tool, file, capsys, monkeypatch):
    from src import config
    monkeypatch.setattr(config, "IS_DEMO", True)
    assert tool.main(["check_dividends.py", "2026Q2"]) == 1
    assert "MISSING      TIP around 2026-04-01, none on file (it paid on 2025-04-01)" in (
        capsys.readouterr().out)
    file(TIP_ZERO)
    assert tool.main(["check_dividends.py", "2026Q2"]) == 0
    assert "No dividend is missing" in capsys.readouterr().out
    # A book that stops short of the quarter's end has no questions past its last close.
    assert tool.main(["check_dividends.py", "2026Q3"]) == 1
    said = capsys.readouterr().out
    assert "prices end before 2026-09-30" in said and "No dividend is missing" not in said
    assert tool.main(["check_dividends.py"]) == 2
    assert tool.main(["check_dividends.py", "Q2"]) == 2


def test_the_tool_brings_a_personal_book_to_what_is_filed_and_asks_again(
        tool, q2, file, capsys, monkeypatch):
    from src import config
    monkeypatch.setattr(config, "IS_DEMO", False)
    amount = _drop(q2, "VTV", "2026-06-26")
    assert tool.main(["check_dividends.py", "2026Q2"]) == 1
    said = capsys.readouterr().out
    assert "VTV around 2026-06-30, none on file" in said and "not asked VTV" in said
    file(TIP_ZERO, _filed("VTV", "2026-06-26", amount))
    assert tool.main(["check_dividends.py", "2026Q2"]) == 0
    assert f"stored    VTV      2026-06-26  {amount:g}" in capsys.readouterr().out
