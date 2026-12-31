"""Liquidity hierarchy for the personal-mode 'If you need cash' page.

The question this answers: to raise cash for a house or car in the next 5–10 years,
what do you sell first? That ranking is nearly the INVERSE of asset location. Money
in tax-advantaged accounts (Roth, both IRAs, 401k) is effectively LOCKED before 59½ —
a withdrawal triggers a 10% early-withdrawal penalty plus ordinary income tax — while
taxable brokerage is fully liquid, taxed only on the embedded gain. So holdings are
ranked by 'how cheaply can I turn this into spendable cash', cheapest first.

Reuses the existing model — compute_embedded_gain(positions) for per-holding gain +
cost basis (cash rows return NaN gain and are treated as immediately spendable), the
account tax_treatment for the wrapper, and the tax profile's rates. No new tax
derivation.

THE TAX PROFILE THIS PAGE PRICES WITH is ``residence_tax_profile``: the federal rates
and the tax year they are for (personal_profile.load_federal_tax, #724), and state and
local rates from the owner's tax residence (load_tax_residence, #706). Both live in the
gitignored private/personal_profile.json; demo mode and tests read synthetic ones. The
committed tree holds no rate of the owner's and names no home state. Asset Location
builds its profile the same way.
"""
from __future__ import annotations

import pandas as pd

from src.household import compute_embedded_gain
from src.ingestion.fidelity import PENDING_ACTIVITY_LABEL, is_pending_activity
from src.location_config import ordinary_rate, ltcg_rate

# Early-withdrawal penalty on IRAs and workplace plans before age 59½.
EARLY_WITHDRAWAL_PENALTY: float = 0.10
# An HSA has its own: 20% on a withdrawal before 65 that is not spent on medical care,
# and none on one that is (IRC § 223(f)). It was priced as an IRA, at 10% until 59½.
HSA_NONMEDICAL_PENALTY: float = 0.20
HSA_AGE = 65
# Embedded-gain % below which a taxable lot is "small gain" (Tier 1, minimal tax).
SMALL_GAIN_PCT: float = 10.0

def tier_labels(tax_profile: dict[str, float]) -> dict[int, str]:
    """The ladder's tier names. Tier 2's states the federal gains rate, read from the
    profile the ladder was priced with."""
    return {
        1: "Tier 1 · free / cheap",
        2: f"Tier 2 · moderate ({float(tax_profile['federal_ltcg']):.0%} federal LTCG)",
        3: "Tier 3 · locked (penalty + tax)",
    }


def residence_tax_profile(residence: dict, federal: dict) -> dict[str, float]:
    """The rates this page prices with: federal from ``federal``
    (personal_profile.load_federal_tax: the ordinary and gains rates, the net investment
    income tax's rate where it applies, and the tax year), state and local summed over
    the residence's jurisdictions. With no jurisdictions the state and local rates are
    0.0, and ``gain_tax_note`` says that no state or local tax is included rather than
    letting the 0 pass for a rate. A federal profile with no rates (its ``problem``
    set) raises: no committed rate stands in for the owner's."""
    for key in ("federal_marginal", "federal_ltcg", "niit", "tax_year"):
        if federal.get(key) is None:
            raise ValueError(f"no federal {key}: {federal.get('problem') or 'not supplied'}")
    juris = residence.get("jurisdictions") or []
    return {
        "federal_marginal": float(federal["federal_marginal"]),
        "federal_ltcg": float(federal["federal_ltcg"]),
        "niit": float(federal["niit"]),
        "state_marginal": round(sum(float(j["ordinary_rate"]) for j in juris), 6),
        "state_ltcg": round(sum(float(j["gains_rate"]) for j in juris), 6),
        "tax_year": int(federal["tax_year"]),
    }


def residence_names(residence: dict) -> str:
    """'A', 'A and B', 'A, B and C' — the jurisdictions the residence names, or ''."""
    names = [str(j["name"]) for j in (residence.get("jurisdictions") or [])]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def gain_tax_note(tax_profile: dict[str, float], tax_location: str) -> str:
    """The tax a taxable gain is priced at, in words read from the profile: the combined
    rate, then its parts. ``tax_location`` names the state and local jurisdictions; ''
    with a 0 state rate says that none is included."""
    fed = float(tax_profile["federal_ltcg"])
    total = ltcg_rate(tax_profile)
    head = f"{total:.2%} on the gain (tax year {int(tax_profile['tax_year'])}): {fed:.0%} federal"
    if float(tax_profile["niit"]) > 0:
        head += f" + {float(tax_profile['niit']):.1%} net investment income tax"
    if tax_location:
        return f"{head} + {tax_location}"
    if float(tax_profile["state_ltcg"]) == 0.0:
        return f"{head} only; no state or local tax is included"
    return f"{head} + {tax_profile['state_ltcg']:.2%} state"


def build_liquidity_ladder(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    tax_profile: dict[str, float],
    roth_contribution_basis: float = 0.0,
    roth_is_qualified_age: bool = False,
    tax_location: str = "",
) -> pd.DataFrame:
    """Rank every household holding by cost to convert to spendable cash, cheapest
    first. Returns a DataFrame with columns:
      symbol, account, tax_treatment, value, embedded_gain, tier, cost_to_cash,
      net_cash (value − cost − pending_netted), cumulative_net_cash (running total,
      cheapest first), pending_netted, note (plain-language reason).

    PENDING ACTIVITY (#705). The export's pending-activity line is cash in its account.
    A positive amount is a cash rung of its own. A negative amount is cash already
    spoken for: it nets against the account's cash rungs first (rows with no embedded
    gain), then against the account's other rungs in ladder order, cheapest first. A
    rung it reaches carries the amount in ``pending_netted``, and its value and net
    cash fall by it, never below the rung's cost: so no rung or tier is negative, the
    running total never falls, and the account's rungs sum to its total in the export.
    A Roth's line is in the Roth total its tranches split. What no rung of the account
    can cover is in ``attrs["pending_uncovered"]`` ({account: dollars}).

    Tiers:
      1  taxable at a loss / small gain, and taxable cash/money-market — ~$0 tax;
         plus the Roth CONTRIBUTION-BASIS tranche (comes out first, free, any age).
      2  taxable with a meaningful embedded gain — the profile's long-term rate on the
         gain, its note naming the parts (gain_tax_note; ``tax_location`` names the
         state and local jurisdictions).
      3  pre-tax IRA/401k (10% penalty + ordinary income on the whole withdrawal), an
         HSA (20% + ordinary income, unless it pays for medical care), and the Roth
         EARNINGS tranche when the owner is under 59½ — locked.

    Roth IRA — basis-aware ordering, NOT pro-rata. The IRS Roth withdrawal order is
    contributions first (tax- and penalty-free at any age), then earnings (free only
    at 59½+ and a 5-year account). That is an ordering over CUMULATIVE dollars, not a
    per-holding split — which security you sell is irrelevant to the cost — so the
    whole Roth is collapsed to two synthetic, fungible tranche rows:
      free_tranche     = min(roth_contribution_basis, roth_total)   # underwater-safe
      earnings_tranche = max(0, roth_total − free_tranche)
    The basis tranche is Tier 1 (net = gross). The earnings tranche is Tier 1 (free)
    when ``roth_is_qualified_age`` else Tier 3 (10% penalty + ordinary). basis/age
    come from the personal profile (src/personal_profile); with a zero basis this
    reduces to one locked earnings row = the whole Roth, the prior behavior.

    Within a tier: rows are ordered by cost as a share of value, what the next dollar
    costs, which is the order the sell plan takes them in. Ordered by the dollars of tax, a
    large position with a small gain came after a small one with a large gain. A $0-cost
    Roth row (basis, or qualified earnings) ranks AFTER every $0-cost taxable row,
    never ahead of one on account of being the larger dollar amount. A Roth
    withdrawal has a real cost the model doesn't price — it permanently forfeits
    that dollar's future tax-free space, which a same-cost taxable sale does not —
    so taxable Tier-1 capacity is meant to exhaust before Roth basis is tapped.
    Only the ORDER shifts; tier assignment (and therefore tier totals and
    Accessible-now) is unchanged.
    """
    ord_rate = ordinary_rate(tax_profile)   # federal + state + local ordinary
    ltcg = ltcg_rate(tax_profile)           # federal LTCG + state + local on gains
    penord = EARLY_WITHDRAWAL_PENALTY + ord_rate
    gain_note = gain_tax_note(tax_profile, tax_location)

    def _locked(treatment: str) -> "tuple[float, str, str]":
        """A pre-tax account's (cost as a share of the withdrawal, kind, why)."""
        if treatment == "hsa":
            return HSA_NONMEDICAL_PENALTY + ord_rate, "an HSA", (
                f"{HSA_NONMEDICAL_PENALTY:.0%} penalty + ordinary income on a withdrawal "
                f"before {HSA_AGE}, unless it pays for medical care")
        return penord, "a pre-tax account", (
            "10% penalty + ordinary income on the whole withdrawal if before 59½")
    eg, _ = compute_embedded_gain(positions_df)

    def _priced(value: float, cost: float) -> dict:
        """A rung's value, cost and net cash as the page prints them: each to the cent, the
        net the value less the cost, so the row and the running total add up as printed.
        The net was the unrounded value less the unrounded cost, a cent from the printed
        figures' difference where both rounded the same way."""
        value, cost = round(float(value), 2), round(float(cost), 2)
        return {"value": value, "cost_to_cash": cost, "net_cash": round(value - cost, 2)}

    # One row an account and symbol, as the gains above are: the export prints a holding on
    # two lines when part of it is on margin, and each line then owed the whole gain's tax.
    held = positions_df.groupby(["pseudonym", "symbol"], as_index=False, sort=False)[
        "current_value"].sum()

    merged = (
        held
        .merge(accounts_df[["pseudonym", "tax_treatment", "display_name"]], on="pseudonym", how="left")
        .merge(eg[["pseudonym", "symbol", "embedded_gain", "cost_basis", "gain_pct"]],
               on=["pseudonym", "symbol"], how="left")
    )

    rows: list[dict] = []
    pending: dict[str, float] = {}      # account -> its negative pending, to net below
    for _, r in merged.iterrows():
        tt = r.get("tax_treatment")
        if tt == "roth_ira":
            continue    # Roth is aggregated into basis/earnings tranches below (ordering, not per-holding)
        value = float(r["current_value"])
        if is_pending_activity(r["symbol"]):
            account = r.get("display_name") or ""
            if value < 0:
                pending[account] = pending.get(account, 0.0) + value
                continue
            if value == 0:
                continue
            if tt == "taxable":
                tier, cost, note = 1, 0.0, "Pending activity — cash in this account, no tax"
            else:
                rate, kind, why = _locked(tt)
                tier, cost = 3, value * rate
                note = f"Pending activity — cash in {kind}: {why}"
            rows.append({
                "symbol": PENDING_ACTIVITY_LABEL, "account": account, "tax_treatment": tt,
                **_priced(value, cost), "embedded_gain": None, "tier": tier,
                "note": note, "_cash": True,
            })
            continue
        egv = r["embedded_gain"]
        gain_pct = r["gain_pct"]

        if tt == "taxable":
            if pd.isna(egv):                    # cash / money-market — no gain, spendable now
                tier, cost, note = 1, 0.0, "Taxable cash — spendable immediately, no tax"
            else:
                egv = float(egv)
                cost = max(0.0, egv) * ltcg     # only gains are taxed; a loss owes nothing
                if egv <= 0 or (pd.notna(gain_pct) and float(gain_pct) < SMALL_GAIN_PCT):
                    tier, note = 1, "Taxable at a loss or small gain — minimal or no tax"
                else:
                    tier, note = 2, f"Taxable with a meaningful gain — {gain_note}"
        else:
            # Pre-tax (Traditional IRA, 401(k)/workplace, HSA): LOCKED — the WHOLE
            # withdrawal is penalized + ordinary-taxed if taken early.
            rate, _kind, why = _locked(tt)
            tier, cost = 3, value * rate
            note = ("HSA — " if tt == "hsa" else "Pre-tax — ") + why

        rows.append({
            "symbol": r["symbol"],
            "account": r.get("display_name") or "",
            "tax_treatment": tt,
            **_priced(value, cost),
            "embedded_gain": (round(float(egv), 2) if pd.notna(egv) else None),
            "tier": tier,
            "note": note,
            "_cash": pd.isna(egv),
        })

    # ── Roth IRA — contribution-basis ordering (two fungible tranches) ───────────
    roth = merged[merged["tax_treatment"] == "roth_ira"]
    if not roth.empty:
        roth_total = float(roth["current_value"].sum())
        roth_account = str(roth["display_name"].iloc[0] or "Roth IRA")
        free_tranche = min(max(0.0, float(roth_contribution_basis)), roth_total)   # underwater-safe cap
        earnings_tranche = max(0.0, roth_total - free_tranche)

        # The two rows are named to fit the Symbol column, a ticker's width: the Account
        # column names the Roth, and the tier and the note say whether it is locked.
        if free_tranche > 0:
            rows.append({
                "symbol": "Roth basis",
                "account": roth_account, "tax_treatment": "roth_ira",
                **_priced(free_tranche, 0.0), "embedded_gain": None, "tier": 1,
                "note": "Roth contributions come out first — tax- and penalty-free at any age (basis you entered)",
            })
        if earnings_tranche > 0:
            if roth_is_qualified_age:
                e_tier, e_cost = 1, 0.0
                e_note = "Roth earnings — tax-free: you are 59½+ (a 5-year account is assumed, not verified)"
            else:
                e_tier, e_cost = 3, earnings_tranche * penord
                e_note = "Roth earnings — locked: 10% penalty + ordinary income if withdrawn before 59½"
            rows.append({
                "symbol": "Roth earnings",
                "account": roth_account, "tax_treatment": "roth_ira",
                **_priced(earnings_tranche, e_cost), "embedded_gain": None,
                "tier": e_tier,
                "note": e_note,
            })

    if not rows:
        empty = pd.DataFrame(columns=[
            "symbol", "account", "tax_treatment", "value", "embedded_gain",
            "tier", "cost_to_cash", "net_cash", "cumulative_net_cash", "pending_netted",
            "note"])
        empty.attrs["pending_uncovered"] = {a: round(-v, 2) for a, v in pending.items()}
        return empty

    out = (
        pd.DataFrame(rows)
        .assign(_roth_last=lambda d: (d["tax_treatment"] == "roth_ira").astype(int),
                _share=lambda d: (d["cost_to_cash"] / d["value"].where(d["value"] > 0)
                                  ).fillna(0.0).round(4),
                _cash=lambda d: d["_cash"].fillna(False).astype(bool))
        .sort_values(["tier", "_share", "_roth_last", "value"],
                     ascending=[True, True, True, False])
        .drop(columns=["_roth_last", "_share"])
        .reset_index(drop=True)
    )
    out["pending_netted"] = 0.0
    uncovered: dict[str, float] = {}
    for account, amount in sorted(pending.items()):
        left = -amount
        mine = out[out["account"] == account]
        # The account's cash first, then its other rungs in ladder order.
        for i in list(mine.index[mine["_cash"]]) + list(mine.index[~mine["_cash"]]):
            if left <= 0.005:
                break
            room = float(out.at[i, "net_cash"])
            take = round(min(room, left), 2)
            if take <= 0:
                continue
            out.at[i, "pending_netted"] = round(take, 2)
            out.at[i, "value"] = round(float(out.at[i, "value"]) - take, 2)
            out.at[i, "net_cash"] = round(room - take, 2)
            out.at[i, "note"] = (f"{out.at[i, 'note']} · {take:,.2f} of it covers this "
                                 "account's pending activity")
            left -= take
        if left > 0.005:
            uncovered[account] = round(left, 2)
    out = out.drop(columns="_cash")
    out["cumulative_net_cash"] = out["net_cash"].cumsum().round(2)
    out.attrs["pending_uncovered"] = uncovered
    return out
