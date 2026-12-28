"""The Household View as it renders on synthetic positions (December 2026).

It is a personal-mode page, so the suite had never rendered it, and nothing noticed that
it printed the made-up sample returns of data/seed/ under "Returns as reported by
Fidelity", counted "six of seven" accounts beside a tile that said six, and showed the
database's own codes ("no_exposure", "workplace_plan") to its reader.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from src.holdings import NO_TRADE_LEDGER
from tests.test_sell_plan import (  # noqa: F401  (bootstrapped_book is a fixture)
    SYNTHETIC_RESIDENCE, _personal_page, bootstrapped_book,
)

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "seed"


def _page(monkeypatch, tmp_path, book, returns: Path):
    from streamlit.testing.v1 import AppTest
    import src.household as household
    _personal_page(monkeypatch, book, tmp_path, SYNTHETIC_RESIDENCE)
    monkeypatch.setattr(household, "RETURNS_DIR", returns)
    at = AppTest.from_file(str(ROOT / "pages" / "13_Household_View.py"), default_timeout=120)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _said(at) -> str:
    return " ".join(str(e.value) for kind in (at.caption, at.markdown, at.info) for e in kind)


def test_without_a_returns_file_it_says_so_and_prints_no_made_up_figure(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    at = _page(monkeypatch, tmp_path, bootstrapped_book, tmp_path / "nothing_here")
    said = _said(at)
    assert "No returns are on file." in said
    assert "Fidelity reported" not in said and "The household returned" not in said
    assert not [d for d in at.dataframe if "1Y" in d.value.columns
                or "1Y Return" in d.value.columns]


def test_with_one_it_prints_that_files_figures_with_their_signs(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    returns = tmp_path / "private"
    returns.mkdir()
    for name in ("household_performance.csv", "household_benchmarks.csv"):
        shutil.copyfile(SAMPLES / name, returns / name)
    perf = returns / "household_performance.csv"
    text = perf.read_text(encoding="utf-8")
    assert "acct_01,TWR,1M,1.00," in text
    perf.write_text(text.replace("acct_01,TWR,1M,1.00,", "acct_01,TWR,1M,-3.10,"),
                    encoding="utf-8")
    at = _page(monkeypatch, tmp_path, bootstrapped_book, returns)
    table = next(d.value for d in at.dataframe if "1Y" in d.value.columns).set_index("Account")
    assert table.loc["Individual Taxable (Self-Directed)", "1M"] == "-3.10%"
    said = _said(at)
    assert "None on file for Traditional IRA." in said       # the one present and unreported
    assert "one year (2025-06-01 to 2026-05-31)" in said
    assert "The household returned +12.00% over the year: it trailed S&P 500" in said


def test_a_returns_file_it_cannot_use_is_not_called_missing(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    returns = tmp_path / "private"
    returns.mkdir()
    (returns / "household_performance.csv").write_text("account,return\nacct_01,1.0\n",
                                                       encoding="utf-8")
    at = _page(monkeypatch, tmp_path, bootstrapped_book, returns)
    assert "No returns are on file." not in _said(at)
    assert [w.value for w in at.warning] == [
        "`private/household_performance.csv` has no column named account_pseudonym, "
        "return_type, period, return_pct, si_start_date, and source."]


def test_its_counts_are_counted_and_its_codes_are_words(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    at = _page(monkeypatch, tmp_path, bootstrapped_book, tmp_path / "nothing_here")
    accounts = next(m.value for m in at.metric if m.label == "Accounts")
    assert str(accounts) == "5"
    said = _said(at)
    assert "Advisor-managed: 3 of 5 accounts." in said and "of seven" not in said
    shown = " ".join(d.value.to_string() for d in at.dataframe)
    for code in ("no_exposure", "workplace_plan", "roth_ira", "traditional_ira", "external"):
        assert code not in shown, code
    for word in ("none held", "underweight", "Workplace plan", "Roth IRA", "Advisor", "Self",
                 "Plan"):
        assert word in shown, word


def test_only_the_advisors_accounts_are_called_the_advisors(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    """It called every account not managed by self "Advisor", the workplace plan included,
    and counted it and its dollars in the advisor's book (December 2026). The self and
    external totals, and managed_by, do not move."""
    import tests.test_sell_plan as tsp
    returns = tmp_path / "private"
    returns.mkdir()
    for name in ("household_performance.csv", "household_benchmarks.csv"):
        shutil.copyfile(SAMPLES / name, returns / name)
    at = _page(monkeypatch, tmp_path, bootstrapped_book, returns)
    p = tsp.PAGE_POSITIONS
    value = lambda accts: float(p.loc[p["pseudonym"].isin(accts), "current_value"].sum())
    advisor = value(["acct_taxable_02", "acct_roth_01", "acct_trad_ira_01"])
    external = advisor + value(["acct_wkpl_02"])
    said = _said(at)
    assert ("the advisor-managed accounts (3 of 5 accounts, \\$" f"{advisor:,.0f}).") in said
    assert f"{external:,.0f}" not in " ".join(str(c.value) for c in at.caption)
    tiles = {m.label: m.value for m in at.metric}
    assert tiles["Ext. Managed"] == f"${external:,.0f}"
    assert tiles["Self-Directed"] == f"${value(['acct_01']):,.0f}"
    for columns in (("Tax Treatment", "Dominant Sleeve"), ("1Y", "SI Start")):
        table = next(d.value for d in at.dataframe if set(columns) <= set(d.value.columns))
        assert sorted(table["Managed By"]) == ["Advisor", "Advisor", "Advisor", "Plan", "Self"]
    accounts = next(d.value for d in at.dataframe if "Dominant Sleeve" in d.value.columns)
    assert list(accounts.loc[accounts["Tax Treatment"] == "Workplace plan", "Managed By"]) == [
        "Plan"]


def test_the_advisors_bond_list_names_no_fund_of_the_workplace_plans(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    """The synthesis's fixed-income list read every externally managed account, so a bond
    fund in the workplace plan was named as the advisor's (December 2026). A synthetic plan
    holds one, and the advisor's taxable account another."""
    import pandas as pd
    import tests.test_sell_plan as tsp
    positions = pd.concat([tsp.PAGE_POSITIONS, pd.DataFrame([
        tsp._pos("acct_wkpl_02", "GBOSX", 5_000.0, 5_000.0),
        tsp._pos("acct_taxable_02", "BFRIX", 4_000.0, 4_000.0)])], ignore_index=True)
    monkeypatch.setattr(tsp, "PAGE_POSITIONS", positions)
    at = _page(monkeypatch, tmp_path, bootstrapped_book, tmp_path / "nothing_here")
    synthesis = next(str(m.value) for m in at.markdown
                     if "a multi-sector fixed income book" in str(m.value))
    assert "a multi-sector fixed income book (BFRIX) built around" in synthesis
    assert "GBOSX" not in synthesis


def _log(book: Path, trades: "list[tuple[str, float]]") -> None:
    """Buys logged in the self-directed taxable account's ledger."""
    with sqlite3.connect(book) as con:
        account = con.execute("SELECT account_id FROM accounts WHERE pseudonym = 'acct_01'"
                              ).fetchone()[0]
        con.executemany("INSERT INTO trades (account_id, ticker, trade_date, action, shares, "
                        "price) VALUES (?, ?, '2026-10-01', 'Buy', ?, 10.0)",
                        [(account, ticker, shares) for ticker, shares in trades])


def _share_table(at):
    return next((d.value for d in at.dataframe if "Trade Ledger" in d.value.columns), None)


@pytest.mark.parametrize("trades, said, table", [
    # The synthetic export holds 200 shares of VGIT and 150 of IEMG in the account.
    ([], f"The export's share counts are not checked against the trade ledger: {NO_TRADE_LEDGER}.",
     None),
    ([("VGIT", 200.0), ("IEMG", 149.996)],          # a reinvested lot's rounding is no gap
     "Every holding in Individual Taxable (Self-Directed) has the same share count in the "
     "trade ledger and in this export.", None),
    ([("VGIT", 50.0), ("IEMG", 150.0)],             # a 4-for-1 split the ledger never saw
     "1 of 2 holdings in Individual Taxable (Self-Directed) have", [["VGIT", 50.0, 200.0, -150.0]]),
    ([("VGIT", 200.0), ("IEMG", 150.0), ("VOO", 3.0)],      # sold, and the sale not logged
     "1 of 3 holdings in Individual Taxable (Self-Directed) have", [["VOO", 3.0, 0.0, 3.0]]),
])
def test_it_checks_the_trade_ledgers_shares_against_the_export(
        monkeypatch, tmp_path, bootstrapped_book, trades, said, table):  # noqa: F811
    """src/reconciliation.py had this check, with tests, and nothing on the site ran it:
    a fund's split or a trade that was never logged left every figure built on the ledger
    wrong with nothing said."""
    from streamlit.testing.v1 import AppTest
    import src.household as household
    _app, copy = _personal_page(monkeypatch, bootstrapped_book, tmp_path, SYNTHETIC_RESIDENCE)
    monkeypatch.setattr(household, "RETURNS_DIR", tmp_path / "nothing_here")
    _log(copy, trades)
    at = AppTest.from_file(str(ROOT / "pages" / "13_Household_View.py"), default_timeout=120)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert said in " ".join(str(e.value) for kind in (at.caption, at.warning) for e in kind)
    shown = _share_table(at)
    assert (None if shown is None else shown.values.tolist()) == table


@pytest.mark.parametrize("name", ["household_performance.csv", "household_benchmarks.csv"])
def test_the_sample_files_say_they_are_samples(name):
    head = (SAMPLES / name).read_text(encoding="utf-8")[:700]
    assert "NOT real returns" in head.replace("\n# ", " ") and f"private/{name}" in head


# ── the funds it names come from the file (December 2026) ──────────────────────────

def _page_holding(monkeypatch, tmp_path, book, positions):
    """The page on ``positions`` in place of the synthetic file."""
    from datetime import date

    from streamlit.testing.v1 import AppTest
    import src.household as household
    import src.household_data as household_data
    import tests.test_sell_plan as tsp
    _personal_page(monkeypatch, book, tmp_path, SYNTHETIC_RESIDENCE)
    monkeypatch.setattr(household, "RETURNS_DIR", tmp_path / "nothing_here")
    path = tmp_path / "Portfolio_Positions_Nov-02-2026.csv"
    monkeypatch.setattr(household_data, "load_latest_positions", lambda *a, **k:
                        household_data.LoadedPositions(positions.copy(), path,
                                                       date.fromisoformat(tsp.PAGE_AS_OF)))
    at = AppTest.from_file(str(ROOT / "pages" / "13_Household_View.py"), default_timeout=120)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return " ".join(str(e.value) for kind in (at.caption, at.markdown, at.info) for e in kind)


def test_on_todays_synthetic_file_it_names_the_funds_it_holds(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    import tests.test_sell_plan as tsp
    said = _page_holding(monkeypatch, tmp_path, bootstrapped_book, tsp.PAGE_POSITIONS)
    rfutx = float(tsp.PAGE_POSITIONS.loc[tsp.PAGE_POSITIONS["symbol"] == "RFUTX",
                                         "current_value"].sum())
    assert "allocation funds (RFUTX, GAOSX) into their underlying sleeve exposures" in said
    assert "one actively-managed multi-asset allocation fund (GAOSX)" in said
    assert "a workplace-default target-date fund (RFUTX)" in said
    assert ("The household holds two funds-of-funds, largest first: RFUTX (American Funds "
            "2060 Target Date (R6), my single largest position at ~\\$"
            f"{rfutx:,.0f}) and GAOSX (JPMorgan Global Allocation Fund I).") in said
    accounts = tsp.PAGE_POSITIONS["pseudonym"].nunique()
    assert f"across {accounts} accounts" in said and "seven accounts" not in said
    assert "plus workplace plans invested mainly in target-date funds" in said
    p = tsp.PAGE_POSITIONS
    share = (float(p.loc[p["symbol"].isin(["RFUTX", "GAOSX"]), "current_value"].sum())
             / float(p["current_value"].sum()) * 100)
    assert f"blobs would hide what {share:.0f}% of the household really holds." in said
    assert "exposure is actually those funds' glide paths, not discretionary" in said


def test_with_no_fund_to_look_through_decision_1_ends_after_saying_so(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    import tests.test_sell_plan as tsp
    p = tsp.PAGE_POSITIONS
    said = _page_holding(monkeypatch, tmp_path, bootstrapped_book,
                         p[~p["symbol"].isin(["GAOSX", "RFUTX"])].reset_index(drop=True))
    assert ("**Methodology decision 1 — look-through over as-held.** The household holds no "
            "fund-of-funds today.\n\n**Methodology decision 2") in said
    assert "of the household really holds" not in said
    assert "those funds' glide paths" not in said


def test_with_gaosx_and_rfutx_gone_it_names_neither_and_does_not_raise(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    """It raised on {rfutx_value} once RFUTX left the file, and named GAOSX after GAOSX had."""
    import pandas as pd
    import tests.test_sell_plan as tsp
    p = tsp.PAGE_POSITIONS
    rfutx = float(p.loc[p["symbol"] == "RFUTX", "current_value"].sum())
    positions = pd.concat([p[~p["symbol"].isin(["GAOSX", "RFUTX"])], pd.DataFrame([
        tsp._pos("acct_wkpl_03", "09259D548", rfutx, quantity=rfutx / 10)])],
        ignore_index=True)
    said = _page_holding(monkeypatch, tmp_path, bootstrapped_book, positions)
    assert "GAOSX" not in said and "RFUTX" not in said
    assert "multi-asset allocation fund" not in said and "single largest" not in said
    assert ("allocation funds (BlackRock LifePath Index 2065 Fund) into their underlying "
            "sleeve exposures") in said
    assert ("The household holds one fund-of-funds, largest first: BlackRock LifePath Index "
            "2065 Fund.") in said
    share = rfutx / float(positions["current_value"].sum()) * 100
    assert f"blobs would hide what {share:.0f}% of the household really holds." in said
    assert "token-sized real-asset diversifiers." in said, "the synthesis ends on its last clause"
