"""Shared test fixtures — chiefly the DB-pinning fixtures.

WHY THIS EXISTS
---------------
The app resolves its mode from the repo-root .env (TRACKER_MODE=personal) so a
normal local run correctly targets the personal book — that is correct and must
not change. But it makes .env the ambient default for the WHOLE test suite too,
and mode is frozen at import: src.config._resolved_mode and src.db.DB_PATH are
both computed once when those modules load, so setting TRACKER_MODE (or the inert
DB_PATH) in os.environ AFTER import does nothing. A test that "wants demo" via
os.environ.setdefault was silently reading the personal book — the invisible
ambient state behind five contradictory baselines.

`use_demo_db` / `use_personal_db` OVERRIDE that frozen state explicitly and
restore it after the test, so a test's DB is a property of the test, not of
whatever the shell exported. TRACKER_MODE is the real knob; DB_PATH the env var
is inert and is deliberately not used here.
"""
import atexit
import functools
import os
import sqlite3
import sys
import shutil
import tempfile
import threading
import time
import traceback
import warnings
from contextlib import contextmanager
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent

# The demo app's runtime cache (src.db.runtime_cache_path) defaults to a file in the
# OS temp directory, shared with any local demo run. A test that runs app.py, in
# process or in a subprocess (which inherits this environment), must neither read
# what a local run fetched nor leave its own writes there: one private file per
# session instead (#368).
#
# THE RUN REMOVES WHAT IT MAKES IN TEMP (#715). Every interpreter that imports this file
# made that folder and none removed it, and the PDF tests' Chrome (kaleido) left its
# scoped_dir folders and extension downloads in the OS temp directory. One CI-style run
# at 970ff99 left 8 of the folders (142 MiB), 17 scoped_dir folders (497 MiB) and 51 of
# Chrome's .tmp files (150 MiB) on December 28, 2026. So the folder is this interpreter's
# own temp folder: the runtime cache sits in it, and so does CHILD_TEMP, which TMP, TEMP
# and TMPDIR name for every process this one starts. Chrome is given a copy of this
# environment when it starts, so whatever it leaves is this run's and nobody else's. This
# process's own temp files stay where they were: tempfile is pinned to the OS temp
# directory, which TRACKER_TEST_SYSTEM_TEMP carries to the interpreters this one starts.
# The folder is removed when the interpreter exits, by atexit: a pytest session, an xdist
# worker and an interpreter that imports this file outside pytest all run it
# (tests/test_run_temp.py).
SYSTEM_TEMP = os.environ.get("TRACKER_TEST_SYSTEM_TEMP") or tempfile.gettempdir()
tempfile.tempdir = SYSTEM_TEMP
os.environ["TRACKER_TEST_SYSTEM_TEMP"] = SYSTEM_TEMP
RUN_TEMP = Path(tempfile.mkdtemp(prefix="demo-runtime-cache-"))
os.environ["DEMO_RUNTIME_CACHE"] = str(RUN_TEMP / "demo_runtime_cache.db")
CHILD_TEMP = RUN_TEMP / "child-processes"
CHILD_TEMP.mkdir()
for _name in ("TMP", "TEMP", "TMPDIR"):
    os.environ[_name] = str(CHILD_TEMP)


def remove_run_temp() -> "list[str]":
    """Remove RUN_TEMP, and return one line per entry that could not be removed (a file
    still open: on Windows, one a process this run started still holds)."""
    failures: "list[str]" = []

    def _record(func, p, exc_info):
        failures.append(f"{p}: {type(exc_info[1]).__name__}: {exc_info[1]}")

    if RUN_TEMP.exists():
        shutil.rmtree(RUN_TEMP, onerror=_record)
    return failures


def _remove_run_temp_reporting() -> None:
    failures = remove_run_temp()
    if failures:
        print("\ntest-run temp folder cleanup left entries in use (#715):\n  "
              + "\n  ".join(failures), file=sys.__stderr__)


atexit.register(_remove_run_temp_reporting)

# The demo's daily price refresh never runs in the suite: tests keep reading
# fixed data (#368 item 3). A test of the refresh turns it on for itself.
os.environ["DEMO_DAILY_FETCH"] = "0"
# Nor does the Macro page's background FRED warm (audit item 15f). A test that turned
# the fetch timer on for the price refresh used to start it too, and the thread outlived
# that test by 17 more, running their migrations against their own databases (#429).
# The warm's own tests turn it on for themselves.
os.environ["DEMO_FRED_WARM"] = "0"
# Nor does a refresh ask the provider again for closes a book lacks (#501): the demo's
# refresh and a personal page load would each fetch for whatever book a test points at,
# and write into it. Its own tests turn it on for themselves.
os.environ["PRICE_GAP_REASK"] = "0"

# The demo answers a page that breaks with a sentence and a line in its log
# (src.ui_helpers.show_page_failure). Here the error is raised, so that every test that
# asserts ``not at.exception`` still sees it; tests/test_page_failure.py turns it on.
os.environ["DEMO_HIDE_ERRORS"] = "0"

# ══════════════════════════════════════════════════════════════════════════════
# TRACKED-DB WRITE REDIRECT (GitHub #227)
# ══════════════════════════════════════════════════════════════════════════════
#
# A suite run WRITES the committed books. Measured 2026-08-19 by wrapping
# sqlite3.connect over a full run: 2,228 write-mode opens of a tracked DB against
# 4 read-only ones, and 1,118 mutating statements.
#
# THE PART THAT WAS INVISIBLE. Only 714 of those statements touch prices or
# dividends. The other 404 are idempotent upserts and conditional creates —
# INSERT securities (65), INSERT fund_compositions (20), INSERT accounts (6),
# UPDATE accounts, ALTER/DROP from the #232 migration, and 293
# CREATE ... IF NOT EXISTS. They leave content hashes UNMOVED, so
# tools/fingerprint_db.py reports IDENTICAL while they happen. Nine consecutive
# sessions read that as "nothing happened"; it only ever meant "nothing
# DETECTABLE happened".
#
# The sharpest instance: importing app.py runs the full personal bootstrap
# against the real data/tracker.db and reseeds securities, fund_compositions and
# accounts (app.py:27 -> src/bootstrap.py:216-245). A collection side effect
# reseeding the live book.
#
# WHAT THIS COVERS: write-mode opens of data/*.db that go through
# sqlite3.connect. That is the whole write channel for this codebase's own code
# AND for tests — get_connection alone would miss 16 direct sqlite3.connect calls
# in tests and every tools/migrate_* path.
#
# WHAT THIS DOES NOT COVER — stated because the existence of a redirect otherwise
# reads as coverage:
#
#   1. shutil.copy OF THE FILE. tests/test_attribution.py:1176,1302 reach the
#      real DB by copying the file, not by connecting, so nothing here sees them.
#      Their guards-up failure (#173) is the LIVE CANARY for exactly this class
#      and is expected to keep failing. Do not "fix" it here.
#   2. SUBPROCESS WRITES. tests/test_imports.py spawns interpreters; an
#      in-process patch cannot reach them. The census is a lower bound.
#   3. THE CSV CHANNEL. src/factors.py:628 writes tracked data/cache/ff_*.csv
#      (#167). Not a database, not visible from here.
#
# AND THE CAVEAT THAT OUTLIVES ALL THREE: this proves the tracked FILE is
# untouched. It does NOT stop the 404 non-price statements — they still execute,
# against the copy. Nothing here has eliminated a single write; it has relocated
# them.
#
# WHY tools/fingerprint_db.py STAYS. Three guards, three disjoint blind spots:
#   - this redirect       sees sqlite writes; blind to CSV and to file copies
#   - the builtins.open trap in tests/test_market_data_immutability.py sees CSV
#     and parquet writes; blind to sqlite, which opens files in C and never goes
#     through builtins.open — and its tracked set explicitly filters out *.db
#   - fingerprint_db      sees demo.db CONTENT after the fact; blind to the other
#     13 tracked files under data/, and to any write that is idempotent
# None subsumes another. Keep running the fingerprint.

_KILL_SWITCH = "TRACKER_TEST_NO_DB_REDIRECT"
_REAL_DB_MARKER = "real_tracked_db"

_TRACKED_DBS = {p.resolve() for p in (_ROOT / "data").glob("*.db")}

_real_connect = sqlite3.connect
_redirect_copies: "dict[Path, Path]" = {}
_redirect_dir: "Path | None" = None
_allow_real_db = False
_installed = False


def _redirect_disabled() -> bool:
    return bool(os.environ.get(_KILL_SWITCH))


def _classify(target, kwargs):
    """(resolved path or None, is_write_mode).

    A read-only URI must NEVER be redirected: it wants the real book and cannot
    harm it. Misclassifying one is the failure mode this whole change could
    introduce — a test silently reading a copy — so the read-only forms are
    matched explicitly and everything else is treated as writable.
    """
    s = str(target)
    if kwargs.get("uri") or s.startswith("file:"):
        head, _, query = s.partition("?")
        raw = head[5:] if head.startswith("file:") else head
        if "mode=ro" in query or "immutable=1" in query:
            try:
                return Path(raw).resolve(), False
            except (OSError, ValueError):
                return None, False
        try:
            return Path(raw).resolve(), True
        except (OSError, ValueError):
            return None, False
    try:
        return Path(s).resolve(), True   # a plain path opens read/write
    except (OSError, ValueError):
        return None, False               # ':memory:', an fd, something exotic


def _copy_for(path: Path) -> Path:
    global _redirect_dir
    if path not in _redirect_copies:
        if _redirect_dir is None:
            _redirect_dir = Path(tempfile.mkdtemp(prefix="tracked_db_redirect_"))
        dst = _redirect_dir / path.name
        # copyfile + explicit chmod, never shutil.copy: the source is read-only
        # whenever guards are up, and copy would carry that bit onto the copy and
        # reproduce #173 inside the fix.
        shutil.copyfile(path, dst)
        os.chmod(dst, 0o644)
        _redirect_copies[path] = dst
    return _redirect_copies[path]


# LEAK DETECTION, DETERMINISTIC (#340). Every connection the redirect opens is held
# here by a STRONG reference, with the phase it was opened in and the test that
# opened it. Before this, a leaked connection was caught only if garbage collection
# had not yet closed it by session end: a short run reported test_seed's leak and
# the full suite, where GC ran first, reported clean. Python 3.11's sqlite3 emits no
# ResourceWarning for an unclosed connection (that arrived in 3.13), so there is no
# warning to promote to an error. Holding the reference means GC cannot close the
# leak before it is checked. Never gc.collect() before a check: that closes the leak
# and hides it.
_open_redirected: "list[tuple[sqlite3.Connection, str, str]]" = []
_phase = "collection"
_current_test = "<collection>"


def _is_open(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("SELECT 1")
        return True
    except sqlite3.ProgrammingError:
        return False


def _redirecting_connect(target, *args, **kwargs):
    path, is_write = _classify(target, kwargs)
    if path is None or path not in _TRACKED_DBS or not is_write or _allow_real_db:
        return _real_connect(target, *args, **kwargs)
    conn = _real_connect(str(_copy_for(path)), *args, **kwargs)
    _open_redirected.append((conn, _phase, _current_test))
    return conn


def _take_leaks(select) -> "list[str]":
    """Close and return every still-open registered connection that `select` picks,
    and drop every closed one, so the registry stays small over a full run."""
    leaks, keep = [], []
    for conn, phase, test in _open_redirected:
        if not _is_open(conn):
            continue
        if select(phase, test):
            leaks.append(f"{test} ({phase})")
            conn.close()
        else:
            keep.append((conn, phase, test))
    _open_redirected[:] = keep
    return leaks


# Installed at MODULE BODY, not in a fixture or hook, and that is deliberate: the
# #232 migration writes fire during COLLECTION (src/db.py:155-156 via a
# module-level import), before any fixture exists. A session fixture would be too
# late for the very writes that make guards-up collection impossible.
if not _installed and not _redirect_disabled():
    sqlite3.connect = _redirecting_connect
    _installed = True

if _redirect_disabled():
    warnings.warn(
        f"{_KILL_SWITCH} is set: tracked-DB write redirect is OFF. This run CAN "
        "write data/demo.db and data/tracker.db. Intended only for the A/B "
        "verification in PR #227; unset it.",
        RuntimeWarning, stacklevel=2,
    )


# ══════════════════════════════════════════════════════════════════════════════
# TRACKED-DATA CONTENT BACKSTOP (GitHub #271)
# ══════════════════════════════════════════════════════════════════════════════
#
# THE ONLY GUARD HERE WHOSE COVERAGE IS NOT A LIST OF CALL SURFACES.
#
# Every other protection patches a surface someone had to think of — the redirect
# above patches sqlite3.connect, tests/test_market_data_immutability.py patches
# builtins.open (and now io.open / os.replace / os.rename). Each covers exactly
# what was enumerated, and enumeration has already failed once: measured
# 2026-08-19, `io.open`, `pathlib.Path.write_text`/`write_bytes` and `os.replace`
# all bypassed the builtins.open trap. Path(...).write_text(...) — the most
# idiomatic file write in Python — walked straight past it.
#
# This one watches CONTENT instead, so it catches a write regardless of the
# surface used, including one nobody enumerated, and including one made by a
# SUBPROCESS that no in-process patch can reach.
#
# TWO TIERS, because the costs differ by 25x (measured over 1876 tests):
#   per-test   stat() size + mtime_ns on all 14 files      3.2 s total  -> names
#              the culprit test, which a session check cannot
#   per-session sha256 of all 14 files, start and end      44 ms total  -> the
#              authoritative check; catches a content change even if stat matched
#
# Hashing per-test would cost 82 s on a 300 s suite. Stat-ing per-session would
# name nothing. Neither tier is redundant.
#
# IT WATCHES ALL 14 `git ls-files data` ENTRIES, INCLUDING demo.db — deliberately
# wider than the write_trap set, which excludes *.db. That puts the database
# channel under a non-enumerating check too, so a subprocess DB write, or a run
# with TRACKER_TEST_NO_DB_REDIRECT set, is still caught here. demo.db is 28.3 MB
# of the 30.7 MB total, which is exactly why it can only be hashed per session.
#
# WHAT IT DOES NOT DO: it does not tell you WHICH LINE wrote, and it cannot refuse
# the write. That is write_trap's job and the reason both exist. The count is now
# three enumerating guards plus one non-enumerating backstop.

_BACKSTOP_OFF = "TRACKER_TEST_NO_DATA_BACKSTOP"


def _tracked_data_paths():
    import subprocess
    try:
        out = subprocess.run(["git", "ls-files", "data"], cwd=str(_ROOT),
                             capture_output=True, text=True, timeout=30).stdout.split()
    except Exception:
        return []
    return [p for p in (_ROOT / q for q in out if q.strip()) if p.exists()]


def _stat_snapshot(paths):
    snap = {}
    for p in paths:
        try:
            st = p.stat()
            snap[p] = (st.st_size, st.st_mtime_ns)
        except OSError:
            snap[p] = None
    return snap


def _hash_snapshot(paths):
    import hashlib
    snap = {}
    for p in paths:
        try:
            snap[p] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            snap[p] = None
    return snap


_TRACKED_DATA = _tracked_data_paths()
_stat_baseline = {}


@pytest.fixture(scope="session", autouse=True)
def _tracked_data_content_backstop():
    """Session bookend: sha256 every tracked data file before and after."""
    if os.environ.get(_BACKSTOP_OFF) or not _TRACKED_DATA:
        yield
        return
    before = _hash_snapshot(_TRACKED_DATA)
    yield
    after = _hash_snapshot(_TRACKED_DATA)
    moved = [p for p in _TRACKED_DATA if before.get(p) != after.get(p)]
    assert not moved, (
        "tracked data files CHANGED during this session: "
        f"{[str(p.relative_to(_ROOT)) for p in moved]}. Something wrote a "
        "committed input. The per-test tripwire above should name the test; if it "
        "did not, the write came from a subprocess or from outside a test."
    )


@pytest.fixture(autouse=True)
def _no_live_marks_carried_between_tests(monkeypatch):
    """Each test starts with an empty record of the open-session bars served.

    src.prices keeps that record per process (_LIVE_MARKS), as a Streamlit server
    needs: the banner reads it to say a current value includes today's unsettled
    price (#160, audit item 4i). In a test process it carried a bar one test served
    into every later banner. 19 banner tests went red in the full suite and none
    alone, so the reset is autouse: a test that forgets it cannot leak."""
    import src.prices as prices
    monkeypatch.setattr(prices, "_LIVE_MARKS", {})


def _forget_cached_pages() -> None:
    """Drop what pages cached. Their loaders are keyed by date and not by the book behind
    it, so a copy's figures would answer for the committed book."""
    if "streamlit" in sys.modules:
        import streamlit as st
        st.cache_data.clear()


@pytest.fixture(autouse=True)
def _no_cached_page_left_by_another_book(monkeypatch):
    """A test that pointed the app at another book clears the pages' cache as it ends.

    tests/render/test_coverage_markers_render.py renders Performance on a copy with
    holdings unpriced. Its cached loads outlived it, and the next module in the same
    process rendered the committed book from them: three checks failed in one order of
    files and passed alone (December 2026). Asking for monkeypatch makes this end before
    the patch is undone, so a changed DB_PATH can still be seen."""
    import src.db as db
    before = db.DB_PATH
    yield
    if db.DB_PATH != before:
        _forget_cached_pages()


@pytest.fixture(autouse=True)
def _no_gap_fetch_failures_carried_between_tests():
    """Each test starts, and ends, with no failed gap fetch on record (#637).

    src.prices keeps that record per process, as the banner and the half-hour retry
    need. In a test process one test's blocked fetch would skip a later test's fetch of
    the same window and reach its banner, so the reset is autouse, as the live marks'
    is above. The record is CLEARED IN PLACE, before and after each test, rather than
    swapped for the test's duration: a module-scoped fixture renders outside any one
    test, and a failure it recorded into the swapped-out record outlived its module.
    The next module's render then skipped fetches the record said had failed (an SAA
    weight moved 0.1 and a page rendered no metrics, in one -n 4 run).

    The windows the provider answered hold no data are cleared the same way (#644): a
    remembered answer would skip a later test's fetch of the same window. So are the
    dividends an answer sent that could not be read (#642): one would reach a later
    test's banner and refuse its lock."""
    import src.prices as prices
    prices._GAP_FAILURES.clear()
    prices._reset_no_data_memo()
    prices._reset_unread_dividends()
    yield
    prices._GAP_FAILURES.clear()
    prices._reset_no_data_memo()
    prices._reset_unread_dividends()


@pytest.fixture(autouse=True)
def _tracked_data_tripwire(request):
    """Per-test: stat-based, so it can name the culprit for ~1% of runtime.

    On a hit the baseline is UPDATED as well as reported, so only the test that
    actually wrote fails — otherwise every subsequent test fails against a moved
    baseline and the real culprit is buried in 1800 identical failures.
    """
    if os.environ.get(_BACKSTOP_OFF) or not _TRACKED_DATA:
        yield
        return
    global _stat_baseline
    if not _stat_baseline:
        _stat_baseline = _stat_snapshot(_TRACKED_DATA)
    yield
    after = _stat_snapshot(_TRACKED_DATA)
    moved = [p for p in _TRACKED_DATA if _stat_baseline.get(p) != after.get(p)]
    if moved:
        _stat_baseline = after
        raise AssertionError(
            f"{request.node.nodeid} wrote tracked data file(s): "
            f"{[str(p.relative_to(_ROOT)) for p in moved]}. Committed inputs are "
            "read-only to runtime code and to tests; refresh is "
            "tools/refresh_market_data.py's job."
        )


def pytest_report_header(config):
    """A kill-switch whose only signal is a CI assertion is invisible locally,
    and a local green run with protection off is what teaches someone to leave it
    set. So it announces itself in the header of every run."""
    if _redirect_disabled():
        return [
            "!" * 78,
            f"!! {_KILL_SWITCH} IS SET — tracked-DB write redirect is OFF.",
            "!! This run can write data/demo.db and data/tracker.db.",
            "!! Restore protection by unsetting it. See tests/conftest.py (#227).",
            "!" * 78,
        ]
    return [f"tracked-DB write redirect: ON ({len(_TRACKED_DBS)} book(s) protected)"]


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        f"{_REAL_DB_MARKER}: this test needs the REAL tracked database, not the "
        "per-session copy. The 2026-08-19 census found NO test that needs this; "
        "the set should stay visibly empty. Do not add without measuring.",
    )


# ══════════════════════════════════════════════════════════════════════════════
# NO THREAD OUTLIVES THE TEST THAT STARTED IT (#429)
# ══════════════════════════════════════════════════════════════════════════════
#
# A thread left running reads module globals that later tests repoint. The FRED warm
# one test started was still alive 17 tests later; between series it opened
# get_connection(), which reads db.DB_PATH at call time, so it ran _auto_migrate on
# THAT test's fresh database while the test ran its own. One full run failed with
# "duplicate column name".
#
# So a thread alive after a test's teardown that was not alive before its setup fails
# that test, with no grace period: a thread that happens to finish quickly has still
# outlived its test, and whether it finishes quickly depends on the machine (without a
# FRED key the warm fails fast and ends within half a second; with one, on #429's
# local run, it was still alive 17 tests later). The thread is then joined, only so the failure cannot run into the next
# test. Measured 2026-09-27 over the CI-style suite (2629 tests): 4 tests left a thread
# alive at teardown, 3 of them the PDF's chart render below and 1 the warm.
#
# THREE EXCEPTIONS to the no-grace-period rule. A chart export's own threads are the
# second, below EXPORT_PACKAGES (#698), and Streamlit's script thread with its run over
# is the third, below SCRIPT_THREAD_NAME (#741). The first (decided by the owner on
# October 17, 2026, #635): a threading.Timer already cancelled when it is reported, its
# finished event set, is joined and fails only if it is still alive after the join. A
# cancelled Timer can never start its function, so it is not the hazard this check exists
# for. What is left of it is a wait that has already returned, and it ends at once on any
# machine.
# Streamlit's st.spinner, which st.cache_data shows by default, starts one and cancels
# it on exit. A page render under AppTest left one alive in the instant before it ended,
# and failed CI on a test whose body passed (#635). Whether it is cancelled is read when
# it is reported, before the join, so a Timer never cancelled fails as any thread does,
# even one that fires and ends within the join. A Timer cancelled while its function
# runs is joined like the rest and fails if the join does not end it. thread_target
# names a Timer by the function it schedules.
#
# Allowed to outlive, each for a stated reason. Anything else fails by default, so the
# next background thread is caught without anyone having to list it first.
ABANDONED_EXPORT = "src.reports._render_chart_to_png.<locals>._render"
THREADS_ALLOWED_TO_OUTLIVE = {
    # The PDF's chart render waits for kaleido 60 s for the first export a process makes
    # and 25 s for every later one (src.reports._export_wait_seconds, #698), then abandons
    # the thread by design (a hung kaleido on Windows). It holds the figure and its own
    # result list, nothing else: no database, no module state.
    ABANDONED_EXPORT:
        "abandoned when its join ends with kaleido still running; touches no shared state",
    # kaleido 0.2.1's stderr reader (kaleido.scopes.base.BaseScope._collect_standard_error)
    # was allowed here too. kaleido 1.5.0 (#567) runs each export on threads of its own,
    # kaleido's, choreographer's and logistro's, and some can still be alive when the
    # export has returned. They are not listed here: EXPORT_PACKAGES below says when they
    # may outlive a test.
}

# A CHART EXPORT'S OWN THREADS (decided by the owner on October 28, 2026, #698). A thread
# whose target lives in one of EXPORT_PACKAGES, read by thread_target when it is
# reported, is an export's: kaleido's run thread, choreographer's thread pools or
# logistro's pipe reader. Two rules let one outlive its test, and every other thread
# fails as before:
# - one reported is joined, and passes if it has ended by the end of its join, as a
#   cancelled Timer does. An export that has returned can leave choreographer's close
#   pool winding down;
# - one alive beside an abandoned _render is not reported: it is that abandoned export,
#   still running, and it may outlive its test only while the _render is alive with it.
# Measured on GitHub's runner over three CI runs, while every export waited 25 s (#698):
# 48 exports took 1.58 to 12.17 s, and none was abandoned. Each run's slowest, 9.03 to
# 12.17 s, was the first export its worker process made. 7 of the 48 returned with one to
# three of choreographer's close-pool threads alive, each ending 2 to 3 ms later. On
# #697's CI run eight of an export's threads were alive at teardown, kaleido's run
# thread among them, which is alive only mid-export: the export had outlived its 25 s
# join, and its threads failed a test whose body passed.
EXPORT_PACKAGES = ("kaleido", "choreographer", "logistro")

# STREAMLIT'S SCRIPT THREAD WITH ITS RUN OVER (decided by the owner on November 19, 2026,
# #741, for the case the source below shows). AppTest runs a page on a thread of
# Streamlit's, named SCRIPT_THREAD_NAME, and returns before that thread exits. Read in
# streamlit 1.57.0, the pinned version:
# - testing/v1/app_test.py, AppTest._run: each run makes a LocalScriptRunner and returns
#   when its run() does. Nothing joins the thread.
# - testing/v1/local_script_runner.py, LocalScriptRunner.run: returns as soon as
#   require_widgets_deltas sees script_stopped(), a SHUTDOWN event recorded.
# - runtime/scriptrunner/script_runner.py, ScriptRunner._run_script_thread: runs the page
#   in a loop until on_scriptrunner_ready returns a STOP request, then sends SHUTDOWN as
#   its last statement.
# - runtime/scriptrunner_utils/script_requests.py, ScriptRequests: on_scriptrunner_ready
#   returns STOP only with no rerun pending, and sets the state to STOP. request_rerun
#   refuses every request in that state. A rerun, a fragment and a widget callback each
#   run only through a rerun request, so none can run after it.
# So a script thread whose runner has recorded SHUTDOWN runs no page code again: what is
# left is the return from _run_script_thread and the thread's own exit. One is joined
# and fails only if it is still alive after the join, as a cancelled Timer does. Main's
# push run for #740 failed on one whose target was already gone (CPython's Thread.run
# deletes _target as it returns, so thread_target named it threading.Thread), on a test
# whose body passed (#741). Whether its run is over is read when it is reported, before
# the join: its target gone, or its runner's script_stopped(). A script thread reported
# while its page still runs fails as any thread does, even one that ends within the join.
SCRIPT_THREAD_NAME = "ScriptRunner.scriptThread"
SCRIPT_THREAD_TARGET = ("streamlit.runtime.scriptrunner.script_runner."
                        "ScriptRunner._run_script_thread")
_THREAD_JOIN_SECONDS = 5.0
_threads_before: "set[threading.Thread]" = set()


def thread_target(t: threading.Thread) -> str:
    """What a thread runs: its target, or for a Timer the function it schedules. Read
    it before a join: a finished thread no longer holds its target."""
    if isinstance(t, threading.Timer):
        fn = getattr(t, "function", None)
    else:
        fn = getattr(t, "_target", None)
    if fn is None:
        return f"{type(t).__module__}.{type(t).__qualname__}"
    return f"{getattr(fn, '__module__', '?')}.{getattr(fn, '__qualname__', repr(fn))}"


def in_an_export(t: threading.Thread) -> bool:
    """A thread whose target lives in kaleido, choreographer or logistro (#698)."""
    return thread_target(t).split(".", 1)[0] in EXPORT_PACKAGES


def threads_outliving(before: "set[threading.Thread]",
                      threads: "list[threading.Thread] | None" = None,
                      ) -> "list[threading.Thread]":
    """Threads alive now that were not in ``before`` and are not allowed to outlive. An
    export's thread is not reported while an abandoned _render is alive with it (#698).
    ``threads`` is every thread alive, threading.enumerate(), unless a test names them."""
    alive = [t for t in (threading.enumerate() if threads is None else threads)
             if t.is_alive()]
    abandoned = any(thread_target(t) == ABANDONED_EXPORT for t in alive)
    return [t for t in alive
            if t not in before and thread_target(t) not in THREADS_ALLOWED_TO_OUTLIVE
            and not (abandoned and in_an_export(t))]


def join_for_cleanup(threads: "list[threading.Thread]",
                     seconds: float = _THREAD_JOIN_SECONDS) -> None:
    deadline = time.monotonic() + seconds
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))


def cancelled_timer(t: threading.Thread) -> bool:
    """A threading.Timer whose finished event is set: it can never start its function."""
    finished = getattr(t, "finished", None)
    return isinstance(t, threading.Timer) and finished is not None and finished.is_set()


def finished_script_thread(t: threading.Thread) -> bool:
    """Streamlit's script thread with its run over (#741): its target has returned, or
    its runner has recorded SHUTDOWN, the event AppTest returns on."""
    if t.name != SCRIPT_THREAD_NAME:
        return False
    from streamlit.runtime.scriptrunner_utils.script_run_context import (
        SCRIPT_RUN_CONTEXT_ATTR_NAME, ScriptRunContext)
    if not isinstance(getattr(t, SCRIPT_RUN_CONTEXT_ATTR_NAME, None), ScriptRunContext):
        return False
    target = getattr(t, "_target", None)
    if target is None:
        return True  # Thread.run deletes its target as it returns
    stopped = getattr(getattr(target, "__self__", None), "script_stopped", None)
    return (thread_target(t) == SCRIPT_THREAD_TARGET and callable(stopped)
            and stopped() is True)


def fails_after_join(alive: "list[threading.Thread]",
                     seconds: float = _THREAD_JOIN_SECONDS) -> "list[threading.Thread]":
    """Of the threads threads_outliving reported, the ones that fail the test. Each is
    joined first, so a failure cannot run into the next test. Every one fails, however
    soon it ends, except three that pass once they have ended by the end of the join: a
    Timer cancelled when reported (#635), a chart export's own thread (#698), and
    Streamlit's script thread with its run over (#741). Each is read before the join: a
    finished thread no longer holds its target."""
    excused = [t for t in alive
               if cancelled_timer(t) or in_an_export(t) or finished_script_thread(t)]
    join_for_cleanup(excused + [t for t in alive if t not in excused], seconds)
    return [t for t in alive if t not in excused or t.is_alive()]


def thread_stacks(threads: "list[threading.Thread]") -> "dict[threading.Thread, str]":
    """Each thread's stack as it stands now. Read when the threads are reported, before
    the join, so a failure shows what each was doing as its test ended (#741)."""
    frames = sys._current_frames()
    return {t: ("".join(traceback.format_stack(frames[t.ident])) if t.ident in frames
                else "  (none: it had ended)\n")
            for t in threads}


def outlived_threads_fail(nodeid: str, before: "set[threading.Thread]",
                          seconds: float = _THREAD_JOIN_SECONDS) -> None:
    """The teardown check (#429): raise when a thread the test left fails
    fails_after_join, naming each one with its stack as it was reported."""
    alive = threads_outliving(before)
    named = {t: (t.name, thread_target(t)) for t in alive}
    stacks = thread_stacks(alive)
    failing = fails_after_join(alive, seconds)
    if failing:
        raise AssertionError(
            f"{nodeid} left {len(failing)} thread(s) running past its teardown: "
            f"{[named[t] for t in failing]}. A thread that outlives its test reads "
            "globals later tests repoint (db.DB_PATH) and acts on their databases "
            "(#429). Join it before the test ends, or keep the test from starting it."
            + "".join(f"\n\nStack of {named[t]} when reported:\n{stacks[t]}"
                      for t in failing))


# ══════════════════════════════════════════════════════════════════════════════
# EVERY REAL CHART EXPORT IS TIMED, AND THE RUN PRINTS THE TIMES (#698)
# ══════════════════════════════════════════════════════════════════════════════
#
# src.reports waits 60 s for the first chart export a process makes and 25 s for every
# later one. How near an export comes to its wait shows only where it is printed, so
# each call of src.reports._render_chart_to_png that reaches plotly's own pio.to_image is
# timed, and the terminal summary prints every process's first export, its slowest, and
# any export that returned no image. A test that stubs the render or pio.to_image makes
# no export and is not timed. Under xdist each worker hands its times to the controller
# in workeroutput.
_chart_exports: "list[dict]" = []
_chart_exports_by_worker: "dict[str, list[dict]]" = {}
_chart_exports_timed = False


def time_chart_exports() -> None:
    """Wrap src.reports._render_chart_to_png, once, as soon as it is imported."""
    global _chart_exports_timed
    reports = sys.modules.get("src.reports")
    if _chart_exports_timed or reports is None:
        return
    render = reports._render_chart_to_png

    @functools.wraps(render)
    def timed(*args, **kwargs):
        if not getattr(reports.pio.to_image, "__module__", "").startswith("plotly."):
            return render(*args, **kwargs)
        first = not reports._first_export_made
        start = time.monotonic()
        png = render(*args, **kwargs)
        _chart_exports.append({
            "test": _current_test, "first": first, "seconds": time.monotonic() - start,
            "wait": (reports.FIRST_EXPORT_WAIT_SECONDS if first
                     else reports.EXPORT_WAIT_SECONDS),
            "image": png is not None})
        return png

    reports._render_chart_to_png = timed
    _chart_exports_timed = True


def chart_export_lines(by_process: "dict[str, list[dict]]") -> "list[str]":
    """The terminal summary's lines for the chart exports each process timed: none when
    no process made one."""
    exports = [(p, e) for p, es in sorted(by_process.items()) for e in es]
    if not exports:
        return []

    def took(e: dict) -> str:
        return f"{e['seconds']:.2f} s of its {e['wait']} s"

    lines = []
    for p, es in sorted(by_process.items()):
        if es:
            first = [e for e in es if e["first"]]
            slowest = max(es, key=lambda e: e["seconds"])
            lines.append(f"{p}: {len(es)} export(s); first "
                         f"{took(first[0]) if first else 'none timed'}; "
                         f"slowest {took(slowest)}")
    p, e = max(exports, key=lambda pe: pe[1]["seconds"])
    lines.append(f"slowest of all: {took(e)}, {p}'s {'first' if e['first'] else 'later'} "
                 f"export, in {e['test']}")
    lines += [f"returned no image: {p}, {took(e)}, in {e['test']}"
              for p, e in exports if not e["image"]]
    return lines


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """xdist, on the controller: keep the chart export times a worker timed."""
    out = getattr(node, "workeroutput", None) or {}
    _chart_exports_by_worker[node.workerinput["workerid"]] = out.get("chart_exports", [])


# ══════════════════════════════════════════════════════════════════════════════
# NO TEST LEAVES THE GAP-FETCH SWITCH CHANGED (#663)
# ══════════════════════════════════════════════════════════════════════════════
#
# src.prices._GAP_FETCH says whether a read may fetch a gap the store does not cover. It
# is a module global: the demo's refresh turns it off for the rest of the process
# (demo_refresh.refresh_if_due), and a test that sets it outlives itself unless it puts
# it back. One test set it with set_gap_fetch(False) and never did, and every later test
# on its worker read with the gap fetch off: 8 tests that expect a gap fetch to be asked
# for, or recorded, failed whenever xdist put them after it and passed otherwise (#663).
#
# So it is checked around every test, as the threads are (decided by the owner on October
# 18, 2026): read before setup, compared after the test's own teardown, once its
# monkeypatch is undone. A test that leaves it changed fails, naming itself, and the
# switch is put back first, so the failure cannot run into the next test. Set it with
# monkeypatch.setattr(prices, "_GAP_FETCH", ...), which restores it.
_GAP_FETCH_DEFAULT = True          # src.prices' own, for a test that first imports it
_gap_fetch_before: bool = _GAP_FETCH_DEFAULT


def gap_fetch_switch() -> bool:
    """src.prices._GAP_FETCH now, or its default when src.prices is not imported yet."""
    prices = sys.modules.get("src.prices")
    return _GAP_FETCH_DEFAULT if prices is None else prices._GAP_FETCH


def gap_fetch_switch_left_changed(nodeid: str, before: bool) -> "str | None":
    """None when the switch is as the test found it. Otherwise it is put back to
    ``before``, and the failure is returned, naming the test."""
    after = gap_fetch_switch()
    if after == before:
        return None
    sys.modules["src.prices"]._GAP_FETCH = before
    return (f"{nodeid} left the gap-fetch switch (src.prices._GAP_FETCH) {after} past its "
            f"teardown; it found it {before}. Every later test in the process would read "
            f"with it {after} (#663). Set it with monkeypatch.setattr(prices, "
            f"'_GAP_FETCH', ...), which puts it back. It has been put back to {before}.")


def pytest_runtest_setup(item):
    global _allow_real_db, _phase, _current_test, _threads_before, _gap_fetch_before
    _allow_real_db = item.get_closest_marker(_REAL_DB_MARKER) is not None
    _phase, _current_test = "setup", item.nodeid
    _threads_before = set(threading.enumerate())
    _gap_fetch_before = gap_fetch_switch()
    time_chart_exports()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    global _phase
    _phase = "call"
    yield
    _phase = "teardown"


_LEAK_HEADLINE = "connection to a tracked-book copy left open (#340)"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    global _allow_real_db, _phase
    yield
    _allow_real_db = False
    _phase = "between"
    # Put back first, whatever fails below, so no failure carries it into the next test.
    switch = gap_fetch_switch_left_changed(item.nodeid, _gap_fetch_before)
    # A connection this test's BODY opened must be closed by the end of its own
    # teardown. Setup-phase opens are exempt here (a module- or session-scoped
    # fixture can legitimately hold one across tests); those are checked at
    # session end instead.
    leaks = _take_leaks(lambda phase, test: phase == "call" and test == item.nodeid)
    if leaks:
        raise AssertionError(
            f"{_LEAK_HEADLINE}: {item.nodeid} opened {len(leaks)} connection(s) to a "
            "redirected tracked-DB copy and never closed them. `with sqlite3.connect(...)"
            " as c:` commits but does NOT close; use contextlib.closing or get_connection.")
    outlived_threads_fail(item.nodeid, _threads_before)
    if switch:
        raise AssertionError(switch)


def remove_tree_reporting(path: Path) -> "list[str]":
    """Remove `path`, returning one line per entry that COULD NOT be removed.

    Replaces `rmtree(ignore_errors=True)`, which is how the redirect's copies went
    silently: on Windows a sqlite connection still open at session end blocks the
    delete, the error was swallowed, and copies of the personal book piled up in
    TEMP with nothing reporting it (#307). A failure here is a LEAK — a connection
    to a tracked-book copy outlived the tests — so it is returned for the caller to
    print, never hidden.
    """
    failures: "list[str]" = []

    def _record(func, p, exc_info):
        err = exc_info[1]
        failures.append(f"{p}: {type(err).__name__}: {err}")

    if path.exists():
        shutil.rmtree(path, onerror=_record)
    return failures


def _cleanup_redirect_dir() -> "list[str]":
    global _redirect_dir
    if _redirect_dir is None:
        return []
    failures = remove_tree_reporting(_redirect_dir)
    if not failures:
        _redirect_dir = None
    return failures


_CLEANUP_HEADLINE = "tracked-DB redirect cleanup FAILED — a connection leaked (#307)"
_CLEANUP_EXPLAIN = (
    "These per-session copies hold TRACKED DATA (possibly the personal book) and "
    "could not be removed, so nothing else will remove them. On Windows this means "
    "a sqlite connection to the copy was still open when the session ended."
)


def pytest_collection_finish(session):
    """Run each collected module's one-time capture AFTER collection (so importing a
    test module reads no DB) and BEFORE the first test (so no test's fetch can move
    what is captured). #166: tests/test_attribution.py's holdings frontier. And make the
    demo book as of Q3 2026 for the modules that read it (DEMO_AT_Q3_2026)."""
    seen = set()
    for item in session.items:
        mod = getattr(item, "module", None)
        if mod is None or id(mod) in seen:
            continue
        seen.add(id(mod))
        capture = getattr(mod, "_capture_holdings_frontier", None)
        if capture is not None:
            capture()
        if any(value is DEMO_AT_Q3_2026 for value in vars(mod).values()):
            demo_at_q3_2026()


_session_leaks: "list[str]" = []


def pytest_sessionfinish(session, exitstatus):
    """Session-end leak check for connections opened OUTSIDE a test body (collection,
    fixture setup): still open now means nothing will close them. Fails the run."""
    _session_leaks.extend(_take_leaks(lambda phase, test: True))
    if _session_leaks and session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    workeroutput = getattr(session.config, "workeroutput", None)
    if workeroutput is not None:
        workeroutput["chart_exports"] = _chart_exports


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Clean up HERE rather than only in pytest_unconfigure, because this is the
    last point where a failure can still be printed where the reader looks. The chart
    exports' times are printed first, by the controller only (#698)."""
    if not hasattr(config, "workerinput"):
        lines = chart_export_lines(_chart_exports_by_worker or {"this process": _chart_exports})
        if lines:
            terminalreporter.write_sep("-", "chart exports (#698)")
            for line in lines:
                terminalreporter.write_line(line)
    if _session_leaks:
        terminalreporter.write_sep("!", _LEAK_HEADLINE + " — at session end", red=True)
        for line in _session_leaks:
            terminalreporter.write_line(f"  opened by {line}", red=True)
    failures = _cleanup_redirect_dir()
    if failures:
        terminalreporter.write_sep("!", _CLEANUP_HEADLINE, red=True)
        terminalreporter.write_line(_CLEANUP_EXPLAIN, red=True)
        for line in failures:
            terminalreporter.write_line(f"  {line}", red=True)


def pytest_unconfigure(config):
    global _installed
    if _installed:
        sqlite3.connect = _real_connect
        _installed = False
    # Backstop for a run whose terminal summary never ran: still never silent.
    failures = _cleanup_redirect_dir()
    if failures:
        print(f"\n{_CLEANUP_HEADLINE}\n{_CLEANUP_EXPLAIN}\n  " + "\n  ".join(failures),
              file=sys.__stderr__)


def _pin_mode(monkeypatch, mode: str) -> None:
    """Repoint every import-frozen mode/DB binding to `mode`, restored on teardown.

    src.db.DB_PATH is what get_connection() actually opens; src.config._resolved_mode
    / IS_DEMO drive is_demo()/is_write_enabled(). All three are frozen at import, so
    all three are overridden here — setting the env var alone would be a no-op.
    """
    import src.config as cfg
    import src.db as db

    db_path = _ROOT / "data" / ("demo.db" if mode == "demo" else "tracker.db")
    monkeypatch.setattr(cfg, "_resolved_mode", mode)
    monkeypatch.setattr(cfg, "IS_DEMO", mode == "demo")
    monkeypatch.setattr(db, "DB_PATH", db_path)


@pytest.fixture
def use_demo_db(monkeypatch):
    """Pin this test to the public demo book, overriding .env=personal."""
    _pin_mode(monkeypatch, "demo")
    yield


@pytest.fixture
def use_personal_db(monkeypatch):
    """Pin this test to the personal tracker book explicitly."""
    _pin_mode(monkeypatch, "personal")
    yield


@pytest.fixture
def no_ambient_db(tmp_path, monkeypatch):
    """Repoint src.db.DB_PATH at an EMPTY sqlite file for this test.

    OPT-IN, never autouse: request it in a test's signature to assert that the
    test reaches NO database. The ~50 honest DB-backed tests that legitimately
    read data are untouched — pinning this autouse would break every one of them.

    Why it exists: production scopes reads with the inline idiom
    ``f(..., account_id=get_portfolio_account_id())``. The resolver argument
    evaluates BEFORE a mock intercepts the wrapped call, so patching only the data
    function (``get_holdings_on_date`` / ``get_portfolio_value_series`` / …) does
    NOT stop the DB hit — and against the ambient DB it silently resolves to
    account 1 and the test passes, masking the coupling. Under this fixture the
    resolver instead opens an empty DB with no ``accounts`` table and RAISES,
    turning that silent coupling into a hard failure. Keep it on any unit test that
    mocks its data layer and must not touch a database, so the next instance of the
    same shape fails loudly instead of passing by accident. Pairs with patching the
    resolver at the module boundary (e.g. ``src.factors.get_portfolio_account_id``).
    """
    import src.db as db
    empty = tmp_path / "no_ambient_db.db"          # created on first connect; no schema
    monkeypatch.setattr(db, "DB_PATH", empty)
    monkeypatch.setattr(db, "_migrated_paths", set(), raising=False)
    return empty


# ── What the suite spends its time on (#544) ──────────────────────────────────
# The live pages wait for FRED at most macro.PAGE_WAIT_SECONDS, 15 s. The tests that hold
# FRED until a page gives up waited out the whole 15 s each, 67 s of the CI step's 786 s
# (#544's measurement). They run at this wait instead, and read every bound and every
# message from it, so they prove the same rule at the length the live page does not use.
FRED_TEST_WAIT = 0.5


@pytest.fixture
def short_fred_wait(monkeypatch):
    """macro.PAGE_WAIT_SECONDS at FRED_TEST_WAIT for this test (#544)."""
    import src.macro
    monkeypatch.setattr(src.macro, "PAGE_WAIT_SECONDS", FRED_TEST_WAIT)
    return FRED_TEST_WAIT


def block_network(mp: "pytest.MonkeyPatch") -> None:
    """No network for the rest of this test: every DNS lookup, price fetch and FRED fetch
    raises at once (#544). A real PDF build otherwise reached the network for something
    other than FRED: blocking DNS cut the two PDF-build tests from 14.8 and 9.6 s to
    5.6 and 3.9 s on GitHub's runner, where stubbing FRED alone changed little."""
    import socket
    import src.macro
    import src.prices

    def _offline(*_a, **_k):
        raise OSError("network blocked: this test reads only the book it is given (#544)")

    mp.setattr(socket, "getaddrinfo", _offline)
    mp.setattr(src.prices._SESSION, "get", _offline)
    mp.setattr(src.macro, "fetch_fred_series", _offline)


# ── The FROZEN TEST BOOK (#302, test half) ─────────────────────────────────────
# tests/fixtures/frozen_book.db, built by tools/build_frozen_book.py from the PUBLIC
# demo.db (never tracker.db), in #304's format, trimmed, with nothing date-keyed.
# Render tests that used to copy the owner's real book use this instead, so they
# run in CI and do not depend on the real book or on how stale its prices are.
# ALWAYS through a copy, with the network blocked: a live fetch would append
# today's prices and make the book depend on the date, and an in-place open would
# mutate a committed fixture.
FROZEN_BOOK = _ROOT / "tests" / "fixtures" / "frozen_book.db"


def point_at_frozen_book(mp: "pytest.MonkeyPatch", tmp_dir: Path) -> Path:
    """Copy the frozen book into ``tmp_dir``, point src.db at the copy, and block
    the network, FRED included. Returns the copy's path."""
    import socket
    import src.db
    import src.macro
    import src.prices
    copy = tmp_dir / "frozen_book.db"
    shutil.copyfile(FROZEN_BOOK, copy)
    os.chmod(copy, 0o644)

    def _offline(*_a, **_k):
        raise OSError("network blocked: the frozen book is offline by design (#302)")

    mp.setattr(socket, "getaddrinfo", _offline)
    mp.setattr(src.prices._SESSION, "get", _offline)
    # FRED's client retries a blocked socket for 13 s per series; offline, it fails at
    # once, and the risk-free rate reads the book's stored bill series (audit item 15a).
    mp.setattr(src.macro, "fetch_fred_series", _offline)
    mp.setattr(src.db, "DB_PATH", copy)
    mp.setattr(src.db, "_migrated_paths", set())
    src.prices._reset_trailing_memo()
    lock_with_the_gap_fetch_off(mp)
    return copy


class _LockReadsWithTheGapFetchOff:
    """src.prices as the lock code (src.cache) reads it under lock_with_the_gap_fetch_off:
    get_prices runs with the gap fetch off; everything else is src.prices's own."""

    def __init__(self, prices):
        self._prices = prices

    def __getattr__(self, name):
        return getattr(self._prices, name)

    def get_prices(self, *args, **kwargs):
        saved = self._prices._GAP_FETCH
        self._prices.set_gap_fetch(False)
        try:
            return self._prices.get_prices(*args, **kwargs)
        finally:
            self._prices.set_gap_fetch(saved)


def lock_with_the_gap_fetch_off(mp: "pytest.MonkeyPatch") -> None:
    """For the rest of this test, a fresh quarter lock is taken with the gap fetch off,
    as tools/lock_demo_quarters.py takes the committed book's (#639, decided by the
    owner on October 18, 2026). The frozen book's stored history is its whole record:
    its histories start in 2021, a lock reads from 2020, and offline every fetch of the
    earlier stretch would fail and, by the lock's rule, refuse it. Stubbing an earlier
    history instead would change the book's locks.

    Only the lock code's reads change: src.cache reads prices through its
    ``_prices_module``, which this replaces, so a test that imported the capture before
    pointing at the book is covered too. Reads outside the lock keep the gap fetch as it
    was, so the failure record's own tests still see it."""
    import src.cache
    import src.prices
    mp.setattr(src.cache, "_prices_module", _LockReadsWithTheGapFetchOff(src.prices))


def metadata_dated_inside_q2(mp: "pytest.MonkeyPatch", tmp_dir: Path) -> Path:
    """Serve data/etf_metadata.json with every entry's as_of set to April 15, 2026, for a
    test that takes a FRESH Q2 2026 lock: a file such a lock takes. The committed file
    cannot stand in, since its durations are dated after Q2 and leave a fresh Q2 lock's
    metadata pending (#389). The dates are synthetic; the figures are the committed ones.
    (It served the pre-#455 equity fact sheets until the style box was withdrawn, #468.)"""
    import json
    from src import etf_metadata
    meta = json.loads(Path(etf_metadata.META_PATH).read_text())
    entries = [v for v in meta.values() if isinstance(v, dict)]
    assert entries and all("duration_years" in v for v in entries), (
        "premise: the committed file carries durations only")
    for v in entries:
        v["as_of"] = "2026-04-15"
    out = tmp_dir / "etf_metadata_inside_q2.json"
    out.write_text(json.dumps(meta))
    mp.setattr(etf_metadata, "META_PATH", out)
    return out


# The record tools/restate_demo_gap_record.py appended to each of the five locks #469
# rewrote (#478), as the text it adds: the lock's last key.
GAP_RECORD_APPENDED = (', "gap_corrections": {"restated_on": "2026-09-28", '
                       '"removed": ["VNQ+DBC"]}}')


def before_the_policy_was_held(text: str) -> str:
    """A lock's stored payload as it stood before the book's SAA policy was recorded in it
    (#525): the same text with inputs["policy"] and inputs_through["policy"] removed. A
    lock that holds none is returned as it is. tests/test_locks_hold_the_policy.py pins
    that this is main's lock at 46b5300, byte for byte, so a test that pins what a lock
    held before the policy undoes it with this first."""
    import json
    blob = json.loads(text)
    if "policy" not in (blob.get("inputs") or {}):
        return text
    del blob["inputs"]["policy"]
    del blob["inputs_through"]["policy"]
    return json.dumps(blob)


def record_the_policy(book) -> None:
    """Run tools/hold_policy_in_demo_locks.py on ``book``, a test's copy, over every lock
    it holds: the last step that made the committed locks (#525). A test that rebuilds a
    committed lock by replaying the tools that made it ends with this."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "hold_policy_in_demo_locks", _ROOT / "tools" / "hold_policy_in_demo_locks.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    con = sqlite3.connect(f"file:{Path(book).as_posix()}?mode=ro", uri=True)
    try:
        quarters = [q for (q,) in con.execute("SELECT quarter_id FROM quarter_snapshots")]
    finally:
        con.close()
    assert tool.main(book, quarters=quarters) == 0


def before_the_gap_record(text: str) -> str:
    """A lock's stored payload as it stood before the gap record was appended (#478): the
    same text less the record. A lock that carries none is returned as it is.
    tests/test_gap_rewrite_is_recorded.py pins that this is main's lock at cc9c31d, byte
    for byte, so a test that pins what a lock held before the record undoes it with this
    first. The SAA policy was recorded after it (#525), so that is undone first."""
    text = before_the_policy_was_held(text)
    if text.endswith(GAP_RECORD_APPENDED):
        return text[:-len(GAP_RECORD_APPENDED)] + "}"
    return text


# What the Q3 2026 lock waited on from French when it was taken (October 13, 2026), with
# the date each file ended then, in the order it waited on them. French published
# September, and the three were completed in data/demo.db on October 27, 2026.
Q3_2026_FRENCH_AS_TAKEN = {"ff5_us": "2026-08-31", "ff5_developed_exus": "2026-08-31",
                           "umd": "2026-08-31"}


def q3_2026_before_french_was_completed(text: str) -> str:
    """The Q3 2026 lock's stored payload as it stood before French's three files were
    completed in it (tools/complete_demo_lock_inputs.py, October 27, 2026): each taken
    back out of the inputs it holds and returned to those it waits on, with the date its
    file ended when the lock was taken. Any other lock is returned as it is: only Q3
    2026's holds them through September 30, 2026. tests/test_q3_2026_lock.py pins that
    this is main's lock at 1855bb4, byte for byte, so a test that pins what the lock held
    before the completion undoes it with this first. The completion touched only keys
    inside the payload, so it and before_the_policy_was_held undo in either order."""
    import json
    blob = json.loads(text)
    through = blob.get("inputs_through") or {}
    if not all(through.get(n) == "2026-09-30" for n in Q3_2026_FRENCH_AS_TAKEN):
        return text
    for name, ended in Q3_2026_FRENCH_AS_TAKEN.items():
        del blob["inputs"][name]
        del blob["inputs_through"][name]
        blob["inputs_pending"][name] = ended
    return json.dumps(blob)


# data/demo.db as Q3 2026's close-out left it: the book every one-time change to its locks
# and closes was made on, and the one the frozen book was cut from. demo_at_q3_2026 makes the
# file, and a test module that imports this name has it made before its first test.
DEMO_AT_Q3_2026 = RUN_TEMP / "at-q3-2026" / "demo.db"


def demo_at_q3_2026() -> Path:
    """Make DEMO_AT_Q3_2026 from data/demo.db, once a process, and return it.

    Each close-out since adds a quarter's closes, dividends, DRIP lots and lock, and puts a
    fund that split on a new scale. All of that is taken back out, so what is left is the
    committed book's own rows and locks through September 30, 2026: a test of what was done
    to them reads it, and a later close-out moves no such test. Until the next close-out
    it is the committed book."""
    import sqlite3
    if DEMO_AT_Q3_2026.exists():
        return DEMO_AT_Q3_2026
    end = "2026-09-30"
    DEMO_AT_Q3_2026.parent.mkdir(parents=True, exist_ok=True)
    making = DEMO_AT_Q3_2026.with_suffix(".making")
    shutil.copyfile(_ROOT / "data" / "demo.db", making)
    con = sqlite3.connect(making)
    try:
        with con:
            con.execute("DELETE FROM quarter_snapshots WHERE snapshot_date > ?", (end,))
            con.execute("DELETE FROM trades WHERE trade_date > ?", (end,))
            con.execute("DELETE FROM prices WHERE price_date > ?", (end,))
            con.execute("DELETE FROM dividends WHERE ex_date > ?", (end,))
            if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'splits'").fetchone():
                for ticker, ratio in con.execute(
                        "SELECT ticker, ratio FROM splits WHERE ex_date > ? AND "
                        "state = 'rescaled'", (end,)).fetchall():
                    con.execute("UPDATE prices SET close = close * ?, adj_close = adj_close * ? "
                                "WHERE ticker = ?", (ratio, ratio, ticker))
                    con.execute("UPDATE dividends SET amount = amount * ? WHERE ticker = ?",
                                (ratio, ticker))
                con.execute("DELETE FROM splits WHERE ex_date > ?", (end,))
                if not con.execute("SELECT 1 FROM splits").fetchone():
                    con.execute("DROP TABLE splits")
    finally:
        con.close()
    making.replace(DEMO_AT_Q3_2026)
    return DEMO_AT_Q3_2026


_Q2_BEFORE_491: "dict[str, str]" = {}


def q2_2026_before_its_closes_were_filled(text: str) -> str:
    """The Q2 2026 lock's stored payload as it stood before #491's restatement, rebuilt
    from the committed one (``text``): its two price frames recomputed WITHOUT the 32
    filled closes, by the restatement tool's own steps (tools/restate_demo_filled_closes
    .frames, on the demo book's closes and the dividends the lock holds), and the record
    removed. tests/test_filled_closes.py pins that this is main's lock at 1e3e5c9, byte
    for byte, so a test that pins what the lock held before #491 undoes the restatement
    with this first. Both books' locks are the same text, so one result serves both.
    The gap record (#478) was appended after #491, so it is undone first."""
    if text not in _Q2_BEFORE_491:
        import importlib.util
        import json
        spec = importlib.util.spec_from_file_location(
            "restate_demo_filled_closes", _ROOT / "tools" / "restate_demo_filled_closes.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        blob = json.loads(before_the_gap_record(text))
        filled = {tuple(c) for c in blob.pop(tool.RECORD)["filled"]}
        tickers, end = list(blob["adj_close"]["columns"]), "2026-06-30"
        closes = {k: c for k, c in tool._closes(demo_at_q3_2026()).items()
                  if k[0] in tickers and tool.INCEPTION <= k[1] <= end and k not in filled}
        held = blob["inputs"]["dividends"]["data"]
        dividends = {(t, d): a for t in tickers
                     for d, a in zip(held[t]["index"], held[t]["data"])}
        blob.update(tool.frames(closes, dividends, tickers, end))
        _Q2_BEFORE_491[text] = json.dumps(blob)
    return _Q2_BEFORE_491[text]


# The day these renders run "as of": the day after the frozen book's frontier
# (2026-07-20). A frozen book alone does not make a render date-independent: the
# pages read date.today() 79 times (YTD, quarter reportability, benchmark coverage
# "as of today"), so against a fixed book the SAME render would change with the
# calendar. Pinning today to the book's own next day is what makes "nothing depends
# on the date" true. test_frozen_book.py checks the pin against the book.
FROZEN_TODAY = __import__("datetime").date(2026, 7, 21)

import datetime as _dt  # noqa: E402

_REAL_DATE = _dt.date


class _PinnedDateMeta(type):
    def __instancecheck__(cls, obj):
        # A real date (from pandas, sqlite, arithmetic) must still pass
        # isinstance(x, date) wherever `date` is now the pinned class.
        return isinstance(obj, _REAL_DATE)


class _PinnedDate(_REAL_DATE, metaclass=_PinnedDateMeta):
    """datetime.date with today() pinned. Everything else is inherited."""
    _pin = FROZEN_TODAY

    @classmethod
    def today(cls):
        return _REAL_DATE(cls._pin.year, cls._pin.month, cls._pin.day)


_REAL_TODAY_ET = None


def _pinned_today_et(now=None):
    """asof.today_et under a pin: the pinned day, unless a caller passes its own
    moment, which is converted as the real function converts it."""
    if now is not None:
        return _REAL_TODAY_ET(now)
    return _REAL_DATE(_PinnedDate._pin.year, _PinnedDate._pin.month, _PinnedDate._pin.day)


def pin_today(mp: "pytest.MonkeyPatch", day=FROZEN_TODAY, *, pin_et: bool = True) -> None:
    """Make date.today() return ``day`` for code run under ``mp``: the datetime
    module (so a page script's `from datetime import date` at exec gets it) and
    every loaded src/tests/pages module that bound the real `date` at import.

    And New York's date: every rendered "today" reads asof.today_et() (#443), so a
    pin that left it on the real clock would put the calendar back into every
    frozen-book render. ``pin_et=False`` leaves it on the clock, for a test that
    sets the clock itself and asks what a UTC machine renders.

    datetime.now() is NOT pinned: its three uses (the unsettled-bar check, reached
    only by a fetch; snapshot capture time; Macro's "Last updated" caption) are not
    reached by an offline frozen-book render."""
    global _REAL_TODAY_ET
    _PinnedDate._pin = day
    mp.setattr(_dt, "date", _PinnedDate)
    for name, mod in list(sys.modules.items()):
        if (name.startswith(("src", "tests", "pages")) or name.startswith("test_"))                 and getattr(mod, "date", None) is _REAL_DATE:
            mp.setattr(mod, "date", _PinnedDate)
    if not pin_et:
        return
    import src.asof
    if _REAL_TODAY_ET is None:
        _REAL_TODAY_ET = src.asof.today_et
    for name, mod in list(sys.modules.items()):
        if (name.startswith(("src", "tests", "pages")) or name.startswith("test_")) \
                and getattr(mod, "today_et", None) is _REAL_TODAY_ET:
            mp.setattr(mod, "today_et", _pinned_today_et)


def unpin_leftovers() -> "list[str]":
    """Restore the real `date` in any module that bound the PINNED class. A module
    first imported while a pin was active took `from datetime import date` from the
    patched datetime module; the monkeypatch only restores what it patched, so
    without this that module would read the pinned day for the rest of the run."""
    fixed = []
    for name, mod in list(sys.modules.items()):
        if getattr(mod, "date", None) is _PinnedDate:
            setattr(mod, "date", _REAL_DATE)
            fixed.append(name)
        if getattr(mod, "today_et", None) is _pinned_today_et and _REAL_TODAY_ET is not None:
            setattr(mod, "today_et", _REAL_TODAY_ET)
            fixed.append(name)
    return fixed


@contextmanager
def on_adjusted_levels():
    """Reads inside the block are on adjusted levels, as inside a lock with no marker,
    and read the live ledger: the rule every lock taken before #369's marker is on, for
    the tests that pin it without taking a lock. The product reads it only inside a lock
    (cache.snapshot_price_context); #369's PR 3 retired the Performance page's interim
    comparison on it."""
    from src import cache
    token = cache._VALUATION_LOCK.set((cache.ADJUSTED_LEVELS_RULE, None))
    try:
        yield
    finally:
        cache._VALUATION_LOCK.reset(token)


def utc_machine(mp: "pytest.MonkeyPatch", instant: "_dt.datetime") -> None:
    """A UTC machine at ``instant`` (an aware datetime), for code run under ``mp``:
    date.today() is the UTC date, and the clock asof.today_et() reads says ``instant``.
    New York's date is left to be derived, not pinned.

    GitHub's runner is such a machine. From 00:00 UTC until midnight in New York its
    date is a day ahead of New York's, and a test that stages a date from date.today()
    for code that counts from today_et() is then a day out (#493). Call
    unpin_leftovers() afterwards, as after any pin_today."""
    import src.asof

    class _Clock(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    pin_today(mp, instant.astimezone(_dt.timezone.utc).date(), pin_et=False)
    mp.setattr(src.asof, "datetime", _Clock)


# One New York day, read on a UTC machine in the morning and in the evening. At 9 PM
# Eastern the machine's date is already the next day.
NEW_YORK_DAY = _REAL_DATE(2026, 10, 12)
_UTC_MACHINE_AT = {
    "11 AM ET": _dt.datetime(2026, 10, 12, 15, 0, tzinfo=_dt.timezone.utc),
    "9 PM ET": _dt.datetime(2026, 10, 13, 1, 0, tzinfo=_dt.timezone.utc),
}


@pytest.fixture(params=list(_UTC_MACHINE_AT))
def new_york_day(request):
    """New York's date, NEW_YORK_DAY, on a UTC machine pinned at 11 AM and again at
    9 PM Eastern that day. A test that counts days against the app's "today" stages
    its dates from this, never from date.today(): in the evening case the machine's
    date is a day ahead, which the fixture checks before the test runs (#493)."""
    import src.asof
    with pytest.MonkeyPatch.context() as mp:
        utc_machine(mp, _UTC_MACHINE_AT[request.param])
        ahead = (_dt.date.today() - NEW_YORK_DAY).days
        assert src.asof.today_et() == NEW_YORK_DAY, "premise: New York's date is derived"
        assert ahead == (1 if request.param == "9 PM ET" else 0), (
            "premise: the machine's date is a day ahead of New York's only in the evening")
        yield NEW_YORK_DAY
    unpin_leftovers()


@pytest.fixture(scope="module")
def frozen_book_module(tmp_path_factory):
    """Module-scoped: a copy of the frozen book, offline, with today pinned to the
    book's next day. For modules whose rendered-page fixture is module-scoped."""
    with pytest.MonkeyPatch.context() as mp:
        pin_today(mp)
        yield point_at_frozen_book(mp, tmp_path_factory.mktemp("frozen_book"))
    unpin_leftovers()
    _forget_cached_pages()


@contextmanager
def ledger_alone():
    """The demo's pages without their simulated years: measured from the ledger's first
    trade, as the personal book's are. For a test whose subject is what a page makes of its
    ledger: a deposit, the window since the first trade, a fully priced book. CI runs in
    demo mode alone, so this is also what holds the personal book's pages there. The pages
    over five years have their own (tests/render/test_five_year_pages.py)."""
    import streamlit as st
    import src.simulated_history as sh
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sh, "years_or_reason", lambda _inception: (None, None))
        st.cache_data.clear()
        yield
    st.cache_data.clear()


@pytest.fixture(scope="module")
def ledger_alone_module():
    """ledger_alone, for a module whose rendered page is module-scoped."""
    with ledger_alone():
        yield


@pytest.fixture(scope="module")
def frozen_clock_module():
    """Only the pinned clock, for modules that copy the frozen book per test."""
    with pytest.MonkeyPatch.context() as mp:
        pin_today(mp)
        yield FROZEN_TODAY
    unpin_leftovers()
    _forget_cached_pages()
