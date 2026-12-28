"""Seed the securities table with Phase 2 ETF holdings and benchmarks."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import get_connection, initialize_db

# Expense ratios are hardcoded WITH provenance: no price/data source the app
# already fetches carries them (the chart price API returns no fee field; the
# free fund-fee endpoints require a per-request auth handshake the app does not
# perform), and ETF ERs change ~annually — a daily fetch for an annual value is
# the wrong trade. So each ER records its issuer source and the date it was
# verified, INLINE next to the value. Re-verify against the issuer fund page and
# bump er_as_of when an issuer changes a fee. (See CHANGELOG 2026-07-23.)
_ER_AS_OF = "2026-07-23"

HOLDINGS = [
    {
        "ticker": "VOO",
        "name": "Vanguard S&P 500 ETF",
        "asset_class": "US Large Core",
        "security_type": "ETF",
        "expense_ratio": 0.0003,
        "er_source": 'Vanguard fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "VOO delivers S&P 500 exposure at {{er:VOO}} and is highly tax-efficient. The benchmark "
            "is SPY, used for attribution because it's the institutional "
            "standard. SPY's unit investment trust structure, however, prevents internal dividend "
            "reinvestment, creating a small cash drag that adds up over "
            "decades. Vanguard's ETF share class structure historically produces fewer capital gains "
            "distributions. The difference between VOO and SPY compounds quietly; at a 30-year "
            "horizon I'm not willing to pay SPY's {{er:SPY}} for intraday liquidity I don't need.\n"
            "\n"
            # The relief: Federal Register, May 14, 2026, 91 FR 27475 (SEC Release 34-105427), read
            # December 24, 2026. The text said none had been granted.
            "**Would revisit if** a competing S&P 500 fund proved materially cheaper or more "
            "tax-efficient. Vanguard's edge was offering an ETF as a share class of a larger fund. "
            "Its patent on that structure expired in 2023, and since late 2025 the SEC has granted "
            "other fund companies the same relief: about 100 had asked for it by March 17, 2026 "
            "(Federal Register, May 14, 2026, 91 FR 27475). The structure is no longer Vanguard's "
            "alone."
        ),
    },
    {
        "ticker": "SPHQ",
        "name": "Invesco S&P 500 Quality ETF",
        "asset_class": "US Large Quality",
        "security_type": "ETF",
        "expense_ratio": 0.0015,
        "er_source": 'Invesco fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "SPHQ over QUAL was a deliberate methodology choice rooted in accounting quality. QUAL "
            "screens on ROE, earnings variability, and debt-to-equity. SPHQ adds an accruals ratio "
            "screen, which filters out companies with aggressive accounting: high accruals relative "
            "to assets predict earnings reversals, as documented in Sloan (1996) and widely "
            "replicated since. CFA training reinforced this: accruals manipulation is real and "
            "persistent, and a quality screen that ignores it is incomplete. The tradeoff is smaller "
            # Net assets from each fund's Form N-PORT filed with the SEC, period July 31, 2026, read
            # 2026-09-28 (#456): SPHQ (Invesco Exchange-Traded Fund Trust) $19,446,477,532.34,
            # accession 0001209466-26-001344; QUAL (iShares Trust) $46,531,547,421.38, accession
            # 0001004726-26-008857. The text typed "$6B vs QUAL's $40B" before.
            "net assets ($19.4B against QUAL's $46.5B on July 31, 2026, from each fund's N-PORT "
            "filing with the SEC), acceptable given SPHQ isn't at closure-risk scale. "
            "Benchmarking against QUAL sets up a natural attribution test over time: whether the "
            "accruals screen adds or costs value.\n"
            "\n"
            "**Would revisit if** SPHQ's accruals screen fails to demonstrate additive return versus "
            "QUAL over a full market cycle (5+ years), directly testing whether the Sloan (1996) "
            "accounting quality premium persists in a live portfolio."
        ),
    },
    {
        "ticker": "VTV",
        "name": "Vanguard Value ETF",
        "asset_class": "US Large Value",
        "security_type": "ETF",
        "expense_ratio": 0.0004,
        "er_source": 'Vanguard fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            # The two indexes' methods as their own documents give them (#427, decided by
            # the owner on October 15, 2026). It listed P/CF among CRSP's value ratios,
            # which has none, and called Russell's method "the P/B-heavy single metric".
            "VTV captures the value factor through a multi-factor model. The index it tracks, "
            "CRSP US Large Cap Value (renamed Morningstar US Large Cap Value in July 2026), scores "
            "value on five ratios: book-to-price, future and historical earnings-to-price, "
            "dividend-to-price and sales-to-price (Morningstar Market Indexes Methodology Guide, "
            "July 2026). IWD, the benchmark, tracks the Russell 1000 Value, whose style score uses "
            "one value variable, book-to-price, beside two growth variables (Russell US Equity "
            "Indexes Construction and Methodology, v7.2, August 2026, section 8.2.1). "
            # "Multi-metric is academically superior: relying solely on P/B overweights
            # asset-heavy industries ..." followed, citing nothing (#608).
            "VTV also costs {{er:VTV}} vs IWD's {{er:IWD}}. The holding differs"
            " from the benchmark by design.\n"
            "\n"
            "**Would revisit if** the multi-metric value definition stopped distinguishing itself "
            "from single-metric value over a full cycle, or if profitability-integrated construction "
            "proved materially better. In that case this sleeve moves to AVLV, the domestic half "
            "of the same asymmetry AVIV's rationale names."
        ),
    },
    {
        "ticker": "AVUV",
        "name": "Avantis US Small Cap Value ETF",
        "asset_class": "US Small Cap",
        "security_type": "ETF",
        "expense_ratio": 0.0025,
        "er_source": 'Avantis fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "AVUV is the US book's small-cap value pick. Avantis, founded by former "
            "DFA researchers, targets the size, value, and profitability factors simultaneously. "
            "Empirically, the size premium is concentrated almost entirely in profitable small-value "
            "firms; unprofitable small-caps drag index returns and explain why naive small-cap "
            "exposure has looked weak for 15 years. The {{er:AVUV}} ER is a real cost, but it buys factor "
            "exposure rather than index replication. Current large-cap valuations structurally "
            "improve the relative opportunity in cheap, profitable small companies. Attribution is "
            "tracked against IWM to test whether the factor tilt earns its fee over time.\n"
            "\n"
            "**Would revisit if** size + value + profitability factor returns underperform large-cap "
            "blend on a rolling 5-year basis, suggesting factor premium decay rather than temporary "
            "cyclical lag."
        ),
    },
    {
        "ticker": "VEA",
        "name": "Vanguard FTSE Developed Markets ETF",
        "asset_class": "International Core",
        "security_type": "ETF",
        "expense_ratio": 0.0003,
        "er_source": 'Vanguard fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "VEA delivers developed-ex-US exposure at {{er:VEA}} versus EFA's {{er:EFA}} for"
            " substantially the same asset class. VEA tracks FTSE Developed All Cap ex "
            "US, which includes Canada (MSCI EAFE excludes it), giving modestly broader coverage. The"
            " valuation thesis behind this sleeve's weight holds regardless of the Canada "
            "distinction; the fee difference is indefensible for passive exposure. Vanguard's "
            "structure also produces fewer capital gains distributions historically.\n"
            "\n"
            "**Would revisit if** a cheaper or more tax-efficient developed ex-US core appeared. At"
            " {{er:VEA}} against a cap-weighted benchmark there is little else to falsify. The position is a"
            " cost choice, not a view, and the only thing that unseats it is a better instrument for "
            "the same exposure."
        ),
    },
    # The three international tilt holdings (added Phase 39). Holding-level
    # rationales were authored after the fact; a fresh seed inserts them directly
    # from the fields below; the existing demo.db picked them up via
    # tools/migrate_demo_intl_rationales.py, and a personal book takes the seed's texts
    # from tools/sync_personal_prose.py (pages/8_Research.py guards on truthiness, so a
    # book without them simply omits the expander).
    {
        "ticker": "IDHQ",
        "name": "Invesco S&P International Developed Quality ETF",
        "asset_class": "International Quality",
        "security_type": "ETF",
        "expense_ratio": 0.0029,
        "er_source": 'Invesco fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "IDHQ tracks S&P's quality screen of developed ex-US large and mid caps. It shares SPHQ's"
            " issuer, index provider, and three fundamental measures: return on equity, accruals, and"
            " leverage. The symmetry is deliberate. The US quality sleeve and the international one "
            "are the same screen applied to different regions, so a divergence in their results "
            "reflects the regions rather than two vendors' definitions of quality.\n"
            "\n"
            "The benchmark is IQLT, iShares' MSCI quality index abroad, which reproduces the SPHQ-to-"
            "QUAL relationship exactly. Cost is a wash ({{er:IDHQ}} against IQLT's {{er:IQLT}}), so this is a "
            "methodology decision, the same one already made domestically.\n"
            "\n"
            # "S&P classifies South Korea as developed where MSCI does not" was here (#608):
            # the pages src/factors.py cites, FTSE's classification and French's country
            # table, say nothing of either S&P's or MSCI's.
            "The Factor Profile page sets out how IDHQ's universe treats South Korea against "
            "the factors'.\n"
            "\n"
            "**Would revisit if** S&P's quality screen diverged materially from MSCI's over a full"
            " cycle, which would mean the two are measuring different things and the SPHQ-IDHQ "
            "symmetry is cosmetic."
        ),
    },
    {
        "ticker": "AVIV",
        "name": "Avantis International Large Cap Value ETF",
        "asset_class": "International Large Value",
        "security_type": "ETF",
        "expense_ratio": 0.0025,
        "er_source": 'Avantis fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "Value abroad, from the same shop that runs the US small-value sleeve. Avantis integrates"
            " profitability into its value screen rather than sorting on price alone: the same "
            "construction as AVUV, applied to international large caps.\n"
            "\n"
            "This leaves an asymmetry: VTV, the US large-value holding, tracks a plain cap-weighted "
            "value index and does not integrate profitability. The international sleeve therefore "
            "holds the more deliberate instrument. If that asymmetry matters, the resolution is AVLV "
            "in the US rather than EFV abroad, because the domestic sleeve is the less considered "
            "one.\n"
            "\n"
            "The benchmark is EFV, MSCI's EAFE value index. Holding and benchmark come from different"
            " index families, exactly as VTV and IWD do, so selection effect measures implementation "
            "rather than the value premium itself. At {{er:AVIV}} against EFV's {{er:EFV}}, the profitability "
            "integration costs nothing relative to the passive alternative.\n"
            "\n"
            "**Would revisit if** the profitability integration proved to be doing the work rather "
            "than the value screen. In that case the US sleeve moves to AVLV, and this one stays in "
            "AVIV rather than moving to EFV."
        ),
    },
    {
        "ticker": "AVDV",
        "name": "Avantis International Small Cap Value ETF",
        "asset_class": "International Small Value",
        "security_type": "ETF",
        "expense_ratio": 0.0036,
        "er_source": 'Avantis fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "AVDV is the small-value interaction abroad, held for the reason AVUV is held at home. "
            "The size premium concentrates almost entirely in profitable small-value firms, and "
            "unprofitable small caps are what made naive small-cap exposure look weak for fifteen "
            "years.\n"
            "\n"
            "The benchmark comparison here is weaker than the other two, deliberately. SCZ, iShares' "
            "EAFE small-cap index, is small blend rather than small value; it is the benchmark "
            "because no passive international small-value index fund exists at acceptable cost. So "
            "the benchmark captures the size dimension and not the value tilt, and selection effect "
            "for this sleeve carries the value premium itself rather than measuring implementation. "
            "This is the same compromise the US sleeve already makes against IWM, with the same "
            "consequence: the factor exhibit, not attribution, shows whether the tilt is being paid.\n"
            "\n"
            "At {{er:AVDV}} it is among the portfolio's costliest positions and its highest-conviction ones;"
            # The filing the Factor Profile page reads, by its date (#427): it said "verified
            # at the position level" and named no filing.
            " the fee buys factor exposure rather than index replication. As of the Avantis "
            "N-PORT holdings disclosure for the period ending {{nport}}, the filing the Factor "
            "Profile page reads, AVDV held no South Korea position, so the universe mismatch "
            "that inflates the developed-core residual does not apply to it.\n"
            "\n"
            "**Would revisit if** the small-value interaction proved materially weaker in "
            "developed ex-US than domestically, or if a passive international small-value fund "
            "appeared at materially lower cost."
        ),
    },
    {
        "ticker": "IEMG",
        "name": "iShares Core MSCI Emerging Markets ETF",
        "asset_class": "Emerging Markets",
        "security_type": "ETF",
        "expense_ratio": 0.0009,
        "er_source": 'iShares fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            # "identical exposure" on "the same index" was wrong: IEMG tracks MSCI EM IMI,
            # which adds small caps (2026-09-25 audit, item 8;
            # tools/migrate_research_prose_item8.py carries it into demo.db).
            "IEMG is the holding because EEM costs {{er:EEM}} against IEMG's {{er:IEMG}}, the largest"
            " fee gap in the portfolio. The two are not the same exposure: IEMG "
            "tracks MSCI Emerging Markets IMI, which adds small caps to the large and mid caps of "
            "EEM's MSCI Emerging Markets index. China inclusion was deliberate. The SAA rationale "
            # "~10x P/E" dropped (#456), as thesis 18 dropped it (#457): MSCI China's P/E was
            # 13.96 (forward 10.76) against MSCI ACWI's 21.85, August 31, 2026, per MSCI's
            # index fact sheets. The discount is the point; the multiple is not needed.
            "flags governance risk as a watch item but not yet a reason to exit: China trades at a"
            " valuation discount to global equities, and the EM valuation thesis meaningfully includes Chinese equities. Excluding "
            "China via EMXC would be a larger active bet than appropriate at current prices.\n"
            "\n"
            "**Would revisit if** ADR delisting risk materializes legislatively or if another sector-"
            "level government intervention occurs."
        ),
    },
    {
        "ticker": "VGIT",
        "name": "Vanguard Intermediate-Term Treasury ETF",
        "asset_class": "Core Fixed Income",
        "security_type": "ETF",
        "expense_ratio": 0.0004,
        "er_source": 'Vanguard fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "VGIT delivers intermediate-term US Treasury exposure at {{er:VGIT}} versus IEF's "
            "{{er:IEF}}. Duration is modestly shorter ({{dur:VGIT}} vs IEF's {{dur:IEF}}), "
            "appropriate for a {{w:Core Fixed Income}} sleeve inside a {{w:Equity}} growth "
            "portfolio. The shorter duration means VGIT underperforms "
            "longer-dated Treasuries in a flight-to-quality rally but limits drawdown in a "
            "rate-selloff. "
            # #283. Was "a real after-tax advantage in a high-income-tax jurisdiction
            # like DC". Two errors pointing OPPOSITE ways: the exemption claim was
            # correct and the register contradicted it until #278, while the
            # jurisdiction was wrong and rendered to a reader as-is. A reader spotting
            # "DC" would have discarded the half that was right.
            #
            # #710: the sentence names no state. It says what its source says, and
            # only that: Treasury interest is exempt from state and local income tax
            # under federal law, 31 U.S.C. § 3124(a), read on November 17, 2026, in the
            # U.S. Code's 2024 edition. The comparison with corporate bond funds the
            # sentence used to make is not in that source, so it went.
            # The committed books carry it, and tools/sync_personal_prose.py gives it to a
            # personal book that already holds the row, because this seed is insert-only.
            #
            # NO RATE STATED. The rate is the residence's (load_tax_residence); putting
            # it here mints a second copy of a config value, which is the mechanism
            # #228 and #284 are both about.
            "Treasury interest is exempt from state and local income tax under federal law "
            "(31 U.S.C. § 3124(a); U.S. Code, 2024 edition, read November 17, 2026). Cost "
            "minimization is the dominant selection "
            "criterion for a sleeve that exists for drawdown buffering and rebalancing optionality, "
            "not return.\n"
            "\n"
            "**Would revisit if** nominal Treasuries stopped hedging equity drawdowns across "
            "successive inflationary episodes. 2022 was one such failure; this sleeve's case rests on"
            " it being the exception rather than the regime.\n"
            "\n"
            "**Would also revisit if** real yields rose enough to make longer duration compensated "
            "for its additional volatility."
        ),
    },
    {
        "ticker": "SCHP",
        "name": "Schwab US TIPS ETF",
        "asset_class": "TIPS",
        "security_type": "ETF",
        "expense_ratio": 0.0003,
        "er_source": 'Schwab fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            # Not "identical exposure": the two track different index families, per the
            # funds' own pages and filings, read 2026-09-27 (#406 item 11). TIP's 0.18% is the
            # expense ratio iShares' fund page gives "as stated in the prospectus", read
            # 2026-09-27 (#436); the rationale typed 0.19% before.
            "SCHP delivers broad TIPS exposure at {{er:SCHP}} versus TIP's {{er:TIP}}. The two track different "
            "indexes: SCHP the Bloomberg US Treasury Inflation-Linked Bond Index (Series-L), TIP the "
            "ICE US Treasury Inflation Linked Bond Index. The "
            "choice of broad TIPS over short-term alternatives (VTIP, STIP) reflects the long-horizon "
            "inflation thesis: the risk being hedged is not near-term inflation volatility but a "
            "decade of sustained real return erosion. Short-term TIPS protect against current inflation but "
            "have less sensitivity to unexpected long-run inflation regimes. Broad TIPS held for decades are "
            "the more appropriate vehicle. SCHP at {{er:SCHP}} makes this hedge essentially free to carry.\n\n"
            "**Would revisit if** 5-year TIPS breakeven inflation falls persistently below 1.5%, indicating "
            "a deflationary regime shift that reduces the case for holding real return protection."
        ),
    },
    {
        "ticker": "VNQ",
        "name": "Vanguard Real Estate ETF",
        "asset_class": "Real Assets",
        "security_type": "ETF",
        "expense_ratio": 0.0012,
        "er_source": 'Vanguard fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            # "$35B AUM" dropped (#456), as thesis 22 dropped it (#457): Vanguard gives $38.1B
            # for the ETF share class and $70.8B for the fund, August 31, 2026. The point, the
            # standard REIT vehicle, stands without it.
            "VNQ is the standard for US REIT exposure: a {{er:VNQ}} ER and broad diversification across "
            "property types. Primary risk accepted knowingly: REIT distributions are predominantly "
            "non-qualified income taxed at ordinary rates. In a perfect construction this sleeve would sit "
            "in a tax-advantaged account; working with a taxable account only, the drag is accepted with "
            "eyes open. The real assets diversification benefit justifies carrying the tax friction.\n\n"
            "**Would revisit if** tax-advantaged space becomes available."
        ),
    },
    {
        "ticker": "PDBC",
        "name": "Invesco Optimum Yield Diversified Commodity Strategy No K-1 ETF",
        "asset_class": "Real Assets",
        "security_type": "ETF",
        "expense_ratio": 0.0059,
        "er_source": 'Invesco fund page', "er_as_of": _ER_AS_OF,
        "holding_rationale": (
            "Among the few broad commodity ETFs that avoid a K-1 (COMT, BCI), PDBC is the one I hold "
            "for its liquidity and track record. Nearly all commodity futures funds are organized as "
            "partnerships and issue K-1s annually, which complicate filing, often arrive late, and "
            "can trigger estimated tax requirements. "
            # From PDBC's prospectus, not "a C-corporation"; the benchmark is DBC, not DJP
            # (2026-09-25 audit, item 8).
            "PDBC is a regulated investment company that "
            "holds its futures through a wholly-owned Cayman Islands subsidiary, so it reports on "
            "Form 1099 instead. It is benchmarked to the DBIQ Optimum Yield Diversified Commodity "
            "Index, the index DBC (the benchmark) tracks as a commodity pool that issues a K-1, and "
            "it costs {{er:PDBC}} against DBC's {{er:DBC}}. DBC is used for attribution only, never as a "
            "holding.\n"
            "\n"
            "**Would revisit if** a broad no-K-1 commodity fund appeared at materially lower cost or with"
            " better liquidity."
        ),
    },
]

# VNQ is already inserted as a holding; skip it in the benchmarks list
BENCHMARKS = [
    {"ticker": "SPY",  "name": "SPDR S&P 500 ETF Trust",                           "asset_class": "US Large Core",
     "expense_ratio": 0.000945, "er_source": "SSGA SPY fund page",  "er_as_of": _ER_AS_OF},
    {"ticker": "QUAL", "name": "iShares MSCI USA Quality Factor ETF",               "asset_class": "US Large Quality",
     "expense_ratio": 0.0015,   "er_source": "iShares QUAL fund page", "er_as_of": _ER_AS_OF},
    {"ticker": "IWD",  "name": "iShares Russell 1000 Value ETF",                    "asset_class": "US Large Value",
     "expense_ratio": 0.0019,   "er_source": "iShares IWD fund page",  "er_as_of": _ER_AS_OF},
    {"ticker": "IWM",  "name": "iShares Russell 2000 ETF",                          "asset_class": "US Small Cap",
     "expense_ratio": 0.0019,   "er_source": "iShares IWM fund page",  "er_as_of": _ER_AS_OF},
    {"ticker": "EFA",  "name": "iShares MSCI EAFE ETF",                             "asset_class": "International Core",
     "expense_ratio": 0.0032,   "er_source": "iShares EFA fund page (net ER)", "er_as_of": _ER_AS_OF},
    {"ticker": "IQLT", "name": "iShares MSCI Intl Quality Factor ETF",              "asset_class": "International Quality",
     "expense_ratio": 0.003, "er_source": "iShares IQLT fund page", "er_as_of": _ER_AS_OF},
    {"ticker": "EFV",  "name": "iShares MSCI EAFE Value ETF",                       "asset_class": "International Large Value",
     "expense_ratio": 0.0033, "er_source": "iShares EFV fund page", "er_as_of": _ER_AS_OF},
    {"ticker": "SCZ",  "name": "iShares MSCI EAFE Small-Cap ETF",                   "asset_class": "International Small Value",
     "expense_ratio": 0.004, "er_source": "iShares SCZ fund page", "er_as_of": _ER_AS_OF},
    {"ticker": "EEM",  "name": "iShares MSCI Emerging Markets ETF",                 "asset_class": "Emerging Markets",
     "expense_ratio": 0.007,    "er_source": "iShares EEM fund page (net ER)", "er_as_of": _ER_AS_OF},
    {"ticker": "IEF",  "name": "iShares 7-10 Year Treasury Bond ETF",               "asset_class": "Core Fixed Income",
     "expense_ratio": 0.0015,   "er_source": "iShares IEF fund page",  "er_as_of": _ER_AS_OF},
    # 0.18% "as stated in the prospectus" on iShares' fund page, read 2026-09-27 (#436);
    # 0.19% before.
    {"ticker": "TIP",  "name": "iShares TIPS Bond ETF",                             "asset_class": "TIPS",
     "expense_ratio": 0.0018,   "er_source": "iShares TIP fund page",  "er_as_of": "2026-09-27"},
    # DJP (iPath Bloomberg Commodity ETN) delisted May 2020; the Real Assets
    # benchmark is DBC (see src/benchmarks.py). Source + reseed now agree on DBC.
    {"ticker": "DBC",  "name": "Invesco DB Commodity Index Tracking Fund",          "asset_class": "Real Assets",
     "expense_ratio": 0.0085,   "er_source": "Invesco DBC fund page (0.85% mgmt fee; total incl. futures brokerage ~0.87-0.89%)", "er_as_of": _ER_AS_OF},
    {"ticker": "BIL",  "name": "SPDR Bloomberg 1-3 Month T-Bill ETF",               "asset_class": "Cash / SPAXX",
     "expense_ratio": 0.001356, "er_source": "SSGA BIL fund page",     "er_as_of": _ER_AS_OF},
]


def seed():
    initialize_db()
    with get_connection() as conn:
        # Migrate: add holding_rationale column if not present
        cols = {row[1] for row in conn.execute("PRAGMA table_info(securities)").fetchall()}
        if "holding_rationale" not in cols:
            conn.execute("ALTER TABLE securities ADD COLUMN holding_rationale TEXT")

        # Build asset class name → id map
        ac_map = {
            r["name"]: r["asset_class_id"]
            for r in conn.execute("SELECT asset_class_id, name FROM asset_classes").fetchall()
        }

        holdings_seeded = 0
        for h in HOLDINGS:
            ac_id = ac_map.get(h["asset_class"])
            if ac_id is None:
                print(f"  WARNING: asset class '{h['asset_class']}' not found — skipping {h['ticker']}")
                continue
            existing = conn.execute(
                "SELECT ticker FROM securities WHERE ticker = ?", (h["ticker"],)
            ).fetchone()
            if existing is None:
                conn.execute(
                    """INSERT INTO securities
                       (ticker, name, asset_class_id, security_type, expense_ratio, holding_rationale)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (h["ticker"], h["name"], ac_id, h["security_type"],
                     h["expense_ratio"], h["holding_rationale"]),
                )
                holdings_seeded += 1

        benchmarks_seeded = 0
        for b in BENCHMARKS:
            ac_id = ac_map.get(b["asset_class"])
            if ac_id is None:
                print(f"  WARNING: asset class '{b['asset_class']}' not found — skipping {b['ticker']}")
                continue
            existing = conn.execute(
                "SELECT ticker FROM securities WHERE ticker = ?", (b["ticker"],)
            ).fetchone()
            if existing is None:
                conn.execute(
                    """INSERT INTO securities
                       (ticker, name, asset_class_id, security_type, expense_ratio)
                       VALUES (?, ?, ?, ?, ?)""",
                    (b["ticker"], b["name"], ac_id, "benchmark", b.get("expense_ratio")),
                )
                benchmarks_seeded += 1

        if holdings_seeded == 0 and benchmarks_seeded == 0:
            print("Securities already seeded, skipping.")
        else:
            print(f"Seeded {holdings_seeded} holdings, {benchmarks_seeded} benchmarks.")


if __name__ == "__main__":
    seed()
