"""Asset Location, Household View and Liquidity survive a rollover (December 2026).

Asset Location raised when acct_wkpl_02 or acct_trad_ira_01 left the positions file, because
a card's text printed a figure from that account, and both are due to roll over. Such a card
now keeps its heading and its rows and prints, in place of its text, that it was written
around an account the file does not hold (location_actions.card_account_gone).
HOUSEHOLD_FIGURE_ACCOUNTS states which account each household figure comes from.

On the synthetic personal book (tests/test_sell_plan.py's bootstrapped book), with a
synthetic household file that holds every card's funds in the accounts the cards name, so
that Asset Location renders on it at all. Each case moves the gone accounts' money into
09259D548, the current employer's plan's target-date fund, in acct_wkpl_03. Pinned:
  * pages 13, 14 and 15 render with acct_wkpl_02 gone, acct_trad_ira_01 gone, and both;
  * exactly the cards whose text prints a gone account's figure say so, under their own
    headings, naming the account by its label, and keep their rows; with nothing gone, none;
  * every figure that goes missing with an account has that account stated;
  * any other missing figure still raises.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date

import pandas as pd
import pytest

from tests.test_sell_plan import (  # noqa: F401  (bootstrapped_book is a fixture)
    NAN, PAGE_AS_OF, SYNTHETIC_RESIDENCE, _personal_page, _pos, bootstrapped_book,
)

# Synthetic figures on real seed tickers, in the bootstrapped accounts.
HOUSEHOLD = pd.DataFrame([
    _pos("acct_01", "SPAXX", 900.0, quantity=NAN),
    _pos("acct_01", "VOO", 3_000.0, 2_800.0),
    _pos("acct_01", "SPHQ", 2_500.0, 2_400.0),
    _pos("acct_01", "VTV", 1_500.0, 1_450.0),
    _pos("acct_01", "AVUV", 1_200.0, 1_300.0),
    _pos("acct_01", "IEMG", 1_000.0, 1_050.0),
    _pos("acct_01", "VEA", 1_800.0, 1_700.0),
    _pos("acct_01", "VGIT", 1_400.0, 1_450.0),
    _pos("acct_01", "SCHP", 900.0, 920.0),
    _pos("acct_01", "VNQ", 1_000.0, 1_010.0),
    _pos("acct_01", "PDBC", 700.0, 690.0),
    _pos("acct_taxable_02", "BFRIX", 3_000.0, 3_100.0),
    _pos("acct_taxable_02", "JEPI", 2_600.0, 2_580.0),
    _pos("acct_taxable_02", "GBOSX", 3_800.0, 3_700.0),
    _pos("acct_taxable_02", "FIWDX", 2_500.0, 2_450.0),
    _pos("acct_taxable_02", "JEPQ", 2_500.0, 2_480.0),
    _pos("acct_taxable_02", "USRT", 1_700.0, 1_650.0),
    _pos("acct_taxable_02", "GAOSX", 10_000.0, 9_500.0),
    _pos("acct_taxable_02", "JCPB", 2_400.0, 2_430.0),
    _pos("acct_taxable_02", "HIMU", 4_300.0, 4_250.0),
    _pos("acct_taxable_02", "BILPX", 700.0, 690.0),
    _pos("acct_taxable_02", "JHEQX", 3_000.0, 2_900.0),
    _pos("acct_taxable_02", "ARKK", 500.0, 600.0),
    _pos("acct_taxable_02", "BOTZ", 800.0, 850.0),
    _pos("acct_taxable_02", "QQQ", 2_000.0, 1_000.0),
    _pos("acct_taxable_02", "IDGT", 400.0, 420.0),
    _pos("acct_taxable_02", "DFAE", 600.0, 620.0),
    _pos("acct_taxable_02", "XSOE", 500.0, 510.0),
    _pos("acct_taxable_02", "MCO", 1_000.0, 400.0),
    _pos("acct_roth_01", "JEPI", 1_000.0, 950.0),
    _pos("acct_roth_01", "JEPQ", 900.0, 850.0),
    _pos("acct_roth_01", "HELO", 800.0, 780.0),
    _pos("acct_roth_01", "JHEQX", 700.0, 690.0),
    _pos("acct_roth_01", "USRT", 500.0, 490.0),
    _pos("acct_roth_01", "IAU", 400.0, 350.0),
    _pos("acct_roth_01", "IDGT", 300.0, 310.0),
    _pos("acct_roth_01", "IEMG", 4_000.0, 3_000.0),
    _pos("acct_roth_01", "SPAXX", 2_000.0, quantity=NAN),
    _pos("acct_trad_ira_01", "VOO", 20_000.0, 12_000.0),
    _pos("acct_wkpl_02", "RFUTX", 30_000.0, quantity=1_000.0),
])

GONE = {"the 401(k) gone": ("acct_wkpl_02",), "the IRA gone": ("acct_trad_ira_01",),
        "both gone": ("acct_wkpl_02", "acct_trad_ira_01")}
IRA = "This card was written around the Traditional IRA, which the positions file does not hold."
PLAN = ("This card was written around the Former employer's 401(k), which the positions file "
        "does not hold.")
BOTH = ("This card was written around the Traditional IRA and the Former employer's 401(k), "
        "which the positions file does not hold.")
NOTICES = {
    (): {},
    ("acct_wkpl_02",): {"Fund the international tilts": PLAN, "401(k) rollover": PLAN},
    ("acct_trad_ira_01",): {"Clear misplaced holdings from the Roth": IRA,
                            "401(k) rollover": IRA, "SAA sleeves in taxable": IRA},
    ("acct_wkpl_02", "acct_trad_ira_01"): {
        "Clear misplaced holdings from the Roth": IRA, "Fund the international tilts": PLAN,
        "401(k) rollover": BOTH, "SAA sleeves in taxable": IRA},
}


def _rolled(gone) -> pd.DataFrame:
    """HOUSEHOLD with ``gone``'s holdings sold and the money in 09259D548 in acct_wkpl_03."""
    if not gone:
        return HOUSEHOLD
    moved = float(HOUSEHOLD.loc[HOUSEHOLD["pseudonym"].isin(gone), "current_value"].sum())
    return pd.concat([HOUSEHOLD[~HOUSEHOLD["pseudonym"].isin(gone)], pd.DataFrame([
        _pos("acct_wkpl_03", "09259D548", moved, quantity=moved / 10)])], ignore_index=True)


def _render(monkeypatch, tmp_path, book, page: str, positions: pd.DataFrame):
    from streamlit.testing.v1 import AppTest
    import src.household_data as household_data
    _personal_page(monkeypatch, book, tmp_path, SYNTHETIC_RESIDENCE)
    path = tmp_path / "Portfolio_Positions_Nov-02-2026.csv"
    monkeypatch.setattr(household_data, "load_latest_positions", lambda *a, **k:
                        household_data.LoadedPositions(positions.copy(), path,
                                                       date.fromisoformat(PAGE_AS_OF)))
    return AppTest.from_file(f"pages/{page}.py", default_timeout=180).run()


def _in_order(at):
    def walk(node):
        yield node
        for child in getattr(node, "children", {}).values():
            yield from walk(child)
    return list(walk(at.main))


def _notices(at) -> "dict[str, str]":
    """{card title: its notice}, each notice read under the heading above it."""
    out, title = {}, None
    for node in _in_order(at):
        kind, value = type(node).__name__, str(getattr(node, "value", ""))
        if kind == "Markdown" and value.startswith("#### "):
            title = value.removeprefix("#### ")
        elif kind == "Markdown" and value.startswith("This card was written around"):
            out[title] = value.split(" It needs a new decision.")[0]
            assert value.endswith(" It needs a new decision."), value
    return out


@pytest.mark.parametrize("page", ["13_Household_View", "14_Asset_Location", "15_Liquidity"])
@pytest.mark.parametrize("gone", list(GONE.values()), ids=list(GONE))
def test_the_household_pages_render_after_a_rollover(monkeypatch, tmp_path, bootstrapped_book,
                                                     page, gone):  # noqa: F811
    positions = _rolled(gone)
    assert positions["current_value"].sum() == pytest.approx(HOUSEHOLD["current_value"].sum())
    assert not set(gone) & set(positions["pseudonym"]), "premise: the accounts are gone"
    at = _render(monkeypatch, tmp_path, bootstrapped_book, page, positions)
    assert not at.exception, [str(e.value)[:300] for e in at.exception]


@pytest.mark.parametrize("gone", list(NOTICES), ids=["nothing gone", *GONE])
def test_a_card_written_around_a_gone_account_says_so_under_its_heading_and_keeps_its_rows(
        monkeypatch, tmp_path, bootstrapped_book, gone):  # noqa: F811
    at = _render(monkeypatch, tmp_path, bootstrapped_book, "14_Asset_Location", _rolled(gone))
    assert not at.exception, [str(e.value)[:300] for e in at.exception]
    assert _notices(at) == NOTICES[gone]
    titles = {m.value.removeprefix("#### ") for m in at.markdown if m.value.startswith("#### ")}
    assert set(NOTICES[("acct_wkpl_02", "acct_trad_ira_01")]) <= titles, "the headings stay"
    rows = {s for d in at.dataframe if "Symbol" in d.value.columns for s in d.value["Symbol"]}
    assert {"PDBC", "SCHP", "VGIT", "VNQ"} <= rows, "SAA sleeves in taxable keeps its rows"


def _tables(book):
    with closing(sqlite3.connect(book)) as c:
        return (pd.read_sql_query("SELECT * FROM accounts", c),
                pd.read_sql_query("SELECT * FROM securities", c),
                pd.read_sql_query("SELECT * FROM asset_classes", c))


def test_every_figure_an_account_takes_with_it_has_its_account_stated(bootstrapped_book):  # noqa: F811
    from src.location_actions import HOUSEHOLD_FIGURE_ACCOUNTS, _household_placeholders
    accounts, securities, classes = _tables(bootstrapped_book)
    full = _household_placeholders(HOUSEHOLD, accounts, securities, classes)
    assert set(HOUSEHOLD_FIGURE_ACCOUNTS) <= set(full), "an entry for a figure that is gone"
    lost_with = {}
    for account in HOUSEHOLD["pseudonym"].unique():
        less = _household_placeholders(HOUSEHOLD[HOUSEHOLD["pseudonym"] != account],
                                       accounts, securities, classes)
        lost = {k for k in full if full[k] is not None and less[k] is None}
        lost_with[account] = lost
        unstated = {k for k in lost if account not in HOUSEHOLD_FIGURE_ACCOUNTS.get(k, ())}
        assert not unstated, f"{sorted(unstated)} go missing with {account} and name no account"
    assert {"workplace_plan_value"} <= lost_with["acct_wkpl_02"], "premise"
    assert {"pretax_capacity", "trad_ira_equity"} <= lost_with["acct_trad_ira_01"], "premise"


def test_any_other_missing_figure_still_raises(bootstrapped_book):  # noqa: F811
    from src.location_actions import (ACTION_GROUPS, card_account_gone, render_prose)
    accounts, _securities, _classes = _tables(bootstrapped_book)
    tilts = next(g for g in ACTION_GROUPS if g["key"] == "fund_intl_tilts")
    assert card_account_gone(tilts, HOUSEHOLD, accounts) is None, "every account is held"
    with pytest.raises(ValueError, match="intl_tilt_target_value"):
        render_prose(tilts["action"], {"intl_tilt_target_value": None,
                                       "workplace_plan_value": "x", "self_directed_value": "x"})


def test_a_figure_in_a_stateful_sentence_counts_as_the_cards_text(bootstrapped_book):  # noqa: F811
    """No card's stateful sentence prints an account's figure today; one that did would
    say so too."""
    from src.location_actions import card_account_gone
    accounts, _securities, _classes = _tables(bootstrapped_book)
    card = {"action": "A sentence with no figure.",
            "stateful_prose": {"drag": {"sized": "It rolls {workplace_plan_value}.",
                                        "unsized": "It cannot be sized."}}}
    assert card_account_gone(card, HOUSEHOLD, accounts) is None
    assert card_account_gone(card, _rolled(("acct_wkpl_02",)), accounts) == (
        PLAN + " It needs a new decision.")
