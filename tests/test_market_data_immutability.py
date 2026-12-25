"""Tracked market-data files must never be written by runtime code.

THE GUARANTEE. Committed data files (the Ken French factor caches, the Shiller
CAPE and trailing-P/E series, the seed CSVs, the pinned HYG parquet) are inputs:
loaders read them, an explicit tool (tools/refresh_market_data.py) refreshes
them, and nothing else may write them. Before this guard, the loaders carried
auto-refresh paths that rewrote tracked files whenever a staleness window fired
— which made `git status` untrustworthy as a verification gate (a test run
could dirty the tree) and made CI's factor inputs depend on Dartmouth rather
than on the repository.

THE TRAP. ``builtins.open`` is wrapped in-process: any write-mode open whose
resolved path is a tracked data file is RECORDED and refused. Recording is the
assertion signal — several runtime paths swallow exceptions (per-sleeve
regression guards, the shiller multpl→Yale fallback chain), so a raise alone
could be silently absorbed while the attempt still proves the defect. The
tracked set is derived from ``git ls-files data`` (minus the SQLite DBs, whose
demo-mode price-cache writes are a separate, documented channel), so a future
tracked data file enrolls automatically.

THE LEGS. Real consumers first — AppTest renders of Factor Profile, Macro, and
SAA plus an in-memory PDF build, with network available, so a refresh is
genuinely attempted wherever the code still tries. Then deterministic per-loader
legs: each loader is called with ``date.today`` moved 500 days on and every fetch in
its module stubbed, and must fetch nothing and write nothing. No loader reads a clock
any more: the staleness windows went with the in-loader refresh, the BE/ME breakpoints'
last, in December 2026, when that file became a tracked input like the rest. A window
that came back would send its loader to a fetch on the moved clock, and fail its leg.
"""
from __future__ import annotations

import builtins
import io
import os
import pathlib
import shutil
import subprocess
import sys
from datetime import date, timedelta

import pytest

_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))


def _tracked_data_files() -> set[str]:
    """Absolute, case-normalised paths of every tracked file under data/ except
    the SQLite databases. Derived from git so future files enroll automatically."""
    out = subprocess.run(
        ["git", "ls-files", "data"],
        cwd=str(_ROOT), capture_output=True, text=True, timeout=30,
    ).stdout.splitlines()
    return {
        os.path.normcase(str((_ROOT / p).resolve()))
        for p in out
        if p.strip() and not p.endswith(".db")
    }


_WRITE_MODES = ("w", "a", "x", "+")


@pytest.fixture
def write_trap(monkeypatch):
    """Record + refuse write-mode opens of tracked data files (install_write_trap,
    over every file ``git ls-files data`` lists but the databases)."""
    tracked = _tracked_data_files()
    assert tracked, "git ls-files returned no tracked data files — trap would be vacuous"
    yield install_write_trap(monkeypatch, tracked)


def install_write_trap(monkeypatch, tracked: "set[str]") -> "list[tuple[str, str]]":
    """Record + refuse write-mode opens of ``tracked`` (absolute, case-normalised
    paths) until ``monkeypatch`` undoes it; returns the list each attempt is recorded
    in. write_trap passes the tracked data files. tests/test_write_surface_coverage.py
    passes a scratch file, so a surface the trap misses writes that file and damages
    nothing tracked (decided by the owner on October 22, 2026, #678).

    FIVE SURFACES, NOT ONE. This wrapped only ``builtins.open`` until #271, and
    measurement showed three common idioms walked straight past it:

        io.open(path, "a")            -> io.open       MISSED
        Path(path).write_text(...)    -> io.open       MISSED
        os.replace(src, path)         -> os.replace    MISSED
        open / to_csv                 -> builtins.open caught

    ``builtins.open`` and ``io.open`` are the SAME function object but SEPARATE
    NAME BINDINGS, so patching one leaves the other untouched — and ``pathlib``
    reaches the latter. That made the most idiomatic file write in Python
    invisible here.

    ``to_parquet`` has been predicted wrong twice, so it is measured, not reasoned
    about. It was expected to be the gap at #271, on the theory that pyarrow opens
    files in C, and with pandas 3.0.6 it is not: pandas' own
    ``pandas.io.parquet._get_path_or_handle`` opens the destination through
    ``builtins.open``. pandas 3.1.0 moved that open into C++: the same function now
    opens it with ``pyarrow.OSFile(path, "wb")``, which never reaches
    ``builtins.open``, and the write went past the trap into data/shiller_cape.csv
    on CI (#678, measured by profiling the call on both versions). So the trap
    guards ``_get_path_or_handle``, the function that opens a local destination on
    both versions, and not ``pyarrow.OSFile``: a test importing pyarrow would make
    it a direct dependency, and nothing pins it. The name is private, so
    monkeypatch fails at setup when pandas removes it, and the trap goes stale
    loudly.

    THIS LIST IS STILL AN ENUMERATION and will go stale the same way. It buys
    attribution — the culprit line, at the moment of the write, refused — not
    coverage. Coverage comes from the content backstop in tests/conftest.py,
    which watches bytes rather than call surfaces. Do not read this widening as
    having closed the class.
    """
    import inspect

    import pandas.io.parquet

    attempts: list[tuple[str, str]] = []
    real_open = builtins.open
    real_io_open = io.open
    real_replace = os.replace
    real_rename = os.rename

    def _hit(resolved, how):
        attempts.append((resolved, how))
        raise AssertionError(f"write-mode {how} of tracked data file {resolved}")

    def _resolve(target):
        try:
            return os.path.normcase(str(pathlib.Path(target).resolve()))
        except (TypeError, ValueError, OSError):
            return None                      # fd or exotic target

    def _make_open(real, label):
        def guarded(file, mode="r", *args, **kwargs):
            resolved = _resolve(file)
            if resolved in tracked and any(m in str(mode) for m in _WRITE_MODES):
                _hit(resolved, f"{label}({mode!r})")
            return real(file, mode, *args, **kwargs)
        return guarded

    def _make_move(real, label):
        def guarded(src, dst, *args, **kwargs):
            resolved = _resolve(dst)
            if resolved in tracked:
                _hit(resolved, f"{label}(dst)")
            return real(src, dst, *args, **kwargs)
        return guarded

    def _make_parquet(real, label):
        signature = inspect.signature(real)

        def guarded(*args, **kwargs):
            call = signature.bind(*args, **kwargs)
            call.apply_defaults()
            resolved, mode = _resolve(call.arguments["path"]), call.arguments["mode"]
            if resolved in tracked and any(m in str(mode) for m in _WRITE_MODES):
                _hit(resolved, f"{label}({mode!r})")
            return real(*args, **kwargs)
        return guarded

    monkeypatch.setattr(builtins, "open", _make_open(real_open, "builtins.open"))
    monkeypatch.setattr(io, "open", _make_open(real_io_open, "io.open"))
    monkeypatch.setattr(os, "replace", _make_move(real_replace, "os.replace"))
    monkeypatch.setattr(os, "rename", _make_move(real_rename, "os.rename"))
    monkeypatch.setattr(pandas.io.parquet, "_get_path_or_handle", _make_parquet(
        pandas.io.parquet._get_path_or_handle, "pandas.io.parquet._get_path_or_handle"))
    return attempts


@pytest.fixture(scope="module")
def demo_db_copy(tmp_path_factory):
    """Pin the module's renders to a throwaway copy of demo.db so the guard test
    itself never writes the committed databases (price fetches land on the copy)."""
    import src.config as cfg
    import src.db as db

    tmp = tmp_path_factory.mktemp("guard_db") / "demo.db"
    shutil.copyfile(_ROOT / "data" / "demo.db", tmp)
    os.chmod(tmp, 0o666)
    saved = (cfg._resolved_mode, cfg.IS_DEMO, db.DB_PATH)
    cfg._resolved_mode, cfg.IS_DEMO, db.DB_PATH = "demo", True, tmp
    yield tmp
    cfg._resolved_mode, cfg.IS_DEMO, db.DB_PATH = saved


def _assert_no_attempts(attempts, context):
    assert not attempts, (
        f"{context} attempted to WRITE tracked data file(s) — runtime code must "
        f"never write committed inputs (refresh belongs to "
        f"tools/refresh_market_data.py): {attempts[:4]}"
    )


# ── Real-consumer legs ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("page", [
    "pages/4_Factor_Profile.py",
    "pages/3_Macro.py",
    "pages/1_SAA.py",
])
def test_page_render_writes_no_tracked_data(page, demo_db_copy, write_trap):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(page, default_timeout=300)
    at.run()
    _assert_no_attempts(write_trap, f"rendering {page}")


def test_pdf_build_writes_no_tracked_data(demo_db_copy, write_trap, monkeypatch):
    """Offline (#544): the build reached the network for something other than FRED,
    about 9 s of this test on GitHub's runner. A fetched value was never what this test
    checked: it checks that nothing the build does writes a tracked file."""
    from src.reports import generate_quarterly_report_bytes
    from tests.conftest import block_network
    block_network(monkeypatch)

    try:
        out = generate_quarterly_report_bytes("2025-05-01", "2026-06-30", is_demo=True)
        assert isinstance(out, bytes) and out, "PDF build returned no bytes"
    except Exception:
        # A build failure is a different defect; the guarantee under test is
        # only that no tracked file was written along the way.
        pass
    _assert_no_attempts(write_trap, "building the quarterly PDF")


# ── Deterministic per-loader legs (the clock each loader reads, warped) ────────

class _WarpedDate(date):
    """date.today() moved 500 days on: past any staleness window a loader could hold,
    the yearly breakpoints' included."""

    @classmethod
    def today(cls):
        return date.today() + timedelta(days=500)


_LOADER_LEGS = {
    "ff_factors_us": ("src.factors", lambda m: m.load_factors("us")),
    "ff_factors_developed_exus": ("src.factors", lambda m: m.load_factors("developed_exus")),
    "ff_umd_us": ("src.factors", lambda m: m.load_umd_factor()),
    "ff_beme_breakpoints": ("src.factors", lambda m: m.load_beme_breakpoints()),
    "shiller_cape": ("src.shiller", lambda m: m.get_cape_series()),
    "trailing_pe": ("src.trailing_pe", lambda m: m.get_trailing_pe()),
}
# The fetch a staleness branch in each module would call. A leg stubs them all, so it
# never reaches the network and a call to one is what "went down a staleness branch"
# means here.
_FETCHERS = {
    "src.factors": ("_fetch_factors", "_fetch_umd", "_fetch_beme_breakpoints"),
    "src.shiller": ("fetch_cape_dataframe",),
    "src.trailing_pe": ("fetch_trailing_pe_dataframe",),
}


@pytest.mark.parametrize("key", sorted(_LOADER_LEGS))
def test_loader_fetches_and_writes_nothing_however_old_its_file(key, write_trap, monkeypatch):
    """Each loader, 500 days on: it reads its committed file, fetches nothing, and writes
    nothing. Refreshing is tools/refresh_market_data.py's alone."""
    import importlib

    mod_name, call = _LOADER_LEGS[key]
    mod = importlib.import_module(mod_name)
    fetched: list[str] = []

    def _stub(name):
        def fetch(*_a, **_k):
            fetched.append(name)
            raise OSError("a loader leg never reaches the network")
        return fetch

    for name in _FETCHERS[mod_name]:
        assert callable(getattr(mod, name)), f"premise: {mod_name}.{name} is the fetch"
        monkeypatch.setattr(mod, name, _stub(name))
    monkeypatch.setattr(mod, "date", _WarpedDate, raising=False)
    assert len(call(mod)), f"{key!r} read nothing"
    assert fetched == [], f"{key!r} fetched: its loader has a staleness window again"
    _assert_no_attempts(write_trap, f"loader leg {key!r} (today moved 500 days on)")


def test_trap_set_covers_the_refresh_family():
    """Sanity: the git-derived trap set contains the six tool-refreshed files —
    if these ever leave tracking, the guard above guards nothing for them and this
    fails loudly. The pinned HYG parquet was listed here until #386 retired it:
    HYG is read from the price layer now, and no tracked file carries it."""
    tracked = _tracked_data_files()
    expected = [
        _ROOT / "data" / "cache" / "ff_factors_us.csv",
        _ROOT / "data" / "cache" / "ff_factors_developed_exus.csv",
        _ROOT / "data" / "cache" / "ff_umd_us.csv",
        _ROOT / "data" / "cache" / "ff_beme_breakpoints.csv",
        _ROOT / "data" / "shiller_cape.csv",
        _ROOT / "data" / "trailing_pe.csv",
    ]
    missing = [str(p) for p in expected if os.path.normcase(str(p.resolve())) not in tracked]
    assert not missing, f"expected tracked data files absent from git: {missing}"
