"""The report's trade table prints the shares a trade was for (December 2026).

It printed every count to the whole share, so the demo book's $170 of VOO at $513.35 read
"0" shares. A quarter locked before the change keeps its table, since a locked figure moves
only with its lock's records; every other report prints the count to four decimals.
"""
from __future__ import annotations

import pytest

from src import reports
from src.db import get_connection
from src.holdings import get_portfolio_account_id


@pytest.fixture
def account(use_demo_db) -> int:
    return get_portfolio_account_id()


def _shares(start: str, end: str, account: int) -> "dict[tuple, str]":
    section = reports._build_thesis_section(start, end, account_id=account)
    return {(t["ticker"], t["action"], t["cost"]): t["shares"] for t in section["trades"]}


def test_a_custom_range_prints_each_count_as_the_ledger_holds_it(account):
    shown = _shares("2025-05-01", "2026-12-22", account)
    with get_connection() as conn:
        held = {(r["ticker"], r["action"].title(), f"${r['shares'] * r['price']:,.0f}"): r["shares"]
                for r in conn.execute("SELECT ticker, action, shares, price FROM trades WHERE "
                                      "account_id = ? AND lot_source IS NOT 'drip'", (account,))}
    assert shown and set(shown) == set(held)
    for key, text in shown.items():
        assert float(text.replace(",", "")) == pytest.approx(held[key], abs=5e-5), key
        assert not text.endswith((".", "0")) or "." not in text, text
    assert shown[("VOO", "Buy", "$170")].startswith("0.33"), "premise: a fraction of a share"


def test_a_quarter_locked_before_the_change_keeps_its_whole_counts(account):
    shown = _shares("2025-03-31", "2025-06-30", account)
    assert shown[("VOO", "Buy", "$170")] == "0", "the 2025 Q2 lock's recorded figure"


@pytest.mark.parametrize("start, end, expected", [
    ("2026-06-30", "2026-09-30", "2"),            # locked before the change
    ("2026-09-30", "2026-12-31", "2.2645"),       # the first quarter it reaches
    ("2026-07-01", "2026-09-15", "2.2645"),       # not a quarter: no lock
])
def test_the_rule_reads_the_quarter(start, end, expected):
    assert reports._shares_str(2.26451, start, end) == expected


def test_a_whole_count_has_no_decimals():
    assert reports._shares_str(1200.0, "2026-01-05", "2026-02-10") == "1,200"
