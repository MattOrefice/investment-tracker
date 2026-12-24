"""Per-account share reconciliation: trade-derived holdings vs broker positions.

Every read of the ledger is scoped to one account (src/holdings.py), so the check is a
true per-account one: the net shares an account's trades imply must equal the quantities
the broker reports for that same account, matched by pseudonym. A difference means a trade
was not logged or was booked to the wrong account, or a fund split and the ledger does not
know it.

It was written because an account-blind read once balanced by coincidence: the same real
account sat under two ids, one with the trades and one with the positions, and summing
every account happened to match (merged by tools/migrate_accounts_phase45_merge.py). The
check then had tests and no caller, so nothing looked. The Household View runs it on the
newest export (check_ledger_against_export) and names every holding that disagrees.
"""
from __future__ import annotations

from datetime import date
from typing import NamedTuple

import pandas as pd

from src.holdings import (PortfolioAccountUnresolved, get_holdings_on_date,
                          get_portfolio_account)
from src.ingestion.fidelity import is_pending_activity

# Fidelity prints shares to three decimals, and a position is many lots, each rounded, so
# the two sums can sit a few thousandths apart with nothing missing.
EXPORT_SHARE_TOLERANCE = 0.01


def _share_counts(account_id: int, positions_df: pd.DataFrame, pseudonym: str,
                  as_of: str) -> pd.DataFrame:
    """[ticker, trade_shares, position_qty, diff] for every ticker the ledger or the export
    holds in the account. SPAXX's rows, whose "quantity" is a dollar balance, are left out,
    and so is the export's pending-activity line: it is cash in the account, never a ticker
    the ledger could hold (#705)."""
    holdings = get_holdings_on_date(as_of, account_id=account_id)
    ledger = holdings["net_shares"] if not holdings.empty else pd.Series(dtype=float)

    pos = positions_df[(positions_df["pseudonym"] == pseudonym)
                       & (positions_df["symbol"] != "SPAXX")
                       & ~positions_df["symbol"].map(is_pending_activity).astype(bool)]
    export = pos.groupby("symbol")["quantity"].sum() if not pos.empty else pd.Series(dtype=float)

    tickers = sorted((set(ledger.index) | set(export.index)) - {"SPAXX"})
    rows = [(t, float(ledger.get(t, 0.0)), float(export.get(t, 0.0))) for t in tickers]
    counts = pd.DataFrame(rows, columns=["ticker", "trade_shares", "position_qty"])
    return counts.assign(diff=counts["trade_shares"] - counts["position_qty"])


def reconcile_account_shares(
    account_id: int,
    positions_df: pd.DataFrame,
    pseudonym: str,
    as_of: str | None = None,
    tol: float = 1e-4,
) -> pd.DataFrame:
    """The MISMATCHES between the trade-derived net shares for ``account_id`` and the broker
    position quantities for ``pseudonym``: columns [ticker, trade_shares, position_qty,
    diff], EMPTY when every ticker balances within ``tol``. Empty == reconciled.

    ``positions_df`` is the parsed Fidelity positions frame (columns include ``pseudonym``,
    ``symbol``, ``quantity``)."""
    counts = _share_counts(account_id, positions_df, pseudonym,
                           as_of or date.today().isoformat())
    return counts[counts["diff"].abs() > tol].reset_index(drop=True)


class ShareCheck(NamedTuple):
    """The portfolio account's ledger against the export: what the check found, in a
    sentence, and the holdings that disagree (none when it balances or could not run)."""

    sentence: str
    mismatches: pd.DataFrame


def check_ledger_against_export(
    positions_df: pd.DataFrame, accounts_df: pd.DataFrame, as_of: str,
) -> ShareCheck:
    """Whether the trade ledger holds the shares the export does, as the Household View
    says it. It also says when the check could not run, and why: silence would read as
    agreement."""
    nothing = pd.DataFrame(columns=["ticker", "trade_shares", "position_qty", "diff"])
    try:
        account = get_portfolio_account()
    except PortfolioAccountUnresolved as exc:
        return ShareCheck("The export's share counts are not checked against the trade "
                          f"ledger: {exc.reason}.", nothing)
    name = account["display_name"]
    pseudonym = accounts_df.set_index("account_id")["pseudonym"].get(account["account_id"])
    if not (positions_df["pseudonym"] == pseudonym).any():
        return ShareCheck("The export's share counts are not checked against the trade "
                          f"ledger: it holds no positions in {name}.", nothing)
    counts = _share_counts(account["account_id"], positions_df, pseudonym, as_of)
    off = counts[counts["diff"].abs() > EXPORT_SHARE_TOLERANCE].reset_index(drop=True)
    if off.empty:
        return ShareCheck(f"Every holding in {name} has the same share count in the trade "
                          "ledger and in this export.", off)
    return ShareCheck(
        f"{len(off)} of {len(counts)} holdings in {name} have a different share count in "
        "the trade ledger than in this export. The usual reasons are a trade or a reinvested "
        "dividend that is not logged yet, and a fund that has split.", off)
