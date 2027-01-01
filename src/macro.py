"""FRED macro data fetcher with 24-hour SQLite cache."""
import json
import math
import os
import queue
import sqlite3
import sys
import threading
import time
from datetime import date, datetime, timezone
from typing import NamedTuple, Optional

import pandas as pd

from src.config import FRED_API_KEY as _FRED_KEY
from src.db import get_connection

_FRED_RETRY_DELAYS = (1, 3, 9)  # seconds between retry attempts (exponential backoff)


class FREDFetchError(Exception):
    """Raised when all FRED API retry attempts are exhausted."""
    def __init__(self, series_id: str, cause: Exception):
        self.series_id = series_id
        self.cause = cause
        super().__init__(
            f"FRED series '{series_id}' fetch failed after {len(_FRED_RETRY_DELAYS) + 1} attempts: {cause}"
        )


class FREDRetryWait(Exception):
    """A series whose last fetch failed, asked for again before its retry time.

    Raised by get_series on the demo's fetch timer instead of fetching: nothing was
    requested from FRED. The first failure raises it too, so every panel reports the
    failure the same way, with the time it retries."""
    def __init__(self, series_id: str, failed_at: datetime, retry_at: datetime, reason: str):
        from src.asof import _when
        self.series_id = series_id
        self.failed_at = failed_at
        self.retry_at = retry_at
        self.reason = reason
        super().__init__(
            f"FRED fetch for '{series_id}' failed {_when(failed_at)} ({reason}); "
            f"it retries after {_when(retry_at)}."
        )


# The demo's retry timer, applied to FRED (#368 item 3's rule for prices): after a
# series fails, get_series does not fetch it again until demo_refresh.RETRY_AFTER has
# passed, so a failure is retried on a timer, never on every page render. Per series,
# so one failing series never holds back the others. series_id -> (failed_at, reason).
_FAILED: "dict[str, tuple[datetime, str]]" = {}
_FAILED_LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)

_CACHE_DDL = """
CREATE TABLE IF NOT EXISTS macro_cache (
    series_id  TEXT NOT NULL,
    fetch_date TEXT NOT NULL,
    data       TEXT NOT NULL,
    PRIMARY KEY (series_id, fetch_date)
)
"""


def _ensure_cache_table() -> None:
    with get_connection() as conn:
        conn.execute(_CACHE_DDL)


def _get_fred():
    from fredapi import Fred
    if not _FRED_KEY:
        raise RuntimeError("FRED_API_KEY not set. Add it to .env (local) or Streamlit secrets (cloud).")

    class _DatesAsSent(Fred):
        """fredapi's client, returning each reading's date as FRED wrote it. The library
        converts them one at a time, which took 9.2 seconds over the Macro page's 24
        series before any network time; fetch_fred_series converts them together."""
        def _parse(self, date_str, format="%Y-%m-%d"):
            return date_str

    return _DatesAsSent(api_key=_FRED_KEY)


def fetch_fred_series(
    series_id: str,
    start_date: str,
    end_date: Optional[str] = None,
) -> pd.Series:
    """Fetch directly from FRED API with exponential backoff retry. Does not touch cache."""
    end  = end_date or date.today().isoformat()
    fred = _get_fred()
    last_exc: Exception = RuntimeError("no attempts made")
    delays = list(_FRED_RETRY_DELAYS)
    for attempt in range(len(delays) + 1):
        try:
            s = fred.get_series(series_id, observation_start=start_date, observation_end=end)
            s.index = pd.to_datetime(s.index, format="%Y-%m-%d")
            return s
        except Exception as exc:
            last_exc = exc
            print(
                f"[INFO] FRED fetch attempt {attempt + 1}/{len(delays) + 1} "
                f"for '{series_id}' failed: {exc}",
                file=sys.stderr,
            )
            if attempt < len(delays):
                time.sleep(delays[attempt])
    raise FREDFetchError(series_id, last_exc)


def get_series(series_id: str, start_date: str = "1990-01-01", *,
               deadline: "float | None" = None) -> pd.Series:
    """
    Return series from 24h SQLite cache; fetches fresh from FRED if stale or
    if the cached window doesn't cover the requested start_date.

    WHERE THE WARM RUNS (warm_enabled(): the demo), EVERY READ IS BOUNDED (#435), by
    the Macro page's rule (audit item 15f). The reader never fetches: it reads today's
    row, raises the series' retry wait, or waits for the warm until ``deadline`` (a
    time.monotonic() value; PAGE_WAIT_SECONDS from now by default). Past it, it raises
    FREDStillFetching carrying the stored copy and the date it was fetched, and the
    warm carries on. series_or_stored() returns that copy instead. Since #419 the
    risk-free rate reads FRED, so Performance and Asset Evaluation are readers too, and
    a slow FRED held them for as long as it took.

    With the warm off (personal mode, the suite) a read fetches as it always did. On
    the demo's fetch timer (demo_refresh.enabled()), a failed fetch raises
    FREDRetryWait, and so does every call for that series until
    demo_refresh.RETRY_AFTER has passed, without fetching. Off it, a failure raises as
    it always did and the next call fetches again.
    """
    if warm_enabled():
        return _wait_for_warm(series_id, start_date, time.monotonic() + PAGE_WAIT_SECONDS
                              if deadline is None else deadline)
    return _get_series_now(series_id, start_date)


def series_or_stored(series_id: str, start_date: str = "1990-01-01", *,
                     deadline: "float | None" = None) -> "tuple[pd.Series, str | None]":
    """get_series, and past the wait the stored copy instead of the exception: the
    series, and the date it was fetched when it is a stored copy (None when it is
    today's). Any other failure raises as get_series does, and so does a wait with
    nothing stored."""
    try:
        return get_series(series_id, start_date, deadline=deadline), None
    except FREDStillFetching as exc:
        if exc.stored is None:
            raise
        return exc.stored, exc.stored_on


def series_without_waiting(series_id: str, start_date: str = "1990-01-01"
                           ) -> "pd.Series | None":
    """The series for a page that only mentions it. Where the warm runs (the demo) this is
    the newest stored copy, which the warm brings to the day: it neither fetches nor waits.
    A short ``deadline`` would not do. Past one, get_series marks the warm as given up on,
    and until the next warm no other reader waits for it (#435): the Macro page would open
    on stored copies because this page had been in a hurry. Elsewhere it is get_series.
    None when nothing is stored."""
    if warm_enabled():
        return _read_stored(series_id, start_date)[0]
    return get_series(series_id, start_date)


def _cache_day() -> str:
    """The FRED cache's day: New York's date (asof.today_et), as every rendered date is
    since #451. A row is stored under it as its fetch_date, a stored copy is labelled
    "fetched" with it, and the warm runs once per such day, so the demo's daily
    re-fetch comes at midnight Eastern. It was the server's date, which on the demo's
    UTC server turns at 8 PM Eastern (listed in #451, decided by the owner on September
    28, 2026)."""
    from src.asof import today_et
    return today_et().isoformat()


def _get_series_now(series_id: str, start_date: str) -> pd.Series:
    """The unbounded read: today's cached row, or a fetch. The warm reads this way,
    since it is what the bounded readers wait for."""
    _ensure_cache_table()
    today = _cache_day()
    cached = _read_cached(series_id, start_date, today)
    if cached is not None:
        return cached
    # One fetch per series at a time (audit item 15f): a page that asks for a series the
    # startup warm is fetching waits for that fetch and reads its row, rather than
    # fetching it a second time.
    with _series_lock(series_id):
        cached = _read_cached(series_id, start_date, today)
        if cached is not None:
            return cached
        return _fetch_and_store(series_id, start_date, today)


def _read_cached(series_id: str, start_date: str, today: str) -> "pd.Series | None":
    """Today's cached row for the series, if it covers ``start_date``; else None."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT data FROM macro_cache WHERE series_id = ? AND fetch_date = ?",
            (series_id, today),
        ).fetchone()

    if row:
        payload = json.loads(row["data"])
        s = pd.Series(
            [float(v) if v is not None else float("nan") for v in payload["values"]],
            index=pd.to_datetime(payload["dates"]),
            name=series_id,
        )
        # Only use the cache if it covers the requested start date. A row records the
        # start it was fetched from, and covers any request from that date on: its first
        # observation is the first FRED has on or after it. Judged by the first
        # observation alone, a series that starts after the requested date (DGS10 from
        # 1990-01-02 for 1990-01-01, the ICE BofA spreads from 2023 for 1996) never
        # matched, and 17 of the Macro page's 22 series were fetched again on every
        # uncached call (#377). Rows written before the start was recorded fall back to
        # the first-observation check.
        fetched_from = payload.get("requested_start")
        if fetched_from is not None:
            covers = fetched_from <= start_date
        else:
            cached_min = s.dropna().index.min()
            covers = not s.dropna().empty and str(cached_min.date()) <= start_date
        if covers:
            return s[s.index >= start_date]
        # Cache hit but coverage is insufficient — re-fetch and overwrite
    return None


_SERIES_LOCKS: "dict[str, threading.Lock]" = {}
_SERIES_LOCKS_GUARD = threading.Lock()
# The warm fetches several series at once and stores them one at a time, as the price
# refresh does (prices._STORE_LOCK, #580), so no store waits on another's write lock.
_STORE_LOCK = threading.Lock()


def _series_lock(series_id: str) -> threading.Lock:
    with _SERIES_LOCKS_GUARD:
        return _SERIES_LOCKS.setdefault(series_id, threading.Lock())


def _retry_wait(series_id: str) -> "FREDRetryWait | None":
    """The wait a failed series is in while its retry time has not come; else None."""
    from src import demo_refresh
    with _FAILED_LOCK:
        failed = _FAILED.get(series_id)
    if failed is None:
        return None
    retry_at = failed[0] + demo_refresh.RETRY_AFTER
    if _now() < retry_at:
        return FREDRetryWait(series_id, failed[0], retry_at, failed[1])
    return None


def _fetch_and_store(series_id: str, start_date: str, today: str) -> pd.Series:
    """Fetch from FRED and write today's row; the demo's retry timer applies."""
    from src import demo_refresh
    timed = demo_refresh.enabled()
    if timed:
        wait = _retry_wait(series_id)
        if wait is not None:
            raise wait
    try:
        raw = fetch_fred_series(series_id, start_date)
    except Exception as exc:
        if not timed:
            raise
        failed_at = _now()
        reason = f"{type(exc).__name__}: {exc}"[:160]
        with _FAILED_LOCK:
            _FAILED[series_id] = (failed_at, reason)
        raise FREDRetryWait(series_id, failed_at,
                            failed_at + demo_refresh.RETRY_AFTER, reason) from exc
    payload = {
        "dates":  [str(d.date()) for d in raw.index],
        "values": [float(v) if pd.notna(v) else None for v in raw.values],
        "requested_start": start_date,
    }
    data = json.dumps(payload)
    with _STORE_LOCK, get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO macro_cache (series_id, fetch_date, data) VALUES (?, ?, ?)",
            (series_id, today, data),
        )
    return raw


# Every FRED series the Macro page reads, with the start it requests
# (pages/3_Macro.py's _try_fred calls; tests/test_fred_warm.py holds the two equal).
# The startup warm fetches exactly these, so it fills the rows the page will read.
# DGS3MO is also the risk-free rate's series, requested from the same start.
MACRO_PAGE_SERIES: "tuple[tuple[str, str], ...]" = (
    ("USREC", "1945-01-01"),
    ("T10Y2Y", "1976-06-01"),
    ("DFF", "1954-07-01"),
    ("BAMLH0A0HYM2", "1996-12-31"),
    ("BAMLC0A0CM", "1996-01-01"),
    ("BAMLH0A3HYC", "1996-01-01"),
    ("DGS10", "1990-01-01"),
    ("DGS3MO", "1990-01-01"),
    ("DGS2", "1990-01-01"),
    ("DGS1", "1990-01-01"),
    ("DGS5", "1990-01-01"),
    ("DGS7", "1990-01-01"),
    ("DGS20", "1990-01-01"),
    ("DGS30", "1990-01-01"),
    ("T10YIE", "2003-01-01"),
    ("DFII10", "2003-01-01"),
    ("UNRATE", "1948-01-01"),
    ("A191RL1Q225SBEA", "1947-01-01"),
    ("PCEPI", "1959-01-01"),
    ("PCEPILFE", "1959-01-01"),
    ("CPILFESL", "1957-01-01"),
    ("CFNAIDIFF", "1967-01-01"),
    ("DTWEXBGS", "2006-01-01"),
    ("NFCI", "1971-01-01"),
)

# The series FRED serves over a rolling window, the ICE BofA option-adjusted spreads
# (about three years). No stored copy of one reaches back further than the window did
# on its fetch day, so each later copy starts later, and _read_stored takes the newest
# copy for them (#442).
ROLLING_WINDOW_SERIES: "frozenset[str]" = frozenset(
    {"BAMLH0A0HYM2", "BAMLC0A0CM", "BAMLH0A3HYC"})

# How long the Macro page waits for today's FRED rows before it renders the stored
# copies with the date each was fetched. One visit in #429's measurements took 184 s,
# cause unrecorded; past this wait the page renders and the warm carries on.
PAGE_WAIT_SECONDS = 15.0

# How many series the warm asks FRED for at a time. One after another, the page's wait
# ran out first: on a container started December 26, 2026, 9 of the 24 had arrived, 12
# were shown as stored in May and July, and the 3 never stored were missing. FRED serves
# up to 120 requests a minute (fred.stlouisfed.org/docs/api/fred/errors.html).
WARM_AT_ONCE = 6
CACHE_LOCK_PATIENCE = 60.0

_WARM_GUARD = threading.Lock()
_WARM_THREAD: "threading.Thread | None" = None
_WARM_DAY: "str | None" = None
# Notified each time the warm finishes a series, fetched or failed, so a page waiting
# for one wakes as soon as it resolves.
_WARM_PROGRESS = threading.Condition()


def warm_enabled() -> bool:
    """Whether the warm runs: on the demo's fetch timer (demo_refresh.enabled()),
    unless DEMO_FRED_WARM=0. tests/conftest.py sets that, so no test starts the
    thread unless it means to; one that did left it running into later tests, where
    it raced their migrations."""
    from src import demo_refresh
    return demo_refresh.enabled() and os.environ.get("DEMO_FRED_WARM", "1") != "0"


def warm_cache_in_background(*, again: bool = False) -> "threading.Thread | None":
    """Fetch the Macro page's series into today's cache on a background thread (audit
    item 15f). A fresh container's first Macro visit waited about 15 seconds for 22
    fetches; warmed at startup, it reads cached rows, and a visit that arrives
    mid-warm waits only for the series still in flight (get_series takes one fetch per
    series at a time).

    The router calls this on every run and it starts one warm a day. The Macro page
    calls it with ``again=True`` when it lacks a row, which starts one unless one is
    running. Returns the thread, or None when none was started (one is running, today's
    has run, or warm_enabled() is False: personal mode, the suite)."""
    global _WARM_THREAD, _WARM_DAY
    if not warm_enabled():
        return None
    today = _cache_day()
    with _WARM_GUARD:
        if _WARM_THREAD is not None and _WARM_THREAD.is_alive():
            return None
        if not again and _WARM_DAY == today:
            return None
        _WARM_DAY = today
        _WARM_THREAD = threading.Thread(target=_warm, name="fred-warm", daemon=True)
        _WARM_THREAD.start()
        return _WARM_THREAD


def _warm_running() -> bool:
    thread = _WARM_THREAD
    return thread is not None and thread.is_alive()


def _warm() -> None:
    """Fetch the page's series in its order, WARM_AT_ONCE at a time, and return when each
    has been fetched or has failed. The threads are daemons, not a ThreadPoolExecutor's,
    which Python waits for at exit: a request FRED never answers would hold the process."""
    waiting: "queue.SimpleQueue[tuple[str, str]]" = queue.SimpleQueue()
    for item in MACRO_PAGE_SERIES:
        waiting.put(item)

    def fetch_until_none_wait() -> None:
        while True:
            try:
                series_id, start = waiting.get_nowait()
            except queue.Empty:
                return
            _warm_one(series_id, start)

    threads = [threading.Thread(target=fetch_until_none_wait, name="fred-warm", daemon=True)
               for _ in range(WARM_AT_ONCE)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def _warm_one(series_id: str, start: str) -> None:
    """Fetch one series into today's cache. A cache found locked past SQLite's busy timeout
    is tried again for up to CACHE_LOCK_PATIENCE seconds, as a page's read of it is (#580):
    another of the warm's own threads may be the one storing."""
    patience = time.monotonic() + CACHE_LOCK_PATIENCE
    try:
        while True:
            try:
                _get_series_now(series_id, start)
                break
            except sqlite3.OperationalError as exc:
                if not _cache_locked(exc) or time.monotonic() >= patience:
                    raise
    except Exception as exc:                              # noqa: BLE001
        # The page reports its own failures when it reads the series.
        print(f"[INFO] FRED warm: {series_id} not cached ({type(exc).__name__})",
              file=sys.stderr)
    finally:
        with _WARM_PROGRESS:
            _WARM_PROGRESS.notify_all()


class FREDStillFetching(Exception):
    """Today's row for a series did not arrive within the page's wait
    (PAGE_WAIT_SECONDS). ``stored`` is the newest stored copy that reaches back to the
    requested start and ``stored_on`` the date it was fetched, both None when nothing
    is stored. The warm keeps fetching, so a later visit reads today's row."""
    def __init__(self, series_id: str, stored: "pd.Series | None", stored_on: "str | None"):
        self.series_id = series_id
        self.stored = stored
        self.stored_on = stored_on
        if stored_on:
            detail = f"showing the copy fetched on {stored_on}"
        else:
            detail = "no earlier copy is stored"
        super().__init__(f"FRED has not returned '{series_id}' within "
                         f"{PAGE_WAIT_SECONDS:.0f} seconds; {detail}. The fetch "
                         "continues in the background.")


def get_series_for_page(series_id: str, start_date: str, deadline: float) -> pd.Series:
    """get_series with one deadline for a whole page (the Macro page's 22 reads)."""
    if not warm_enabled():
        return get_series(series_id, start_date)
    return get_series(series_id, start_date, deadline=deadline)


# The warm a reader gave up waiting on (#435). While that warm is still running, a read
# does not wait again: one stalled warm costs the first reader PAGE_WAIT_SECONDS and
# every later reader, of any series on any page, nothing. A new warm clears it.
_STALLED_WARM: "threading.Thread | None" = None


def _cache_locked(exc: Exception) -> bool:
    """Whether a SQLite error is its busy timeout: another connection held the cache's
    lock for longer than this one waits for it (sqlite3's default, 5 seconds)."""
    return (isinstance(exc, sqlite3.OperationalError)
            and str(getattr(exc, "sqlite_errorname", "")).startswith("SQLITE_BUSY"))


def _wait_for_warm(series_id: str, start_date: str, deadline: float) -> pd.Series:
    """The bounded read (see get_series): today's row, the series' retry wait, or the
    warm's fetch until ``deadline``; past it, FREDStillFetching with the stored copy.

    A read that finds the cache locked past SQLite's busy timeout has not found the row
    yet, and reads again until ``deadline``, like a read that finds no row (#580). It
    raised. Under -n 4 on GitHub's runner the warm, the only other connection to that
    test's cache, held it locked past the timeout, and the Macro page's read of USREC
    raised "OperationalError: database is locked" in a render that took 6.8 of its 15
    seconds. Both USREC panels showed that error while the other 21 series rendered. The
    demo's page reads the same cache while its warm and its price refresh write it."""
    global _STALLED_WARM
    started = False
    while True:
        # Read BEFORE the row: a warm seen finished here has written all it will.
        running = _warm_running()
        try:
            _ensure_cache_table()
            cached = _read_cached(series_id, start_date, _cache_day())
            locked = False
        except sqlite3.OperationalError as exc:
            if not _cache_locked(exc):
                raise
            cached, locked = None, True
        if cached is not None:
            return cached
        wait = _retry_wait(series_id)
        if wait is not None:
            raise wait
        remaining = deadline - time.monotonic()
        if running and _STALLED_WARM is _WARM_THREAD:
            break                      # an earlier reader already gave up on this warm
        if remaining <= 0:
            if running:
                _STALLED_WARM = _WARM_THREAD
            break
        if not running and not locked:
            if started:
                break                  # it ran without resolving this series
            warm_cache_in_background(again=True)
            started = True
            continue
        with _WARM_PROGRESS:
            _WARM_PROGRESS.wait(min(remaining, 0.5))
    stored, stored_on = _read_stored(series_id, start_date)
    raise FREDStillFetching(series_id, stored, stored_on)


def _read_stored(series_id: str, start_date: str) -> "tuple[pd.Series | None, str | None]":
    """The newest stored row for the series that reaches back to ``start_date``, sliced
    from it, with the date it was fetched; (None, None) when there is none.

    A row that records its requested start reaches back when it was requested from
    ``start_date`` or earlier. An older row, without that record, is judged by its first
    observation: it reaches back when no other stored row of the series starts earlier.
    Other callers request some series from later starts (the PDF asks for T10Y2Y from
    1990, the page from 1976), and their rows must not shorten a panel's history.

    A ROLLING-WINDOW SERIES TAKES THE NEWEST COPY (#442, decided by the owner on October
    16, 2026). FRED serves the ICE BofA spreads (ROLLING_WINDOW_SERIES) over a rolling
    window, so no copy reaches back further than its fetch day's window, and "starts as
    early as any stored copy" picked an old one: demo.db's HY OAS served the copy fetched
    2026-05-03, ending 2026-04-30, where one ending 2026-05-26 is stored. Every other
    series keeps the rule above (#429)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT fetch_date, data FROM macro_cache WHERE series_id = ?",
            (series_id,)).fetchall()
    parsed = []
    for row in rows:
        payload = json.loads(row["data"])
        s = pd.Series(
            [float(v) if v is not None else float("nan") for v in payload["values"]],
            index=pd.to_datetime(payload["dates"]), name=series_id)
        valid = s.dropna()
        if valid.empty:
            continue
        parsed.append((row["fetch_date"], payload.get("requested_start"), valid.index[0], s))
    if not parsed:
        return None, None
    if series_id in ROLLING_WINDOW_SERIES:
        fetched, _requested, _first, s = max(parsed, key=lambda r: r[0])
        return s[s.index >= start_date], fetched
    earliest = min(first for _, _, first, _ in parsed)
    reaching = [(fetched, s) for fetched, requested, first, s in parsed
                if (requested <= start_date if requested is not None else first == earliest)]
    if not reaching:
        return None, None
    fetched, s = max(reaching, key=lambda r: r[0])
    return s[s.index >= start_date], fetched


def clear_macro_cache() -> int:
    """Delete all macro_cache rows. Returns count of rows deleted."""
    _ensure_cache_table()
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM macro_cache")
        return cur.rowcount


def recession_periods(usrec: pd.Series, start_date: str, end_date: str) -> list:
    """(start, end) dates of the recessions in a USREC series (1 in an NBER-dated recession,
    0 otherwise), for a chart's shading. The caller holds the series: the Macro page loads
    USREC within its wait and must not fetch it a second time without one."""
    window = usrec.loc[start_date:end_date].dropna()

    periods: list = []
    in_rec = False
    rec_start = None

    for dt, val in window.items():
        if val == 1 and not in_rec:
            in_rec = True
            rec_start = dt.date()
        elif val == 0 and in_rec:
            in_rec = False
            periods.append((rec_start, dt.date()))

    if in_rec and rec_start is not None:
        periods.append((rec_start, date.fromisoformat(end_date)))

    return periods


MAX_WINDOW_SENTINEL = "1800-01-01"


def window_start(window: str, today: date) -> str:
    """The first day of a chart's "5Y", "10Y" or "20Y" window; "Max" starts before any data.

    On February 29 the day has no counterpart in most years, so the window starts on
    February 28. The error that raised was caught and answered with "Max", so on a leap day
    every window would have drawn the whole history.
    """
    years = {"5Y": 5, "10Y": 10, "20Y": 20}.get(window)
    if years is None:
        return MAX_WINDOW_SENTINEL
    try:
        return today.replace(year=today.year - years).isoformat()
    except ValueError:
        return today.replace(year=today.year - years, day=28).isoformat()


def percentile(series: pd.Series, current_value: float) -> float | None:
    """Percentile rank of current_value in the series (0–100), or None if there is none.

    RETURNS None ON AN EMPTY SERIES. It used to return 50.0 — the median rank, which is
    the single most plausible-looking wrong answer: it reads as a real measurement, sits
    in the middle of every band a consumer might test, and is indistinguishable from a
    genuine mid-range reading. Measured consequence in the PDF: a fabricated 50 maps to a
    "Moderate" allocation stance (#244). There is no percentile of no observations.

    Callers that cannot receive an empty series are unaffected; those that can must handle
    None. See window_pctile for the case where the number is real but its SCOPE was not
    what the label claimed — a different defect with the opposite disposition.
    """
    clean = series.dropna()
    if clean.empty:
        return None
    return float((clean <= current_value).mean() * 100)


class WindowedPctile(NamedTuple):
    """A windowed percentile with a record of what actually produced it.

    ``fell_back`` is the disclosure this type exists for: the requested window held no
    observations, so ``value`` is the FULL-series percentile rendered under a window label
    that overstates its scope. The number is real — it is a true percentile of real data —
    which is why the fix is to declare the window rather than to refuse the value.

    ``n`` is the count actually used (windowed when in-window, full when fallen back), so a
    caller can say "over N observations" truthfully in BOTH cases. Reporting the series
    length instead would be wrong on every normal load.

    The Max sentinel is NOT a fallback: '1800-01-01' means "use everything" by design, so
    "fell back" and "did what was asked" coincide and there is nothing to disclose.
    Flagging it would fire on every render of the two panels that use it and train the
    reader to ignore the marker.
    """

    value: float | None
    n: int
    fell_back: bool


def window_pctile(series: pd.Series, current_value: float,
                  w_start: str) -> WindowedPctile:
    """Percentile of current_value within series windowed from w_start onward.

    Falls back to the full series when the windowed slice is empty (the series ends before
    w_start), and SAYS SO via the returned ``fell_back``. Before that flag existed the
    caller received a bare float and rendered it under the reader's selected window label:
    pick 10Y, get the full-history number, no marker. Measured on the unemployment panel
    with a series ending 2015 — "33rd percentile of the 10Y window, near the historical
    median for this window" over a window containing zero observations.
    """
    if w_start == MAX_WINDOW_SENTINEL:
        windowed = series.dropna()
        fell_back = False
    else:
        windowed = series.loc[w_start:].dropna()
        fell_back = windowed.empty
        if fell_back:
            windowed = series.dropna()
    return WindowedPctile(value=percentile(windowed, current_value),
                          n=int(len(windowed)),
                          fell_back=fell_back)


_REGIME_LABELS = ("Recession", "Early-cycle", "Mid-cycle", "Late-cycle")

# The three signals, in the order coverage is reported.
_REGIME_SIGNALS = ("usrec", "t10y2y", "unrate")

# Heuristic branches need at least this many present signals. Recession is exempt: it
# reads USREC alone and one signal is COMPLETE there, not partial — NBER's indicator is
# definitionally the answer to "is it a recession", not evidence toward it.
_HEURISTIC_MIN_SIGNALS = 2


class RegimeVerdict(NamedTuple):
    """A regime label with a record of what it rests on.

    ``label`` is one of ``_REGIME_LABELS``, or **None** when the signals present cannot
    support a classification. None is a value to inspect, not an error: app.py imports
    pages unwrapped and fifteen other panels on the Macro page degrade rather than crash,
    so a raise here would take the page down for one badge.

    ``present``/``missing`` partition ``_REGIME_SIGNALS`` so a caller can say "from 2 of
    3 signals — T10Y2Y unavailable" without recomputing what it supplied. That is worth
    rendering even when nothing is missing: it is strictly more than a bare label.
    """

    label: str | None
    present: tuple[str, ...]
    missing: tuple[str, ...]


# The classifier's thresholds, named once so the verdict and its explanation read the
# same numbers (audit item 5). Rationale in docs/regime_classifier.md.
REGIME_UNRATE_EARLY: float = 5.5    # UNRATE above: Early-cycle (with T10Y2Y above the trigger)
REGIME_UNRATE_TIGHT: float = 4.2    # UNRATE below: the tight-labor Late-cycle trigger
REGIME_CURVE_TRIGGER: float = -0.25  # T10Y2Y below, in percent: the inverted-curve trigger


def classify_regime(
    usrec: float | None,
    t10y2y: float | None,
    unrate: float | None,
) -> RegimeVerdict:
    """
    Classify the macro regime given three FRED indicator values.

    Rules applied in priority order (first match wins):
      1. Recession   — USREC = 1
      2. Early-cycle — USREC = 0, UNRATE > 5.5%, T10Y2Y > -0.25
      3. Late-cycle  — USREC = 0, T10Y2Y < -0.25 OR UNRATE < 4.2
      4. Mid-cycle   — default

    Missing signals (None) are treated as neutral WITHIN a rule, but NEUTRALITY HAS A
    FLOOR: below it, "neutral" stops being a modest assumption and becomes the entire
    basis of the answer. Because Mid-cycle is the default branch, without a floor an
    empty argument list returns a confident mid-cycle verdict — and pages/3_Macro.py
    rendered exactly that as a coloured badge with interpretive prose while every FRED
    series was unavailable.

    The floor is PER-BRANCH because the branches differ in kind. Recession reads USREC
    alone and that is complete. The other three are heuristic combinations needing
    ``_HEURISTIC_MIN_SIGNALS`` present; the deciding case is ``curve_ok``, which defaults
    True when t10y2y is None — so an absent curve actively supplies half the Early-cycle
    test, and a lone UNRATE reading would otherwise decide it. A missing signal there
    VOTES rather than abstains, which is why a flat "at least one present" floor does not
    catch it.

    Returns a RegimeVerdict; ``label`` is one of _REGIME_LABELS or None.
    See docs/regime_classifier.md for rationale and limitations.
    """
    supplied = {"usrec": usrec, "t10y2y": t10y2y, "unrate": unrate}
    present  = tuple(n for n in _REGIME_SIGNALS if supplied[n] is not None)
    missing  = tuple(n for n in _REGIME_SIGNALS if supplied[n] is None)

    def _verdict(label: str | None) -> RegimeVerdict:
        return RegimeVerdict(label=label, present=present, missing=missing)

    if usrec is not None and usrec >= 0.5:
        return _verdict("Recession")

    if len(present) < _HEURISTIC_MIN_SIGNALS:
        return _verdict(None)

    unrate_high  = unrate is not None and unrate > REGIME_UNRATE_EARLY
    curve_ok     = t10y2y is None or t10y2y > REGIME_CURVE_TRIGGER
    if unrate_high and curve_ok:
        return _verdict("Early-cycle")

    curve_inv    = t10y2y is not None and t10y2y < REGIME_CURVE_TRIGGER
    labor_tight  = unrate is not None and unrate < REGIME_UNRATE_TIGHT
    if curve_inv or labor_tight:
        return _verdict("Late-cycle")

    return _verdict("Mid-cycle")


def regime_explanation(label: str | None, t10y2y: float | None,
                       unrate: float | None) -> str:
    """The signals behind a verdict, with their values against classify_regime's own
    thresholds: what fired, then what did not (audit item 5). Written from the same
    comparisons the classifier makes, so the explanation cannot contradict the label.
    It used to be one fixed sentence per label ("the yield curve is inverted or labor
    markets are historically tight") beside a +0.31% curve.

    The curve and its trigger are in basis points, as the page's table and panel print the
    spread; t10y2y and REGIME_CURVE_TRIGGER stay in the series' own percent. A no-break space
    keeps each figure on the line of its "bps": a phone broke the line between "-25" and it."""
    from src.prose_helpers import signed

    def _curve() -> str:
        return (f"the 2/10 curve at {signed(t10y2y * 100)}\u00a0bps" if t10y2y is not None
                else "the 2/10 curve (unavailable)")

    def _ur() -> str:
        return f"unemployment at {unrate:.1f}%" if unrate is not None else "unemployment (unavailable)"

    trig = f"{signed(REGIME_CURVE_TRIGGER * 100)}\u00a0bps"
    if label == "Recession":
        return "Recession: the NBER recession indicator (USREC) reads 1."
    if label == "Early-cycle":
        curve = (f"{_curve()} is above the {trig} inversion trigger" if t10y2y is not None
                 else "the 2/10 curve is unavailable, which the classifier reads as not inverted")
        return (f"Early-cycle: {_ur()} is above {REGIME_UNRATE_EARLY:.1f}%, and {curve}.")
    if label == "Late-cycle":
        fired, quiet = [], []
        if t10y2y is not None and t10y2y < REGIME_CURVE_TRIGGER:
            fired.append(f"{_curve()} is below the {trig} inversion trigger")
        elif t10y2y is not None:
            quiet.append(f"{_curve()} is above the {trig} inversion trigger")
        if unrate is not None and unrate < REGIME_UNRATE_TIGHT:
            fired.append(f"{_ur()} is below the {REGIME_UNRATE_TIGHT:.1f}% tight-labor threshold")
        elif unrate is not None:
            quiet.append(f"{_ur()} is at or above the {REGIME_UNRATE_TIGHT:.1f}% "
                         "tight-labor threshold")
        text = "Late-cycle: " + " and ".join(fired) + "."
        if quiet:
            text += " Not triggered: " + "; ".join(quiet) + "."
        return text
    if label == "Mid-cycle":
        return (f"Mid-cycle: neither late-cycle trigger fired. {_curve()[0].upper()}"
                f"{_curve()[1:]} is above the {trig} inversion trigger, and {_ur()} is "
                f"between {REGIME_UNRATE_TIGHT:.1f}% and {REGIME_UNRATE_EARLY:.1f}%.")
    return ""


def compute_ecy_real(cape: float, real10y_pct: float) -> float:
    """Excess CAPE Yield from the 10-year real yield itself (DFII10, the TIPS yield):
    ECY = 100 / CAPE − real 10Y. The Macro page reads DFII10 for its real-yield panel
    and now for ECY too, so the page shows one real 10Y, not DFII10 (2.85%) on one
    panel and nominal minus breakeven (2.84%) on another (audit item 5)."""
    return (100.0 / cape) - real10y_pct


# ── Interpretation thresholds ──────────────────────────────────────────────────

# ECY percentile thresholds (0.0–1.0) — used by interpret_excess_cape for regime branching
ECY_EXTREME_LOW_PCT:  float = 0.10   # bottom decile → extreme compression
ECY_LOW_PCT:          float = 0.30   # bottom tercile → below-average premium
ECY_HIGH_PCT:         float = 0.70   # top tercile → above-average premium
ECY_EXTREME_HIGH_PCT: float = 0.90   # top decile → historically wide premium

# Yield curve (basis points)
CURVE_INVERTED: float =   0.0
CURVE_FLAT:     float =  50.0   # 0–50 bps
CURVE_NORMAL:   float = 150.0   # 50–150 bps

# GDP growth rate (QoQ annualized, percent)
# The FOMC's longer-run median projection for real GDP growth, Summary of Economic
# Projections, September 16, 2026 (federalreserve.gov/monetarypolicy/fomcprojtabl20260916.htm).
# It read 2.5 "(CBO estimate)"; no CBO figure near 2.5% could be found, and CBO's
# February 2026 outlook has real GDP growth averaging 1.8% a year over 2027-2036.
GDP_TREND:       float = 2.0
GDP_TREND_SOURCE: str = "the FOMC's longer-run median projection, September 2026"
GDP_ABOVE_TREND: float = 3.5   # solidly above trend


def interpret_excess_cape(value: float, percentile: float) -> str:
    """
    Dynamic 1–2 sentence interpretation of the Excess CAPE Yield. It says where the
    reading stands and not what follows from it: "This historically precedes muted forward
    equity returns" and "has historically signalled materially undervalued equity markets"
    cited nothing, over a history that begins in 2003 (as CAPE's went, #627).

    Args:
        value:      ECY in percent (e.g. 0.48 means 0.48%).
        percentile: ECY's rank in its historical distribution, 0.0–1.0.
                    The Jan 2003+ window is used (T10YIE inception).
    """
    assert 0.0 <= percentile <= 1.0, (
        f"percentile must be a fraction 0.0–1.0, got {percentile} "
        f"(units bug? if 0–100 scale, divide by 100 at call site)"
    )
    # An ordinal: "at the 0% percentile" read as a share, not a rank (audit item 9).
    from src.prose_helpers import percentile_ordinal
    pct_label = percentile_ordinal(percentile * 100)
    if percentile < ECY_EXTREME_LOW_PCT:
        # Below zero there is no premium to be thin: the CAPE yield is under the TIPS yield.
        premium = ("equities yield less than TIPS on this measure" if value < 0 else
                   "equities offer essentially no real-yield premium over bonds")
        return (
            f"ECY of {value:.2f}% is at extreme compression: at the {pct_label} percentile of "
            f"the Jan 2003+ history, {premium}. The Core Fixed Income and TIPS sleeves are "
            "competitively priced relative to equities on a real-yield basis."
        )
    elif percentile < ECY_LOW_PCT:
        return (
            f"ECY of {value:.2f}% is below average at the {pct_label} percentile. "
            "The equity risk premium over real bond yields is thin by historical standards, "
            "suggesting forward equity returns may be below long-run averages."
        )
    elif percentile < ECY_HIGH_PCT:
        return (
            f"ECY of {value:.2f}% is near the historical median (at the {pct_label} percentile). "
            "Equities offer a moderate real-yield premium over bonds, neither a strong valuation "
            "tailwind nor headwind for forward returns."
        )
    elif percentile < ECY_EXTREME_HIGH_PCT:
        return (
            f"ECY of {value:.2f}% is above average at the {pct_label} percentile, indicating "
            "equities offer a meaningful real-yield premium over bonds."
        )
    else:
        return (
            f"ECY of {value:.2f}% is unusually wide: at the {pct_label} percentile of the "
            "Jan 2003+ history, equities offer a large real-yield premium over bonds."
        )


# What a flat 10Y−2Y spread says. It read "implies bond markets expect short rates to
# remain near current levels", which the spread does not measure: in December 2026 it
# stood at +17 bps with the 2-year 71 bps above the fed funds rate (policy_path_sentence).
_FLAT_CURVE = ("A flat curve pays little extra for lending for ten years rather than two, "
               "which points to a thin term premium, lower policy rates expected further "
               "out, or both.")


def policy_path_sentence(two_year: "float | None", fed_funds: float) -> str:
    """Where the 2-year Treasury sits against the fed funds rate, and what that gap points
    to for the next two years; "" with no 2-year reading. Within 25 bps, one usual move,
    it points to neither direction."""
    if two_year is None:
        return ""
    gap = round((two_year - fed_funds) * 100)
    head = f"The 2-year Treasury, at {two_year:.2f}%, is "
    if abs(gap) <= 25:
        return (head + f"within {abs(gap)} bps of it" if gap else head + "level with it") + (
            ", so the market is pricing little change over the next two years on average.")
    side, path = ("above", "higher") if gap > 0 else ("below", "lower")
    return (head + f"{abs(gap)} bps {side} it, which points to a market expecting {path} policy "
            "rates over the next two years.")


# What an inversion has meant. It read "Persistent inversion has preceded each of the last
# seven US recessions with a 12–18 month lead time", cited to nothing; the letter's range is
# wider, and it counts a false signal.
_INVERSION_RECORD = (
    "An inversion came before every US recession in the six decades to 2018, by anywhere "
    "from 6 to 24 months, and once came before none (San Francisco Fed, Economic Letter "
    "2018-07).")


def interpret_curve_spread(value_bps: float) -> str:
    """Dynamic 1–2 sentence interpretation of the 10Y−2Y yield curve spread (in bps).

    A spread that prints as 0 bps reads as zero (#424): 0 bps read "positive but
    compressed", and -0.4 bps, printed "-0 bps", read "inverted"."""
    if f"{abs(value_bps):.0f}" == "0":
        return (
            f"The yield curve is flat at 0 bps: the 10Y−2Y spread is zero. {_FLAT_CURVE}"
        )
    if value_bps < CURVE_INVERTED:
        # The regime classifier counts an inversion only below its trigger (-25 bps), so
        # a shallower one says so here rather than contradicting the verdict (item 5).
        buffer = (
            f" It is above the regime classifier's {REGIME_CURVE_TRIGGER * 100:+.0f} bps "
            "trigger, so the regime does not count it as inverted."
            if value_bps > REGIME_CURVE_TRIGGER * 100 else ""
        )
        return (
            f"The yield curve is inverted at {value_bps:+.0f} bps: short-term rates exceed long-term "
            f"rates.{buffer} {_INVERSION_RECORD}"
        )
    elif value_bps < CURVE_FLAT:
        return (
            f"The yield curve is flat at {value_bps:+.0f} bps: the 10Y−2Y spread is positive but "
            f"compressed. {_FLAT_CURVE} A fall of {value_bps:.0f} bps would invert it."
        )
    elif value_bps < CURVE_NORMAL:
        return (
            f"The yield curve is modestly upward-sloping at {value_bps:+.0f} bps, consistent with a "
            "normal term structure. Duration earns its carry in this environment; "
            "the Core Fixed Income and TIPS sleeves operate as expected portfolio ballast."
        )
    else:
        return (
            f"The yield curve is steep at {value_bps:+.0f} bps. A steep curve historically reflects "
            "high term premium and often emerges in early-cycle recoveries as short rates are cut "
            "while long-end inflation expectations remain elevated; such a curve has historically "
            "been favorable for duration and early-cycle equity returns."
        )


def interpret_hy_spread(value_bps: float) -> str:
    """The HY OAS panel's sentence: the spread, standing alone (#606, decided by the owner
    on October 15, 2026). It graded the spread on fixed cuts that named no window:
    "historically tight" below 300 bps, "the normal mid-cycle range", "elevated", "the
    stress zone" and "recessionary levels" above 800 bps, each followed by a reading the
    grade carried. The panel's caption gives the spread's percentile within the history
    it holds."""
    return f"The high-yield spread over Treasuries is {value_bps:.0f} bps."


def interpret_gdp_growth(value: float) -> str:
    """Dynamic 1–2 sentence interpretation of real GDP growth (QoQ annualized, percent).

    From the trend to GDP_ABOVE_TREND the growth rate stands alone (#424, decided by the
    owner on October 15, 2026). That band read "near the long-run trend of ~2.0%, a
    mid-cycle Goldilocks range" up to 3.5%, one and a half points above the trend it
    named. A rate that prints as 0.0% reads as zero."""
    if f"{abs(value):.1f}" == "0.0":
        return "Real GDP growth is 0.0%: output was flat."
    if value < 0.0:
        return (
            f"Real GDP growth of {value:.1f}% is negative. Two consecutive quarters of negative "
            "growth satisfies the informal recession definition (NBER uses a broader indicator set). "
            "Negative growth is associated with rising unemployment, falling earnings, and "
            "widening credit spreads, conditions in which duration and quality equity historically outperform."
        )
    elif value < GDP_TREND:
        return (
            f"Real GDP growth of {value:.1f}% is below the long-run trend of "
            f"~{GDP_TREND:.1f}% ({GDP_TREND_SOURCE}). Below-trend growth is consistent with a late-cycle "
            "slowdown or early recovery, where monetary easing becomes more likely and "
            "duration (Core Fixed Income, TIPS) gains defensive value."
        )
    elif value < GDP_ABOVE_TREND:
        return f"Real GDP growth is {value:.1f}%."
    else:
        return (
            f"Real GDP growth of {value:.1f}% is well above the long-run trend of ~{GDP_TREND:.1f}%. "
            "Above-trend growth typically drives strong corporate earnings momentum but "
            "also upward inflation pressure; cyclical sleeves (US Small Cap, Emerging Markets) "
            "tend to outperform, while TIPS provides inflation protection if growth is sustained."
        )


def treasury_series_id(tenor: str) -> str:
    """FRED's series ID for a constant-maturity Treasury tenor as the Macro page labels
    it: "10Y" is DGS10 and "3M" is DGS3MO. Only a month tenor carries "MO" (#424): the
    yield-curve caption printed "DGS1Y" to "DGS30Y", which FRED does not have."""
    n, unit = tenor[:-1], tenor[-1:]
    if not n.isdigit() or unit not in ("M", "Y"):
        raise ValueError(f"not a Treasury tenor: {tenor!r}")
    return f"DGS{n}MO" if unit == "M" else f"DGS{n}"


# The 2% reference line on the Core CPI and breakeven charts, as the owner decided on
# October 15, 2026 (#424). It read "Fed target 2%" over two series that are not the one
# the target is set for: the FOMC states its 2% goal for the annual change in the PCE
# price index (Statement on Longer-Run Goals and Monetary Policy Strategy, adopted
# January 25, 2012).
INFLATION_TARGET_LINE = "2% (the Fed's target is set for PCE inflation)"
# The same line on the PCE chart, where it is the goal itself: that statement sets it for
# the whole price index, not for core.
PCE_TARGET_LINE = "2%, the Fed's goal for headline PCE"


def cfnai_sentence(value: float) -> str:
    """The CFNAIDIFF caption's reading: which side of zero the index sits on, and what
    that side has been consistent with. An index that prints as 0.00 sits on the neutral
    line and gets no cycle reading (#424): it read "below zero, indicating below-trend
    economic breadth"."""
    if f"{abs(value):.2f}" == "0.00":
        return "At 0.00, the index is at zero, the neutral line."
    if value > 0:
        return (
            f"At {value:+.2f}, the index is above zero, indicating above-trend economic "
            "breadth. Positive diffusion is consistent with mid-to-late-cycle expansion "
            "momentum and correlates with tightening credit spreads and support for cyclical "
            "equity sleeves."
        )
    return (
        f"At {value:.2f}, the index is below zero, indicating below-trend economic breadth. "
        "Negative diffusion is consistent with below-trend activity or early-cycle "
        "conditions. It has historically preceded credit-spread widening and supports a "
        "quality bias in equity sleeves."
    )


def twelve_month_change(levels: pd.Series) -> pd.Series:
    """A monthly series' percent change from the same month a year before.

    The year-ago level is found by its month, never by counting twelve rows back. October
    2025's CPI was never published, FRED leaves it blank, and across that gap twelve rows
    are thirteen months: the core CPI panel's changes for November 2025 to October 2026
    read high, January's by 0.4 of a point. A month with no level of its own, or none a
    year before, has no change."""
    s = levels.dropna()
    month = pd.DatetimeIndex(s.index).to_period("M")
    year_ago = pd.Series(s.values, index=month + 12)
    year_ago = year_ago[~year_ago.index.duplicated(keep="last")]    # one level a month
    return ((s / year_ago.reindex(month).values - 1) * 100).dropna()


def missing_months(levels: pd.Series) -> "list[pd.Timestamp]":
    """The months between a monthly series' first and last value that have none."""
    s = levels.dropna()
    if s.empty:
        return []
    have = set(pd.DatetimeIndex(s.index).to_period("M"))
    return [m.to_timestamp() for m in pd.period_range(s.index[0], s.index[-1], freq="M")
            if m not in have]


def interpret_pce(headline: float, core: float, core_before: "float | None" = None,
                  core_cpi: "float | None" = None) -> str:
    """The PCE panel's reading: headline against the Fed's 2% goal, which is set for it;
    then core, beside where it stood three months earlier (``core_before``) and beside core
    CPI for the same month. A comparison whose other figure is None is left out. Each gap
    is between the two figures as printed, so a reader can check it."""
    def against(gap: float, level: str) -> str:
        if gap == 0:
            return f"level with {level}"
        points = "point" if abs(gap) == 1 else "points"
        return f"{abs(gap):.1f} {points} {'above' if gap > 0 else 'below'} {level}"

    head, c = round(headline, 1), round(core, 1)
    beside = []
    if core_before is not None:
        b = round(core_before, 1)
        beside.append("the same as three months earlier" if b == c else
                      f"{'up' if c > b else 'down'} from {b:.1f}% three months earlier")
    if core_cpi is not None:
        x = round(core_cpi, 1)
        beside.append(against(round(c - x, 1), f"core CPI's {x:.1f}% for the same month"))
    goal = against(round(head - 2.0, 1), "the Fed's 2% goal")
    return (f"Headline PCE inflation is {head:.1f}%, {goal}, which is set for this measure. "
            f"Core PCE, which leaves out food and energy, is {c:.1f}%"
            f"{', ' + ' and '.join(beside) if beside else ''}.")


def interpret_core_cpi(value: float) -> str:
    """The Core CPI panel's reading of the year-over-year rate against 2% (#424). It
    measured core CPI against "the Fed's 2% target", which the FOMC sets for PCE
    inflation (INFLATION_TARGET_LINE), and said "disinflation is in progress but not
    complete" without reading which way the series was moving."""
    if value > 4.0:
        return (
            f"Core CPI at {value:.1f}% is well above 2%, an inflationary regime in which TIPS "
            "and Real Assets provide direct portfolio hedging."
        )
    if value > 2.5:
        return (
            f"Core CPI at {value:.1f}% is above 2%. Whether this reflects stalled "
            "disinflation or sticky services inflation matters for the TIPS sleeve: a "
            "persistent plateau near 3% is more bearish for nominal bonds than a CPI still "
            "trending gradually toward 2%."
        )
    if value > 1.5:
        return (
            f"Core CPI at {value:.1f}% is near 2%, a regime in which nominal duration (Core "
            "Fixed Income) is reasonably priced."
        )
    return (
        f"Core CPI at {value:.1f}% is below 2%. Disinflationary conditions historically "
        "support nominal bond returns and may reduce the immediate urgency of the TIPS "
        "inflation hedge."
    )


def breakeven_vs_cpi(breakeven: float, core_cpi: "float | None") -> "str | None":
    """The breakeven caption's comparison with core CPI, or None with no core CPI
    reading (#424): it read "Compared to Core CPI at N/A, the market is pricing
    persistence near or above current CPI levels"."""
    if core_cpi is None or not math.isfinite(core_cpi):
        return None
    if core_cpi > breakeven + 0.3:
        framing = "pricing disinflation: it expects inflation to fall from current levels"
    elif abs(core_cpi - breakeven) <= 0.3:
        framing = ("in line with current realized inflation and is not pricing significant "
                   "directional change")
    else:
        framing = "pricing persistence near or above current CPI levels"
    return f"Compared to Core CPI at {core_cpi:.1f}%, the market is {framing}."


def interpret_real_10y(value: float) -> str:
    """The real 10-year yield's reading. A yield that prints as 0.00% is at zero (#424):
    it read "is negative", and +0.003% read "modestly positive" beside "+0.00%"."""
    if f"{abs(value):.2f}" == "0.00":
        return "Real 10Y at 0.00% is at zero."
    if value > 1.5:
        return (
            f"Real 10Y at {value:+.2f}% is well above zero, a change from 2010–2022, when it "
            "was mostly below 1%. Positive real rates above 1.5% raise discount rates for "
            "long-duration growth equities, support USD strength, and make TIPS attractive as "
            "a source of real yield with inflation protection."
        )
    if value > 0:
        return (
            f"Real 10Y at {value:+.2f}% is modestly positive: the TIPS sleeve earns a small "
            "return above inflation at this level."
        )
    return (
        f"Real 10Y at {value:+.2f}% is negative, consistent with financial repression or "
        "aggressive policy easing. Negative real rates are historically supportive of "
        "equities, real assets, and gold, but reduce the real return available from the TIPS "
        "sleeve."
    )


def rate_vol_reading(annualized_bp: float, pctile: float, scope: str) -> str:
    """The rate-volatility panel's reading: its grade against ``scope``, and what the
    annualized figure means for a month. It went on to say what each grade does for
    carry, bid-ask spreads and active managers, which this series does not measure."""
    from src.prose_helpers import percentile_ordinal
    level = "elevated" if pctile > 70 else "moderate" if pctile > 30 else "low"
    return (f"Rate volatility at {annualized_bp:.0f} bps (annualized) is {level}, at the "
            f"{percentile_ordinal(pctile)} percentile of {scope}. At that pace, one standard "
            f"deviation of a month's move in the 10-year yield is about "
            f"{annualized_bp / 12 ** 0.5:.0f} bps.")


def credit_reading(series: str, current_bps: float, pctile: float, since: str,
                   hy_bps: "float | None" = None) -> str:
    """The IG or CCC OAS panel's reading of its percentile, graded against the history
    the panel holds and saying so (#424). Each called a bottom-quartile reading
    "historically tight" against FRED's ICE BofA window, about three years. The grade says
    what the spread pays against that window and no more: an IG spread of 97 bps read
    "reflecting credit stress or risk-off positioning" because it was wide for the three
    years FRED holds (December 2026). ``series``
    is "IG" or "CCC"; ``since`` is the month the panel's history starts; ``hy_bps`` is
    the HY spread, which an elevated CCC reading is set against when there is one."""
    span = f"its history since {since}"
    if series == "IG":
        head = (f"IG OAS at {current_bps:.0f} bps, the investment-grade corporate spread "
                "over Treasuries, is")
        if pctile < 25:
            return (f"{head} tight against {span}: investors are paid less for IG credit risk "
                    "than in most of that short period.")
        if pctile < 60:
            return f"{head} near the median of {span}."
        return (f"{head} elevated against {span}: investors are paid more for IG credit risk "
                "than in most of that short period.")
    head = f"CCC OAS at {current_bps:.0f} bps is"
    if pctile < 25:
        # "Tight CCC alongside tight BB indicates few idiosyncratic stress situations"
        # followed: the page computes no BB spread (#606).
        return (f"{head} tight against {span}: broad risk-on appetite is reaching into "
                "distressed names.")
    if pctile < 60:
        return f"{head} near the median of {span}."
    return (f"{head} elevated against {span}. "
            + (f"The CCC/HY spread differential is {current_bps - hy_bps:.0f} bps. "
               if hy_bps is not None else "")
            + "Stress tends to show in the weakest issuers first, so a widening gap between "
            "CCC and the whole HY index is worth watching.")


def year_change_phrase(series: pd.Series, year_ago: str) -> "str | None":
    """The broad dollar caption's change over 12 months, "+2.3% over 12 months", from the
    last observation on or before ``year_ago`` to the latest. None when the series holds
    no observation that far back (#606): it fell back to the latest value and printed
    "+0.0% over 12 months". A change that prints as 0.0% carries no sign."""
    clean = series.dropna()
    if clean.empty:
        return None
    then = clean[clean.index <= year_ago]
    if then.empty or float(then.iloc[-1]) == 0:
        return None
    pct = (float(clean.iloc[-1]) / float(then.iloc[-1]) - 1) * 100
    if f"{abs(pct):.1f}" == "0.0":
        return "0.0% over 12 months"
    return f"{pct:+.1f}% over 12 months"


def dollar_reading(pctile: float, span: str) -> "tuple[str, str]":
    """The broad dollar's grade from its window percentile, and what that grade means
    for the international sleeves. The grade names the span it is read against (#424):
    it said "historically strong" and "near its historical median" from a percentile of
    the selected window. ``span`` is "window" or, on a fallback, "series"."""
    if pctile > 70:
        return (f"strong for that {span}",
                "A strong dollar is a headwind for unhedged international and EM equity "
                "holdings through translation losses.")
    if pctile > 30:
        return (f"near that {span}'s median",
                f"A dollar near its median for that {span} exerts a neutral translation effect on "
                "international equity sleeves, with no significant currency tailwind or "
                "headwind.")
    return (f"weak for that {span}",
            "A weak dollar is a tailwind for unhedged international and EM equity holdings "
            "through positive translation, supporting the developed-international and EM "
            "sleeves.")


def earnings_gap_paragraph(ttm: float, cape: float, cape_read: str) -> str:
    """"Reading the gap": trailing P/E against CAPE, and what their ratio says of current
    earnings against their ten-year real average (#424). It printed "≈-12% above" when
    CAPE sat below the trailing multiple, and explained an "elevated-earnings base"
    whatever the gap was; the explanation renders only when earnings run above the
    average."""
    gap = cape / ttm - 1.0
    head = (
        f"**Reading the gap.** The same market prices at {ttm:.1f}× trailing twelve-month "
        f"earnings but {cape:.1f}× its ten-year average of real earnings (CAPE, "
        f"{cape_read}). Algebraically, current S&P 500 earnings are running "
    )
    if f"{abs(gap):.0%}" == "0%":
        return head + "level with their inflation-adjusted ten-year average."
    if gap < 0:
        return head + f"≈{-gap:.0%} below their inflation-adjusted ten-year average."
    return head + (
        f"≈{gap:.0%} above their inflation-adjusted ten-year average. CAPE smooths away "
        "that elevated-earnings base, which is the structural reason CAPE has read "
        "\"extreme\" for a decade while the market compounded. When earnings grow "
        "persistently, the ten-year average lags behind, and the ratio stays high even when "
        "prices are not unusually high relative to *current* profits."
    )


def three_lenses_paragraph(ttm: float, fwd: float, cape: float, cape_read: str) -> str:
    """"Three lenses, one market": the three multiples, then which sits lowest and
    highest only as the printed figures order them (#424). It called forward P/E the
    lowest and CAPE the highest whatever the three were, and closed on a reading of that
    order."""
    shown = {k: float(f"{v:.1f}") for k, v in (("trailing", ttm), ("forward", fwd),
                                                ("cape", cape))}
    forward_lowest = shown["forward"] < min(shown["trailing"], shown["cape"])
    cape_highest = shown["cape"] > max(shown["trailing"], shown["forward"])
    parts = [
        f"**Three lenses, one market.** Trailing {ttm:.1f}× (what was earned), forward "
        f"{fwd:.1f}× (what analysts expect), CAPE {cape:.1f}× (ten-year real average, "
        f"{cape_read})."
    ]
    if forward_lowest:
        parts.append("Forward sits lowest because its denominator is the largest and most "
                     "optimistic.")
    if cape_highest:
        parts.append("CAPE sits highest because its denominator averages away the recent "
                     "earnings surge.")
    if forward_lowest and cape_highest:
        parts.append("When the three disagree, the gap shows that the market is priced for "
                     "the earnings analysts expect rather than the earnings it has averaged.")
    return " ".join(parts)


def interpret_us_vs_intl_spread(spread_pp: float, rolling_mean_pp: float) -> str:
    """
    Dynamic interpretation of the trailing 12-month US vs International return spread.

    Args:
        spread_pp:       12-month US minus Intl return, in percentage points (+ve = US leads).
        rolling_mean_pp: 5-year rolling mean of that spread, in pp.

    Both are differences of returns, so they are stated in percentage points: "4.6%
    below its average of 4.6%" read as a garble when the spread was 0.0 (audit item 5).
    A spread that rounds to zero says the two matched instead of "outperformed by 0.0".
    """
    delta = spread_pp - rolling_mean_pp
    if abs(spread_pp) < 0.05:
        lead = ("Over the trailing 12 months, US equities (SPY) and international developed "
                "(EFA) returned about the same (a spread of 0.0 points).")
    else:
        verb = "outperformed" if spread_pp > 0 else "underperformed"
        lead = (f"Over the trailing 12 months, US equities (SPY) {verb} international "
                f"developed (EFA) by {abs(spread_pp):.1f} percentage points.")
    avg = f"its 5-year rolling average of {rolling_mean_pp:+.1f} points"

    if delta > 10:
        context = (f"That is {delta:.1f} points above {avg}, well into extended "
                   "US-leadership territory. Historically such extremes have mean-reverted via "
                   "valuation convergence and dollar cycle turns, supporting the case for the "
                   "international developed sleeves.")
    elif delta > 3:
        context = (f"That is {delta:.1f} points above {avg}, indicating continued US "
                   "leadership.")
    elif delta > -3:
        context = (f"That is near {avg}: US and international relative performance is close "
                   "to its recent historical norm.")
    elif delta > -10:
        context = (f"That is {abs(delta):.1f} points below {avg}, consistent with "
                   "international narrowing the performance gap.")
    else:
        context = (f"That is {abs(delta):.1f} points below {avg}, a strong reversal in "
                   "international's favor, consistent with the valuation mean-reversion thesis "
                   "underlying the developed-international allocation.")
    return f"{lead} {context}"


def interpret_nfci(value: float) -> str:
    """Banded interpretation of the Chicago Fed National Financial Conditions Index.

    NFCI is standardized (mean 0, std 1): POSITIVE = financial conditions TIGHTER
    than the historical average, NEGATIVE = LOOSER, near-zero = around average.
    Crisis peaks run well above +1; sustained easy-money regimes sit below zero.
    The sign convention is the opposite of a valuation percentile — high NFCI is
    "tight/stressed," not "expensive."
    """
    if value >= 0.5:
        return (
            f"NFCI at {value:+.2f} signals financial conditions materially tighter than the "
            "historical average: elevated composite stress across money, debt, equity, and "
            "shadow-banking markets. Tight conditions historically precede credit-spread widening "
            "and pressure on risk assets, favoring a quality bias in the equity sleeves."
        )
    if value <= -0.5:
        return (
            f"NFCI at {value:+.2f} signals financial conditions materially looser than the "
            "historical average: accommodative composite conditions across money, debt, equity, "
            "and shadow-banking markets, historically supportive of risk assets."
        )
    lean = (
        "leaning slightly tighter than" if value > 0
        else "leaning slightly looser than" if value < 0
        else "right at"
    )
    return (
        f"NFCI at {value:+.2f} is around the historical average ({lean} the long-run norm); "
        "financial conditions are neither notably tight nor notably loose."
    )


def format_ur_delta(delta_bps: float) -> str:
    """Format the unemployment rate year-over-year delta for display.

    Args:
        delta_bps: change in bps of percentage points (current − year_ago) × 100.
    Returns:
        Human-readable string, e.g. "+20 bps from one year ago" or "Flat vs one year ago".
    """
    rounded = round(delta_bps)
    if abs(rounded) < 1:
        return "Flat vs one year ago"
    sign = "+" if rounded > 0 else ""
    return f"{sign}{rounded} bps from one year ago"
