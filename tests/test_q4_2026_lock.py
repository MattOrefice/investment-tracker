"""Q4 2026's lock is committed in data/demo.db (the quarterly close-out's last demo step).

Taken by tools/lock_demo_quarters.py from the committed book, once it held every close
through December 31 (tools/check_price_histories.py) and no dividend was open
(tools/check_dividends.py). Pinned here:

  * what it holds: 26 price series from 2020 through December 31 with no gap inside a
    history, and no split-sized move where QUAL and EFV split on November 5, 2026. What it
    holds never moves again, so its frames and held inputs are pinned as hashes;
  * the December dividends the price provider left out or got wrong, as they are filed in
    data/filed_dividends.json (src.dividend_gaps). It is the first quarter locked under
    that rule, and the first on the raw-close rule (#369), so it holds the ledger too;
  * what it waits on: Shiller's December CAPE reading and French's three files, each
    published after the quarter ended.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from src.dividend_gaps import filed

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "data" / "demo.db"
Q4, END = "2026Q4", "2026-12-31"
# SHA-256 of json.dumps of each part the lock HOLDS, as locked. A held part never moves.
HELD: "dict[str, str]" = {
    "adj_close": "d63124f6fc08ed644330cee5b6becdf79c36543f6fa9006d58e28ff27503a0c9",
    "close": "c87570e1df2a5e739c457865c8395989afc772bcb5e7009b9a0abba68b058405",
    "ledger": "a00f78516bd2293384b7200ef2ce744ae05dbe571220cba6e3da50f1e835ee1c",
    "hyg": "7b0dfb2e7129d4bcddb76a77f7a29b953ec0c3c5dae6766a54ab84c46f16c255",
    "etf_metadata": "ad816ca9e968efa6c49293ef4c089f03666107196568ec4e2c020523ae378aac",
    "dividends": "a52d6328bd40ed6d1236a9bb6e5820c03f91f2fcec75972aae83366b8c3dfab9",
    "policy": "0bd77d846ab94077f9da39b95400c44f479bea70c96f1f00f8bcbadc3fffe08d",
}
# What it waited on when it was taken, each published after the quarter ends. One that is
# completed in the committed book since (tools/complete_demo_lock_inputs.py) leaves this.
WAITS_ON = {"cape", "ff5_us", "ff5_developed_exus", "umd"}


@pytest.fixture(scope="module")
def lock() -> dict:
    con = sqlite3.connect(f"file:{DEMO.as_posix()}?mode=ro", uri=True)
    try:
        (day, text), = con.execute("SELECT snapshot_date, snapshot_data FROM quarter_snapshots "
                                   "WHERE quarter_id = ?", (Q4,)).fetchall()
    finally:
        con.close()
    return {"snapshot_date": day, **json.loads(text)}


def _series(frame: dict, ticker: str) -> "dict[str, float]":
    at = frame["columns"].index(ticker)
    return {day[:10]: row[at] for day, row in zip(frame["index"], frame["data"])}


def test_the_lock_holds_prices_through_the_quarters_last_session_with_no_gap(lock):
    from src.benchmarks import BLENDED_RULE
    from src.cache import INPUTS_RULE, QUARTER_END_RULE, RAW_CLOSE_RULE
    assert lock["snapshot_date"] == END and lock["gaps"] == []
    assert (lock["rule"], lock["inputs_rule"], lock["benchmark_rule"], lock["valuation_rule"]) == (
        QUARTER_END_RULE, INPUTS_RULE, BLENDED_RULE, RAW_CLOSE_RULE)
    for basis in ("adj_close", "close"):
        frame = lock[basis]
        assert len(frame["columns"]) == 26, basis
        assert (frame["index"][0][:10], frame["index"][-1][:10]) == ("2020-01-02", END)
        for ticker in frame["columns"]:
            closes = list(_series(frame, ticker).values())
            first = next(i for i, c in enumerate(closes) if c is not None)
            assert None not in closes[first:], f"{basis} {ticker}: a gap inside its history"


def test_what_the_lock_holds_is_pinned(lock):
    parts = {"adj_close": lock["adj_close"], "close": lock["close"], "ledger": lock["ledger"],
             **lock["inputs"]}
    got = {k: hashlib.sha256(json.dumps(v).encode("utf-8")).hexdigest() for k, v in parts.items()}
    assert {k: v for k, v in got.items() if k not in WAITS_ON} == HELD, got


def test_it_holds_every_filed_dividend_of_the_quarter_for_the_funds_it_prices(lock):
    held = lock["inputs"]["dividends"]["data"]
    due = [f for f in filed() if "2026-10-01" <= f.ex_date.isoformat() <= END and f.ticker in held]
    assert {"VEA", "VGIT", "AVUV", "TIP", "DBC", "IDHQ"} <= {f.ticker for f in due}, "premise"
    for f in due:
        paid = dict(zip(held[f.ticker]["index"], held[f.ticker]["data"])).get(f.ex_date.isoformat())
        if f.amount:
            assert paid == pytest.approx(f.amount, rel=0.005), (f.ticker, f.ex_date)
        else:
            assert paid is None, (f.ticker, f.ex_date)


def test_neither_split_left_a_jump_in_it(lock):
    """QUAL went 4-for-1 and EFV 2-for-1 on November 5: each moves that day as its class did."""
    for basis in ("adj_close", "close"):
        for ticker in ("QUAL", "EFV"):
            closes = _series(lock[basis], ticker)
            assert 0.9 < closes["2026-11-05"] / closes["2026-11-04"] < 1.1, (basis, ticker)


def test_it_holds_the_ledger_through_the_quarter_and_no_later(lock):
    at = lock["ledger"]["columns"].index("trade_date")
    days = [str(row[at])[:10] for row in lock["ledger"]["data"]]
    assert days and max(days) <= END and date.fromisoformat(min(days)) == date(2025, 5, 1)


def test_it_waits_only_on_what_is_published_after_the_quarter(lock):
    assert set(lock["inputs_pending"]) <= WAITS_ON
    assert all(through is None or through[:10] < END for through in lock["inputs_pending"].values())
    funds = {t: v for t, v in lock["inputs"]["etf_metadata"]["data"].items() if isinstance(v, dict)}
    assert {"VGIT", "SCHP", "IEF", "TIP", "BIL", "AGG"} <= set(funds)
    assert all("2026-10-01" <= v["as_of"] <= END for v in funds.values())
