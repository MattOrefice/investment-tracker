"""#368 item 3: the demo fetches settled prices daily, at runtime, into the cache.

Every test here stubs the provider (tests.test_runtime_cache._session_get); nothing
reaches the network, and conftest keeps the refresh off everywhere else
(DEMO_DAILY_FETCH=0).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import src.db as db
import src.demo_refresh as refresh
import src.prices as prices
from src.asof import as_of_live_line
from tests.test_runtime_cache import _session_get

_ROOT = Path(__file__).resolve().parent.parent
_DEMO = _ROOT / "data" / "demo.db"
# The snapshot the staged tests copy: the frozen book, whose prices end 2026-07-20 for
# good, so NOW (September 24) is after its frontier whatever the committed demo book
# has since been advanced to (#397).
_SNAPSHOT = _ROOT / "tests" / "fixtures" / "frozen_book.db"
NOW = datetime(2026, 9, 24, 22, 0, tzinfo=timezone.utc)      # after the New York close


def _why(st) -> str:
    """What an assertion on a refresh prints when it fails: the attempt's status, what it
    served, and each fetch that raised, as (ticker, reason). Two CI runs under -n 4
    recorded `failed` on the stubbed provider, and their logs could not say which fetch
    raised or why (#580)."""
    if st is None:
        return "no refresh attempt was recorded"
    return (f"status {st.status!r}, served through {st.served_through}, failed fetches "
            f"{list(st.failed)}, gaps left {list(st.gaps)}")


@pytest.fixture
def demo(tmp_path, monkeypatch):
    """A demo.db copy standing in for the committed file, the runtime cache on, the
    refresh enabled for this test only, and a call counter on the provider."""
    copy = tmp_path / "demo.db"
    shutil.copyfile(_SNAPSHOT, copy)
    os.chmod(copy, 0o644)
    monkeypatch.setattr(db, "DB_PATH", copy)
    monkeypatch.setattr(db, "_migrated_paths", set())
    monkeypatch.setattr(db, "_RUNTIME_CACHE", None)
    monkeypatch.setattr(db, "_SEEDED", {})
    db.use_runtime_cache(tmp_path / "cache.db", committed=copy)
    monkeypatch.setenv("DEMO_DAILY_FETCH", "1")
    monkeypatch.setattr(refresh, "_STATE", None)
    monkeypatch.setattr(prices, "_GAP_FETCH", True)
    prices._reset_trailing_memo()
    calls = []

    def answer(fail=(), no_close=None):
        """``no_close`` {ticker: n}: that ticker's answer holds its last n bars with no
        close in them, as Yahoo's did on the evening of December 30, 2026."""
        def get(url, params=None, timeout=None):
            ticker = url.rstrip("/").split("/")[-1]
            calls.append(ticker)
            if fail == "all" or ticker in fail:
                raise OSError(f"unreachable: {ticker}")
            resp = _session_get(url, params, timeout)
            n = (no_close or {}).get(ticker, 0)
            if n:
                closes = resp.json()["chart"]["result"][0]["indicators"]["quote"][0]["close"]
                closes[-n:] = [None] * n
            return resp
        monkeypatch.setattr(prices._SESSION, "get", get)

    return copy, calls, answer


def test_a_fetch_moves_the_frontier_to_the_latest_settled_close(demo):
    copy, calls, answer = demo
    before = hashlib.sha256(copy.read_bytes()).hexdigest()
    answer()
    st = refresh.refresh_if_due(NOW)
    assert st.status == "fetched" and st.failed == ()
    assert st.served_through == "2026-09-24", (
        "the latest settled close, as the banner reads it: today's, stored after the close")
    assert st.next_attempt_at == datetime(2026, 9, 25, 20, 30, tzinfo=timezone.utc), (
        "after a success: the next New York close plus the publish margin")
    assert len(set(calls)) == len(calls) > 30, "every ticker the demo prices, once"
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == before, "demo.db untouched"


def test_a_failed_fetch_serves_the_snapshot_and_waits_for_its_timer(demo):
    _copy, calls, answer = demo
    answer(fail="all")
    st = refresh.refresh_if_due(NOW)
    assert st.status == "failed" and st.served_through == "2026-07-20"
    assert st.fetched_before is None
    assert st.next_attempt_at == NOW + refresh.RETRY_AFTER
    n = len(calls)
    assert refresh.refresh_if_due(NOW + timedelta(minutes=10)) is st
    assert len(calls) == n, "no attempt before the timer"
    assert refresh.refresh_if_due(NOW + refresh.RETRY_AFTER + timedelta(minutes=1)) is not st
    assert len(calls) > n, "the timer lets the next attempt through"


def test_a_close_not_yet_published_is_asked_for_again_in_half_an_hour(demo):
    """The evening of December 30, 2026: the answer for each of 16 tickers held a December
    30 bar with no close in it. The refresh recorded "fetched", served December 29 and
    set its next attempt for the next day's close. Here a holding's answer holds today's
    bar without its close: the fetch succeeds, serves yesterday, and asks again after
    RETRY_AFTER. The full answer then serves today and goes back to the daily timer."""
    _copy, calls, answer = demo
    assert "VOO" in refresh._frontier_tickers(), "premise: VOO is a holding"
    assert refresh.last_close_due(NOW) == date(2026, 9, 24), "premise: today's close is due"
    answer(no_close={"VOO": 1})
    st = refresh.refresh_if_due(NOW)
    assert st.status == "fetched" and st.failed == (), _why(st)
    assert st.served_through == "2026-09-23", _why(st)
    assert st.next_attempt_at == NOW + refresh.RETRY_AFTER, (
        "the only close missing is the one not yet published: ask again in half an hour")
    n = len(calls)
    assert refresh.refresh_if_due(NOW + timedelta(minutes=10)) is st and len(calls) == n, (
        "nothing fetches before the timer")

    answer()
    st = refresh.refresh_if_due(NOW + refresh.RETRY_AFTER)
    assert len(calls) > n, "the timer lets the next attempt through"
    assert st.status == "fetched" and st.served_through == "2026-09-24", _why(st)
    assert st.next_attempt_at == datetime(2026, 9, 25, 20, 30, tzinfo=timezone.utc), (
        "with today's close served: the next New York close plus the publish margin")


def test_a_holding_two_sessions_behind_keeps_the_daily_schedule(demo):
    """Two closes missing is not a close the provider is late with: a fund that stops
    trading would otherwise set off a fetch every half hour. The banner states the lag
    with the fetch time."""
    _copy, calls, answer = demo
    answer(no_close={"VOO": 2})
    st = refresh.refresh_if_due(NOW)
    assert st.status == "fetched" and st.served_through == "2026-09-22", _why(st)
    assert st.next_attempt_at == datetime(2026, 9, 25, 20, 30, tzinfo=timezone.utc)
    n = len(calls)
    assert refresh.refresh_if_due(NOW + refresh.RETRY_AFTER) is st and len(calls) == n, (
        "no attempt on the half-hour timer")
    assert as_of_live_line(date(2026, 9, 24)) == (
        "Prices through September 22, 2026 (settled closes, fetched September 24, 2026 at "
        "6:00 PM ET), 1 trading day behind.")


_ET = ZoneInfo("America/New_York")


@pytest.mark.parametrize("at, due", [
    (datetime(2026, 12, 30, 16, 29, tzinfo=_ET), date(2026, 12, 29)),  # before the margin
    (datetime(2026, 12, 30, 16, 30, tzinfo=_ET), date(2026, 12, 30)),  # the close plus it
    (datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc), date(2026, 12, 30)),  # 9 PM ET
    (datetime(2026, 12, 31, 9, 30, tzinfo=_ET), date(2026, 12, 30)),   # next morning
    (datetime(2026, 9, 26, 18, 0, tzinfo=_ET), date(2026, 9, 25)),     # Saturday
    (datetime(2026, 9, 28, 9, 0, tzinfo=_ET), date(2026, 9, 25)),      # Monday morning
    (datetime(2026, 11, 26, 18, 0, tzinfo=_ET), date(2026, 11, 25)),   # Thanksgiving
    (datetime(2027, 1, 1, 18, 0, tzinfo=_ET), date(2026, 12, 31)),     # New Year's Day
    (datetime(2027, 1, 4, 9, 0, tzinfo=_ET), date(2026, 12, 31)),      # holiday + weekend
])
def test_last_close_due_is_the_latest_session_whose_close_has_published(at, due):
    assert refresh.last_close_due(at) == due


def test_reads_do_not_fetch_once_the_refresh_runs(demo):
    """The per-render retry the timer exists to prevent: gap fills are off, a dividend
    read never fetches (#494), and a read serves what the cache holds."""
    _copy, calls, answer = demo
    answer(fail="all")
    refresh.refresh_if_due(NOW)
    n = len(calls)
    got = prices.get_prices("VOO", "2026-07-01", "2026-12-31")
    prices.get_dividends("VOO", "2026-07-21", "2026-12-31")
    assert len(calls) == n and max(got.index) == date(2026, 7, 20)


def test_a_non_holding_that_fails_does_not_fail_the_fetch_and_a_holding_does(demo):
    _copy, _calls, answer = demo
    answer(fail=("XLK",))
    st = refresh.refresh_if_due(NOW)
    assert st.status == "fetched" and [t for t, _ in st.failed] == ["XLK"], _why(st)
    refresh._STATE = None
    answer(fail=("VOO",))
    st = refresh.refresh_if_due(NOW + timedelta(days=1))
    assert st.status == "failed" and [t for t, _ in st.failed] == ["VOO"], _why(st)
    assert st.fetched_before == NOW.isoformat(timespec="minutes"), "the earlier success is recorded"


def test_the_refresh_stores_one_fetch_at_a_time(demo, monkeypatch):
    """#580: the refresh fetches on four threads (refresh._WORKERS), and each fetch stored
    its rows through its own connection to the runtime cache, so two stores at once
    meant one waited on the other's write lock. In one of twenty CI runs under -n 4 that
    wait outlasted sqlite3's 5-second busy timeout: "database is locked", a holding's
    fetch failed, and the attempt with it. fetch_prices now stores under one
    process-wide lock (prices._STORE_LOCK): the fetches still run in parallel, and the
    stores take turns.

    Here SQLite's wait is cut to 10 ms and each store is held open 100 ms past its first
    row, so two stores that overlap fail as #580's did."""
    _copy, _calls, answer = demo
    real = db._runtime_overlay_connection
    held = []

    def short_wait_long_store(committed, cache):
        conn = real(committed, cache)
        conn.execute("PRAGMA busy_timeout = 10")
        inserts = []

        def trace(sql):
            if sql.lstrip().upper().startswith("INSERT"):
                inserts.append(sql)
                if len(inserts) == 2:              # the first row's write lock is held
                    held.append(threading.current_thread().name)
                    time.sleep(0.1)

        conn.set_trace_callback(trace)
        return conn

    monkeypatch.setattr(db, "_runtime_overlay_connection", short_wait_long_store)
    answer()
    st = refresh.refresh_if_due(NOW)
    assert st.status == "fetched" and st.failed == (), _why(st)
    assert len(held) > 30 and len(set(held)) > 1, (
        "premise: every ticker's store was held open, on more than one thread", held)


def test_the_refresh_is_off_in_the_suite_and_without_the_cache(monkeypatch):
    monkeypatch.setattr(refresh, "_STATE", None)
    monkeypatch.setenv("DEMO_DAILY_FETCH", "0")
    assert refresh.refresh_if_due(NOW) is None
    monkeypatch.setenv("DEMO_DAILY_FETCH", "1")
    monkeypatch.setattr(db, "_RUNTIME_CACHE", None)
    assert refresh.refresh_if_due(NOW) is None, "never fetch into demo.db itself"


# ── the banner, in each state ─────────────────────────────────────────────────

def _state(status, served, before=None, attempted=NOW):
    return refresh.RefreshState(
        status=status, attempted_at=attempted,
        next_attempt_at=(refresh.next_close_after(attempted) if status == "fetched"
                         else attempted + refresh.RETRY_AFTER),
        served_through=served, fetched_before=before)


@pytest.mark.parametrize("st, frontier, text", [
    (_state("fetched", "2026-09-23"), "2026-09-23",
     "Prices through September 23, 2026 (settled closes, fetched September 24, 2026 at 6:00 PM ET)."),
    (_state("fetched", "2026-09-22"), "2026-09-22",
     "Prices through September 22, 2026 (settled closes, fetched September 24, 2026 at 6:00 PM "
     "ET), 1 trading day behind."),
    (_state("fetched", "2026-09-18"), "2026-09-18",
     "Prices through September 18, 2026 (settled closes, fetched September 24, 2026 at 6:00 PM "
     "ET), 3 trading days behind."),
    (_state("failed", "2026-07-20"), "2026-07-20",
     "Prices through July 20, 2026 (settled closes), 46 trading days behind. The daily price fetch "
     "failed September 24, 2026 at 6:00 PM ET; serving the committed snapshot until it "
     "retries after September 24, 2026 at 6:30 PM ET."),
    (_state("failed", "2026-09-22", before="2026-09-23T21:05+00:00"), "2026-09-22",
     "Prices through September 22, 2026 (settled closes), 1 trading day behind. The daily price "
     "fetch failed September 24, 2026 at 6:00 PM ET; serving prices last fetched "
     "September 23, 2026 at 5:05 PM ET until it retries after September 24, 2026 at 6:30 PM ET."),
    (None, "2026-07-20", "Prices through July 20, 2026 (settled closes), 46 trading days behind."),
])
def test_the_banner_states_the_date_served_its_basis_and_any_failure(monkeypatch, st, frontier, text):
    monkeypatch.setattr(refresh, "_STATE", st)
    assert as_of_live_line(date(2026, 9, 24), frontier=frontier) == text


def test_a_fetch_that_did_not_reach_this_page_still_reads_behind(monkeypatch):
    """"Fetched" drops the lag only for a date the fetch confirmed. A page served an
    older date keeps its honest lag."""
    monkeypatch.setattr(refresh, "_STATE", _state("fetched", "2026-09-23"))
    assert as_of_live_line(date(2026, 9, 24), frontier="2026-09-19") == (
        "Prices through September 19, 2026 (settled closes), 3 trading days behind.")


# ── the landing page, end to end ──────────────────────────────────────────────

def test_the_landing_banner_reports_the_fetched_date_before_it_renders(tmp_path, monkeypatch):
    """app.py in demo mode, fetch answered: the landing banner is read AFTER the
    startup refresh, so it names the fetched date: the newest weekday the stand-in
    provider answers, which is the last one on or before today. (It asserted that
    "July 20" was absent, the snapshot's date until the Q3 2026 advance.)"""
    from tests.conftest import _pin_mode
    _pin_mode(monkeypatch, "demo")
    monkeypatch.setattr(db, "_RUNTIME_CACHE", None)
    monkeypatch.setattr(db, "_migrated_paths", set())
    monkeypatch.setattr(db, "_SEEDED", {})
    monkeypatch.setenv("DEMO_RUNTIME_CACHE", str(tmp_path / "cache.db"))
    monkeypatch.setenv("DEMO_DAILY_FETCH", "1")
    monkeypatch.setattr(refresh, "_STATE", None)
    monkeypatch.setattr(prices, "_GAP_FETCH", True)
    monkeypatch.setattr(prices._SESSION, "get", _session_get)
    before = hashlib.sha256(_DEMO.read_bytes()).hexdigest()

    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(_ROOT / "app.py"), default_timeout=300).run()
    assert not at.exception, at.exception
    banner = next(m.value for m in at.markdown if 'class="endow-recency"' in m.value)
    banner = banner.split('class="endow-recency">')[1].split("</p>")[0]
    from datetime import timedelta
    from src.asof import today_et
    served = today_et()
    while served.weekday() > 4:
        served -= timedelta(days=1)
    assert "fetched" in banner, f"{_why(refresh.state())}; banner: {banner}"
    assert f"{served.strftime('%B')} {served.day}, {served.year}" in banner, (
        f"{_why(refresh.state())}; banner: {banner}")
    assert hashlib.sha256(_DEMO.read_bytes()).hexdigest() == before


# ── the report's live sections say when they are from ─────────────────────────

def test_the_reports_live_sections_state_their_own_as_of(tmp_path, monkeypatch):
    from src import reports
    from tests.conftest import pin_today, point_at_frozen_book, unpin_leftovers
    monkeypatch.setattr(reports, "_render_chart_to_png", lambda *a, **k: None)
    pin_today(monkeypatch)
    try:
        point_at_frozen_book(monkeypatch, tmp_path)
        macro = reports._build_macro_section()
        assert macro["as_of"].startswith("Live, not locked to the report's quarter: "
                                         "each reading is its latest observation")
        assert "CAPE " in macro["as_of"]
        ae = reports._build_asset_eval_section()
        assert ae["as_of"].startswith("Live, not locked to the report's quarter: returns from ")
        # MIGRATED at #523. The frozen book's tickers end on two days, so the line names
        # each series' last date; it gave July 16 alone, the day three joined series shared.
        assert "BTC-USD and GLD through 2026-07-16; " in ae["as_of"], ae["as_of"]
        assert " and VOO through 2026-07-20. " in ae["as_of"], ae["as_of"]
    finally:
        unpin_leftovers()
