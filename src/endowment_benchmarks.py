"""
Endowment allocations for the SAA comparison panel, from each university's audited
financial statements.

The two rows were typed percentages headed "FY2024 Annual Report". Neither endowment
prints one with an allocation table, and the figures match nothing either published: Yale's
row had 35% in private equity and venture capital where its statements have 45%, and 25%
in real assets where they have 11%; Princeton's had 32% and 25% in private and public
equity where its statements have 42% and 18% (December 2026). Each row is now the
statements' dollar figures at June 30, 2024, and its percentages are computed from them.

Grouping into comparable categories is the author's: each institution uses its own names.
"""
from __future__ import annotations

from typing import NamedTuple

# ── Allocation categories (display order) ─────────────────────────────────────
CATEGORIES = [
    "Public Equity",
    "Private Equity / VC",
    "Absolute Return / HF",
    "Real Assets",
    "Fixed Income",
    "Cash and Other",
]


class Statement(NamedTuple):
    """One institution's investments at fair value, as its audited statements list them."""
    label: str
    source: str                                   # document, note and page
    lines: "dict[str, tuple[tuple[str, float], ...]]"   # category -> (line as printed, $)

    def weights(self) -> dict[str, float]:
        """Percent of the listed investments in each category."""
        total = sum(v for lines in self.lines.values() for _, v in lines)
        return {c: 100 * sum(v for _, v in self.lines.get(c, ())) / total for c in CATEGORIES}


# In thousands of dollars. The note prints assets held at quoted or modelled prices and
# assets held at net asset value (NAV) in two tables; a class in both is summed.
YALE = Statement(
    label="Yale (June 2024)",
    source="Yale University Financial Report 2023–2024, note 2 (Investments), pages 35–36",
    lines={
        "Public Equity": (("Common stock", 1_388_283), ("Developed equities", 1_597_481),
                          ("Developed equities, at NAV", 5_499_213),
                          ("Emerging equities, at NAV", 1_266_060)),
        "Private Equity / VC": (("Venture capital", 128_154),
                                ("Leveraged buyouts, at NAV", 10_685_258),
                                ("Venture capital, at NAV", 10_102_369)),
        "Absolute Return / HF": (("Marketable alternatives, at NAV", 6_141_123),),
        "Real Assets": (("Real assets", 375_952), ("Real assets, at NAV", 4_551_622)),
        "Fixed Income": (("Fixed income", 1_970_296),),
        "Cash and Other": (("Cash and short-term investments", 1_280_880),
                           ("Other investments", 1_130_801)),
    },
)
YALE_TOTAL = 46_117_492          # "Total investments", as the note prints it

# In millions of dollars.
PRINCETON = Statement(
    label="Princeton (June 2024)",
    source="Princeton University Consolidated Financial Statements, June 30, 2024 and 2023, "
           "note 3 (Investments), page 11",
    lines={
        "Public Equity": (("Developed markets", 3_468.2), ("Emerging markets", 2_607.4)),
        "Private Equity / VC": (("Private equity", 14_042.7),),
        "Absolute Return / HF": (("Independent return", 8_709.1),),
        "Real Assets": (("Real assets", 3_568.2),),
        "Fixed Income": (("Fixed income", 66.9),),
        "Cash and Other": (("Cash and other", 1_259.6),),
    },
)
PRINCETON_TOTAL = 33_722.1       # "Gross managed investments", as the note prints it

READ_ON = "December 24, 2026"

# ── This portfolio: the SAA's targets, read from the book ─────────────────────
# The row used to be a typed-in "Phase 1 locked" allocation, 78 / 10 / 10 / 2 cash,
# under the label "This Portfolio (SAA)". The SAA it sat beside targets 80 / 10 / 10
# with no cash (Equity 79.6, Income 10.2, Real Assets 10.2, Cash 0), so the chart
# plotted neither the targets nor the holdings. It now reads the targets.
PARENT_TO_CATEGORY = {
    "Equity":      "Public Equity",
    "Income":      "Fixed Income",
    "Real Assets": "Real Assets",
    "Cash":        "Cash and Other",
}

PORTFOLIO_LABEL = "This Portfolio (SAA targets)"
ENDOWMENTS = {s.label: s.weights() for s in (YALE, PRINCETON)}


def this_portfolio_targets() -> dict[str, float]:
    """The SAA's top-level target weights, in percent, on the endowment categories.

    Raises on a parent with a positive target and no category: a silent drop would
    plot an allocation that does not sum to the SAA.
    """
    from src.db import get_connection

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT name, target_weight FROM asset_classes WHERE parent_id IS NULL"
        ).fetchall()
    out = {c: 0.0 for c in CATEGORIES}
    for r in rows:
        w = float(r["target_weight"] or 0.0) * 100
        if w == 0:
            continue
        cat = PARENT_TO_CATEGORY.get(r["name"])
        if cat is None:
            raise ValueError(
                f"SAA parent {r['name']!r} carries a {w:.1f}% target but maps to no "
                f"endowment category. Add it to PARENT_TO_CATEGORY."
            )
        out[cat] += w
    return out


def entities() -> dict[str, dict[str, float]]:
    """The endowments, then this portfolio's SAA targets, in display order."""
    return {**ENDOWMENTS, PORTFOLIO_LABEL: this_portfolio_targets()}


# What an endowment holds and a brokerage account cannot: the share the panel states.
ALTERNATIVES = ("Private Equity / VC", "Absolute Return / HF", "Real Assets")


def alternatives_share(s: Statement) -> float:
    """Percent of an endowment in private equity, hedge funds and real assets."""
    w = s.weights()
    return sum(w[c] for c in ALTERNATIVES)


def source_line() -> str:
    """Where the endowment rows come from, for the panel's caption."""
    return (f"Sources: {YALE.source}; {PRINCETON.source}; read {READ_ON}. Percentages are of "
            "all the investments each note lists. The grouping is the author's: each university "
            "names its asset classes its own way.")
