"""Capital Deployment two to a row from 2,200px (December 2026).

Three panels, each ending in a divider: Deploy New Cash down to the Execute and Log
button; the suggested shares, the drift preview and their caption, in a panel made from
the grid where the page writes them; Rebalancing Check. With an amount entered the shares
sit beside the amounts and the check takes both columns. With none, or with an amount the
page cannot split, the check sits beside the cash. Methodology stays below at full width.
Below 2,200px the page keeps its order, with a divider above Suggested Shares and one
above Methodology that it did not have.
"""
from __future__ import annotations

import os
import shutil
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from tests.section_grids import ROOT, heading, rendered, rendered_grids

PAGE = ROOT / "pages" / "11_Capital_Deployment.py"
FROZEN_BOOK = ROOT / "tests" / "fixtures" / "frozen_book.db"
G, P = "endow-grid-deployment", "endow-panel-deployment-"

pytestmark = pytest.mark.usefixtures("frozen_book_module")


def _render(cash: float):
    import streamlit as st
    st.cache_data.clear()
    at = AppTest.from_file(str(PAGE), default_timeout=300)
    at.session_state["contrib_cash"] = cash
    at.run()
    st.cache_data.clear()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


@pytest.fixture(scope="module")
def amount(frozen_book_module):
    return _render(1000.0)


@pytest.fixture(scope="module")
def none(frozen_book_module):
    return _render(0.0)


@pytest.fixture
def unsplit(tmp_path, monkeypatch):
    """An amount entered on a book whose sleeve holds nothing: the page warns, and suggests none."""
    import src.db
    import src.prices
    db = tmp_path / "book.db"
    shutil.copyfile(FROZEN_BOOK, db)
    os.chmod(db, 0o644)
    with sqlite3.connect(db) as con:
        assert con.execute("DELETE FROM trades WHERE ticker = 'AVDV'").rowcount > 0
    con.close()
    monkeypatch.setattr(src.db, "DB_PATH", db)
    monkeypatch.setattr(src.db, "_migrated_paths", set())
    src.prices._reset_trailing_memo()
    at = _render(1000.0)
    assert [w.value for w in at.warning if "no holdings yet" in w.value], "premise: it warns"
    return at


@pytest.fixture
def outside(tmp_path, monkeypatch):
    """No amount entered, on a book whose bands are cut to a hundredth of a percent, so its
    sleeves sit outside them and the check asks for corrective cash."""
    import src.db
    import src.prices
    db = tmp_path / "book.db"
    shutil.copyfile(FROZEN_BOOK, db)
    os.chmod(db, 0o644)
    with sqlite3.connect(db) as con:
        assert con.execute("UPDATE asset_classes SET tolerance_band = 0.0001 "
                           "WHERE parent_id IS NOT NULL").rowcount > 0
    con.close()
    monkeypatch.setattr(src.db, "DB_PATH", db)
    monkeypatch.setattr(src.db, "_migrated_paths", set())
    src.prices._reset_trailing_memo()
    return _render(0.0)


def _in(elements, panel):
    return [e for e, inside in elements if inside and inside[-1] == panel]


def _cases(request):
    return {name: request.getfixturevalue(name) for name in ("amount", "none", "unsplit")}


def test_the_shares_beside_the_amounts_and_with_none_the_check_beside_the_cash(request):
    cases = _cases(request)
    assert rendered_grids(cases["amount"]) == {G: [f"{P}cash", f"{P}shares", f"{P}check"]}
    for name in ("none", "unsplit"):
        assert rendered_grids(cases[name]) == {G: [f"{P}cash", f"{P}check"]}, name


def test_deploy_new_cash_runs_down_to_the_execute_and_log_button(request):
    for name, at in _cases(request).items():
        cash = _in(rendered(at), f"{P}cash")
        assert cash[0].type == "subheader" and heading(cash[0]) == "Deploy New Cash", name
        assert [e.type for e in cash].count("number_input") == 1, name
        kinds = [e.type for e in cash]
        assert kinds[-1] == "divider" and kinds.count("divider") == 1, (name, kinds)
        last = cash[-2]
        if name == "amount":
            assert (last.type, last.label) == ("button", "Execute and Log")
        elif name == "none":
            assert (last.type, last.value) == (
                "info", "Enter a cash amount above to see contribution suggestions.")
        else:
            assert last.type == "warning" and "no holdings yet" in last.value


def test_the_shares_the_preview_and_their_caption_in_a_panel_of_their_own(amount):
    elements = rendered(amount)
    shares = _in(elements, f"{P}shares")
    assert [e.label for e in shares if e.type == "expander"] == [
        "Suggested Shares (recomputed from edited amounts)", "Post-deployment drift preview"]
    assert [e.type for e in shares][-2:] == ["caption", "divider"]
    assert [e.type for e in shares].count("divider") == 1
    assert shares[-2].value.startswith("To overweight a sleeve persistently")
    assert not [e for e in _in(elements, f"{P}cash") if e.type == "expander"]


def test_the_shares_and_the_drift_preview_open_expanded(amount):
    """At 3,408 the shares left room under them, beside the taller amounts, and the preview
    opened closed. Open, it fills that room; below 2,200px the page is longer by its table
    (December 2026)."""
    opened = [(e.label, e.proto.expanded) for e in _in(rendered(amount), f"{P}shares")
              if e.type == "expander"]
    assert opened == [("Suggested Shares (recomputed from edited amounts)", True),
                      ("Post-deployment drift preview", True)], opened


def test_the_rebalancing_check_ends_in_its_divider_and_methodology_keeps_the_full_width(request):
    for name, at in _cases(request).items():
        elements = rendered(at)
        check = _in(elements, f"{P}check")
        assert check[0].type == "subheader" and heading(check[0]) == "Rebalancing Check", name
        kinds = [e.type for e in check]
        assert kinds[-1] == "divider" and kinds.count("divider") == 1, (name, kinds)
        method = [i for i, (e, inside) in enumerate(elements)
                  if e.type == "expander" and e.label == "Methodology"]
        assert len(method) == 1 and not elements[method[0]][1], name
        assert elements[method[0] - 1][0] is check[-1], "Methodology follows the check"


def test_the_corrective_cash_help_names_deploy_new_cash_without_placing_it(outside):
    """From 2,200px the check sits beside Deploy New Cash, not under it: the help on the
    corrective cash names that section, without "above"."""
    asked = [e for e in _in(rendered(outside), f"{P}check")
             if e.type == "number_input" and e.key == "rebal_cash"]
    assert len(asked) == 1, "premise: a sleeve outside its band asks for corrective cash"
    assert asked[0].label == "Cash for corrective rebalancing ($)"
    assert asked[0].help.endswith(". Routine contributions go in Deploy New Cash."), asked[0].help
    assert "above" not in asked[0].help and "below" not in asked[0].help


def test_the_differences_between_weights_are_in_percentage_points(amount):
    """The check's drift and the preview's change are differences between two weights, so
    they print in percentage points, as SAA and Household View print theirs, where a
    percent sign read as a share of the book. Labels and formats only: the columns keep
    their names in the data (December 2026)."""
    import json
    printed = {}
    for table in amount.dataframe:
        config = json.loads(table.proto.columns)
        for name in ("Drift", "Change"):
            if name in table.value.columns:
                printed[name] = (config[name]["label"], config[name]["type_config"]["format"])
    assert printed == {"Drift": ("Drift (pp)", "%+.1f"), "Change": ("Change (pp)", "%+.1f")}
    assert not [c for t in amount.dataframe for c in t.value.columns if "(pp)" in c]


def test_the_caption_does_not_place_the_share_counts(amount):
    said = [c.value for c in amount.caption if "share counts" in c.value]
    assert len(said) == 1 and "the share counts recompute automatically" in said[0]
    assert "below" not in said[0]
