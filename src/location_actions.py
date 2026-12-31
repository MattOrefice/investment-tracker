"""Authored action groups for the Asset Location page.

Six decisions, not thirty-two rows. Scores and prose are AUTHORED here (the
repository owner's judgement) — they are NOT computed from the data and there is
deliberately no scoring formula. The underlying rows still come from
``build_location_register`` (PR A); this module only groups and narrates them.

Dollar figures inside prose are TEMPLATED from live data via named placeholders
({value}, {embedded_gain}, {annual_benefit}, {count}) — never hardcoded. If a
placeholder a group's prose uses cannot resolve against the current CSV,
``render_prose`` RAISES rather than emitting a blank or "$0".

Placeholder resolution (per group, against the newest positions CSV):
  {value}          Σ current_value of the group's symbols in its accounts
                   (for deploy_roth_cash: the Roth's idle cash)
  {count}          number of those holdings
  {embedded_gain}  Σ embedded_gain of those holdings (compute_embedded_gain)
  {annual_benefit} Σ annual_benefit of the group's matching REGISTER rows
                   (symbols ∩ case_filter ∩ accounts)
  {register_count} number of those register rows — the holdings actually driving
                   {annual_benefit}; differs from {count} for matched_symbols
                   groups (frozen_tod_income counts its municipal fund, which is
                   never a row)
value/count/embedded_gain are position-based (the whole holding); annual_benefit
is register-based (only the mislocated rows). This asymmetry is intentional and
matches the authored prose.
"""
from __future__ import annotations

import re
from typing import NamedTuple

import pandas as pd

from src.household import (
    compute_embedded_gain, compute_sleeve_by_account, sleeve_display_name,
)
from src.location_config import ROLLOVER_SOURCE_PSEUDONYM
from src.prose_helpers import and_list, escape_md

# Distinguishes "argument omitted — resolve it" from an explicit None, which means
# "known to be unknown". Both are meaningful for ordinary income, so they cannot
# share a default.
_UNSET = object()

# ── Authored prose (verbatim; do not edit for style) ───────────────────────────

# {value} is a cash BALANCE (largest cash sleeve in any Roth, see _roth_idle_cash),
# not a provenance. It used to be called "this year's contribution", which asserts
# an identity nothing here can check — the repo holds no contribution ledger, and
# an idle Roth balance can equally be a swept dividend or a sale awaiting
# redeployment. The deploy argument does not depend on how it got there.
# The SIZE OF THE EFFECT, not urgency adjectives (#309). The buys split in proportion
# to each sleeve's gap, so every leg closes the same share of its own gap — cash ÷
# Σgap — and one number states what the trade does. The sentence is then true and
# calibrated at $450 or $45,000 alike; "every day it sits is compounding you don't
# get back" was true at any amount and so said nothing about this one.
_DEPLOY_ROTH_CASH_PROS = (
    "Zero tax, zero friction, one session. {value} is sitting uninvested "
    "in a money market inside your most valuable account, the one wrapper where "
    "growth is never taxed. Deployed as sized below, it closes {gap_share_closed} of "
    "every underweight sleeve's gap to target at once — {deploy_largest_sleeve}, the "
    "deepest underweight, moves from {largest_current} to {largest_after} of the "
    "household against its {largest_target} target. The buys are sized to each "
    "sleeve's dollar gap, so the trade closes an allocation gap and a location gap "
    "together — the largest share goes to the deepest underweight, not split by a "
    "round number."
)

# THE DEPLOY FLOOR (#309). floor = DEPLOY_FLOOR_BAND_FRACTION × the smallest SAA
# tolerance band × household value. The BAND is the anchor; the 10% is a CHOICE, not
# derived from it. What the floor measures is TOTAL cash against ONE band. It does
# not bound any single sleeve's move: the buys split across the underweight sleeves,
# so at the floor the largest sleeve moves far less than 10% of its band (measured on
# the personal book's gaps of 2026-09-23).
DEPLOY_FLOOR_BAND_FRACTION = 0.10

# Rendered INSTEAD of the argument when a real, nonzero balance is below the floor.
# Not the zero state: at a few dollars "the cash sleeve is empty" is false. It states the
# balance and the rule, and forbids the reassuring misreading (#261's shape). It
# deliberately says nothing about how the cash got there — the repo has no
# contribution ledger, the same reason {value} stopped being "this year's
# contribution". The action line already says no buy is proposed, so this does not
# repeat it.
_DEPLOY_ROTH_CASH_BELOW_FLOOR = (
    "{value_exact} sits in the Roth's cash sleeve. That is below the deploy floor of "
    "{deploy_floor} — {floor_fraction} of the tightest drift band, {band_points} "
    "points of the {household_value} household — and a trade this size would close "
    "{gap_share_closed} of each underweight sleeve's gap. The Roth is not empty and "
    "the balance is not lost: it stays in the money market, and this card returns as "
    "a deploy when the balance reaches the floor."
)

# The buy tables' number format. Cents, never whole dollars: "$%.0f" printed a
# $0.40 leg as "$0", a real amount shown as zero. A small leg is possible at ANY
# balance (a sleeve with a tiny gap gets a tiny share), so this does not rely on the
# floor.
DEPLOY_BUY_FORMAT = "${:,.2f}"
# Rendered INSTEAD of the pros when the balance is a measured zero. It must not
# template {value}: there is no figure to state, and printing "$0" is what made
# the fabricated zero indistinguishable from a real one in the first place.
_DEPLOY_ROTH_CASH_ZERO_STATE = (
    "Nothing to deploy. The Roth resolved and its cash sleeve is empty — every "
    "dollar in the account is invested. This card returns when a contribution, a "
    "dividend, or a sale leaves cash sitting in the money market. The zero here is "
    "a measurement, not a missing figure; a balance that could not be resolved "
    "raises instead of rendering."
)

_DEPLOY_ROTH_CASH_CONS = (
    "Tilts the Roth toward the factor sleeves you are most underweight — small-cap "
    "value and emerging markets among them. Small-cap value underperformed broad "
    "equity for most of the 2010s; emerging markets have had worse decades. You "
    "will open this account in some future year and see it trailing the S&P 500, "
    "and that will be the design working, not failing. The emerging-markets slice "
    "(IEMG) also forfeits the foreign tax credit inside the Roth: foreign "
    "governments withhold tax on non-US dividends, which a taxable account "
    "reclaims as a credit against your US taxes. A Roth owes no US tax to credit "
    "it against, so it is simply lost — a minor drag, accepted because this cash "
    "is Roth-trapped and never-taxed growth outweighs it. If you can't hold that, "
    "hold less of it."
)

_CLEAR_ROTH_PROS = (
    "Free — trades inside a shelter aren't taxable events. This clears {value} of "
    "misplaced income and non-equity holdings across {count} lots out of your most "
    "valuable account, then puts only the equity portion back to work in the Roth: "
    "the {roth_equity_rebuy} of hedged, covered-call funds is rebought "
    "one-for-one as VOO — the uncapped US large-cap they were selling away, a "
    "location move sized to the equity sold, not an allocation change — those are "
    "the Deploy card's job, with new cash. VTI is broader and the default in "
    "isolation, same cost, but VOO is US Large Core's SAA ticker: the rebuy stays "
    "countable where VTI would sit off-SAA, as these hedged funds do today. The "
    "mid/small tail VTI adds is already held in its own sleeves, so bundling it in "
    "would double it where the SAA cannot track. The measured overweight widens "
    "against the 17.35% target — visibility, not new exposure; only the option "
    "overlay goes. The equivalents are bought "
    "inside the Traditional IRA to keep household exposure flat: that is where "
    "hedged, covered-call funds belong, not the Roth — their heavy ordinary income "
    "is sheltered for free there (withdrawals are ordinary regardless), while their "
    "capped upside doesn't merit the Roth's never-taxed growth. Gold yields nothing "
    "and compounds at roughly inflation; thirty-two years of never-taxed growth is "
    "wasted on it. REIT income is ordinary and belongs in pre-tax."
)
_CLEAR_ROTH_CONS = (
    "JHEQX is a mutual fund — check Fidelity's transaction fee and redemption "
    "charge before selling. These (JEPI/JEPQ/HELO/JHEQX) are equity funds with an "
    "option-income overlay, not stable income — most of the long-run return still "
    "comes from equity exposure, with a high distribution yield (largely option "
    "premium) standing in for some appreciation. They cap upside for income; they "
    "are not bond-like, so rebuilding the hedge is optional: you give up that "
    "downside cushion, a real change in risk profile. The horizon argument that "
    "pulls the hedge from the Roth applies to the Traditional IRA too, so keeping "
    "it is a volatility decision, not a tax one — decide it deliberately, not as a "
    "side effect of location.\n\n"
    "**What happens in the Traditional IRA.** This rebuild, the loss-side bond "
    "rebuy, and the gain-side relocation compete for the same {trad_ira_equity} — "
    "the equity now in the Traditional IRA, the only dollars sellable to make room "
    "for relocated assets without new contributions — one shared capacity, not "
    "three; none fit until the 401(k) rollover frees space. The practical default "
    "is not to rebuild at all: over a multi-decade horizon a return-capped fund "
    "fits neither shelter, so the honest baseline lets household hedged equity fall "
    "to about zero. If space stays scarce after the rollover, the rebuild is the "
    "claim to drop: the loss-side bond rebuy and gain-side relocation each buy real "
    "drag relief ({loss_side_benefit}/yr and {gain_side_benefit}/yr) the rebuild lacks."
)

_LOSS_SIDE_PROS = (
    "These {count} holdings sit at a net embedded gain of {embedded_gain} — "
    "effectively flat. Selling owes almost nothing (BFRIX's harvested loss offsets "
    "JEPI's small gain). It removes "
    "{annual_benefit} of recurring annual drag on {value} of assets, and removes "
    "credit risk from holdings treated as a safety buffer. Floating-rate bank "
    "loans and multisector income are equity-correlated in exactly the drawdowns "
    "where you would want them stable."
)
_LOSS_SIDE_CONS = (
    "The wash-sale rule. Rebuying substantially identical funds within 30 days "
    "either side permanently destroys the loss — it cannot attach to a basis "
    "inside an IRA. Rebuy the exposure with a broad total-bond-market fund — BND, "
    "AGG, or FXNAX — in the Traditional IRA, not the same ticker: different enough "
    "to clear the wash-sale rule, and it restores investment-grade bond ballast. "
    "Note the change in kind, not just location: this trades BFRIX's credit "
    "and floating-rate risk for a bond index's duration (rate) risk. This is what "
    "the SAA's Treasury-ballast intent wants — an improvement, but a change in "
    "character, not like-for-like. Relocating into the Traditional IRA also means "
    "these dollars are no longer penalty-free accessible before 59½ — a real "
    "liquidity cost if the house/car goal lands sooner than expected. This "
    "capacity is shared — see {group_2_title}'s Traditional IRA summary."
)

_GAIN_SIDE_PROS = (
    "{annual_benefit} of recurring annual drag on {value} of assets, and the same "
    "credit-risk argument as the loss side. Relocating realizes {embedded_gain} of "
    "gains, taxable at {gain_rate} ({gain_rate_parts}). {bracket_sentence} But that "
    "{cost_to_realize} is a {payback} payback against the {annual_benefit}/yr of relief. "
    "On the merits, worth doing."
)
_GAIN_SIDE_CONS = (
    "It is worth doing, but there is nowhere to put it yet — the same shared "
    "Traditional IRA capacity {group_2_title} details is already spoken for. So "
    "this is blocked on capacity, not merit: the 401(k) rollover is what frees "
    "the pre-tax space to shelter these gains, the same constraint that makes "
    "that rollover the household's largest lever."
)

# The fee figures this card used to carry ("roughly 0.45% in average fees against
# 0.07% for broad index", and a dollar "excess fee" a year) were authored
# literals with no source: securities.expense_ratio is NULL for all 16 thematic
# tickers, so neither can be computed. They were also wrong by their own
# arithmetic — 38 bps on the live book did not give the dollar figure typed, which
# implied a position set the card does not hold. The qualitative claim survives;
# the false precision does not.
_THEMATIC_PROS = (
    "{count} unmanaged positions worth {value}, carrying materially higher fees "
    "than a broad index fund. Most are slivers you could not state a "
    "forward thesis for. The intellectual case for cleaning it up is real."
)
# The share "of your equity" this cons paragraph used to assert was an authored
# literal with no source and no stated denominator — six readings of "equity" were
# available and none of them produced it on the live book (look-through household
# equity and as-held both read otherwise). It also sat next to a TOD-scoped {value},
# so a reader dividing the figures the card displays could not reach it by any route.
# All three figures are templated now, on the basis household.py's methodology
# decision 1 commits the household to, and the sentence states its own scope.
#
# The rate and the tax are read from the profile the register's figures use (#706),
# and "the 0% bracket" sentence is chosen by the computed budget, so neither can
# disagree with the figures beside it. "Several hundred dollars" was a reading of a
# figure the card did not show; the card shows the figure now ({gain_tax}).
_THEMATIC_CONS = (
    "{unwind_sentence} {bracket_sentence} You have decided to keep the sector bets. "
    "{value} of that book sits in the taxable TOD account; household-wide the same "
    "symbols hold {thematic_equity_value} of equity against the household's "
    "{lookthrough_equity_value} of look-through equity — {thematic_equity_share}, a "
    "real allocation, though each position is a rounding error. That share counts "
    "equity only: IBIT is crypto, so it sits inside the {count} positions this card "
    "lists and outside the percentage. The correct action is to log "
    "this as accepted, capped at its current weight — not to fix it. A logged "
    "decision is not drift."
)

_THEMATIC_CAPTION = (
    "This group covers {population_count} holdings worth {population_value}. "
    "{row_count} appear below (worth {shown_value}) — the register lists "
    "mislocations, and most of this book is correctly located in taxable. The "
    "case for cleanup is fees and sprawl, not location."
)

# The rollover card (owner's decision, November 3, 2026). It says nothing about the
# owner's employment beyond "the current employer's plan", names no employer, and
# cites the two IRS documents its claims rest on. tests/test_no_availability_claim.py
# keeps the removed phrases out of committed text.
_ROLLOVER_PROS = (
    "Available now — a former employer's plan. "
    "It converts {workplace_plan_value} of self-allocating target-date money "
    "into pre-tax space that can hold your bonds — letting fixed income leave "
    "taxable entirely. Pre-tax capacity (room to relocate assets into the "
    "Traditional IRA/401(k) before they're full) is {pretax_capacity} today; "
    "this raises it to {pretax_capacity_after}. Rollovers "
    "typically sell to cash and reinvest in the new plan's menu — these exact "
    "holdings don't survive."
)
_ROLLOVER_CONS = (
    "Two destinations. The former employer's plan can roll to the current "
    "employer's plan, if that plan accepts roll-ins: its plan documents say, and "
    "a plan is not required to (IRS, Rollovers of Retirement Plan and IRA "
    "Distributions, reviewed May 31, 2026). Or it can roll to the Traditional IRA. "
    "The IRS rollover chart allows both from a 401(k), and a Traditional IRA into "
    "an employer plan too (Rollover Chart; the PDF prints no date and is linked "
    "from that page). Only the IRA route adds to the December 31 total: the "
    "taxable share of a Roth conversion is figured from the value of all your "
    "traditional IRAs, SEP and SIMPLE IRAs included, on December 31 "
    "(Instructions for Form 8606 (2025), line 6), and an employer plan's balance "
    "is not in it. The Traditional IRA's balance is already in that total; moving "
    "its pre-tax money into an employer plan would take it out, if a backdoor "
    "Roth is ever wanted. Worth a CPA check either way."
)


# Groups 7–9 are register-backed COVERAGE groups (they exist so every register
# row is claimed by some group). Prose is AUTHORED by the repository owner —
# verbatim; do not edit for style. Dollar figures are templated ({value}/{count}/
# {annual_benefit}/{embedded_gain}/{trad_ira_equity}/{pretax_capacity}/
# {pretax_capacity_threshold}); render_prose raises on any unresolvable one.
_TOD_INCOME_PROS = (
    "{count} ordinary-income holdings worth {value} sit in the TOD account. "
    "{register_count} of them — a hedged-equity mutual fund, a liquid-alternatives "
    "fund, a global allocation fund, and a core-plus bond ETF — throw ordinary "
    "income into your highest-taxed wrapper. {drag_amount} "
    "None of which you selected, none of which you "
    "would buy today. Relocating them to pre-tax space would eliminate that drag "
    "entirely."
)
_TOD_INCOME_CONS = (
    "There is no pre-tax space — the Traditional IRA capacity {group_2_title} "
    "details is already spoken for. {muni_sentence} The rest carry embedded gains of "
    "{embedded_gain}, taxable at {gain_rate} ({gain_rate_parts}) — another reason to "
    "leave them undisturbed. {bracket_sentence} This book is externally managed "
    "and frozen by decision, not by oversight. Logged as accepted."
)

# {population_count}/{population_value} span all matched holdings (matched_symbols);
# {row_count} is the register-row count shown in the expander. The gap is the book's
# municipal fund: federally exempt, so it generates no A/B action and is counted but
# not listed. Its ticker is read from the book ({muni_caption}), never typed (#706).
_TOD_INCOME_CAPTION = (
    "This group covers {population_count} holdings worth {population_value}. "
    "{row_count} appear below (worth {shown_value}) — {muni_caption}"
)

# The sentences a book-read municipal fund puts in the TOD card, by how many the book
# holds. A sentence chosen by a computed figure covers zero: with no municipal fund
# in the group there is nothing exempt to explain, and the card says so.
_MUNI_SENTENCE = {
    0: "No municipal fund sits in this book.",
    1: ("And {muni_symbols} is a municipal fund — its interest is federally exempt, so "
        "taxable is exactly where it belongs; sheltering it would waste the shelter."),
    "many": ("And {muni_symbols} are municipal funds — their interest is federally "
             "exempt, so taxable is exactly where they belong; sheltering them would "
             "waste the shelter."),
}
_MUNI_CAPTION = {
    0: "every holding in this group is a register row.",
    1: ("{muni_symbols} is a federally exempt municipal fund, so there is no federal "
        "tax to save and moving it into a pre-tax account would convert exempt "
        "interest into ordinary income. It is correctly located and generates no "
        "action."),
    "many": ("{muni_symbols} are federally exempt municipal funds, so there is no "
             "federal tax to save and moving them into a pre-tax account would convert "
             "exempt interest into ordinary income. They are correctly located and "
             "generate no action."),
}

_SAA_TAXABLE_PROS = (
    "{count} holdings worth {value} — treasuries, TIPS, commodities, and a REIT — "
    "sit in a taxable account, generating ordinary income annually — including the "
    "inflation accruals the TIPS are taxed on but pay no cash for until maturity. "
    "{drag_amount} The framework says these are the sleeves that most "
    "deserve shelter. The register is right to flag them."
)
_SAA_TAXABLE_CONS = (
    "But it is flagging a capacity constraint, not a mistake. These are the SAA's "
    "own fixed-income and real-asset sleeves, and the framework is right that a "
    "pre-tax account would hold them better. Investable pre-tax capacity is "
    "{pretax_capacity}, exhausted at a policy book of roughly "
    "{pretax_capacity_threshold} — already smaller than this book, and "
    "{group_2_title} claims what's left. So the better home exists and is full. "
    "{drag_sentence} Whatever its size, it is the honest price of running a "
    "coherent SAA inside the only wrapper you control. Accepted until the 401(k) rollover "
    "creates space, which is the argument that makes that rollover the "
    "household's largest lever."
)

_STRANDED_EQUITY_PROS = (
    "{count} equity positions worth {value} sit in taxable accounts whose sleeves "
    "rank higher in a Roth than in taxable — small-cap value and emerging markets, "
    "the two sleeves carrying the largest long-run risk premia. Case D is "
    "comparative: it fires only when a sheltered account wants a sleeve more than "
    "taxable does. These four qualify."
)
_STRANDED_EQUITY_CONS = (
    "Two of them resolve themselves. The Roth deploy above buys AVUV and IEMG "
    "directly, which is the correct response to the flag — you build the sheltered "
    "position rather than relocating the taxable one. DFAE and XSOE are "
    "emerging-markets exposure inside the frozen TOD book: observed, not "
    "actionable, and carrying {embedded_gain} of embedded gain. Note also that "
    "holding EM in taxable preserves the foreign tax credit, which an IRA forfeits "
    "entirely — so the case for moving them is weaker than the ranking alone "
    "suggests. Evaluate, don't act."
)


# ── International tilt funding: taxable is the tax-home, capacity lives pre-tax ──
# Target share of the household: the 15/9/8-of-49 US-structure proportions applied to
# the 20% ex-cash international region (matches seed_saa's Intl Quality/LV/SV targets).
_INTL_TILT_TARGET_FRACTION = 0.20 * (15 + 9 + 8) / 49 / 0.98
# Estimated annual drag of sheltering the tilts instead of holding them in taxable —
# the forgone foreign tax credit, ~3% intl dividend yield x ~15% effective foreign
# withholding. Both terms vary by country mix and year, so this is one editable
# assumption and {intl_tilt_ftc_cost} scales off it live — never a hardcoded dollar.
_INTL_FTC_DRAG = 0.0045
# The self-directed taxable book (post-Phase-45 single account identity).
_SELF_DIRECTED_PSEUDONYM = "acct_01"

_FUND_INTL_TILTS_PROS = (
    "The split completes the factor structure abroad: Quality (IDHQ), Large Value "
    "(AVIV) and Small Value (AVDV) apply the US structure's proportions to the 20% "
    "international region — the 15-, 9- and 8-of-49 weights the domestic tilts carry — "
    "so the sizing follows from choices already made, not a separate decision. Together "
    "they target {intl_tilt_target_value} against the household. The capacity to fund "
    "them exists in exactly one place: the {workplace_plan_value} "
    "{rollover_source_label} rollover. The self-directed taxable book — international's tax-home, the only "
    "wrapper you control that can credit the foreign tax withheld — holds "
    "{self_directed_value}, so "
    "it cannot fund a {intl_tilt_target_value} sleeve. The counterfactual to funding "
    "these from pre-tax is therefore not 'hold them in taxable' — there is no taxable "
    "capacity — it is 'do not hold them at all,' which forfeits the whole factor "
    "structure to save a credit worth a fraction of it."
)
_FUND_INTL_TILTS_CONS = (
    "Pre-tax forfeits the foreign tax credit. In a taxable account the ~15% foreign tax "
    "withheld on international dividends can generally be credited against US tax on "
    "that income; a shelter cannot claim it at all — and the credit is itself limited, "
    "capped by US liability on the foreign income and not combinable with the "
    "deduction, so a low-income year can leave part of it unused. On current "
    "assumptions the loss is roughly 45 bps a year on the sleeve — about a 3% dividend "
    "yield times that ~15% effective withholding, both of which move with country mix "
    "and year — an estimated {intl_tilt_ftc_cost} a year on the {intl_tilt_target_value} "
    "target. And the two shelters are not equal homes for it: the Traditional IRA is "
    "the worse one — it loses the credit AND converts these funds' qualified dividends "
    "into ordinary income at withdrawal, taxed at your marginal rate — while a Roth "
    "loses the same credit but never taxes the growth again. If the tilts must sit in a "
    "shelter, the Roth is the less-bad one, a live input to where the rollover lands. "
    "That estimated {intl_tilt_ftc_cost} is priced, not hidden: the standing cost of "
    "running the abroad factor structure without the taxable capacity to house it "
    "correctly."
)


# ── Authored group config (scores/statuses are fixed, never computed) ──────────
# status order for the page: act_now, evaluate, blocked, accepted.
STATUS_ORDER = ["act_now", "evaluate", "blocked", "accepted"]
STATUS_LABEL = {"act_now": "Act now", "evaluate": "Evaluate", "blocked": "Blocked",
                "accepted": "Accepted"}

ACTION_GROUPS: list[dict] = [
    {
        "key": "deploy_roth_cash", "title": "Deploy idle Roth cash",
        "score": 10, "status": "act_now",
        "action": "Buy {deploy_targets} with the {value} of idle Roth cash, each "
                  "sized to its household underweight gap — most to {deploy_largest}.",
        "symbols": None, "case_filter": None, "accounts": None,   # informational
        "pros": _DEPLOY_ROTH_CASH_PROS, "cons": _DEPLOY_ROTH_CASH_CONS,
        "zero_state": _DEPLOY_ROTH_CASH_ZERO_STATE,
        "below_floor_state": _DEPLOY_ROTH_CASH_BELOW_FLOOR,
        "below_floor_action": "No buy proposed: {value_exact} of Roth cash is below "
                              "the {deploy_floor} deploy floor.",
        # The score and status above are the FULL-BAND tier: a deploy that can by
        # itself move a sleeve through its band is an allocation decision. Below one
        # full band the balance selects one of these, still AUTHORED here, never
        # computed (deploy_state only chooses the row). A deploy of a few hundred
        # dollars scoring 10/10 beside one of thousands was the same disproportion as
        # a few dollars scoring it, relocated.
        "floor_tiers": {
            "below_floor":    {"score": None, "status": "accepted"},
            "under_one_band": {"score": 6,    "status": "evaluate"},
        },
    },
    {
        "key": "clear_roth_non_equity", "title": "Clear misplaced holdings from the Roth",
        "score": 9, "status": "act_now",
        "action": "Sell the {count} misplaced income and non-equity holdings in the "
                  "Roth and rebuy the {roth_equity_rebuy} of hedged equity as VOO "
                  "there — free, no tax.",
        "symbols": ["JEPI", "JEPQ", "HELO", "JHEQX", "USRT", "IAU", "IDGT"],
        "case_filter": ["C"], "accounts": ["Roth IRA"],
        # The Roth equity rebuy (VOO — US Large Core's is_in_saa ticker, so the buy
        # stays inside the SAA; VTI is in no sleeve at all) is sized 1:1 to the
        # hedged, covered-call EQUITY
        # sold — a location move, not the whole card value; {roth_equity_rebuy} sums
        # these symbols in the Roth from live positions (resolve_placeholders).
        "equity_rebuy_symbols": ["JEPQ", "JEPI", "JHEQX", "HELO"],
        "pros": _CLEAR_ROTH_PROS, "cons": _CLEAR_ROTH_CONS,
    },
    {
        # No free/costly verdict in the title: that is derived per render from the
        # register (_summary_line), and this card sells in a TAXABLE account, which
        # the page glossary calls costly regardless of what the block nets. The old
        # "(free)" was authored when the block carried a net loss and stayed put
        # when the Aug-2026 swap turned it into a net gain — a literal cannot track
        # the register, so it does not get to make this claim.
        "key": "relocate_loss_side", "title": "Relocate the loss side",
        # Re-scored Aug-2026 (9/act_now -> 4/evaluate): the 9 rested on "harvests a
        # deduction at zero cost", and that premise left with HLIPX — the advisor
        # took the loss, and the remaining BFRIX+JEPI block nets to a small GAIN.
        # What survives is the credit-risk argument (BFRIX's floating-rate/credit
        # exposure vs the Treasury duration the SAA wants): real but structural —
        # nothing expires, no window closes. That is evaluate, not act_now.
        "score": 4, "status": "evaluate",
        # JEPI in this group is a small GAIN lot (a distinct account-lot that stays
        # here); naming it individually "at a loss" was false, and only BFRIX is named
        # that way now. The block itself nets to a small GAIN since HLIPX left (see
        # the re-scoring note above) — the action prose says "nets to roughly zero"
        # and reports {embedded_gain}, which is templated (never a literal).
        # HLIPX left this block in Aug 2026: the advisor sold it and rebought the same
        # Core Plus strategy as JCPB (ETF wrapper) in taxable — so the harvest this
        # card proposed for HLIPX was executed externally, and JCPB is claimed by the
        # frozen_tod_income card, not here.
        "action": "Sell BFRIX at a loss, and JEPI in taxable; the block "
                  "nets to roughly zero ({embedded_gain} embedded gain), so selling "
                  "costs almost nothing. Rebuy the exposure in the Traditional IRA "
                  "with a broad total-bond fund (BND/AGG/FXNAX).",
        "symbols": ["BFRIX", "JEPI"],
        "case_filter": ["A", "B"], "accounts": ["Individual Taxable (TOD)"],
        "pros": _LOSS_SIDE_PROS, "cons": _LOSS_SIDE_CONS,
    },
    {
        "key": "relocate_gain_side", "title": "Relocate the gain side",
        # A genuinely good move (short payback) that is BLOCKED on pre-tax capacity,
        # not weak on merit — so it sits in the blocked/waiting bucket, scored near
        # the rollover that unblocks it, not down at "not worth doing".
        "score": 3, "status": "blocked",
        # "With the 0% bracket gone" left this line (#706): whether the bracket is gone
        # is the computed budget's to say, and the For paragraph's {bracket_sentence}
        # says it.
        "action": "Defer — this costs {cost_to_realize} to "
                  "relieve {annual_benefit}/yr (a {payback} payback, worth doing), but "
                  "the Traditional IRA is full: the loss side alone nearly consumes it. "
                  "Revisit after the 401(k) rollover frees space.",
        "symbols": ["GBOSX", "FIWDX", "JEPQ", "USRT"],
        "case_filter": ["A", "B"], "accounts": ["Individual Taxable (TOD)"],
        "pros": _GAIN_SIDE_PROS, "cons": _GAIN_SIDE_CONS,
    },
    {
        "key": "thematic_sprawl", "title": "Thematic sprawl",
        "score": 2, "status": "accepted",
        "action": "Leave as-is — logged as an accepted {thematic_equity_share} "
                  "thematic tilt, capped at its current weight.",
        "symbols": ["ARKK", "BOTZ", "CIBR", "EMQQ", "FINX", "FRNW", "IBB", "ICLN",
                    "IDGT", "PAVE", "ROBO", "IWC", "QQQJ", "XLK", "XLV", "UFO",
                    "JTEK", "QQQ", "IBIT"],
        "case_filter": ["B", "D"], "accounts": ["Individual Taxable (TOD)"],
        "pros": _THEMATIC_PROS, "cons": _THEMATIC_CONS,
        # {count}/{value} measure the whole sprawl (matched symbols), but the expander
        # lists only the MISLOCATION rows among those symbols — so a caption is
        # mandatory to reconcile the two. `resolve_caption` derives both numbers, so
        # neither is written down here.
        "population": "matched_symbols", "caption": _THEMATIC_CAPTION,
        # A RECORDED DECISION (#706): it keeps its decision and the date it was
        # recorded, taken from the commit that recorded it because the text states
        # none. Its figures and rates are today's. "reason_by_rates" names the
        # stated reason today's rates could reverse: here, that unwinding costs
        # capital-gains tax for no location benefit. decision_review checks it.
        "decision": {"recorded": "2026-07-09", "commit": "ab62f8d",
                     "reason_by_rates": "gain_tax"},
    },
    {
        "key": "rollover_401k", "title": "401(k) rollover",
        "score": 3, "status": "evaluate",
        "action": "Roll the {workplace_plan_value} {rollover_source_label} to the current "
                  "employer's plan if it accepts roll-ins, which keeps it out of the "
                  "December 31 IRA total that sets a Roth conversion's taxable share, "
                  "or to the Traditional IRA, which adds it to that total.",
        "symbols": None, "case_filter": None, "accounts": None,   # informational
        "pros": _ROLLOVER_PROS, "cons": _ROLLOVER_CONS,
    },
    # ── Coverage groups (7–9): every register row must belong to some group ─────
    # These exist so assert_full_coverage passes over the FULL register, not a
    # narrated subset. Prose is scaffolded (see above) pending authored copy.
    {
        "key": "frozen_tod_income", "title": "Frozen TOD income assets",
        "score": 5, "status": "accepted",
        "action": "Leave as-is — no better account exists until the 401(k) rollover "
                  "frees pre-tax space.",
        # Income holdings in the frozen TOD book (case A/B). THE BOOK NAMES THEM, not
        # this list (#706): bind_groups_to_book fills `symbols` with every holding in
        # the account whose sleeve is in `book_sleeves`, less any symbol another group
        # names for the same account. So when the book's manager swaps a fund, as
        # HLIPX became JCPB in Aug-2026, the group follows the book with no edit
        # here. MCO is
        # NOT here (single_stock, correctly located).
        # A municipal fund in these sleeves is federally exempt:
        # build_location_register drops it from cases A/B, so it stays in the
        # population ({count}/{value}, via matched_symbols) but is NOT a register row —
        # the caption states that gap, naming the fund from the book.
        # {drag_amount} states the group's annual cost, or why it is withheld. The
        # refusal here is NARROW: four rows, one refuses. GAOSX is a blend that looks
        # through to real_assets_commodities at 5%, and a blend with an unsizable
        # component refuses whole rather than normalising over the remaining 95%
        # (src/household.py). So the total is withheld because ONE holding cannot be
        # sized — not because none can. Every other figure on this card stays live.
        "stateful_prose": {
            "drag_amount": {
                "sized": "That costs {amount} a year.",
                "unsized": (
                    "The annual cost is not stated here: the global allocation fund "
                    "holds 5% commodities, and commodity distributions are realized "
                    "gains with no steady-state yield, so its drag cannot be sized — "
                    "and a total that dropped it would understate the other three."
                ),
            },
        },
        "symbols": None,
        "book_sleeves": ("liquid_alt", "multi_asset", "high_yield_muni", "hedged_equity",
                         "core_fi_credit"),
        "case_filter": ["A", "B"], "accounts": ["Individual Taxable (TOD)"],
        "pros": _TOD_INCOME_PROS, "cons": _TOD_INCOME_CONS,
        "population": "matched_symbols", "caption": _TOD_INCOME_CAPTION,
        "decision": {"recorded": "2026-07-09", "commit": "516f2c6",
                     "reason_by_rates": "gain_tax"},
    },
    {
        "key": "saa_sleeves_taxable", "title": "SAA sleeves in taxable",
        # Two stateful sentences. PDBC is one of this group's four rows, and it is
        # not-modelled (#210): a commodity fund distributes realized gains, not
        # income. The cons sentence carries the EVIDENCE inline — 0.0%-40.4% across
        # the eight years in the cache — so a reader can check the claim rather than
        # take it, and separates the fact (the drag is real) from the measurement
        # (its size is unknown), which is what an ACCEPTED position needs: the
        # decision stands, only the figure is withheld.
        "stateful_prose": {
            "drag_amount": {
                "sized": "That costs {amount} a year.",
                "unsized": ("The annual cost is not stated: one of these four "
                            "cannot be sized — see below."),
            },
            "drag_sentence": {
                "sized": "The drag is {amount} a year —",
                "unsized": (
                    "The drag is real and deliberately unsized: PDBC distributes "
                    "realized gains rather than income, so it has no steady-state "
                    "yield to apply — its payout has ranged from 0.0% to 40.4% of "
                    "price across the eight years in the cache. The other three "
                    "holdings are sized normally; the group total is withheld rather "
                    "than stated without it."
                ),
            },
        },
        "score": 1, "status": "accepted",
        "action": "Leave as-is — these belong in a shelter, but pre-tax space is "
                  "full. Revisit after the 401(k) rollover.",
        # The SAA's own fixed-income/real-asset sleeves in the self-directed
        # account (case A). Accepted: pre-tax capacity is exhausted, so there is
        # nowhere better until the 401(k) rollover creates space.
        "symbols": ["PDBC", "SCHP", "VGIT", "VNQ"],
        "case_filter": ["A"], "accounts": ["Individual Taxable (Self-Directed)"],
        "pros": _SAA_TAXABLE_PROS, "cons": _SAA_TAXABLE_CONS,
        # Its stated reason is capacity (pre-tax space is full), which no rate moves,
        # so there is no rate-dependent reason to review.
        "decision": {"recorded": "2026-07-09", "commit": "516f2c6",
                     "reason_by_rates": None},
    },
    {
        "key": "predeploy_stranded_equity", "title": "Taxable small-cap/EM — already handled",
        "score": 4, "status": "evaluate",
        "action": "No action — the Roth deploy above already builds these positions. "
                  "The taxable lots stay put.",
        # Case-D equity a shelter wants more than taxable does. AVUV/IEMG are what
        # the Roth deploy buys directly; DFAE/XSOE are EM in the frozen TOD book —
        # observed, not actionable. (Key kept as predeploy_stranded_equity; the
        # title is plain-language, the jargon lived only in the header.)
        "symbols": ["AVUV", "IEMG", "DFAE", "XSOE"],
        "case_filter": ["D"],
        "accounts": ["Individual Taxable (Self-Directed)", "Individual Taxable (TOD)"],
        "pros": _STRANDED_EQUITY_PROS, "cons": _STRANDED_EQUITY_CONS,
    },
    {
        "key": "fund_intl_tilts", "title": "Fund the international tilts",
        "score": 4, "status": "evaluate",
        "action": "Fund IDHQ / AVIV / AVDV — {intl_tilt_target_value} against the "
                  "household — from the {workplace_plan_value} rollover once it lands in "
                  "a shelter. Taxable is their tax-home but holds {self_directed_value}, "
                  "so pre-tax is the only capacity; price the foreign-tax-credit cost in "
                  "when choosing the shelter.",
        # No holdings yet, so informational (no register rows). The forgone foreign
        # tax credit is stated and quantified ({intl_tilt_ftc_cost}) rather than
        # silently allowed by adding the sleeves to _PRETAX_PRIORITY. The mirror of
        # saa_sleeves_taxable: there the SAA sleeves belong in a shelter that is full;
        # here they belong in taxable, which has no capacity.
        "symbols": None, "case_filter": None, "accounts": None,
        "pros": _FUND_INTL_TILTS_PROS, "cons": _FUND_INTL_TILTS_CONS,
    },
]

# Groups rendered without an "Underlying positions" expander (no register rows).
INFORMATIONAL_KEYS = frozenset({"deploy_roth_cash", "rollover_401k", "fund_intl_tilts"})


# ── Roth deploy answer ─────────────────────────────────────────────────────────
# Eligibility is structural: only sleeves in the roth_ira priority map can be
# deployed into, so cash / fixed income / real assets / hedged equity /
# international never appear — they are simply not in that map. No exclusion list,
# no alias; the ticker and the label both resolve from one sleeve key.


def _saa_ticker_by_sleeve(securities_df: pd.DataFrame) -> dict[str, str]:
    saa = securities_df[securities_df["is_in_saa"] == 1]
    return dict(zip(saa["sleeve_category"], saa["ticker"]))


def _roth_idle_cash(
    sba: pd.DataFrame, accounts_df: pd.DataFrame
) -> "tuple[str, float | None]":
    """Return (roth_pseudonym, idle_cash) for the Roth holding the most cash.

    ``idle_cash`` is None when NO Roth account resolves at all: the balance is
    UNKNOWN, not zero. These two used to share a single 0.0, and the difference
    is the whole point — a measured zero is a fact about the account, a
    fabricated zero is a fact about nothing. Downstream, None reaches
    resolve_placeholders, which leaves {value} unresolved so render_prose raises;
    0.0 renders the card's zero state (see deploy_prose_for).

    That mattered because render_prose only guards None. A 0.0 manufactured up
    here sailed through it and the card argued "$0 is sitting uninvested in a
    money market ... every day it sits is compounding you don't get back" — an
    argument to act, over an account that may not exist — while the page's own
    Assumptions expander promised "an unresolvable figure raises rather than
    rendering $0".
    """
    roth_pseudos = set(accounts_df[accounts_df["tax_treatment"] == "roth_ira"]["pseudonym"])
    if not roth_pseudos:
        return "", None
    cash = sba[(sba["sleeve_category"] == "cash") & (sba["pseudonym"].isin(roth_pseudos))]
    if cash.empty:
        # A Roth resolved and holds no cash sleeve -> genuinely, measurably zero.
        return next(iter(roth_pseudos)), 0.0
    row = cash.loc[cash["current_value"].idxmax()]
    return str(row["pseudonym"]), float(row["current_value"])


def deploy_prose_for(group: dict, idle_cash: "float | None", *, tier: str) -> str:
    """The deploy card's body for this balance: the argument, the below-floor state,
    or the zero state.

    `tier` is REQUIRED (from deploy_state). A caller that did not know the floor
    used to get the full argument for any nonzero balance, which is how a balance of
    a few dollars rendered as an urgent deploy.

    Raises on None rather than choosing for the caller — an unknown balance is
    not a zero balance, and picking either branch for it would re-open the hole
    this function exists to close.
    """
    if idle_cash is None:
        raise ValueError(
            "idle Roth cash is unresolvable, so neither the deploy argument nor "
            "the zero state is true — refusing to choose one. See _roth_idle_cash."
        )
    if float(idle_cash) == 0.0:
        return group["zero_state"]
    if tier == "below_floor":
        return group["below_floor_state"]
    return group["pros"]


def _smallest_band(saa_targets_df: pd.DataFrame) -> float:
    """The tightest SAA tolerance band, as a fraction. Raises if the frame does not
    carry `tolerance_band`: a floor computed without its anchor would be a number
    with no source, so the caller must select the column."""
    if "tolerance_band" not in saa_targets_df.columns:
        raise ValueError(
            "saa_targets_df has no tolerance_band column, so the deploy floor has no "
            "anchor. Select asset_classes.tolerance_band with the targets.")
    bands = saa_targets_df["tolerance_band"].dropna()
    bands = bands[bands > 0]
    if bands.empty:
        raise ValueError("no positive tolerance_band among the SAA sleeves; the "
                         "deploy floor has no anchor")
    return float(bands.min())


def _fmt_share(p: float) -> str:
    """A share of the gaps, as text. Two decimals under 1% so a small effect does
    not round to a misleading zero; one decimal above."""
    pct = p * 100
    if pct >= 100:
        return "100%"
    if 0 < pct < 0.005:
        return "under 0.01%"
    return f"{pct:.2f}%" if pct < 1 else f"{pct:.1f}%"


def deploy_state(group: dict, deploy: dict, saa_targets_df: pd.DataFrame) -> dict:
    """Which tier the idle Roth balance selects, and the figures the card states.

    Tiers, both thresholds anchored to the ONE smallest tolerance band:
      zero            measured 0                   -> the zero state, scored as below_floor
      below_floor     0 < cash < floor             -> below-floor state
      under_one_band  floor <= cash < one band     -> the argument, lower score
      full_band       cash >= one band             -> the group's own score/status
    floor = DEPLOY_FLOOR_BAND_FRACTION × band × household value.

    The score and status come from AUTHORED config (group["floor_tiers"], or the
    group's own keys for the full band). This only selects the row.
    """
    cash = deploy["idle_cash"]
    if cash is None:
        raise ValueError("idle Roth cash is unresolvable; no tier is true for it")
    band = _smallest_band(saa_targets_df)
    hh = float(deploy["household_value"])
    full_band = band * hh
    floor = DEPLOY_FLOOR_BAND_FRACTION * full_band

    if cash == 0:
        tier = "zero"
    elif cash < floor:
        tier = "below_floor"
    elif cash < full_band:
        tier = "under_one_band"
    else:
        tier = "full_band"
    # A measured zero is below the floor too (#313): it takes the below-floor row's
    # score and status, so $0 cannot outrank a few dollars. Only its WORDING differs.
    row_key = "below_floor" if tier == "zero" else tier
    row = group["floor_tiers"].get(row_key)
    score, status = (row["score"], row["status"]) if row else (group["score"], group["status"])

    gaps = deploy.get("gaps")
    share = largest = None
    if gaps is not None and not gaps.empty and hh > 0:
        total_gap = float(gaps["gap"].clip(lower=0).sum())
        share = min(cash / total_gap, 1.0) if total_gap > 0 else None
        top = gaps.iloc[0]                            # ordered largest gap first
        buy = float(top["gap"]) * share if share is not None else 0.0
        largest = {
            "sleeve": str(top["sleeve"]),
            "current": float(top["current"]) / hh,
            "after": (float(top["current"]) + buy) / hh,
            "target": float(top["target"]) / hh,
        }
    return {"tier": tier, "score": score, "status": status, "cash": float(cash),
            "band": band, "household_value": hh, "full_band": full_band,
            "floor": floor, "gap_share": share, "largest": largest}


_DEPLOY_PLACEHOLDER_KEYS = (
    "value_exact", "deploy_floor", "floor_fraction", "band_points", "household_value",
    "gap_share_closed", "deploy_largest_sleeve", "largest_current", "largest_after",
    "largest_target",
)


def _deploy_placeholders(state: "dict | None") -> dict:
    """The deploy card's floor and effect figures, formatted. All None without a
    state, so prose that cites them raises instead of rendering an unstated effect."""
    if state is None:
        return dict.fromkeys(_DEPLOY_PLACEHOLDER_KEYS)
    lg = state["largest"]

    def pct(f: float) -> str:
        return f"{f * 100:.1f}%"

    return {
        "value_exact": f"${state['cash']:,.2f}",
        "deploy_floor": _fmt_dollars(state["floor"]),
        "floor_fraction": f"{DEPLOY_FLOOR_BAND_FRACTION * 100:g}%",
        "band_points": f"{state['band'] * 100:g}",
        "household_value": _fmt_dollars(state["household_value"]),
        "gap_share_closed": _fmt_share(state["gap_share"]) if state["gap_share"] is not None else None,
        "deploy_largest_sleeve": sleeve_display_name(lg["sleeve"]) if lg else None,
        "largest_current": pct(lg["current"]) if lg else None,
        "largest_after": pct(lg["after"]) if lg else None,
        "largest_target": pct(lg["target"]) if lg else None,
    }


def deploy_card_text(group: dict, state: dict, resolved: dict) -> dict:
    """What the deploy card renders for its tier: the subheader, the action line,
    the status label, the summary caption, the body, and which parts appear.

    Built HERE rather than inline on the page so the tier's effect on the rendered
    card is testable without a personal-mode book. The page renders exactly these
    strings.
    """
    tier = state["tier"]
    title = group["title"]
    subheader = f"{title}  ·  {state['score']}/10" if state["score"] is not None else title
    status_label = "Below floor" if tier == "below_floor" else STATUS_LABEL[state["status"]]
    body = deploy_prose_for(group, state["cash"], tier=tier)
    if tier == "below_floor":
        action = render_prose_md(group["below_floor_action"], resolved)
        summary = (f"{resolved['value_exact']} idle Roth cash · a trade this size closes "
                   f"{resolved['gap_share_closed']} of the gaps")
    elif tier == "zero":
        action = "Nothing to deploy — the Roth's cash sleeve is empty."
        summary = f"{resolved['value']} idle Roth cash · free · zero tax, zero friction"
    else:
        action = None          # the page renders group['action'] with the buy tickers
        summary = f"{resolved['value']} idle Roth cash · free · zero tax, zero friction"
    return {
        "subheader": subheader,
        "action": action,
        "status_label": status_label,
        "summary": summary,
        "body": render_prose_md(body, resolved),
        "show_against": tier not in ("zero", "below_floor"),
        "show_buys": tier != "below_floor",   # zero keeps its (empty) table, as before
    }


def household_deploy_gaps(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    compositions_df: pd.DataFrame,
    saa_targets_df: pd.DataFrame,
) -> pd.DataFrame:
    """Roth-deploy-eligible sleeves that are HOUSEHOLD-underweight, with each one's
    dollar gap (target$ − current$), sourced from the single household aggregation
    the Household View uses — compute_household_allocation(mode='look_through',
    scope='total'). Weights are NOT recomputed here; this only reads that frame.

    Eligibility is the same structural rule as the deploy: a sleeve in the roth_ira
    priority map that also has an is_in_saa ticker to buy (so cash / fixed income /
    real assets / hedged equity / developed international never qualify).

    THE FOURTH COPY of a claim corrected in three other places (#221 / da2e590,
    found by #228). This sentence used to name the forgone foreign tax credit as the
    reason the developed sleeves are absent from the map — right about WHICH sleeves,
    wrong about why. It cannot be the credit: emerging_markets IS in the map and
    forfeits MORE credit than the developed sleeves do, so the credit is not what
    separates them. The three reasons that do are recorded once, above _ROTH_PRIORITY
    in src/location_config.py; deliberately not restated here, since restating is what
    produced four copies of the wrong one.

    The retired wording is DESCRIBED above rather than quoted, on purpose. Quoting it
    would put the exact string back into a file the #228 sweep scans, so the sweep
    would flag its own correction — a checker inside its own sample.

    A sleeve at or over its household target (gap ≤ 0) is dropped — new cash never
    overshoots a target. Returns [sleeve, ticker, roth_rank, current, target, gap],
    underweight only, ordered by gap descending (largest underweight first). Empty
    if nothing eligible is underweight.
    """
    from src.location_config import SLEEVE_PRIORITY_BY_ACCOUNT_TYPE
    roth_priority = SLEEVE_PRIORITY_BY_ACCOUNT_TYPE["roth_ira"]
    ticker_by_sleeve = _saa_ticker_by_sleeve(securities_df)
    total_hh = float(positions_df["current_value"].sum())

    from src.household import compute_household_allocation
    alloc = compute_household_allocation(
        positions_df, accounts_df, securities_df, compositions_df, saa_targets_df,
        mode="look_through", scope="total",
    )
    # sleeve_category → SAA output name: the SAME join compute_household_allocation
    # builds internally (is_in_saa securities → asset_classes.name), so the deploy's
    # sleeve_category keys line up with the allocation's SAA-named rows.
    saa_secs = (
        securities_df[securities_df["is_in_saa"] == 1][["sleeve_category", "asset_class_id"]]
        .drop_duplicates("sleeve_category")
    )
    saa_join = saa_secs.merge(
        saa_targets_df[["asset_class_id", "name", "target_weight"]], on="asset_class_id", how="left"
    )
    sleeve_to_saa_name = dict(zip(saa_join["sleeve_category"], saa_join["name"]))
    alloc_by_name = alloc.set_index("sleeve")

    cols = ["sleeve", "ticker", "roth_rank", "current", "target", "gap"]
    rows: list[dict] = []
    for sleeve, rank in sorted(roth_priority.items(), key=lambda kv: kv[1]):
        if sleeve not in ticker_by_sleeve:
            continue                                  # no is_in_saa ticker → not a deploy target
        name = sleeve_to_saa_name.get(sleeve)
        if name is None or name not in alloc_by_name.index:
            continue                                  # sleeve not represented in the SAA allocation
        r = alloc_by_name.loc[name]
        current = float(r["dollar_value"])
        target = float(r["target_weight"]) * total_hh
        gap = target - current
        if gap <= 0:
            continue                                  # at/over household target → don't add
        rows.append({
            "sleeve": sleeve, "ticker": ticker_by_sleeve[sleeve], "roth_rank": rank,
            "current": round(current, 2), "target": round(target, 2), "gap": round(gap, 2),
        })
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(rows, columns=cols).sort_values("gap", ascending=False).reset_index(drop=True)


def _gap_proportional_split(cash: float, gaps: list[float]) -> tuple[list[float], float]:
    """Allocate `cash` across sleeves in proportion to their dollar `gaps`, capping
    each sleeve's buy at its own gap so none overshoots target. Returns (allocs,
    residual).

    Because the proportional share of sleeve i is cash·gapᵢ/Σgap, a share exceeds
    its gap iff cash > Σgap — the SAME condition for every sleeve at once (the ratio
    share/gap = cash/Σgap is uniform). So there is no partial-cap case: either cash
    ≤ Σgap and a single proportional pass never overshoots, or cash > Σgap and every
    gap fills to the brim with cash − Σgap left over. No iterative water-filling
    needed. Non-positive gaps contribute nothing and receive nothing.
    """
    cash = float(cash)
    pos = [g if g > 0 else 0.0 for g in gaps]
    total = sum(pos)
    if cash <= 0 or total <= 0:
        return [0.0] * len(gaps), round(max(0.0, cash), 2)
    if cash <= total:
        allocs = [round(cash * g / total, 2) for g in pos]
    else:
        allocs = [round(g, 2) for g in pos]          # fill every gap; remainder is residual
    residual = round(cash - sum(allocs), 2)
    return allocs, max(0.0, residual)


def build_roth_deploy_answer(
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    compositions_df: pd.DataFrame | None = None,
    saa_targets_df: pd.DataFrame | None = None,
) -> dict:
    """Answer 'where does the idle Roth cash go' with GAP-PROPORTIONAL sizing: the
    idle cash is spread across every Roth-eligible equity sleeve that is
    household-underweight, in proportion to each sleeve's dollar gap, capped at its
    gap so no sleeve overshoots target. Ticker AND label resolve from ONE sleeve key
    (no alias): us_small_value → its is_in_saa ticker AVUV → the label "US Small
    Value". Only roth-map sleeves with an SAA ticker qualify, so cash / fixed income /
    real assets / hedged equity / developed international never surface.

    The number of tickers now FOLLOWS from how many sleeves are underweight (not a
    fixed count): the pool expands or contracts on real gaps. If the cash exceeds the
    sum of gaps, every gap is filled and the remainder is reported as `residual`
    rather than forced into a sleeve.

    Gaps come from household_deploy_gaps (one household aggregation, not recomputed).
    compositions_df / saa_targets_df are required to size the buys; when omitted (a
    caller that only needs idle_cash) the table is empty and residual == idle_cash.

    Returns {idle_cash, sleeves, table, residual} with table columns
    [ticker, sleeve, dollar], ordered largest-gap first.
    """
    sba = compute_sleeve_by_account(positions_df, accounts_df, securities_df)
    _, idle_cash = _roth_idle_cash(sba, accounts_df)

    empty = pd.DataFrame(columns=["ticker", "sleeve", "dollar"])
    hh = float(positions_df["current_value"].sum())
    if idle_cash is None:
        # Unknown, not zero: propagate it rather than rounding it into a figure.
        return {"idle_cash": None, "sleeves": [], "table": empty, "residual": None,
                "gaps": None, "household_value": hh}
    if compositions_df is None or saa_targets_df is None:
        return {"idle_cash": idle_cash, "sleeves": [], "table": empty,
                "residual": round(idle_cash, 2), "gaps": None, "household_value": hh}

    gaps_df = household_deploy_gaps(
        positions_df, accounts_df, securities_df, compositions_df, saa_targets_df)
    if gaps_df.empty or idle_cash <= 0:
        return {"idle_cash": idle_cash, "sleeves": [], "table": empty,
                "residual": round(idle_cash, 2), "gaps": gaps_df, "household_value": hh}

    allocs, residual = _gap_proportional_split(idle_cash, gaps_df["gap"].tolist())
    table = pd.DataFrame({
        "ticker": gaps_df["ticker"].tolist(),
        "sleeve": gaps_df["sleeve"].tolist(),
        "dollar": allocs,
    }, columns=["ticker", "sleeve", "dollar"])
    return {
        "idle_cash": idle_cash,
        "sleeves": gaps_df["sleeve"].tolist(),
        "table": table,
        "residual": residual,
        # For deploy_state: the effect of the trade is stated against these gaps.
        "gaps": gaps_df,
        "household_value": hh,
    }


# ── Register filtering + placeholder resolution ────────────────────────────────

def _accounts_to_pseudonyms(accounts_df: pd.DataFrame, display_names) -> set[str]:
    if not display_names:
        return set()
    return set(accounts_df[accounts_df["display_name"].isin(display_names)]["pseudonym"])


def filter_register_for_group(register: pd.DataFrame, group: dict) -> pd.DataFrame:
    """Register rows belonging to a group: symbols ∩ case_filter ∩ accounts.

    Rows keep their ORIGINAL register index — no reset_index — so a caller can
    union the returned indices across groups and diff against register.index to
    find rows no group claims (assert_full_coverage depends on exactly this).
    Every current consumer reads column values, lengths, sums, or iterrows, none
    of which the index affects, so preserving it is inert for them; the previous
    reset_index(drop=True) was a footgun that collided a 0-based result index with
    the register's own 0-based index in any index-set arithmetic."""
    if register.empty or not group.get("symbols"):
        return register.iloc[0:0]
    out = register[register["symbol"].isin(group["symbols"])]
    if group.get("case_filter"):
        out = out[out["case"].isin(group["case_filter"])]
    if group.get("accounts"):
        out = out[out["account"].isin(group["accounts"])]
    return out


def _group_title(key: str) -> str:
    """The authored title of a group, by key — so prose can reference another
    group's title (e.g. group 3 → group 2) without hardcoding it, surviving a
    retitle. Raises if the key is unknown (a config typo, caught at render)."""
    return next(g["title"] for g in ACTION_GROUPS if g["key"] == key)


def _group_annual_benefit(register: pd.DataFrame, key: str,
                          groups: "list[dict] | None" = None) -> str | None:
    """Another group's total annual_benefit (drag relief), formatted — or None if it
    claims no register rows. Lets one card cite a sibling card's LIVE tax-relief figure
    (the Roth-cleanup card weighs which Traditional-IRA claim to drop against the loss-
    and gain-side relief) without hardcoding a dollar amount. ``groups`` are the groups
    bound to the book (bind_groups_to_book); the authored ones by default."""
    grp = next(g for g in (ACTION_GROUPS if groups is None else groups) if g["key"] == key)
    reg = filter_register_for_group(register, grp)
    if reg.empty:
        return None
    if reg["yield_basis"].eq("not_modelled").any():
        # REFUSE, do not understate. A group total that silently drops a row the
        # model could not size would land inside authored prose as a complete
        # figure; None makes render_prose raise instead. The KPI takes the other
        # branch (state the exclusion) because refusing there would take the page
        # down — see drag_coverage.
        return None
    return _fmt_dollars(float(reg["annual_benefit"].sum()))


def assert_full_coverage(register: pd.DataFrame, groups: "list[dict] | None" = None) -> None:
    """Every register row must be claimed by at least one action group. RAISE (at
    render) if any row is orphaned — the authored groups and the computed register
    must never silently drift apart. Depends on filter_register_for_group keeping
    each row's original register index (see that function).

    ``groups`` is the page's groups bound to the book (bind_groups_to_book); without
    it the authored ACTION_GROUPS are checked, and a group whose symbols the book
    names claims nothing."""
    if register.empty:
        return
    covered: set = set()
    for g in (ACTION_GROUPS if groups is None else groups):
        covered |= set(filter_register_for_group(register, g).index)
    orphans = register.index.difference(covered)
    if len(orphans):
        det = "; ".join(
            f"{r.symbol}/{r.account}/{r.case}"
            for r in register.loc[orphans, ["symbol", "account", "case"]].itertuples()
        )
        raise ValueError(
            f"{len(orphans)} register row(s) belong to no action group: {det}. "
            "Every register row must be claimed by a group — extend a group's "
            "symbols/case_filter/accounts, or add a group."
        )


def _is_municipal(sleeve) -> bool:
    """A sleeve whose declared character is municipal interest (TAX_CHARACTER)."""
    from src.location_config import SLEEVE_TAX_CHARACTER
    return str(SLEEVE_TAX_CHARACTER.get(str(sleeve), "")).startswith("muni")


def bind_groups_to_book(
    securities_df: pd.DataFrame, positions_df: pd.DataFrame, accounts_df: pd.DataFrame,
    groups: "list[dict] | None" = None,
) -> list[dict]:
    """The action groups with every symbol list the BOOK decides filled in (#706).

    A group carrying ``book_sleeves`` (frozen_tod_income) types no tickers. Its
    symbols are the holdings in its accounts whose sleeve (securities.sleeve_category)
    is one of its book_sleeves, less any symbol another group names for one of the
    same accounts: JEPI and JEPQ share the hedged-equity sleeve, and the loss and gain
    sides claim them. Its ``muni_symbols`` are those of its symbols in a municipal
    sleeve, which its texts name. Every other group is returned as authored.

    Returns copies: ACTION_GROUPS itself is never changed, so one render's book cannot
    leak into the next.
    """
    groups = ACTION_GROUPS if groups is None else groups
    sleeve_of = dict(zip(securities_df["ticker"], securities_df["sleeve_category"]))
    out = []
    for g in groups:
        sleeves = g.get("book_sleeves")
        if not sleeves:
            out.append(g)
            continue
        accounts = set(g.get("accounts") or [])
        named = {s for o in groups if o is not g and o.get("symbols")
                 and (o.get("accounts") is None or accounts & set(o["accounts"]))
                 for s in o["symbols"]}
        pseudos = _accounts_to_pseudonyms(accounts_df, g.get("accounts"))
        held = positions_df.loc[positions_df["pseudonym"].isin(pseudos), "symbol"]
        symbols = sorted({str(s) for s in held
                          if sleeve_of.get(s) in sleeves and s not in named})
        out.append({**g, "symbols": symbols,
                    "muni_symbols": [s for s in symbols if _is_municipal(sleeve_of[s])]})
    return out


def _gain_tax_today(gain: float, tax_profile: dict, headroom_remaining: float) -> float:
    """The capital-gains tax a realization of ``gain`` costs at today's rates: the
    residence's rate and the net investment income tax where it applies on all of it
    (the 0% bracket is the federal gains rate's, not the NIIT's: #724), and the federal
    rate on what the 0% bracket's remaining room does not cover. Zero for a gain of zero
    or less."""
    from src.location_config import _require_rate
    if gain <= 0:
        return 0.0
    federal = _require_rate(tax_profile, "federal_ltcg")
    niit = _require_rate(tax_profile, "niit")
    state = _require_rate(tax_profile, "state_ltcg")
    return (state + niit) * gain + federal * max(0.0, gain - max(0.0, headroom_remaining))


def decision_review(
    group: dict, positions_df: pd.DataFrame, accounts_df: pd.DataFrame,
    register: pd.DataFrame, tax_profile: dict, headroom: dict,
) -> "dict | None":
    """A recorded decision's record for this render, or None for a group that records
    none: {recorded, commit, reason, holds, review}.

    The decision and its date stay as recorded; its figures are today's. ``holds`` is
    False when today's rates would reverse the decision's stated rate-dependent
    reason, and ``review`` then says why, for the page to flag. No decision is changed
    here. A decision whose reason no rate moves has ``holds`` True and reason None.
    """
    rec = group.get("decision")
    if not rec:
        return None
    out = {"recorded": rec["recorded"], "commit": rec["commit"],
           "reason": rec.get("reason_by_rates"), "holds": True, "review": None}
    if rec.get("reason_by_rates") == "gain_tax":
        pop = _pop_holdings(group, positions_df, accounts_df, register)
        gain = 0.0
        if not pop.empty:
            eg, _ = compute_embedded_gain(positions_df)
            eg = eg.merge(pop[["pseudonym", "symbol"]].drop_duplicates(),
                          on=["pseudonym", "symbol"], how="inner")
            gain = float(eg["embedded_gain"].sum()) if not eg.empty else 0.0
        tax = _gain_tax_today(gain, tax_profile, headroom["remaining"])
        out["gain"], out["tax"] = gain, tax
        if tax <= 0:
            out["holds"] = False
            out["review"] = (
                "At today's rates, realizing this group's gains costs no capital-gains "
                "tax, so the tax cost this decision gave as a reason no longer holds. "
                "Review it.")
    return out


def _fmt_dollars(x: float) -> str:
    """Whole dollars, EXCEPT that a nonzero amount that would round to $0 keeps its
    cents: $0.40 is "$0.40", never "$0", a real amount shown as zero (#309). Narrow
    on purpose. Every other figure keeps whole dollars, so no card's rendered
    length moves for a reader-invisible reason."""
    x = float(x)
    sign = "-" if x < 0 else ""
    if 0 < abs(x) < 0.5:
        return f"{sign}${abs(x):,.2f}"
    return f"{sign}${abs(x):,.0f}"


# Only the table case is unmarked: it is the only basis a reader can verify unaided.
# `default` and `look_through_partial` were removed with the fallback itself (#210
# PR 3) — a label for a basis that cannot occur is a claim the artifact does not
# support. The .get() fallback below keeps an UNKNOWN basis visible rather than silent.
_BASIS_SUFFIX = {
    "proxy":        "",
    "constructed":  "",
    "authored":     " (authored)",
    # NOT " (structural)". The suffix has to say WHY the number is not a measurement,
    # because a zero marked with a category name still reads as an estimate of zero.
    "structural":   " (no cash flow to yield)",
    "look_through": " (look-through)",
}


def format_assumed_yield(sleeve_yield: "float | None", basis: str,
                         weakest: "str | None" = None) -> str:
    """Render a row's yield with its provenance.

    ``"3.97%"`` / ``"6.00% (authored)"`` / ``"2.48% (look-through)"`` /
    ``"not modelled"``.

    THE OLD JUSTIFICATION WAS WRONG, NOT MERELY INCOMPLETE, and saying so is the point
    of this paragraph. It read: *"Only the table case is unmarked, because it is the
    only one a reader can verify unaided — a sleeve entry can be looked up."* Tested
    against the three kinds ``table`` actually spanned, that principle does not track
    verifiability at all:

    ======================  =====================================================
    kind                    can a reader check it unaided?
    ======================  =====================================================
    ``constructed``         YES — formula and components are in the config; a
                            reader adds 2.35 + 2.26
    ``proxy``               no — needs the price cache and a TTM computation
    ``authored``            nothing to check
    ======================  =====================================================

    So ``constructed`` is the MOST checkable and would be the one left unmarked under
    the stated rule. **The surviving distinction is simpler: an entry either DECLARES
    A BASIS or it does not.** Unmarked means declared; ``(authored)`` means not.

    NOT MARKING ALL THREE, and this does not transfer from ``format_tax_character``,
    which marks every character. There, unmarked was genuinely ambiguous because NO
    character is verifiable from a dollar figure. Here unmarked has exactly one meaning
    once ``authored`` is marked, and suffixing 15 of 27 rows costs legibility for no
    added information. Recorded so a later consistency pass does not "fix" it.

    A 0.00% row still carries its marker: a zero is the value most likely to be read
    as "no assumption was made here", and for real_assets_gold/crypto the authored
    zero is a deliberate fact where a defaulted zero would be an accident.
    """
    if basis == "not_modelled" or sleeve_yield is None or pd.isna(sleeve_yield):
        return "not modelled"
    if basis == "look_through" and weakest:
        # Derived from the composition, AND what the weakest part of it rests on
        # (#297): "look-through" alone would hide an authored component.
        return f"{sleeve_yield:.2%} (look-through; least-verified component: {weakest})"
    return f"{sleeve_yield:.2%}{_BASIS_SUFFIX.get(basis, f' ({basis})')}"


_CHARACTER_LABEL = {
    "ordinary":          "ordinary",
    "qualified":         "qualified",
    "qualified_199a":    "REIT §199A",
    "treasury":          "Treasury (state-exempt)",
    "muni_out_of_state": "muni (federally exempt)",
    "muni_in_state":     "muni (fully exempt)",
    "collectibles":      "collectibles (on sale)",
}


def assumed_yield_cells(rows: "pd.DataFrame") -> list:
    """The register's Assumed Yield column as page 14 renders it: each row's yield
    with its basis, and for a blend the least-verified component (#297). One place,
    so the page cannot drop the component while the formatter still knows it."""
    weakest = (rows["yield_basis_weakest"] if "yield_basis_weakest" in rows.columns
               else [None] * len(rows))
    return [format_assumed_yield(y, b, w)
            for y, b, w in zip(rows["assumed_yield"], rows["yield_basis"], weakest)]


def format_tax_character(character: "str | None") -> str:
    """Render a row's tax character — the provenance of the RATE, as
    format_assumed_yield is of the yield (#278).

    EVERY CHARACTER IS MARKED, and this deliberately departs from
    format_assumed_yield above, which leaves its `table` case unmarked "because it is
    the only one a reader can verify unaided."

    No character is verifiable unaided. A reader cannot tell the ordinary rate from the
    §199A one by looking at a dollar figure, so there is no case that earns going unmarked — and an
    unmarked row would read as "no character was declared here" rather than as "the
    ordinary one", which inverts the meaning. Following the precedent literally would
    have been the wrong call; stating why stops someone restoring consistency later.
    """
    if not character:
        return "—"
    return _CHARACTER_LABEL.get(character, character)


class DragCoverage(NamedTuple):
    """A drag total AND what it left out.

    ``total`` covers only the rows whose income the model could size. The rest of the
    fields exist because pandas reads NaN as zero: ``reg["annual_benefit"].sum()``
    returns exactly this total whether the refused rows are present or absent, so the
    bare sum is numerically right and silently incomplete. That is the same shape as a
    value series summed past a holding with no price (#188) — a default nobody typed
    turning a partial figure into one that renders as complete.

    ``not_modelled_value`` is position market value, NOT a benefit: the whole point is
    that the benefit is unknown. It sizes what the total is blind to.
    """
    total: float
    n_not_modelled: int
    not_modelled_value: float
    symbols: tuple


def drag_coverage(register, cases: tuple = ("A", "B", "D")) -> DragCoverage:
    """The annual-drag total for ``cases``, with the refused rows accounted for."""
    if register.empty:
        return DragCoverage(0.0, 0, 0.0, ())
    scoped = register[register["case"].isin(cases)]
    if scoped.empty:
        return DragCoverage(0.0, 0, 0.0, ())
    refused = scoped[scoped["yield_basis"] == "not_modelled"]
    modelled = scoped[scoped["yield_basis"] != "not_modelled"]
    return DragCoverage(
        total=float(pd.to_numeric(modelled["annual_benefit"], errors="coerce").sum()),
        n_not_modelled=len(refused),
        not_modelled_value=float(refused["current_value"].sum()),
        symbols=tuple(refused["symbol"]),
    )


def format_drag_exclusion(coverage: DragCoverage) -> "str | None":
    """The sentence that keeps a drag total from reading as complete.

    ``None`` when nothing was excluded — a notice that always renders teaches the
    reader to skip it, which is how the disclosure this replaces went unread.
    """
    if not coverage.n_not_modelled:
        return None
    names = and_list(sorted(set(coverage.symbols)))
    return (
        f"Excludes {coverage.n_not_modelled} holding"
        f"{'' if coverage.n_not_modelled == 1 else 's'} "
        f"({names}, {_fmt_dollars(coverage.not_modelled_value)} of positions) whose "
        "income the model does not size — their drag is not modelled, not zero."
    )


_CHARACTER_PHRASE = {
    "ordinary":          "taxed as **ordinary income**",
    "qualified":         "taxed at the **qualified-dividend** rate",
    "qualified_199a":    "taxed at the **REIT §199A** rate (ordinary less the 20% deduction)",
    # The two members whose second fact is about the residence (TAX_CHARACTER). Neither
    # names a place: the rates the residence switches on come from load_tax_residence.
    "treasury":          "**US Treasury obligations**, whose interest federal law exempts "
                         "from state and local income tax (31 U.S.C. § 3124(a), U.S. Code "
                         "2024 edition) — the federal rate only",
    "muni_out_of_state": "**federally exempt municipal** interest, taxed in full at the "
                         "residence's rate (no in-state share is modelled)",
    "muni_in_state":     "**fully exempt municipal** interest",
    "collectibles":      "a **collectible**, which changes the rate on a *sale* rather "
                         "than on income",
}


def tax_character_note(register) -> str:
    """The Assumptions-expander disclosure for the RATE multiplicand (#278).

    The rate block above lists four rates and stopping there implies the model has
    exactly four — which was true only while the rate was a boolean, and is what let
    US Treasury interest be charged state tax (#283). This says what a holding is
    actually taxed at and why that is a per-holding fact.

    COUNTS ARE DERIVED FROM THE REGISTER, never written down, for the same reason
    every dollar figure on the page is templated: a hand-written count is false the
    first time a position moves, and this paragraph would then be describing a table
    the reader can see disagreeing with it.

    Parallel to yield_assumption_note in form and in the admission it ends on — the
    character is AUTHORED, exactly as the yield is. Neither is measured, and a note
    that disclosed one provenance while implying the other was self-evident would
    reproduce the #191 defect this family keeps circling.
    """
    note = "**Not every holding is taxed at the rates above.** "
    if register.empty or "tax_character" not in register.columns:
        return note + (
            "Income **tax character** is declared per sleeve — ordinary, qualified, "
            "REIT §199A, Treasury or municipal — and each row's *Tax Character* "
            "column says which. **Character is declared, not measured.**"
        )

    counts = register["tax_character"].value_counts()
    total = int(len(register))
    unsized = int((register["yield_basis"] == "not_modelled").sum())
    parts = []
    for char, phrase in _CHARACTER_PHRASE.items():
        n = int(counts.get(char, 0))
        if n:
            parts.append(f"**{n}** {phrase}")
    body = "; ".join(parts) if parts else "no rows carry a declared character"
    tail = ""
    if unsized:
        tail = (f" **{unsized}** of the {total} are not sized at all, so no income "
                f"rate reaches them — their character still governs a sale.")
    return note + (
        f"What a holding pays depends on its income's **tax character**, declared per "
        f"sleeve rather than inferred. Of {total} rows: {body}.{tail} "
        f"**Character is declared, not measured** — like the sleeve yields below, it "
        f"is an authored fact about how income is taxed, and a sleeve whose character "
        f"has not been declared **raises rather than defaulting to ordinary**."
    )


def yield_assumption_note(register, *, today=None) -> str:
    """The Assumptions-expander disclosure for the assumed-yield multiplicand.

    Page 14's expander enumerated all six tax rates, disclosed that scores are
    authored and that deploy targets are ordinal, then closed with "Dollar figures in
    every card are templated from the live positions CSV". That sentence is true of
    ``current_value`` and false of ``annual_benefit``, which is
    ``value × assumed yield × tax rate`` — it named one multiplicand and let the
    result inherit its provenance. A reader who checks the assumptions was therefore
    MORE misled than one who did not, which is what made the omission a false claim
    rather than a gap.

    Deliberately one paragraph, not a fifteen-row table: the expander discloses two
    other modelling choices in exactly this form, and reproducing the whole yield
    table would make the section unreadable without adding a checkable fact.

    Every count is computed from ``register`` rather than authored, so the note tracks
    the book instead of going stale, and each clause is omitted when its count is zero
    — a disclosure that always warns teaches the reader to skip it.
    """

    from datetime import date

    from src.location_config import (PROXY_SPREAD_UNMEASURED, PROXY_WIDEST_SPREAD_PCT,
                                     SLEEVE_YIELD_AUTHORED, SLEEVE_YIELD_STRUCTURAL,
                                     SLEEVE_YIELD_CONSTRUCTION, SLEEVE_YIELD_PROXY,
                                     YIELD_CONSTRUCTION_REVIEW_DAYS)

    from src.asof import today_et   # the review age renders: New York's date (#443)
    ref = today or today_et()

    note = (
        "**Annual benefit is modelled, not measured**: `position value × assumed "
        "sleeve yield × tax rate`. The value is live from the positions CSV and the "
        "rate is the policy above **as it applies to that holding's declared tax "
        "character**, but the **yield is an authored assumption** "
        "(`SLEEVE_ASSUMED_YIELD` in `src/location_config.py`), not a measured "
        "distribution rate. Authored stays true even where a benchmark basis is "
        "declared below: choosing EFV over AVIV for the same sleeve is a judgement, "
        f"and those two differ by {PROXY_WIDEST_SPREAD_PCT}%."
    )
    if register.empty:
        return note + (
            " Some entries declare that basis and some carry **no declared basis** at "
            "all; each row's *Assumed Yield* column says which."
        )

    # Split the table rows by whether their sleeve declares a basis. Before #210 PR 2
    # the blanket claim "it carries no declared basis" was true of every entry; it is
    # now false for the proxied ones, and leaving it would understate what is known —
    # the #191 defect running the other way.
    # THREE-WAY, not two. #213 gave tips a constructed basis (published real yield +
    # breakeven), and a two-way split counted it under "authored, no declared basis at
    # all" — false the moment the construction landed, and the same understatement this
    # docstring warns about one paragraph up. A basis that exists in the config and not
    # in the rendered note is not disclosed.
    table_rows = register[register["yield_basis"].isin(
        ("proxy", "constructed", "authored", "structural"))]
    n_proxied = int(table_rows["sleeve"].isin(SLEEVE_YIELD_PROXY).sum())
    n_constructed = int(table_rows["sleeve"].isin(SLEEVE_YIELD_CONSTRUCTION).sum())
    n_structural = int(table_rows["sleeve"].isin(SLEEVE_YIELD_STRUCTURAL).sum())
    n_authored = len(table_rows) - n_proxied - n_constructed - n_structural

    if n_proxied:
        note += (
            f" **{n_proxied} of {len(register)} rows** use a yield with a **declared "
            "basis** — a named benchmark's trailing-twelve-month distribution yield, "
            "recorded per entry with the other candidates in the price cache it is "
            f"compared against. The spreads between them are wide, up to "
            f"**+{PROXY_WIDEST_SPREAD_PCT}%** "
            "on one sleeve, and "
            f"for {len(PROXY_SPREAD_UNMEASURED)} sleeves only one candidate is cached "
            "so the spread is **unmeasured rather than zero**."
        )
    if n_constructed:
        one = n_constructed == 1
        note += (
            f" **{n_constructed} of {len(register)} rows** {'uses' if one else 'use'} a "
            f"**constructed** yield — {'its' if one else 'their'} value is the sum of "
            "published series rather than an estimate or a benchmark's distributions, "
            "recorded per entry with "
            "the formula, the series and the as-of date (`SLEEVE_YIELD_CONSTRUCTION`). "
            "The TIPS entry is real yield plus breakeven inflation, so it carries the "
            "inflation accrual that is taxed without paying cash. **A dated snapshot, "
            "not a live feed** — the figure does not move until the entry is updated."
        )
        # THE DATE, AND WHAT IT COVERS. Naming one row's vintage inside a note about 26
        # invites the inference that the rest are current, so the scope travels with the
        # date. It is the same move as declaring a basis: the honest content is the
        # boundary, not the figure.
        stamps = sorted(
            date.fromisoformat(SLEEVE_YIELD_CONSTRUCTION[s]["as_of"])
            for s in set(table_rows["sleeve"]) if s in SLEEVE_YIELD_CONSTRUCTION
        )
        oldest = stamps[0]
        age_days = (ref - oldest).days
        note += (
            f" {'It is' if one else 'The oldest is'} stamped "
            f"**{oldest.isoformat()}**, {age_days} days ago. That date **speaks only "
            f"for** the constructed {'row' if one else 'rows'} — the proxy-backed rows "
            "share one measurement date recorded in a config comment, which is **not "
            "checked here**, and the authored rows carry a date of a DIFFERENT KIND "
            "(below). Nothing above says any of them is current."
        )
        # Silent while fresh, per staleness_note's rule and this function's own
        # docstring: a disclosure that always warns teaches the reader to skip it.
        if age_days > YIELD_CONSTRUCTION_REVIEW_DAYS:
            note += (
                " **Past its annual review** — re-derive it from the component series "
                "and stamp a new date. A review prompt, **not a materiality warning**: "
                "a year of typical drift moves the total above by pennies at this "
                "position size. The cadence exists so the entry gets looked at, and it "
                "rides the annual tax-figure review this model already needs."
            )
    if n_authored:
        one = n_authored == 1
        note += (
            f" **{n_authored} of {len(register)} rows** use an **authored** yield — a "
            "**judgement, not a measurement**. Each row's *Assumed Yield* column marks "
            "{it} `(authored)`; for {them}, a trailing-twelve-month, SEC 30-day, or "
            "forward figure would each give a different answer."
        ).format(it="it" if one else "them", them="those" if not one else "it")
        # THE DATE, AND WHY IT IS NOT A VINTAGE. A measured value's date is a fact
        # about the WORLD; an authored value's date can only be a fact about the
        # AUTHOR. A constructed entry drifts because the world moves — #231 measured a
        # year of TIPS drift at a median 31bp. An authored value does not drift,
        # because there is nothing it could drift FROM.
        #
        # So this sentence must NOT read as a staleness warning. "Authored 82 days ago"
        # beside a figure invites the inference that the number has gone out of date,
        # which is the wrong inference in a harmful direction: the failure mode is that
        # it may never have been right, and elapsed time neither creates nor cures
        # that. The date is therefore stated HERE, as a review fact, and never rendered
        # next to the figure it would miscolour.
        stamps = sorted(
            SLEEVE_YIELD_AUTHORED[s]["authored"]
            for s in set(table_rows["sleeve"]) if s in SLEEVE_YIELD_AUTHORED
        )
        if stamps:
            same = stamps[0] == stamps[-1]
            note += (
                f" {'They were' if not one else 'It was'} authored "
                + (f"**{stamps[0]}** — all on the same day, wholesale rather than "
                   "judged entry by entry" if same and not one
                   else f"**{stamps[0]}**" if one
                   else f"between **{stamps[0]}** and **{stamps[-1]}**")
                + ". **That date is not a vintage.** An authored value does not go "
                "stale, because there is nothing it could drift from — the date says "
                "how long it has gone **unexamined**, not how far it has moved. "
                "`SLEEVE_YIELD_AUTHORED` records why each one is a judgement."
            )
    if n_structural:
        one = n_structural == 1
        note += (
            f" **{n_structural} of {len(register)} rows** {'has' if one else 'have'} "
            f"**no cash flow to yield** — bullion and crypto distribute nothing, so "
            f"{'its' if one else 'their'} zero is a fact about the asset rather than an "
            "estimate of its size. Marked separately from the authored rows because a "
            "zero labelled *authored* invites the next review to reconsider whether "
            "gold pays a dividend, and that question has a fixed answer."
        )

    n = len(register)
    basis = register["yield_basis"]
    n_lt = int(basis.eq("look_through").sum())
    n_nm = int(basis.eq("not_modelled").sum())

    if n_lt:
        one = n_lt == 1
        note += (
            f" **{n_lt} of {n} rows** {'is a' if one else 'are'} multi-asset or "
            f"target-date fund{'' if one else 's'}, sized by **looking through** "
            f"{'its' if one else 'their'} `fund_compositions` holdings to the sleeve "
            f"yields above rather than given a yield of {'its' if one else 'their'} own."
        )
    if n_nm:
        note += (
            f" For **{n_nm} of {n} rows** the model declines to size the income at "
            "all — sleeves with no benchmark to declare a basis against. Their drag "
            "is **not modelled, not zero**, they are excluded from the drag total "
            "above, and that exclusion is stated with it."
        )

    note += (
        " Each row's *Assumed Yield* column shows the figure used and how it was "
        "arrived at."
    )
    return note


def deploy_targets_split(deploy_answer: dict) -> dict[str, str | None]:
    """The {deploy_targets}/{deploy_largest} placeholders for the deploy_roth_cash
    action line: the tickers the idle Roth cash buys, grammatically joined, and the
    ticker taking the largest buy (the deepest household underweight). Sourced from
    build_roth_deploy_answer's gap-proportional table — never hardcoded — so the
    one-liner tracks the deploy table shown directly below it. The per-sleeve amounts
    are no longer a single figure (they vary with each sleeve's gap), so the table
    below carries them; the line names the pool and its largest buy. Returns None
    values when there is nothing to deploy; the page falls back to a generic line."""
    tbl = deploy_answer.get("table")
    if tbl is None or tbl.empty:
        return {"deploy_targets": None, "deploy_largest": None}
    tickers = tbl["ticker"].tolist()
    largest = str(tbl.loc[tbl["dollar"].idxmax(), "ticker"])
    return {"deploy_targets": and_list(tickers), "deploy_largest": largest}


def capital_gains_headroom(
    register: pd.DataFrame,
    ordinary_income: float | None = _UNSET,
    is_demo: bool | None = None,
    tax_year: int | None = _UNSET,
) -> dict:
    """The 0% LTCG bracket as a finite budget: total, consumed by the recommended
    gain-side realizations, and remaining. Single source of truth for both the
    Assumptions block and group 4's prose, so the two can never disagree.

    Income is resolved from the runtime profile unless passed explicitly. Omitting
    the argument and passing None are DIFFERENT: omitted means "resolve it", None
    means "known to be unknown" — hence the sentinel, so a caller can state the
    unknown case without the resolver silently overriding it. The tax year is
    resolved the same way, from the federal profile (load_federal_tax), so the
    ceiling is the one for the year the page's rates are for (#728).

    ``income_known`` is False when no income is configured, or the profile's names no
    tax year or another year than the rates' (#734), and ``income_problem`` says which;
    ``ceiling`` is None
    when the tax year has no recorded ceiling (location_config's
    LTCG_ZERO_RATE_CEILING_SINGLE); in either case the budget collapses to zero — the
    conservative reading — and the page says which, rather than presenting a
    computed-looking $0.
    """
    from src.location_config import ltcg_headroom, ltcg_zero_rate_ceiling

    if is_demo is None and (ordinary_income is _UNSET or tax_year is _UNSET):
        from src.config import IS_DEMO
        is_demo = IS_DEMO
    if tax_year is _UNSET:
        from src.personal_profile import load_federal_tax
        tax_year = load_federal_tax(is_demo)["tax_year"]
    income_problem = None
    if ordinary_income is _UNSET:
        # One year's inputs (#734): the profile's income is used only for the tax year
        # the rates and the ceiling are for, and otherwise is unknown, with the reason.
        from src.personal_profile import load_income_profile
        income = load_income_profile(is_demo)
        ordinary_income, income_problem = income["ordinary_income"], income["problem"]
        if ordinary_income is not None and income["tax_year"] != tax_year:
            income_problem = (f"ordinary_income is for tax year {income['tax_year']}, "
                              f"the rates for tax year {tax_year}")
            ordinary_income = None
    elif ordinary_income is None:
        income_problem = "no ordinary income was given"

    ceiling = ltcg_zero_rate_ceiling(tax_year)
    headroom = ltcg_headroom(ordinary_income, tax_year)
    income_known = ordinary_income is not None
    total = float(headroom) if headroom is not None else 0.0

    gain = next(g for g in ACTION_GROUPS if g["key"] == "relocate_gain_side")
    rows = filter_register_for_group(register, gain)
    consumed = max(0.0, float(rows["embedded_gain"].sum())) if not rows.empty else 0.0
    remaining = max(0.0, total - consumed)
    return {
        "total": total,
        "consumed": consumed,
        "remaining": remaining,
        "income_known": income_known,
        "income_problem": income_problem,
        "ordinary_income": ordinary_income,
        "tax_year": tax_year,
        "ceiling": ceiling,
    }


def _pop_holdings(
    group: dict, positions_df: pd.DataFrame, accounts_df: pd.DataFrame, register: pd.DataFrame,
) -> pd.DataFrame:
    """Holdings a group's {value}/{count} measure over, per its `population`:
      "matched_symbols" — every held position matching symbols ∩ accounts;
      "register_rows"   — only those that are actual register rows (the default).
    For groups whose symbols are all mislocations the two coincide, so making
    "register_rows" the default leaves their rendered output byte-identical."""
    syms = set(group.get("symbols") or [])
    if not syms:
        return positions_df.iloc[0:0]
    pseudos = _accounts_to_pseudonyms(accounts_df, group.get("accounts")) if group.get("accounts") else None
    matched = positions_df[positions_df["symbol"].isin(syms)]
    if pseudos is not None:
        matched = matched[matched["pseudonym"].isin(pseudos)]

    if group.get("population", "register_rows") == "matched_symbols":
        return matched

    reg = filter_register_for_group(register, group)
    if reg.empty:
        return matched.iloc[0:0]
    disp_to_pseudo = dict(zip(accounts_df["display_name"], accounts_df["pseudonym"]))
    reg_pairs = {(r["symbol"], disp_to_pseudo.get(r["account"])) for _, r in reg.iterrows()}
    keep = matched.apply(lambda r: (r["symbol"], r["pseudonym"]) in reg_pairs, axis=1)
    return matched[keep] if len(matched) else matched


# WHICH ACCOUNT EACH OF _household_placeholders' FIGURES COMES FROM (December 2026). The
# Traditional IRA's figures are read by tax treatment; the household holds one, this.
# A rollover empties an account, and the positions file then stops holding it: a card
# whose text prints a figure from it prints CARD_ACCOUNT_GONE in place of its text
# (card_account_gone), where it used to raise. The two tilt figures are the household's,
# from no one account. tests/test_rollover_pages.py fails when a figure that goes missing
# with an account has no entry here; any other missing figure still raises.
_TRAD_IRA_PSEUDONYM = "acct_trad_ira_01"
HOUSEHOLD_FIGURE_ACCOUNTS: "dict[str, tuple[str, ...]]" = {
    "trad_ira_equity":           (_TRAD_IRA_PSEUDONYM,),
    "pretax_capacity":           (_TRAD_IRA_PSEUDONYM,),
    "pretax_capacity_threshold": (_TRAD_IRA_PSEUDONYM,),
    "workplace_plan_value":      (ROLLOVER_SOURCE_PSEUDONYM,),
    "rollover_source_label":     (ROLLOVER_SOURCE_PSEUDONYM,),
    "pretax_capacity_after":     (_TRAD_IRA_PSEUDONYM, ROLLOVER_SOURCE_PSEUDONYM),
    "self_directed_value":       (_SELF_DIRECTED_PSEUDONYM,),
}
CARD_ACCOUNT_GONE = ("This card was written around {accounts}, which the positions file does "
                     "not hold. It needs a new decision.")


def card_account_gone(group: dict, positions_df: pd.DataFrame,
                      accounts_df: pd.DataFrame) -> "str | None":
    """What a card prints in place of its text when its text prints a figure from an
    account the positions file does not hold (HOUSEHOLD_FIGURE_ACCOUNTS), or None. Its
    heading and its rows stay. The account is named by its label in the accounts table."""
    texts = [group.get(k) or "" for k in ("action", "pros", "cons", "below_floor_action",
                                          "caption")]
    for sentences in (group.get("stateful_prose") or {}).values():
        texts += [s for s in sentences.values() if isinstance(s, str)]
    named = {k for t in texts if isinstance(t, str) for k in _PLACEHOLDER_RE.findall(t)}
    held = set(positions_df["pseudonym"])
    gone: "list[str]" = []
    for key in HOUSEHOLD_FIGURE_ACCOUNTS:
        if key in named:
            gone += [a for a in HOUSEHOLD_FIGURE_ACCOUNTS[key] if a not in held and a not in gone]
    if not gone:
        return None
    labels = (accounts_df.set_index("pseudonym")["display_name"].to_dict()
              if "display_name" in accounts_df else {})
    return CARD_ACCOUNT_GONE.format(
        accounts=and_list([f"the {labels.get(a) or a}" for a in gone]))


def _household_placeholders(
    positions_df: pd.DataFrame, accounts_df: pd.DataFrame, securities_df: pd.DataFrame,
    asset_classes_df: pd.DataFrame | None = None,
) -> dict[str, str | None]:
    """Account-level placeholders derived straight from positions (not register
    rows), available to every group. A value is None (→ render_prose raises) only
    when an input is absent — never a $0 fallback.

      trad_ira_equity        Σ current_value of the Traditional IRA's holdings in
                             an equity sleeve (household.equity_sleeves: taxonomy
                             for SAA sleeves, declared for off-SAA ones). None
                             without asset_classes_df, since there is then no
                             category to read
      pretax_capacity        Traditional IRA total current_value
      workplace_plan_value   total of the specific rollable 401(k) account
                             (ROLLOVER_SOURCE_PSEUDONYM) — a definition, not an
                             argmax; the $0-vested former-employer plan (acct_wkpl_01)
                             is deliberately excluded
      rollover_source_label  that account's display_name, read from the accounts
                             table: the book's own label, so committed text names
                             no plan provider (#725)
      pretax_capacity_after  pretax_capacity + workplace_plan_value (derived)
      pretax_capacity_threshold
                             the fixed-income/real-asset policy book that the
                             pre-tax capacity can shelter, given pre-tax's ~25%
                             target share of that book: pretax_capacity / 0.25
    """
    from src.household import equity_sleeves
    from src.location_config import ROLLOVER_SOURCE_PSEUDONYM
    tt = accounts_df.set_index("pseudonym")["tax_treatment"].to_dict()
    pos = positions_df.copy()
    pos["_tt"] = pos["pseudonym"].map(tt)

    trad = pos[pos["_tt"] == "traditional_ira"]
    pretax_capacity = float(trad["current_value"].sum()) if not trad.empty else None

    trad_ira_equity = None
    if not trad.empty and asset_classes_df is not None:
        sec = securities_df[["ticker", "sleeve_category"]]
        joined = trad.merge(sec, left_on="symbol", right_on="ticker", how="left")
        # A symbol missing from securities has no sleeve at all. That is the
        # unmapped-holdings check's job (bootstrap, #217), not a category question.
        mapped = joined[joined["sleeve_category"].notna()].drop_duplicates("sleeve_category")
        eq_set = equity_sleeves(dict(zip(mapped["sleeve_category"], mapped["symbol"])),
                                securities_df, asset_classes_df)
        eq = joined[joined["sleeve_category"].isin(eq_set)]
        trad_ira_equity = float(eq["current_value"].sum())

    # The rollable 401(k) is identified by pseudonym — never by comparing balances.
    wk = positions_df[positions_df["pseudonym"] == ROLLOVER_SOURCE_PSEUDONYM]
    workplace_plan_value = float(wk["current_value"].sum()) if not wk.empty else None
    labels = accounts_df.loc[accounts_df["pseudonym"] == ROLLOVER_SOURCE_PSEUDONYM,
                             "display_name"] if "display_name" in accounts_df else []
    rollover_source_label = str(labels.iloc[0]) if len(labels) else None

    after = None
    if pretax_capacity is not None and workplace_plan_value is not None:
        after = pretax_capacity + workplace_plan_value

    # The pre-tax capacity shelters a policy book ~4x its size — pre-tax is the
    # ~25% ordinary-income/real-asset share of that book, so capacity / 0.25.
    _PRETAX_BOOK_SHARE = 0.25
    threshold = None if pretax_capacity is None else pretax_capacity / _PRETAX_BOOK_SHARE

    # International tilt sizing + the forgone-FTC cost of sheltering it (fund_intl_tilts).
    # The tilt target is a household share; the FTC drag scales off it live, so no
    # dollar figure is hardcoded.
    household_total = float(positions_df["current_value"].sum()) if not positions_df.empty else None
    sd = positions_df[positions_df["pseudonym"] == _SELF_DIRECTED_PSEUDONYM]
    self_directed_value = float(sd["current_value"].sum()) if not sd.empty else None
    intl_tilt_target = None if household_total is None else household_total * _INTL_TILT_TARGET_FRACTION
    intl_tilt_ftc = None if intl_tilt_target is None else intl_tilt_target * _INTL_FTC_DRAG

    def _fmt(x): return None if x is None else _fmt_dollars(x)
    return {
        "trad_ira_equity":           _fmt(trad_ira_equity),
        "pretax_capacity":           _fmt(pretax_capacity),
        "workplace_plan_value":      _fmt(workplace_plan_value),
        "rollover_source_label":     rollover_source_label,
        "pretax_capacity_after":     _fmt(after),
        "pretax_capacity_threshold": _fmt(threshold),
        "self_directed_value":       _fmt(self_directed_value),
        "intl_tilt_target_value":    _fmt(intl_tilt_target),
        "intl_tilt_ftc_cost":        _fmt(intl_tilt_ftc),
    }


def _thematic_equity_figures(
    positions_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    compositions_df: pd.DataFrame | None,
    asset_classes_df: pd.DataFrame | None = None,
) -> dict[str, str | None]:
    """The thematic book's household weight, as the three figures its prose needs:

      lookthrough_equity_value  Σ equity-sleeve dollars across the household, every
                                fund-of-funds decomposed into its underlying sleeves.
                                Equity is household.equity_sleeves, which RAISES on
                                a held sleeve with no category rather than dropping
                                it from this denominator (#212)
      thematic_equity_value     the same sum restricted to the thematic card's own
                                authored symbol list
      thematic_equity_share     the second as a percent of the first

    LOOK-THROUGH, not as-held, because household.py's methodology decision 1 makes
    look-through the household's stated basis and the Household View defaults to it.
    As-held reads a materially larger share than look-through on the same data, so
    as-held would put this card in contradiction with the methodology note it sits behind.
    Decomposition goes through look_through_position — the same function the Household
    View aggregates with — rather than a second local implementation, because one
    quantity meaning two things on two pages is the defect this figure exists to fix.

    The numerator is the CARD's symbol list, not sleeve_category == 'thematic'. Seven
    of the card's symbols (QQQ, QQQJ, JTEK, XLK, XLV, IWC, IBIT) live in other
    sleeves, so the sleeve filter would describe a different population the card does not
    display while the card enumerates the one it does.

    Numerator and denominator are filtered out of the SAME decomposed frame, which
    makes the numerator a strict subset of the denominator by construction — a share
    of equity has to be a share of something. That is what excludes IBIT: it is
    crypto, so it counts in the card's {count}/{value} and not in a percentage of
    equity. The cons prose names that exclusion rather than dropping it silently, and
    test_thematic_non_equity_holdings_are_named_in_the_cons_prose fails if the symbol
    list gains another non-equity name (or loses this one).

    Returns None values when there is no compositions frame — the caller did not ask
    for household look-through, and a share computed on some other basis is worse than
    no share, so render_prose raises. Same contract as roth_idle_cash. Likewise with
    no asset_classes_df: without the taxonomy there is no category to read.
    """
    none = {"lookthrough_equity_value": None, "thematic_equity_value": None,
            "thematic_equity_share": None}
    if compositions_df is None or asset_classes_df is None or positions_df.empty:
        return none

    from src.household import equity_sleeves, look_through_position

    symbols = set(next(
        (g["symbols"] for g in ACTION_GROUPS if g["key"] == "thematic_sprawl"), None) or [])
    if not symbols:
        return none

    parts: list[pd.DataFrame] = []
    for _, p in positions_df.iterrows():
        sym = str(p["symbol"])
        part = look_through_position(sym, float(p["current_value"]),
                                     compositions_df, securities_df)
        part["symbol"] = sym
        parts.append(part)
    decomposed = pd.concat(parts, ignore_index=True)

    first = decomposed.drop_duplicates("sleeve")
    eq_set = equity_sleeves(dict(zip(first["sleeve"], first["symbol"])),
                            securities_df, asset_classes_df)
    equity = decomposed[decomposed["sleeve"].isin(eq_set)]
    denominator = float(equity["dollar_value"].sum())
    numerator = float(equity[equity["symbol"].isin(symbols)]["dollar_value"].sum())
    if denominator <= 0 or numerator <= 0:
        return none

    return {
        "lookthrough_equity_value": _fmt_dollars(denominator),
        "thematic_equity_value":    _fmt_dollars(numerator),
        # One decimal, matching household.single_stock_exposure_line's household
        # share and the precision the authored "11.8%" claimed — enough to show the
        # drift this placeholder exists to track, no more than daily prices support.
        "thematic_equity_share":    f"{numerator / denominator * 100:.1f}%",
    }


def resolve_placeholders(
    group: dict,
    positions_df: pd.DataFrame,
    accounts_df: pd.DataFrame,
    securities_df: pd.DataFrame,
    register: pd.DataFrame,
    roth_idle_cash: float | None = None,
    compositions_df: pd.DataFrame | None = None,
    tier_state: "dict | None" = None,
    asset_classes_df: pd.DataFrame | None = None,
    tax_profile: "dict | None" = None,
) -> dict[str, str | None]:
    """Resolve every placeholder for a group. A key maps to a formatted string, or
    None if it cannot resolve (empty subset) — render_prose raises if the prose
    references a None key.

    tax_profile is the profile the register was built with (federal from the private
    federal_tax, state and local from the residence: liquidity.residence_tax_profile). Every rate a
    card's text states is read from it — {gain_rate}, {gain_rate_parts}, {gain_tax} —
    so a text and the figures beside it cannot disagree (#706). Omit it and those
    resolve to None, so a card that states a rate raises rather than typing one.
    {bracket_sentence} is chosen by the computed 0% budget, never typed.

    tier_state (from deploy_state) supplies the deploy card's effect and floor
    figures. Omit it and those resolve to None, so the deploy prose raises rather
    than stating an effect it did not compute.

    value/count/embedded_gain measure over the group's `population` holdings;
    annual_benefit is register-based; headroom_* and the account-level values
    (trad_ira_equity, workplace_plan_value, …) are household-wide.

    compositions_df (the fund_compositions table) is needed only for the thematic
    card's household look-through figures; omit it and those resolve to None, which
    makes render_prose raise rather than render a share on the wrong basis.

    asset_classes_df (the whole asset_classes table: id, name, parent_id) is the
    taxonomy that says which sleeves are equity, for {trad_ira_equity} and the
    thematic figures. Omit it and those resolve to None, the same contract.
    """
    # The budget's tax year is the rates' (#728): read from the profile when there is one.
    hr = capital_gains_headroom(
        register, tax_year=int(tax_profile["tax_year"]) if tax_profile else _UNSET)
    base = {
        **_rate_placeholders(tax_profile, hr),
        "headroom_total": _fmt_dollars(hr["total"]),
        "headroom_consumed": _fmt_dollars(hr["consumed"]),
        "headroom_remaining": _fmt_dollars(hr["remaining"]),
        # A group may reference another group's authored title (group 3 → group 2)
        # without hardcoding it, so a retitle never leaves stale cross-references.
        "group_2_title": _group_title("clear_roth_non_equity"),
        # Sibling cards' live drag-relief figures, so the Roth-cleanup card can weigh
        # which shared-capacity claim to drop against the loss-/gain-side tax value
        # without hardcoding either dollar amount.
        "loss_side_benefit": _group_annual_benefit(register, "relocate_loss_side"),
        "gain_side_benefit": _group_annual_benefit(register, "relocate_gain_side"),
        **_household_placeholders(positions_df, accounts_df, securities_df,
                                  asset_classes_df),
        # Keyed off the thematic card by name, like group_2_title and the sibling
        # benefit figures above — so the household thematic weight means the same
        # thing whichever card cites it, rather than following whichever group is
        # being resolved.
        **_thematic_equity_figures(positions_df, securities_df, compositions_df,
                                   asset_classes_df),
    }
    if group["key"] == "deploy_roth_cash":
        v = None if roth_idle_cash is None else _fmt_dollars(roth_idle_cash)
        return {**base, "value": v, "count": None, "embedded_gain": None,
                "annual_benefit": None, **_deploy_placeholders(tier_state)}

    pop = _pop_holdings(group, positions_df, accounts_df, register)
    value = _fmt_dollars(pop["current_value"].sum()) if not pop.empty else None
    count = str(len(pop)) if not pop.empty else None

    _gain_raw = None
    if not pop.empty:
        eg, _ = compute_embedded_gain(positions_df)
        eg = eg.merge(pop[["pseudonym", "symbol"]].drop_duplicates(), on=["pseudonym", "symbol"], how="inner")
        _gain_raw = float(eg["embedded_gain"].sum()) if not eg.empty else None
        embedded_gain = _fmt_dollars(_gain_raw) if _gain_raw is not None else None
    else:
        embedded_gain = None

    reg = filter_register_for_group(register, group)
    # A group holding a row the model could not size resolves BOTH {annual_benefit}
    # and {payback} to None, so render_prose raises rather than rendering a figure
    # that silently omits it (pandas would have summed the NaN as zero).
    _refuses = (not reg.empty) and bool(reg["yield_basis"].eq("not_modelled").any())
    annual_benefit = (
        None if (reg.empty or _refuses) else _fmt_dollars(reg["annual_benefit"].sum()))
    # The count of register rows (the holdings driving {annual_benefit}) — derived,
    # never a literal in prose, so a symbols-list change can't strand a spelled-out
    # number (the "Three of them" staleness JCPB's arrival exposed).
    register_count = str(len(reg)) if not reg.empty else None
    # Cost to realize the group's gains (<=0 for a net-loss / free move) and the
    # payback in years (cost / annual relief) — used by the gain-side defer prose.
    _ctr = float(reg["cost_to_realize"].sum()) if not reg.empty else 0.0
    _ab = 0.0 if (reg.empty or _refuses) else float(reg["annual_benefit"].sum())
    cost_to_realize = _fmt_dollars(_ctr) if not reg.empty else None
    # _ab is the denominator of a rendered "<n>-year payback". A silently reduced
    # denominator renders a payback that is too SHORT — the direction that invites
    # action — so a refusing group yields no payback at all.
    payback = f"{_ctr / _ab:.1f}-year" if (_ctr > 0 and _ab > 0) else None

    # Placeholders whose SENTENCE depends on whether the group's drag could be sized.
    # The mechanism is generic; the prose is authored per card in `stateful_prose`,
    # because what to say about a refusal is card-specific — which holding refused,
    # and what the card had already concluded without it.
    #
    # A WHOLE SENTENCE, never a spliced clause: a card must read correctly in both
    # states, and substituting a fragment into a sentence built around a dollar
    # amount is how the grammar breaks in the state nobody renders.
    #
    # NOTE the refusal is NARROW. These groups hold four rows each and one refuses,
    # so the total is withheld because one holding cannot be sized — not because
    # none can. Every other figure on the card stays live.
    stateful: dict[str, str | None] = {}
    for _name, _variants in (group.get("stateful_prose") or {}).items():
        if _refuses:
            stateful[_name] = _variants["unsized"]
        elif annual_benefit is not None:
            stateful[_name] = _variants["sized"].format(amount=annual_benefit)
        else:
            stateful[_name] = None

    # Roth equity-rebuy sizing (clear_roth_non_equity): the VOO buy is 1:1 with the
    # hedged, covered-call EQUITY sold — a location move, not the whole card value —
    # so it sums current_value over equity_rebuy_symbols ∩ the group's accounts, from
    # live positions. None (→ render raises) if none of those symbols are held.
    roth_equity_rebuy = None
    _rebuy_syms = group.get("equity_rebuy_symbols")
    if _rebuy_syms:
        _rebuy = positions_df[positions_df["symbol"].isin(_rebuy_syms)]
        _pseudos = _accounts_to_pseudonyms(accounts_df, group.get("accounts"))
        if _pseudos:
            _rebuy = _rebuy[_rebuy["pseudonym"].isin(_pseudos)]
        if not _rebuy.empty:
            roth_equity_rebuy = _fmt_dollars(float(_rebuy["current_value"].sum()))

    # The tax a realization of the population's gain costs at the profile's full rate,
    # the same convention as cost_to_realize, and the sentence that states it. Both
    # cover a gain of zero or less, and an unknown profile resolves to None.
    gain_tax = unwind_sentence = None
    if tax_profile is not None and _gain_raw is not None:
        from src.location_config import ltcg_rate
        gain_tax = _fmt_dollars(max(0.0, _gain_raw) * ltcg_rate(tax_profile))
        if _gain_raw > 0:
            unwind_sentence = (
                f"Unwinding realizes {embedded_gain} of gain, costing {gain_tax} in "
                f"capital-gains tax at {base['gain_rate']} ({base['gain_rate_parts']}) "
                "— for no location benefit.")
        else:
            unwind_sentence = (
                f"Unwinding realizes no net gain ({embedded_gain}), so it would cost no "
                "capital-gains tax, and it would win no location benefit either.")

    # The municipal funds a book-bound group holds (bind_groups_to_book), named from
    # the book. An unbound group has none to name and resolves to None.
    muni = group.get("muni_symbols")
    muni_symbols = and_list(muni) if muni else None
    muni_sentence = (None if muni is None else
                     _MUNI_SENTENCE[len(muni) if len(muni) < 2 else "many"]
                     .format(muni_symbols=muni_symbols))

    return {**base, "value": value, "count": count,
            "embedded_gain": embedded_gain, "annual_benefit": annual_benefit,
            "register_count": register_count,
            "cost_to_realize": cost_to_realize, "payback": payback,
            "roth_equity_rebuy": roth_equity_rebuy,
            "gain_tax": gain_tax, "unwind_sentence": unwind_sentence,
            "muni_symbols": muni_symbols, "muni_sentence": muni_sentence,
            **stateful}


def _rate_placeholders(tax_profile: "dict | None", hr: dict) -> dict[str, str | None]:
    """{gain_rate}, {gain_rate_parts} and {bracket_sentence}, read from the profile and
    the computed 0% budget (capital_gains_headroom). No profile: all three None.

    The budget must be the one for the profile's tax year: a sentence that named one
    year and sized the bracket with another's ceiling would be no year's (#728)."""
    if tax_profile is None:
        return {"gain_rate": None, "gain_rate_parts": None, "bracket_sentence": None}
    from src.location_config import _require_rate, ltcg_rate
    federal = _require_rate(tax_profile, "federal_ltcg")
    niit = _require_rate(tax_profile, "niit")
    state = _require_rate(tax_profile, "state_ltcg")
    year = int(tax_profile["tax_year"])
    if hr.get("tax_year") != year:
        raise ValueError(f"the 0% budget is for tax year {hr.get('tax_year')}, "
                         f"the rates for {year}")
    parts = f"tax year {year}: {federal:.0%} federal"
    if niit > 0:
        parts += f" + {niit:.1%} net investment income tax"
    if state > 0:
        parts += f" + {state:.2%} state and local"
    else:
        parts += ("" if niit > 0 else " only") + "; no state or local tax is included"
    if not hr["income_known"]:
        bracket = "No income is configured, so the 0% bracket is treated as used up."
    elif hr.get("ceiling") is None:
        bracket = (f"No 0% ceiling is recorded for tax year {year}, so the 0% bracket "
                   "is treated as used up.")
    elif hr["total"] <= 0:
        bracket = f"The configured income puts tax year {year}'s 0% bracket out of reach."
    else:
        bracket = (f"The 0% bracket still has {_fmt_dollars(hr['total'])} of room in "
                   f"tax year {year}, which these figures do not deduct.")
    return {"gain_rate": f"{ltcg_rate(tax_profile):.2%}", "gain_rate_parts": parts,
            "bracket_sentence": bracket}


_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def render_prose(template: str, resolved: dict[str, str | None]) -> str:
    """Substitute {placeholders}. RAISE if a referenced placeholder is unresolvable
    — never render a blank or a misleading $0. Returns raw text with real "$"
    (use render_prose_md for anything passed to st.markdown)."""
    def _repl(m: re.Match) -> str:
        key = m.group(1)
        val = resolved.get(key)
        if val is None:
            raise ValueError(
                f"Unresolvable placeholder {{{key}}} — no live data for it in this "
                "group; refusing to render a blank or $0."
            )
        return val
    return _PLACEHOLDER_RE.sub(_repl, template)


def render_prose_md(template: str, resolved: dict[str, str | None]) -> str:
    """render_prose, then escape "$" for safe rendering inside st.markdown."""
    return escape_md(render_prose(template, resolved))


def ideal_location_reference(tax_year: int | None) -> dict:
    """The Asset Location page's ideal-location reference, for ``tax_year``: the tax
    year the page's federal rates are for (#735).

    Returns {title, table, notes}, Markdown with every "$" escaped. Each limit is
    templated from location_config.IRS_LIMITS' row for the year and from
    HSA_CATCHUP_55, and ``notes`` cites each document with its date. A year with no
    row shows "not recorded" in each limit's place, never another year's figure.
    Ages and years in the text are inherent content, not figures."""
    from src.location_config import HSA_CATCHUP_55, irs_limits

    def _d(x):   return escape_md(_fmt_dollars(x))     # full dollars
    def _k(x):   return "\\$" + f"{x / 1000:,.0f}k"    # abbreviated, in thousands
    def _rng(t): return f"{_k(t[0])}–{_k(t[1])}"       # a phase-out range

    lim = irs_limits(tax_year)
    if lim is None:
        none = f"Not recorded for tax year {tax_year}"
        ira_contrib = roth_income = workplace_contrib = hsa_contrib = none
        trad_income = ("Anyone can contribute; the deduction's phase-out is not recorded "
                       f"for tax year {tax_year}")
        combined = "¹ The IRA limit is the *combined* ceiling across both IRAs, not each."
        sources = (f"**No IRS limits are recorded for tax year {tax_year}**, so none is "
                   "shown here rather than another year's.")
    else:
        ira_contrib = (f"{_d(lim['ira_contrib_limit'])} combined¹ "
                       f"(+{_d(lim['ira_catchup_50'])} if 50+)")
        roth_income = (f"Phases out MAGI {_rng(lim['roth_magi_phaseout_single'])} single, "
                       f"{_rng(lim['roth_magi_phaseout_mfj'])} joint")
        trad_income = (f"Anyone can contribute; deduction phases out "
                       f"{_rng(lim['trad_ira_deduction_phaseout_single'])} single if covered "
                       "by a workplace plan")
        workplace_contrib = (
            f"{_d(lim['workplace_elective_deferral'])} employee "
            f"(+{_d(lim['workplace_catchup_50'])} if 50+, "
            f"+{_d(lim['workplace_catchup_60_63'])} if 60–63); "
            f"{_k(lim['workplace_415c_total'])} incl. employer")
        hsa_contrib = (f"{_d(lim['hsa_contrib_limit_self'])} self / "
                       f"{_d(lim['hsa_contrib_limit_family'])} family "
                       f"(+{_d(HSA_CATCHUP_55['amount'])} if 55+)")
        combined = (f"¹ {_d(lim['ira_contrib_limit'])} is the *combined* ceiling across "
                    "both IRAs, not each.")
        sources = (
            f"**Sources, tax year {tax_year}.** Retirement plans and IRAs: "
            f"{escape_md(lim['retirement_source'])}, {escape_md(lim['retirement_source_date'])}. "
            f"HSAs: {escape_md(lim['hsa_source'])}, {escape_md(lim['hsa_source_date'])}. "
            f"The HSA catch-up: {escape_md(HSA_CATCHUP_55['source'])}, "
            f"{escape_md(HSA_CATCHUP_55['source_date'])}.")

    rows = [
        ("Roth IRA",
         "Highest-return equity — broad-market, growth-tilted",
         ira_contrib,
         roth_income,
         "Growth & withdrawals never taxed; contributions withdrawable anytime; "
         "no RMDs."),
        ("Traditional IRA",
         "Income-heavy / lower-return — bonds, REITs, hedged equity",
         ira_contrib,
         trad_income,
         "Withdrawn as ordinary income; RMDs from 73 (75 if born 1960+)."),
        ("401(k) / 403(b)",
         "Same as Traditional; capture the full employer match first",
         workplace_contrib,
         "No income limit",
         "Employer match beats any market return. Roth 401(k): after-tax in, "
         "tax-free growth out, no income limit — same ideal contents as a Roth "
         "IRA; pre-tax side holds bonds like a Traditional IRA."),
        ("Taxable brokerage",
         "Tax-efficient broad equity, munis, anything needed before 59½",
         "No limit",
         "No limit",
         "Low turnover + qualified dividends keep drag low; no early-withdrawal "
         "penalty; harvest losses; step-up at death."),
        ("HSA (needs HDHP)",
         "Long-horizon growth equity, if medical bills paid out of pocket",
         hsa_contrib,
         "No income limit; requires an HSA-eligible HDHP",
         "Triple tax-free; after 65 works like a Traditional IRA for non-medical spending."),
    ]
    header = (f"| Account | Ideal holdings | {tax_year} contribution limit | "
              f"{tax_year} income / eligibility limit | Why here / key note |\n"
              "|---|---|---|---|---|\n")
    notes = (
        f"{combined}\n\n"
        "**Why growth, not drag, picks the Roth.** Value scales with tax-free growth, "
        "not drag avoided — equities (highest return) go here; bonds (low return, "
        "tax-inefficient) cost nothing extra in the Traditional IRA regardless. The "
        "40-year horizon is beside the point: location only answers where the bonds "
        "you hold go, not whether to hold them — that is a whole-portfolio risk "
        "decision (the SAA's fixed-income target), not a location one.\n\n"
        "² Pre-tax 401(k), Roth 401(k), and Roth IRA can coexist — the 401(k) limit "
        "is shared across pre-tax + Roth; the Roth IRA limit is separate.\n\n"
        f"{sources}")
    return {"title": f"Where each account type ideally sits — tax year {tax_year}",
            "table": header + "\n".join("| " + " | ".join(r) + " |" for r in rows),
            "notes": notes}


def resolve_caption(
    group: dict, positions_df: pd.DataFrame, accounts_df: pd.DataFrame, register: pd.DataFrame,
) -> str | None:
    """Render a group's population caption (escaped for markdown), or None if the
    group has none. Uses {population_count}/{population_value} (population holdings),
    {row_count} (register rows shown in the expander), and {shown_value} (the value
    of those shown rows — equals the expander's Value total row, so the caption's
    second figure matches the table rather than the population figure)."""
    tmpl = group.get("caption")
    if not tmpl:
        return None
    pop = _pop_holdings(group, positions_df, accounts_df, register)
    reg = filter_register_for_group(register, group)
    row_count = len(reg)
    # {muni_caption}: the book-bound group's municipal funds, named from the book
    # (bind_groups_to_book). An unbound group resolves it to None, so it raises.
    muni = group.get("muni_symbols")
    muni_caption = (None if muni is None else
                    _MUNI_CAPTION[len(muni) if len(muni) < 2 else "many"]
                    .format(muni_symbols=and_list(muni) if muni else ""))
    resolved = {
        "population_count": str(len(pop)) if not pop.empty else None,
        "population_value": _fmt_dollars(pop["current_value"].sum()) if not pop.empty else None,
        "row_count": str(row_count),
        "shown_value": _fmt_dollars(reg["current_value"].sum()) if not reg.empty else None,
        "muni_caption": muni_caption,
    }
    out = escape_md(render_prose(tmpl, resolved))
    # Subject-verb agreement for the "{row_count} appear below" clause, fixed HERE so
    # no caption template carries a per-group singular/plural form: one row "appears",
    # more than one "appear".
    if row_count == 1:
        out = out.replace(" appear below", " appears below")
    return out


def validate_action_groups() -> None:
    """Config-load-time invariants — raise HERE (at import), never at render time:
      - a group whose population can differ from its register-row count
        (population='matched_symbols') MUST supply a caption."""
    for g in ACTION_GROUPS:
        if g.get("population") == "matched_symbols" and not g.get("caption"):
            raise ValueError(
                f"group {g['key']!r} uses population='matched_symbols' (its count may "
                "differ from its register-row count) but supplies no caption."
            )
        # A group the book names (#706) types no tickers: a typed list beside
        # book_sleeves would be a second copy that the book and the list could split.
        if g.get("book_sleeves") and g.get("symbols") is not None:
            raise ValueError(
                f"group {g['key']!r} reads its symbols from the book (book_sleeves) "
                "but also types a symbols list.")
        rec = g.get("decision")
        if rec is not None:
            from datetime import date as _date
            _date.fromisoformat(rec["recorded"])   # raises on a malformed date
            if not rec.get("commit"):
                raise ValueError(f"group {g['key']!r} records a decision with no commit.")


validate_action_groups()   # enforce config invariants at import time
