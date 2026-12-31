"""Tests for the liquidity hierarchy (src/liquidity.py) + the 'If you need cash' page.

Synthetic tests (tiering, cost model, sort/cumulative, inverse-of-shelter) run
everywhere; the render test skips without personal-mode inputs.
"""
import pathlib

import pandas as pd
import pytest

from src.liquidity import build_liquidity_ladder, EARLY_WITHDRAWAL_PENALTY
from src.location_config import ordinary_rate, ltcg_rate
from tests.page_layout import sections, tables
from tests.tax_profiles import SYNTHETIC_TAX_PROFILE
from tests.test_sell_plan import (  # noqa: F401  (bootstrapped_book is a fixture)
    SYNTHETIC_RESIDENCE, _personal_page, bootstrapped_book,
)


# ── Combined-rate helpers must fail loud on an incomplete tax_profile ──────────

def test_full_tax_profile_yields_the_expected_combined_rates():
    assert ltcg_rate(SYNTHETIC_TAX_PROFILE) == pytest.approx(
        SYNTHETIC_TAX_PROFILE["federal_ltcg"] + SYNTHETIC_TAX_PROFILE["niit"]
        + SYNTHETIC_TAX_PROFILE["state_ltcg"])
    assert ordinary_rate(SYNTHETIC_TAX_PROFILE) == pytest.approx(
        SYNTHETIC_TAX_PROFILE["federal_marginal"] + SYNTHETIC_TAX_PROFILE["state_marginal"])


@pytest.mark.parametrize("fn, drop", [
    (ltcg_rate,     "state_ltcg"),
    (ltcg_rate,     "federal_ltcg"),
    (ltcg_rate,     "niit"),
    (ordinary_rate, "state_marginal"),
    (ordinary_rate, "federal_marginal"),
])
def test_combined_rate_raises_on_missing_component(fn, drop):
    """A missing component must RAISE, not silently drop to 0 and halve the rate
    (which would understate every tax-drag / payback figure downstream)."""
    partial = {k: v for k, v in SYNTHETIC_TAX_PROFILE.items() if k != drop}
    with pytest.raises(KeyError, match=drop):
        fn(partial)

ROOT = pathlib.Path(__file__).resolve().parents[1]
TRACKER_DB = ROOT / "data" / "tracker.db"


# The Roth's two rows, named to fit the Symbol column: the tier and the note say whether
# the earnings are locked (December 2026).
_ROTH_FREE = "Roth basis"
_ROTH_EARN = "Roth earnings"


def _fixture():
    """Taxable loss / small gain / big gain / cash, a Roth (securities + cash, total
    $2,500), and a pre-tax IRA holding. The Roth is represented as basis/earnings
    tranches (not per-holding), so RGROW/RCASH never appear as ladder rows."""
    accounts = pd.DataFrame([
        {"pseudonym": "tax",  "tax_treatment": "taxable",         "display_name": "Taxable"},
        {"pseudonym": "roth", "tax_treatment": "roth_ira",        "display_name": "Roth IRA"},
        {"pseudonym": "trad", "tax_treatment": "traditional_ira", "display_name": "Trad IRA"},
    ])
    positions = pd.DataFrame([
        {"pseudonym": "tax",  "symbol": "LOSS",  "current_value": 1000.0, "total_gain_loss": -200.0, "cost_basis_total": 1200.0},
        {"pseudonym": "tax",  "symbol": "SMALL", "current_value": 1050.0, "total_gain_loss":   50.0, "cost_basis_total": 1000.0},  # +5%
        {"pseudonym": "tax",  "symbol": "BIG",   "current_value": 1500.0, "total_gain_loss":  500.0, "cost_basis_total": 1000.0},  # +50%
        {"pseudonym": "tax",  "symbol": "SPAXX", "current_value":  300.0, "total_gain_loss": float("nan"), "cost_basis_total": float("nan")},
        {"pseudonym": "roth", "symbol": "RGROW", "current_value": 2000.0, "total_gain_loss":  800.0, "cost_basis_total": 1200.0},
        {"pseudonym": "roth", "symbol": "RCASH", "current_value":  500.0, "total_gain_loss": float("nan"), "cost_basis_total": float("nan")},
        {"pseudonym": "trad", "symbol": "TDX",   "current_value": 1000.0, "total_gain_loss":    0.0, "cost_basis_total": 1000.0},
    ])
    return positions, accounts


def test_liquidity_tiers_and_costs():
    pos, acct = _fixture()
    # No basis entered (default) → the whole Roth ($2,500) is one locked earnings row.
    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE).set_index("symbol")
    ltcg = ltcg_rate(SYNTHETIC_TAX_PROFILE)
    penord = EARLY_WITHDRAWAL_PENALTY + ordinary_rate(SYNTHETIC_TAX_PROFILE)

    # Tiers: taxable loss/small/cash -> 1, taxable meaningful gain -> 2, sheltered -> 3
    assert lad.loc["LOSS", "tier"] == 1 and lad.loc["SMALL", "tier"] == 1 and lad.loc["SPAXX", "tier"] == 1
    assert lad.loc["BIG", "tier"] == 2
    assert lad.loc[_ROTH_EARN, "tier"] == 3 and lad.loc["TDX", "tier"] == 3
    # Roth per-holding lots never appear — the Roth is fungible tranches, not tickers.
    assert "RGROW" not in lad.index and "RCASH" not in lad.index

    # Costs: a loss and cash owe nothing; a taxable gain owes LTCG on the gain only;
    # pre-tax owes penalty+ordinary on the WHOLE value; with no basis, the whole Roth
    # is the locked earnings tranche at the same penalty+ordinary rate.
    assert lad.loc["LOSS", "cost_to_cash"] == 0.0
    assert lad.loc["SPAXX", "cost_to_cash"] == 0.0
    assert lad.loc["BIG", "cost_to_cash"] == pytest.approx(500.0 * ltcg, abs=0.01)
    assert lad.loc["TDX", "cost_to_cash"] == pytest.approx(1000.0 * penord, abs=0.01)
    assert lad.loc[_ROTH_EARN, "value"] == pytest.approx(2500.0, abs=0.01)
    assert lad.loc[_ROTH_EARN, "cost_to_cash"] == pytest.approx(2500.0 * penord, abs=0.01)
    # every Tier-3 row (locked Roth earnings + pre-tax) uses value × (penalty + ordinary), > $0
    t3 = lad[lad["tier"] == 3]
    assert (t3["cost_to_cash"] > 0).all(), "no Tier-3 row may show $0 cost"
    for sym, r in t3.iterrows():
        assert r["cost_to_cash"] == pytest.approx(r["value"] * penord, abs=0.01), (
            f"{sym}: Tier-3 cost must be whole-withdrawal value × {penord:.4f}"
        )


def test_an_hsa_is_priced_by_its_own_rule():
    """It was priced as an IRA, at 10% until 59½. A withdrawal before 65 that is not spent
    on medical care owes 20% and income tax (IRC § 223(f))."""
    accounts = pd.DataFrame([
        {"pseudonym": "hsa",  "tax_treatment": "hsa",             "display_name": "HSA"},
        {"pseudonym": "trad", "tax_treatment": "traditional_ira", "display_name": "Trad IRA"},
    ])
    rows = [("hsa", "HFUND", 1000.0), ("trad", "TFUND", 1000.0), ("hsa", "Pending activity", 50.0)]
    positions = pd.DataFrame([{"pseudonym": a, "symbol": s, "current_value": v,
                               "total_gain_loss": float("nan"), "cost_basis_total": float("nan")}
                              for a, s, v in rows])
    lad = build_liquidity_ladder(positions, accounts, SYNTHETIC_TAX_PROFILE).set_index("symbol")
    income_tax = ordinary_rate(SYNTHETIC_TAX_PROFILE)
    assert lad.loc["HFUND", "cost_to_cash"] == pytest.approx(1000.0 * (0.20 + income_tax))
    assert lad.loc["Pending activity", "cost_to_cash"] == pytest.approx(50.0 * (0.20 + income_tax))
    assert lad.loc["TFUND", "cost_to_cash"] == pytest.approx(1000.0 * (0.10 + income_tax))
    for symbol in ("HFUND", "Pending activity"):
        assert "20% penalty" in lad.loc[symbol, "note"] and "medical care" in lad.loc[symbol, "note"]
        assert "59½" not in lad.loc[symbol, "note"]
    assert set(lad["tier"]) == {3}


def test_each_rungs_net_is_its_value_less_its_cost_to_the_cent():
    """As the page prints them (December 2026). A pre-tax holding worth 1.10 at the
    synthetic profile's 35% costs 0.385, printed 0.39, so its net is 0.71. The net was the
    unrounded difference, 0.715, printed 0.72: a cent over the row's value less its cost. So
    were an HSA's 0.50 at 45% and a locked Roth's 1.70 at 35%. Synthetic figures, in
    dollars."""
    accounts = pd.DataFrame([
        {"pseudonym": "trad", "tax_treatment": "traditional_ira", "display_name": "Trad IRA"},
        {"pseudonym": "hsa",  "tax_treatment": "hsa",             "display_name": "HSA"},
        {"pseudonym": "roth", "tax_treatment": "roth_ira",        "display_name": "Roth IRA"},
    ])
    rows = [("trad", "TDX", 1.10), ("hsa", "HFUND", 0.50), ("roth", "RGROW", 1.70)]
    positions = pd.DataFrame([{"pseudonym": a, "symbol": s, "current_value": v,
                               "total_gain_loss": float("nan"), "cost_basis_total": float("nan")}
                              for a, s, v in rows])
    lad = build_liquidity_ladder(positions, accounts, SYNTHETIC_TAX_PROFILE).set_index("symbol")
    got = {s: (r["value"], r["cost_to_cash"], r["net_cash"]) for s, r in lad.iterrows()}
    assert got == {"TDX": (1.10, 0.39, 0.71), "HFUND": (0.50, 0.23, 0.27),
                   _ROTH_EARN: (1.70, 0.59, 1.11)}
    nets = [round(n * 100) for n in lad["net_cash"]]
    assert [round(c * 100) for c in lad["cumulative_net_cash"]] == [
        sum(nets[:i + 1]) for i in range(len(nets))], "the running total of the nets"


def test_liquidity_roth_basis_tranches():
    """Basis-aware Roth ordering (contributions first, then earnings) — NOT pro-rata.
    With a $1,500 basis on a $2,500 Roth and the owner under 59½: $1,500 becomes a
    Tier-1 free tranche (net = gross), $1,500..$2,500 the Tier-3 earnings tranche at
    the whole-withdrawal rate; the two sum to the Roth total and no per-holding row
    survives. At 59½+, the earnings tranche also becomes free (Tier 1)."""
    pos, acct = _fixture()
    penord = EARLY_WITHDRAWAL_PENALTY + ordinary_rate(SYNTHETIC_TAX_PROFILE)

    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE,
                                 roth_contribution_basis=1500.0, roth_is_qualified_age=False).set_index("symbol")
    assert _ROTH_FREE in lad.index and _ROTH_EARN in lad.index
    assert "RGROW" not in lad.index and "RCASH" not in lad.index, "no per-holding Roth split (not pro-rata)"
    free, earn = lad.loc[_ROTH_FREE], lad.loc[_ROTH_EARN]
    assert free["tier"] == 1 and free["cost_to_cash"] == 0.0 and free["net_cash"] == free["value"] == 1500.0
    assert earn["tier"] == 3 and earn["value"] == pytest.approx(1000.0, abs=0.01)
    assert earn["cost_to_cash"] == pytest.approx(1000.0 * penord, abs=0.01)
    assert free["value"] + earn["value"] == pytest.approx(2500.0, abs=0.01), "tranches sum to the Roth total"

    # 59½+ → the earnings tranche is free too (whole Roth Tier 1).
    lad_q = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE,
                                   roth_contribution_basis=1500.0, roth_is_qualified_age=True).set_index("symbol")
    assert lad_q.loc[_ROTH_EARN, "tier"] == 1 and lad_q.loc[_ROTH_EARN, "cost_to_cash"] == 0.0

    # A basis covering the whole Roth → one free tranche, no earnings row (underwater-safe cap).
    lad_full = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE, roth_contribution_basis=99_999.0).set_index("symbol")
    assert _ROTH_EARN not in lad_full.index
    assert lad_full.loc[_ROTH_FREE, "value"] == pytest.approx(2500.0, abs=0.01) and lad_full.loc[_ROTH_FREE, "tier"] == 1


def test_the_roth_rows_are_named_to_fit_the_symbol_column():
    """The Symbol column is a ticker's width. "Roth IRA — earnings (locked until 59½)" was
    cut off at 1,440 and at 3,408, and the Account and Why columns already say the rest:
    which Roth, and whether its earnings are locked (December 2026)."""
    pos, acct = _fixture()
    for qualified, tier, why in ((False, 3, "Roth earnings — locked: "),
                                 (True, 1, "Roth earnings — tax-free: ")):
        lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE,
                                     roth_contribution_basis=1500.0,
                                     roth_is_qualified_age=qualified)
        roth = lad[lad["tax_treatment"] == "roth_ira"].set_index("symbol")
        assert sorted(roth.index) == ["Roth basis", "Roth earnings"], list(roth.index)
        assert set(roth["account"]) == {"Roth IRA"}
        assert roth.loc["Roth basis", "tier"] == 1
        assert roth.loc["Roth basis", "note"].startswith("Roth contributions come out first")
        assert roth.loc["Roth earnings", "tier"] == tier, qualified
        assert roth.loc["Roth earnings", "note"].startswith(why), roth.loc["Roth earnings", "note"]


def test_liquidity_sorted_cheapest_first_and_cumulative():
    pos, acct = _fixture()
    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE)
    assert list(lad["tier"]) == sorted(lad["tier"]), "must be tier-ascending (cheapest tier first)"
    # net_cash == value − cost; cumulative == running sum of net_cash
    for _, r in lad.iterrows():
        assert r["net_cash"] == pytest.approx(round(r["value"] - r["cost_to_cash"], 2))
    assert lad["cumulative_net_cash"].tolist() == pytest.approx(lad["net_cash"].cumsum().round(2).tolist())
    assert (lad["cumulative_net_cash"].diff().dropna() >= -0.01).all(), "cumulative must be non-decreasing"


def test_within_a_tier_the_order_is_cost_per_dollar_as_the_sell_plans_is():
    """Ordered by the dollars of tax, a large position with a 20% gain came after one a
    tenth its size with a 100% gain, under a heading that says cheapest first."""
    accounts = pd.DataFrame([
        {"pseudonym": "tax",  "tax_treatment": "taxable",         "display_name": "Taxable"},
        {"pseudonym": "trad", "tax_treatment": "traditional_ira", "display_name": "Trad IRA"},
        {"pseudonym": "hsa",  "tax_treatment": "hsa",             "display_name": "HSA"},
    ])
    rows = [("tax", "SMALL_DEAR", 1_000.0, 500.0), ("tax", "LARGE_CHEAP", 10_000.0, 10_000.0 / 1.2),
            ("hsa", "SMALL_HSA", 100.0, 100.0), ("trad", "LARGE_IRA", 10_000.0, 10_000.0)]
    positions = pd.DataFrame([
        {"pseudonym": a, "symbol": s, "current_value": v, "cost_basis_total": c,
         "total_gain_loss": v - c, "quantity": 1.0} for a, s, v, c in rows])
    lad = build_liquidity_ladder(positions, accounts, SYNTHETIC_TAX_PROFILE)
    assert list(lad["symbol"]) == ["LARGE_CHEAP", "SMALL_DEAR", "LARGE_IRA", "SMALL_HSA"]
    assert lad.set_index("symbol").loc["LARGE_CHEAP", "cost_to_cash"] > \
        lad.set_index("symbol").loc["SMALL_DEAR", "cost_to_cash"], "the premise"
    share = lad["cost_to_cash"] / lad["value"]
    for _tier, group in share.groupby(lad["tier"]):
        assert group.is_monotonic_increasing

    from src.sell_plan import build_sell_plan
    securities = pd.DataFrame({"ticker": ["SMALL_DEAR", "LARGE_CHEAP"],
                               "sleeve_category": ["us_large_core"] * 2})
    picks = build_sell_plan(10_500.0, positions, accounts, securities).picks
    assert list(picks["symbol"]) == ["LARGE_CHEAP", "SMALL_DEAR"]


def test_a_holding_on_two_lines_owes_its_gains_tax_once():
    """The export prints a holding on two lines when part of it is on margin."""
    accounts = pd.DataFrame([
        {"pseudonym": "tax", "tax_treatment": "taxable", "display_name": "Taxable"}])
    line = {"pseudonym": "tax", "symbol": "FUND", "cost_basis_total": 500.0}
    positions = pd.DataFrame([{**line, "current_value": 1000.0, "total_gain_loss": 500.0},
                              {**line, "current_value": 800.0, "total_gain_loss": 300.0}])
    lad = build_liquidity_ladder(positions, accounts, SYNTHETIC_TAX_PROFILE)
    assert lad["value"].tolist() == [1800.0] and lad["embedded_gain"].tolist() == [800.0]
    assert lad["cost_to_cash"].tolist() == pytest.approx([800.0 * ltcg_rate(SYNTHETIC_TAX_PROFILE)])


def test_liquidity_taxable_ranks_before_roth_basis_at_equal_cost():
    """Within a cost_to_cash tie in Tier 1, taxable holdings must sort AHEAD of the
    Roth contribution-basis tranche — not behind it just because the Roth tranche
    is the larger dollar amount. Tapping Roth basis has a hidden cost (permanently
    forfeited tax-free space) a same-cost taxable sale does not, so taxable Tier-1
    capacity should exhaust first. Tier assignment and tier totals are unchanged —
    only the row order (and therefore the cumulative walk) shifts."""
    pos, acct = _fixture()
    # $1,500 basis < LOSS's $1,000 value? No — size the basis LARGER than every
    # individual taxable Tier-1 row (LOSS=1000, SPAXX=300) so a value-only
    # tie-break would have wrongly floated it to the very top.
    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE,
                                 roth_contribution_basis=1500.0, roth_is_qualified_age=False)
    t1 = lad[lad["tier"] == 1].reset_index(drop=True)
    # All of these are $0-cost Tier-1 rows.
    assert (t1[t1["symbol"].isin(["LOSS", "SPAXX"])]["cost_to_cash"] == 0.0).all()
    assert (t1[t1["symbol"] == _ROTH_FREE]["cost_to_cash"] == 0.0).all()
    roth_pos = t1.index[t1["symbol"] == _ROTH_FREE][0]
    taxable_pos = t1.index[t1["symbol"].isin(["LOSS", "SPAXX"])]
    assert roth_pos > taxable_pos.max(), (
        "Roth contribution-basis tranche must sort AFTER every taxable Tier-1 row, "
        f"got roth at position {roth_pos}, taxable at {list(taxable_pos)}"
    )
    # Tier totals must be unchanged by the reorder (same rows, same sum: LOSS,
    # SMALL, SPAXX, and the Roth basis tranche are all Tier 1 in this fixture).
    assert lad[lad["tier"] == 1]["value"].sum() == pytest.approx(1000.0 + 1050.0 + 300.0 + 1500.0, abs=0.01)


def test_liquidity_is_the_inverse_of_shelter_priority():
    """The core insight: sheltered money (Roth / IRA) is the LEAST liquid (Tier 3),
    even though it's the most valuable to shelter — liquidity inverts asset location."""
    pos, acct = _fixture()
    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE).set_index("symbol")
    assert lad.loc[_ROTH_EARN, "tier"] == 3 and lad.loc["TDX", "tier"] == 3
    assert lad.loc["LOSS", "tier"] == 1
    # a taxable loss converts to cash more cheaply than a sheltered dollar
    assert lad.loc["LOSS", "cost_to_cash"] < lad.loc["TDX", "cost_to_cash"]


def test_tier_capital_reconciles_to_ladder():
    """Part 2: the tier cards are pure aggregation of the ladder's own columns —
    Σ per-tier gross == total Value, Σ per-tier net == total Net cash, and gross ≥ net
    for every tier (cost is non-negative). No new tax computation is introduced."""
    pos, acct = _fixture()
    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE)
    by = lad.groupby("tier").agg(gross=("value", "sum"), net=("net_cash", "sum"))
    assert abs(by["gross"].sum() - lad["value"].sum()) < 0.01, "tier grosses must sum to total value"
    assert abs(by["net"].sum() - lad["net_cash"].sum()) < 0.01, "tier nets must sum to total net cash"
    assert (by["gross"] >= by["net"] - 0.01).all(), "gross must be >= net for every tier"


def test_marginal_cost_exhibit_derivation():
    """Part 3: marginal cost per tier = tier cost ÷ tier gross (cheapest-first) and it
    steps UP across tiers (T1 ≤ T2 ≤ T3); Tier 3 == the whole-withdrawal rate (~35%).
    Boundaries are the cumulative gross at the end of Tier 1 and Tier 2. All derived
    from the ladder's existing columns — no tax recomputation."""
    pos, acct = _fixture()
    lad = build_liquidity_ladder(pos, acct, SYNTHETIC_TAX_PROFILE)
    mc = lad.groupby("tier").agg(gross=("value", "sum"), cost=("cost_to_cash", "sum")).sort_index()
    mc["pct"] = mc["cost"] / mc["gross"] * 100
    assert mc.loc[1, "pct"] <= mc.loc[2, "pct"] <= mc.loc[3, "pct"], "marginal cost must step up T1→T2→T3"
    penord = EARLY_WITHDRAWAL_PENALTY + ordinary_rate(SYNTHETIC_TAX_PROFILE)
    assert mc.loc[3, "pct"] == pytest.approx(penord * 100, abs=0.1), "Tier 3 marginal == whole-withdrawal rate"
    cum = mc["gross"].cumsum()
    assert cum.loc[1] == pytest.approx(mc.loc[1, "gross"]), "boundary 1 = Tier-1 gross"
    assert cum.loc[2] == pytest.approx(mc.loc[1, "gross"] + mc.loc[2, "gross"]), "boundary 2 = Tier1+2 gross"


def test_liquidity_page_renders_live(monkeypatch):
    """End-to-end render on real personal data: page loads, the ladder has the
    cumulative column, tiers are the three known labels, and cumulative is monotone."""
    from src.household_data import find_latest_positions_csv
    csv = find_latest_positions_csv()
    if csv is None or not TRACKER_DB.exists() or TRACKER_DB.stat().st_size == 0:
        pytest.skip("personal-mode inputs absent")
    import src.config
    import src.db
    import src.personal_profile
    monkeypatch.setattr(src.config, "IS_DEMO", False)
    monkeypatch.setattr(src.db, "DB_PATH", TRACKER_DB)
    # Inject a SYNTHETIC Roth profile so the basis tranche renders without needing (or
    # committing) any real DOB/basis. $20k basis on the real Roth total, under 59½.
    monkeypatch.setattr(src.personal_profile, "load_roth_profile", lambda is_demo, as_of: {
        "roth_contribution_basis": 20_000.0, "date_of_birth": None,
        "is_qualified_age": False, "source": "test-synthetic"})
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "pages" / "15_Liquidity.py"), default_timeout=90).run()
    assert not at.exception, f"page raised: {at.exception}"
    # Part 2 — tier-capital cards (replaced the prose line); the three tiers reconcile
    # to Total available (gross), and the caveat + settlement caption render.
    import re
    mets = {m.label: m.value for m in at.metric}

    def _num(s):
        return float(re.sub(r"[^\d.]", "", s))

    for lbl in ("Tier 1: taxable, minimal gains", "Tier 2: taxable with gains",
                "Tier 3: locked (retirement)", "Accessible now, no penalty (Tier 1 + Tier 2)",
                "Total portfolio (gross)", "Total net if fully liquidated"):
        assert lbl in mets, f"tier card '{lbl}' missing"
    _t1, _t2, _t3 = (_num(mets["Tier 1: taxable, minimal gains"]),
                     _num(mets["Tier 2: taxable with gains"]), _num(mets["Tier 3: locked (retirement)"]))
    assert abs((_t1 + _t2 + _t3) - _num(mets["Total portfolio (gross)"])) < 1.5, "tier cards must sum to portfolio gross"
    # "Accessible now" is exactly Tier 1 + Tier 2 (excludes locked Tier 3) — same source.
    assert abs(_num(mets["Accessible now, no penalty (Tier 1 + Tier 2)"]) - (_t1 + _t2)) < 1.5, (
        "accessible-now gross must equal Tier 1 + Tier 2")
    assert _num(mets["Accessible now, no penalty (Tier 1 + Tier 2)"]) < _num(mets["Total portfolio (gross)"]), (
        "accessible-now must exclude locked Tier 3")
    assert any("T+1" in c.value and "same-day" in c.value for c in at.caption), "settlement caption missing"
    # Basis-aware caveat (replaced "can't see your basis or age"): names the templated
    # basis, the Tier-1 treatment, the verification forms, and the 5-year-clock clause.
    assert any("contribution basis of" in i.value and "Tier-1 free" in i.value
               and "Form 8606" in i.value and "5-year clocks" in i.value for i in at.caption), "basis caveat missing"
    assert not any("can't see your basis or age" in i.value
                   for i in [*at.info, *at.caption]), "stale caveat still present"
    # Part 3 — marginal cost exhibit: subheader + readout naming both boundaries
    assert "Marginal Cost of the Next Dollar Raised" in sections(at), "exhibit missing"
    assert any("before touching a taxable gain" in c.value and "before touching retirement" in c.value
               for c in at.caption), "exhibit readout missing the two boundaries"
    # ladder
    ladders = [d.value for d in at.dataframe if "Cumulative net cash ($)" in list(d.value.columns)]
    assert ladders, "liquidity ladder not rendered"
    t = ladders[0]
    assert (t["Cumulative net cash ($)"].diff().dropna() >= -0.01).all(), "cumulative must be non-decreasing"
    # The tier names the page priced with, read from the private federal profile, never
    # typed here (#724).
    from src.liquidity import residence_tax_profile, tier_labels
    _live = residence_tax_profile(src.personal_profile.load_tax_residence(False),
                                  src.personal_profile.load_federal_tax(False))
    assert set(t["Tier"]) <= set(tier_labels(_live).values())
    # Roth is two synthetic tranche rows: basis (free) in Tier 1, earnings (locked) in Tier 3.
    _syms = set(t["Symbol"])
    assert _ROTH_FREE in _syms, "Roth basis tranche missing"
    assert _ROTH_EARN in _syms, "Roth earnings tranche missing"
    _free = t[t["Symbol"] == _ROTH_FREE].iloc[0]
    _earn = t[t["Symbol"] == _ROTH_EARN].iloc[0]
    assert "Tier 1" in _free["Tier"] and float(_free["Cost to cash ($)"]) == 0.0, "basis tranche must be Tier-1, free"
    assert float(_free["Value ($)"]) == pytest.approx(20_000.0, abs=1.0), "basis tranche == entered basis"
    assert "locked" in _earn["Tier"] and float(_earn["Cost to cash ($)"]) > 0, "earnings tranche must be locked"
    # Tier-header cards reflect the shift: Tier 1 now includes the $20k basis tranche.
    assert _num(mets["Tier 1: taxable, minimal gains"]) > 20_000.0, "Tier 1 must include the Roth basis tranche"
    # Fix 1 — no locked (Tier-3) row shows $0 cost
    locked = t[t["Tier"].str.contains("locked")]
    assert not locked.empty and (locked["Cost to cash ($)"] > 0).all(), "no locked row may show $0 cost"
    # The sell plan (replaced Feature A's "sell the top N" readout, which walked the
    # ladder into the Roth and the IRAs): entering an amount plans sales from taxable
    # accounts only, and the totals read off the picks table.
    at.number_input[0].set_value(4000).run()
    assert not at.exception
    plan = tables(at).get("liquidity-picks")
    assert plan is not None, "sell plan table missing"
    _taxable = {"Individual Taxable (Self-Directed)", "Individual Taxable (TOD)"}
    assert set(plan.index) <= _taxable, "the plan picked a tax-advantaged account"
    _raised = next(m.value for m in at.markdown if m.value.startswith("**Total raised:** "))
    assert _num(_raised.split(". **")[0]) == pytest.approx(plan["Value"].map(_num).sum(), abs=0.01)
    assert not any("sell the top" in s.value for s in at.success), "Feature A's readout survived"


# ── Ordinary-income runtime profile ────────────────────────────────────────────
# Income is a real personal figure, so it lives in private/personal_profile.json
# (gitignored) rather than tracked source. Same loader shape and same graceful
# degradation as the Roth profile.

def test_demo_income_is_the_synthetic_constant():
    """Pins the committed demo income to the obviously-invented value.

    Deliberately asserts what the constant IS, not what it isn't: a
    `!= <real income>` check would bake the real figure into this tracked file,
    which is the exact leak the runtime profile exists to prevent. The real
    value is never named anywhere in the tree — it is only in the gitignored
    profile, so equality against the synthetic constant is the whole check.
    """
    from src.personal_profile import DEMO_ORDINARY_INCOME
    assert DEMO_ORDINARY_INCOME == 100_000.0


def test_demo_income_never_reads_the_private_profile(monkeypatch, tmp_path):
    """Demo must not fall through to a real profile even if one is present."""
    import src.personal_profile as pp
    p = tmp_path / "personal_profile.json"
    p.write_text('{"ordinary_income": 777777}', encoding="utf-8")
    monkeypatch.setattr(pp, "_PROFILE_PATH", p)
    prof = pp.load_income_profile(is_demo=True)
    assert prof["ordinary_income"] == pp.DEMO_ORDINARY_INCOME
    assert prof["ordinary_income"] != 777777
    assert prof["source"] == "demo-synthetic"


def test_demo_mode_uses_synthetic_income():
    from src.personal_profile import load_income_profile, DEMO_ORDINARY_INCOME
    prof = load_income_profile(is_demo=True)
    assert prof["ordinary_income"] == DEMO_ORDINARY_INCOME
    assert prof["source"] == "demo-synthetic"


def test_absent_profile_yields_unknown_income_not_zero(monkeypatch, tmp_path):
    """UNKNOWN, never zero. Zero would compute the FULL 0% ceiling as available
    headroom and advise realizing gains that are in fact taxed."""
    import src.personal_profile as pp
    monkeypatch.setattr(pp, "_PROFILE_PATH", tmp_path / "nope.json")
    prof = pp.load_income_profile(is_demo=False)
    assert prof["ordinary_income"] is None
    assert prof["ordinary_income"] != 0
    assert prof["source"] == "absent"


@pytest.mark.parametrize("body", [
    "{ not json",                       # unparseable
    '{"ordinary_income": "abc"}',       # non-numeric
    '{"ordinary_income": null}',        # explicit null
    '{"ordinary_income": 0}',           # zero == not configured
    '{"ordinary_income": -5}',          # negative
    '{}',                               # key absent
    '{"ordinary_income": 123456}',      # a bare number names no tax year (#734)
    '{"ordinary_income": {"amount": 123456}}',                  # no tax year
    '{"ordinary_income": {"tax_year": "2027", "amount": 1}}',  # not a year
    '{"ordinary_income": {"tax_year": 2027, "amount": 0}}',    # not positive
])
def test_malformed_income_degrades_to_unknown(monkeypatch, tmp_path, body):
    """A bad profile must not raise and must not fabricate an income."""
    import src.personal_profile as pp
    p = tmp_path / "personal_profile.json"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(pp, "_PROFILE_PATH", p)
    assert pp.load_income_profile(is_demo=False)["ordinary_income"] is None


def test_personal_profile_income_is_read(monkeypatch, tmp_path):
    import src.personal_profile as pp
    p = tmp_path / "personal_profile.json"
    p.write_text('{"ordinary_income": {"tax_year": 2027, "amount": 123456}}', encoding="utf-8")
    monkeypatch.setattr(pp, "_PROFILE_PATH", p)
    prof = pp.load_income_profile(is_demo=False)
    assert prof["ordinary_income"] == 123456.0 and prof["tax_year"] == 2027
    assert prof["source"] == "private/personal_profile.json"


@pytest.mark.parametrize("body, problem", [
    (None, None),                                              # no file: nothing was entered
    ('{"date_of_birth": "1990-01-31", "roth_contribution_basis": 100}', None),
    ('{"date_of_birth": "1/31/1990"}', "Invalid isoformat string: '1/31/1990'"),
    ('{"roth_contribution_basis": "a lot"}', "could not convert string to float: 'a lot'"),
])
def test_a_roth_entry_that_cannot_be_read_is_not_called_absent(
        monkeypatch, tmp_path, body, problem):
    """A mistyped date read as if nothing had been entered, so the page asked for the
    entry that was already there."""
    from datetime import date
    import src.personal_profile as pp
    path = tmp_path / "personal_profile.json"
    if body is not None:
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(pp, "_PROFILE_PATH", path)
    got = pp.load_roth_profile(is_demo=False, as_of=date(2026, 11, 2))
    assert got["problem"] == problem
    if problem:
        assert got["source"] == "invalid" and got["roth_contribution_basis"] == 0.0


def test_the_page_says_why_the_roth_entries_were_not_read(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    import src.personal_profile as pp
    at, _copy = _personal_page(monkeypatch, bootstrapped_book, tmp_path, SYNTHETIC_RESIDENCE)
    monkeypatch.setattr(pp, "load_roth_profile", lambda is_demo, as_of: {
        "roth_contribution_basis": 0.0, "date_of_birth": None, "is_qualified_age": False,
        "source": "invalid", "problem": "Invalid isoformat string: '1/31/1990'"})
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("could not be read (Invalid isoformat string: '1/31/1990')" in w.value
               for w in at.warning)
    assert not any("No Roth contribution basis is configured" in i.value
                   for i in [*at.info, *at.caption])


_LADDER_DOLLARS = ("Value ($)", "Embedded Gain ($)", "Cost to cash ($)", "Net cash ($)",
                   "Cumulative net cash ($)")


def test_the_ladder_prints_every_dollar_column_to_the_cent(
        monkeypatch, tmp_path, bootstrapped_book):  # noqa: F811
    """Each row's value less its cost is its net, and the running total adds up, as printed
    (December 2026). In whole dollars an HSA's 1.01 dollars of cash, 50% to take out at the
    page's rates, printed a dollar of value, a dollar of cost and no net, and a locked row's
    cost under 50 cents printed none. Synthetic figures."""
    import json
    from datetime import date

    import src.household_data as household_data
    import tests.test_sell_plan as tsp

    positions = pd.concat([tsp.PAGE_POSITIONS, pd.DataFrame([
        tsp._pos("acct_hsa_01", "FDRXX", 1.01, quantity=tsp.NAN),
        tsp._pos("acct_trad_ira_01", "FZFXX", 0.75, quantity=tsp.NAN)])], ignore_index=True)
    at, _copy = _personal_page(monkeypatch, bootstrapped_book, tmp_path, SYNTHETIC_RESIDENCE)
    path = tmp_path / "Portfolio_Positions_Nov-02-2026.csv"
    monkeypatch.setattr(household_data, "load_latest_positions", lambda *a, **k:
                        household_data.LoadedPositions(positions.copy(), path,
                                                       date.fromisoformat(tsp.PAGE_AS_OF)))
    at.run()
    assert not at.exception, at.exception
    table = next(d for d in at.dataframe if "Cumulative net cash ($)" in list(d.value.columns))
    config = json.loads(table.proto.columns)
    for column in _LADDER_DOLLARS:
        printed = config[column]["type_config"]
        assert printed.get("format") == "dollar" and printed.get("step") is None, (
            f"{column} does not print to the cent: {printed}")

    t = table.value

    def cents(column: str) -> pd.Series:
        return t[column].map(lambda v: round(float(v) * 100))

    assert (cents("Value ($)") - cents("Cost to cash ($)") == cents("Net cash ($)")).all(), (
        "a row's printed value less its printed cost must be its printed net")
    assert list(cents("Cumulative net cash ($)")) == list(cents("Net cash ($)").cumsum()), (
        "the running total must be the printed nets added up")
    rung = t.set_index("Symbol")
    assert tuple(rung.loc["FDRXX", ["Value ($)", "Cost to cash ($)", "Net cash ($)"]]) == (
        1.01, 0.51, 0.50)
    assert rung.loc["FZFXX", "Cost to cash ($)"] == 0.30, "a locked row's cost, to the cent"


# ── Headroom is a budget, and unknown income must collapse it ──────────────────

def test_ltcg_headroom_unknown_income_returns_none():
    from src.location_config import ltcg_headroom
    assert ltcg_headroom(None, 2026) is None


def test_ltcg_headroom_never_reports_full_ceiling_for_unknown_income():
    """The specific wrong answer this design exists to prevent."""
    from src.location_config import LTCG_ZERO_RATE_CEILING_SINGLE, ltcg_headroom
    for year, entry in LTCG_ZERO_RATE_CEILING_SINGLE.items():
        assert ltcg_headroom(None, year) != entry["amount"]


def test_the_zero_rate_ceiling_is_each_years_irs_figure_with_its_source():
    """#728. Each year's ceiling is section 3.03's maximum zero rate amount for All
    Other Individuals in that year's revenue procedure, cited with its date. 2026's is
    Rev. Proc. 2025-32's (49,450), not 2025's (48,350), which the old constant held."""
    from src.location_config import LTCG_ZERO_RATE_CEILING_SINGLE as table
    assert {y: e["amount"] for y, e in table.items()} == {2026: 49_450.0, 2027: 51_050.0}
    assert table[2026]["source"].startswith("Rev. Proc. 2025-32 (IR-2025-103), section 3.03")
    assert table[2026]["source_date"] == "October 9, 2025"
    assert table[2027]["source"].startswith("Rev. Proc. 2026-35 (IR-2026-133), section 3.03")
    assert table[2027]["source_date"] == "November 5, 2026"
    for entry in table.values():
        assert "All Other Individuals" in entry["source"]


def test_a_year_with_no_ceiling_has_no_headroom():
    """No other year's ceiling stands in for a year the table does not hold."""
    from src.location_config import ltcg_headroom, ltcg_zero_rate_ceiling
    assert ltcg_zero_rate_ceiling(2025) is None and ltcg_zero_rate_ceiling(None) is None
    assert ltcg_headroom(1.0, 2025) is None
    assert ltcg_headroom(1.0, None) is None


@pytest.mark.parametrize("year", [2026, 2027])
def test_ltcg_headroom_known_income(year):
    from src.location_config import ltcg_headroom, ltcg_zero_rate_ceiling
    c = ltcg_zero_rate_ceiling(year)["amount"]
    assert ltcg_headroom(c + 51_650.0, year) == 0.0                   # above — exhausted
    assert ltcg_headroom(c, year) == 0.0                              # exactly at it
    assert ltcg_headroom(c - 8_350.0, year) == pytest.approx(8_350.0)  # below — real room
    assert ltcg_headroom(0.5, year) == pytest.approx(c - 0.5)


def test_income_constant_absent_from_tracked_config():
    """The tracked config must expose no income constant at all, and no ceiling that
    names a year in its own name (#728)."""
    import src.location_config as lc
    assert not hasattr(lc, "ORDINARY_INCOME_2026")
    assert not hasattr(lc, "LTCG_HEADROOM_2026")
    assert not hasattr(lc, "LTCG_0_BRACKET_CEILING_SINGLE_2026")
