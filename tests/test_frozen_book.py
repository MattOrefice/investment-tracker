"""The FROZEN TEST BOOK itself (#302, test half): tests/fixtures/frozen_book.db.

It is a committed SQLite file, which this repo's .gitignore refuses by default (every
*.db is ignored; demo.db and this file are the two named exceptions). So what makes the
exception safe is asserted here, not stated in a PR: public origin, #304's format,
nothing date-keyed, a fixed frontier, and a clock pin that agrees with it.
"""
import datetime
import sqlite3
import subprocess
from pathlib import Path

import pytest

from tests.conftest import DEMO_AT_Q3_2026

ROOT = Path(__file__).resolve().parent.parent
FROZEN = ROOT / "tests" / "fixtures" / "frozen_book.db"
DEMO = DEMO_AT_Q3_2026          # the book it was cut from


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def test_public_origin_every_row_that_names_the_book_is_demo_s():
    """Accounts and trades are exactly rows of the PUBLIC demo.db. A book seeded
    from anywhere else (the personal tracker.db above all) fails here, in CI."""
    f, d = _ro(FROZEN), _ro(DEMO)
    # A DRIP lot is compared on what it is, not on trade_id and created_at: the
    # close-out's tools/rebuild_demo_drip_lots.py removes every lot and writes it again,
    # so those two are new in demo.db after each one while the lot itself is the same.
    lot = ("account_id, ticker, thesis_id, trade_date, action, shares, price, fees, notes, "
           "lot_source")
    reads = {"accounts": "SELECT * FROM accounts", "securities": "SELECT * FROM securities",
             "theses": "SELECT * FROM theses",
             "trades": "SELECT * FROM trades WHERE lot_source IS NOT 'drip'",
             "trades (DRIP lots)": f"SELECT {lot} FROM trades WHERE lot_source = 'drip'"}
    for table, sql in reads.items():
        frozen_rows = set(f.execute(sql))
        assert frozen_rows, f"{table} is empty in the frozen book"
        assert frozen_rows <= set(d.execute(sql)), (
            f"{table} has rows that are not demo.db's: the frozen book must be built "
            "from the public demo.db only (tools/build_frozen_book.py)")
    assert set(lot.split(", ")) | {"trade_id", "created_at"} == {
        r[1] for r in d.execute("PRAGMA table_info(trades)")}, "every trades column is read"
    assert f.execute("SELECT COUNT(*) FROM accounts").fetchone() == (1,)


def test_stored_in_304_format_with_nothing_date_keyed(pytestconfig):
    f = _ro(FROZEN)
    n, adj = f.execute("SELECT COUNT(*), COUNT(adj_close) FROM prices").fetchone()
    assert n > 0 and adj == 0, f"{adj} of {n} rows carry a stored adjustment"
    assert f.execute("SELECT COUNT(*) FROM dividends").fetchone()[0] > 0
    # Migrated deliberately by audit item 15a. macro_cache is keyed on the fetch date,
    # so the book carries none of it EXCEPT the newest stored 3-month bill series: the
    # risk-free rate reads the newest stored row whatever day it was fetched when FRED
    # is unavailable (src.risk_free), so that row does not depend on the date. It is
    # demo.db's own row, and it is not dated on the pinned today, which is the one day
    # macro.get_series would read it as a same-day cache hit.
    rows = f.execute("SELECT series_id, fetch_date, data FROM macro_cache").fetchall()
    assert [(s, d) for s, d, _ in rows] == [(
        "DGS3MO",
        _ro(DEMO).execute("SELECT MAX(fetch_date) FROM macro_cache "
                          "WHERE series_id = 'DGS3MO'").fetchone()[0])], (
        "macro_cache is keyed on the fetch date; a frozen book carries only the newest "
        "stored 3-month bill series")
    assert rows[0][2] == _ro(DEMO).execute(
        "SELECT data FROM macro_cache WHERE series_id = 'DGS3MO' AND fetch_date = ?",
        (rows[0][1],)).fetchone()[0], "the row is demo.db's, byte for byte"
    frozen_today = next(p for p in pytestconfig.pluginmanager.get_plugins()
                        if getattr(p, "FROZEN_TODAY", None) is not None).FROZEN_TODAY
    assert rows[0][1] != frozen_today.isoformat()


def test_the_book_is_frozen_and_the_pinned_today_is_its_next_day(pytestconfig):
    conftest = next(p for p in pytestconfig.pluginmanager.get_plugins()
                    if getattr(p, "FROZEN_TODAY", None) is not None)
    f = _ro(FROZEN)
    frontier = f.execute("SELECT MAX(price_date) FROM prices").fetchone()[0]
    inception = f.execute("SELECT MIN(trade_date) FROM trades").fetchone()[0]
    assert (frontier, inception) == ("2026-07-20", "2025-05-01")
    assert conftest.FROZEN_TODAY == datetime.date.fromisoformat(frontier) + datetime.timedelta(days=1)


def test_its_prices_are_demos_from_the_first_day_the_pages_read():
    """The simulated years start in October 2021, and the pages are rendered over them."""
    from tools import build_frozen_book as builder
    f, d = _ro(FROZEN), _ro(DEMO)
    for table, day in (("prices", "price_date"), ("dividends", "ex_date")):
        value = {"prices": "close", "dividends": "amount"}[table]
        rows = set(f.execute(f"SELECT ticker, {day}, {value} FROM {table}"))
        assert rows <= set(d.execute(f"SELECT ticker, {day}, {value} FROM {table}"))
        assert min(r[1] for r in rows) >= builder.FROM
    first = dict(f.execute("SELECT ticker, MIN(price_date) FROM prices GROUP BY ticker"))
    assert first["VOO"] == builder.FROM == "2021-09-20" and first["AVIV"] == "2021-09-30"


def test_extending_it_adds_older_rows_alone_and_refuses_another_basis(tmp_path, monkeypatch):
    """From the book it was cut from. Once a close-out has put a fund that split on a new
    scale, the committed book is on another basis, and is refused like the one staged below."""
    import shutil

    from tools import build_frozen_book as builder
    monkeypatch.setattr(builder, "SOURCE", DEMO)
    short = tmp_path / "short.db"
    shutil.copyfile(FROZEN, short)
    con = sqlite3.connect(short)
    with con:
        con.execute("DELETE FROM prices WHERE price_date < '2024-01-01'")
        con.execute("DELETE FROM dividends WHERE ex_date < '2024-01-01'")
    con.close()
    assert builder.extend(DEMO, short)[0] > 10_000 and builder.extend(DEMO, short) == (0, 0)
    a, b = _ro(FROZEN), _ro(short)
    for (table,) in a.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
        assert set(a.execute(f"SELECT * FROM {table}")) == set(b.execute(f"SELECT * FROM {table}")), table
    b.close()
    con = sqlite3.connect(short)
    with con:
        con.execute("DELETE FROM prices WHERE price_date < '2024-01-01'")
        con.execute("UPDATE prices SET close = close / 2 WHERE ticker = 'VOO'")
    con.close()
    with pytest.raises(SystemExit, match="nothing written"):
        builder.extend(DEMO, short)
    assert _ro(short).execute("SELECT MIN(price_date) FROM prices").fetchone() == ("2024-01-01",)


def test_the_pin_holds_while_active_and_is_gone_after(pytestconfig):
    """Under the pin, today is the book's next day, a real date (as pandas or sqlite
    hand back) still counts as a date, and no loaded app module escapes the sweep.
    Pinned and unpinned HERE rather than via the module-scoped fixture, so no other
    test in this file runs under a pin."""
    import sys
    import src.holdings  # noqa: F401  (a module that binds `date` at import)
    conftest = next(p for p in pytestconfig.pluginmanager.get_plugins()
                    if getattr(p, "FROZEN_TODAY", None) is not None)
    real = type(datetime.datetime(2026, 1, 2).date())
    with pytest.MonkeyPatch.context() as mp:
        conftest.pin_today(mp)
        assert datetime.date.today() == conftest.FROZEN_TODAY
        assert src.holdings.date.today() == conftest.FROZEN_TODAY
        assert isinstance(datetime.datetime(2026, 1, 2).date(), datetime.date)
        unpinned = sorted(n for n, m in list(sys.modules.items())
                          if n.startswith(("src", "pages")) and getattr(m, "date", None) is real)
        assert not unpinned, f"modules that escaped the clock pin: {unpinned}"
    conftest.unpin_leftovers()
    assert datetime.date is real and src.holdings.date is real
    assert datetime.date.today() != conftest.FROZEN_TODAY


def test_the_ignore_rule_admits_this_file_and_still_refuses_any_other_db():
    """The .gitignore exception is ONE named file. Any other SQLite file, here or
    anywhere, must still be ignored: fail-closed is the rule the exception rides on."""
    def ignored(path: str) -> bool:
        return subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0
    assert not ignored("tests/fixtures/frozen_book.db")
    assert ignored("tests/fixtures/another_book.db")
    assert ignored("tests/fixtures/tracker.db")
    assert ignored("data/tracker.db")


def test_a_module_imported_during_a_pin_does_not_keep_it(pytestconfig, tmp_path, monkeypatch):
    """The pin must not outlive its module scope through an import made under it."""
    import importlib
    import sys
    conftest = next(p for p in pytestconfig.pluginmanager.get_plugins()
                    if getattr(p, "FROZEN_TODAY", None) is not None)
    (tmp_path / "late_import_probe.py").write_text("from datetime import date\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.MonkeyPatch.context() as mp:
        conftest.pin_today(mp)
        mod = importlib.import_module("late_import_probe")
        assert mod.date.today() == conftest.FROZEN_TODAY      # the pin reached it
    assert mod.date.today() == conftest.FROZEN_TODAY, "premise: the import kept the pin"
    conftest.unpin_leftovers()
    assert mod.date.today() == datetime.date.today() and mod.date is datetime.date
    sys.modules.pop("late_import_probe", None)
