"""Investment Analytics Tracker — entry point and router."""
import html
import logging
import pathlib
from datetime import date

import streamlit as st

st.set_page_config(
    page_title="Investment Analytics Tracker",
    page_icon="📈",
    layout="wide",
)

from src.asof import as_of_banner, format_long_date
from src.config import IS_DEMO
from src.db import initialize_db
from src.ui_helpers import (
    mark_routed, render_footer, render_sidebar_footer, set_home_page, show_page_failure,
)

# Defined for BOTH branches: the render guard below reads it, and relying on `not
# IS_DEMO` short-circuiting before an undefined name is a NameError waiting for anyone
# who reorders that condition.
_unmapped_notice = None

if IS_DEMO:
    # Before anything reads or writes: everything the demo writes while it runs
    # (fetched prices and dividends, FRED series, quarter locks) goes to a separate
    # runtime cache, and demo.db is opened read-only. It used to take all four, and
    # 127 FRED rows from past runs were committed that way (#368).
    from src.db import after_reseed, use_runtime_cache
    # A new demo.db is served from this load on (#480): the cache re-seeds from it, and
    # the figures the pages cached from the book before go with the old seed.
    after_reseed(st.cache_data.clear)
    use_runtime_cache()
    initialize_db()          # demo.db is committed/prebuilt — just ensure base schema
    # The daily price refresh, BEFORE the landing page reads its date (#368 item 3):
    # settled closes and dividends past the snapshot, into the runtime cache. It runs
    # when due (the next close after a success, a timer after a failure or after a
    # success that lacks only the latest close due) and returns at once otherwise; the
    # banner reports what it served and whether it failed.
    from src.demo_refresh import refresh_if_due
    with st.spinner("Fetching the latest settled prices…"):
        refresh_if_due()
    # The Macro page's FRED series, fetched into today's cache on a background thread
    # once per process, so a first visit to Macro does not wait for them (audit item
    # 15f). The landing page does not wait either: the thread starts and returns.
    from src.macro import warm_cache_in_background
    warm_cache_in_background()
else:
    from src.bootstrap import bootstrap_personal_db, unmapped_holdings_notice
    # The result is USED, not discarded: bootstrap reconciles the newest holdings CSV
    # against `securities` and reports symbols the location register would silently
    # drop. Before this, the call was bare and anything it learned died here.
    _boot = bootstrap_personal_db()  # base schema + all migrations + all seeds
    _unmapped_notice = unmapped_holdings_notice(_boot["unmapped_holdings"])


def _inject_global_styles():
    """Inject one site-wide stylesheet, ONCE, at the router (runs before every page via
    app.py's top-to-bottom rerun).

    The first block is the page frame. Every page drew its own by putting its content in
    the middle of three columns, inside Streamlit's wide padding: on a laptop the header
    and the demo banner ran 110px past the content on each side, and the content had a
    little over half the window. One centered column holds all three now, and running text
    stops at a readable measure inside it while charts and tables take the whole width.

    The second block is the phone. Selectors are STABLE (data-testid attributes,
    .block-container, and the landing .endow-* classes) — never st-emotion-cache-*
    hashes, which change every Streamlit release.
    """
    st.markdown(
        """
        <style>
        /* 68rem on a laptop. A big monitor gives it 92% of the main area, up to 132rem:
           at 100rem a 3,408px window left 40% of the page empty */
        [data-testid="stMain"] .block-container {
            max-width: min(132rem, max(68rem, 92%));
            margin: 0 auto;
            padding: 3.75rem 2.5rem 4rem;
        }
        /* a page of wide tables asks for more (ui_helpers.wide_page) */
        [data-testid="stMain"] .block-container:has(.st-key-endow-wide-page) {
            max-width: min(132rem, max(90rem, 92%));
        }
        /* and the type grows with it, about 16px at 2,200px to 22px at 3,408px and 24px
           from about 3,830px. The open sidebar grows by the same factor, or "Policy
           Backtest (hypothetical)" is cut off */
        @media (min-width: 2200px) {
            html { font-size: clamp(16px, 5.9px + 0.472vw, 24px) !important; }
            [data-testid="stSidebar"][aria-expanded="true"] { min-width: 18.75rem; }
        }
        /* Sections two to a row. A page puts each section that sits beside another in a
           panel of its own (endow-panel-*), and the panels of a row in a grid (endow-grid-*).
           The odd panel out, a grid's only one or its last of three or five, takes both
           columns, so no row is left half empty. The two panels of a row are as tall as
           each other and end in a divider at the same height, and a panel with both
           columns keeps its text to a readable line. Expanders in a list sit two to a row
           (endow-list-*), each as tall as itself, and long text runs in two columns
           (endow-columns-*) */
        @media (min-width: 2200px) {
            [class*="st-key-endow-grid-"] {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                column-gap: 3.5rem;
                align-items: stretch;
            }
            [class*="st-key-endow-grid-"] > :last-child:nth-child(odd) { grid-column: 1 / -1; }
            [class*="st-key-endow-panel-"] > :last-child:has(hr) { margin-top: auto; }
            [class*="st-key-endow-grid-"] > :last-child:nth-child(odd) :is([data-testid="stMarkdown"], [data-testid="stCaptionContainer"]) p {
                max-width: 62rem;
            }
            [class*="st-key-endow-list-"] {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                column-gap: 3.5rem;
                align-items: start;
            }
            [class*="st-key-endow-columns-"] {
                display: block;
                columns: 2;
                column-gap: 3.5rem;
            }
            [class*="st-key-endow-columns-"] > * + * { margin-top: 1rem; }
            /* Policy Backtest's history two by two: growth beside the rolling returns, the
               drawdowns beside the calendar years. The page writes growth, drawdowns,
               rolling returns, calendar years, the order they keep below 2,200px */
            .st-key-endow-grid-backtest-history > :has(> .st-key-endow-panel-backtest-drawdowns),
            .st-key-endow-grid-backtest-history > :has(> .st-key-endow-panel-backtest-calendar) {
                order: 1;
            }
        }
        /* neither that mark nor a stylesheet's own element takes a line */
        [data-testid="stLayoutWrapper"]:has(> .st-key-endow-wide-page),
        [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > style:only-child) {
            display: none;
        }
        [data-testid="stMain"] [data-testid="stMarkdownContainer"] > :is(p, ul, ol) {
            max-width: 100ch;
        }
        [data-testid="stMain"] [data-testid="stAlert"] [data-testid="stMarkdownContainer"] > * {
            max-width: none;
        }
        [data-testid="stMain"] h1 { font-size: 2.25rem; }
        [data-testid="stMain"] hr { margin: 1.25rem 0; }
        /* captions carry much of what these pages say. Streamlit prints them at 60%, a
           contrast of 3.7 to 1 on white where small text needs 4.5; this is 6.7 */
        [data-testid="stCaptionContainer"] { opacity: 0.8; }
        /* a caption under a figure belongs to it */
        [data-testid="stElementContainer"]:has([data-testid="stMetric"])
            + [data-testid="stElementContainer"]:has([data-testid="stCaptionContainer"]) {
            margin-top: -0.75rem;
        }

        @media (max-width: 640px) {
            /* viewport breathing room — wide-layout padding eats a 390px screen */
            .block-container {
                padding-left: 1rem !important;
                padding-right: 1rem !important;
                padding-top: 3.5rem !important;
            }
            /* type scale — st.title h1 ~2.75rem is huge on a phone */
            h1 { font-size: 1.65rem !important; }
            h2 { font-size: 1.35rem !important; }
            h3 { font-size: 1.15rem !important; }
            h4 { font-size: 1.02rem !important; }
            /* a row of figures: two to a line, where each took a line of its own */
            [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [data-testid="stMetric"]):not(:has([data-testid="stPlotlyChart"], [data-testid="stDataFrame"])) > [data-testid="stColumn"] {
                min-width: calc(50% - 0.5rem) !important;
                flex: 1 1 calc(50% - 0.5rem) !important;
            }
            /* a table's toolbar shows on hover; a touch screen shows it always, on top of
               the text above the table */
            [data-testid="stElementToolbar"] { display: none !important; }
            [data-testid="stMetricValue"] { font-size: 1.4rem !important; }
            [data-testid="stMetricLabel"] { font-size: 0.8rem !important; }
            /* a long label takes a second line, where it was cut off */
            [data-testid="stMetricLabel"] :is(div, p) {
                white-space: normal !important;
                overflow: visible !important;
            }
            /* and so does a sector's name, the figure in Macro's best and worst sector */
            .st-key-endow-sector-extremes [data-testid="stMetricValue"] :is(div, p) {
                white-space: normal !important;
                overflow: visible !important;
            }
            /* dataframes: slightly denser so more columns fit before scroll */
            [data-testid="stDataFrame"] { font-size: 0.85rem; }
            /* Plotly modebar: hover-only on desktop, but persistently visible on
               touch viewports — hide on mobile (charts remain fully rendered;
               zoom/pan chrome is unusable on a phone anyway) */
            .modebar, .modebar-container { display: none !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _sleeve_phrase() -> str:
    """'12-sleeve' / '9-sleeve' from the book this process is pointed at.

    The landing page renders in both modes, so the count must come from the DB
    (like the sleeve maps) rather than hardcoding either taxonomy's number.
    Falls back to 'multi-sleeve' if the DB is unavailable — a degraded phrase
    beats a wrong number.
    """
    try:
        from src.sleeve_config import strategic_sleeve_weights
        n = len(strategic_sleeve_weights())
        return f"{n}-sleeve" if n else "multi-sleeve"
    except Exception:
        return "multi-sleeve"


# Every page but Home by the sidebar's groups: its script, its name, and what it shows.
_CARDS = {
    "Portfolio": [
        ("pages/1_SAA.py", "Strategic Asset Allocation",
         "{sleeves} SAA policy with target weights and tolerance bands; the bands set when "
         "rebalancing is warranted, and positions follow the targets."),
        ("pages/2_Performance.py", "Performance",
         "Time-weighted return{since} against the blended SAA benchmark: summary, cumulative "
         "return chart, and Brinson-Fachler attribution by period."),
        ("pages/6_Benchmark_Attribution.py", "Benchmark Attribution",
         "Portfolio excess return regressed on the blended benchmark and three style factors, "
         "with Newey-West HAC standard errors. Alpha is what is left."),
        ("pages/4_Factor_Profile.py", "Factor Profile",
         "Fama-French five-factor regressions for the equity sleeves, and a TERM/CREDIT "
         "decomposition for Fixed Income."),
        ("pages/7_Risk.py", "Risk",
         "The portfolio's volatility split by factor and by sleeve, and what five hypothetical "
         "market shocks would do to it."),
        ("pages/16_Policy_Backtest.py", "Policy Backtest",
         "Hypothetical: today's targets and bands applied to monthly returns since 2006, beside "
         "the S&P 500 and a 60/40 mix."),
    ],
    "Markets & Macro": [
        ("pages/3_Macro.py", "Macro",
         "Regime classification, with inflation, CAPE, ECY, the yield curve, credit spreads, "
         "labor, and growth read against their historical percentiles."),
        ("pages/9_Correlations.py", "Correlations",
         "How closely the sleeves have moved together, over the past six weeks to a year, and "
         "which pairs diversify."),
        ("pages/8_Research.py", "Research",
         "The fund chosen for each sleeve, its alternatives, and why: cost, index, and method."),
        ("pages/5_Asset_Evaluation.py", "Asset Evaluation",
         "A candidate-asset framework applied to Bitcoin: univariate statistics, "
         "regime-conditional correlation with the SAA sleeves, and mean-variance contribution."),
    ],
    "Operations": [
        ("pages/10_Trade_Log.py", "Trade Log",
         "Every trade, and the position thesis and investment view behind it."),
        ("pages/11_Capital_Deployment.py", "Capital Deployment",
         "How to split new cash across the sleeves, and which have drifted outside their bands."),
        ("pages/12_Tax_Lots.py", "Tax Lots",
         "Each lot's cost, gain, and holding period, with candidates for tax-loss harvesting."),
    ],
}
if not IS_DEMO:
    _CARDS["Household"] = [
        ("pages/13_Household_View.py", "Household View",
         "Every account together against the SAA, looking through the funds of funds."),
        ("pages/14_Asset_Location.py", "Asset Location",
         "Which holdings sit in the wrong kind of account, and what moving each would save."),
        ("pages/15_Liquidity.py", "Liquidity",
         "What to sell first if cash is needed, and what it would cost in tax."),
    ]


@st.cache_data(ttl=3600, show_spinner=False)
def _headline(today: str):
    from src.headline import since_inception
    return since_inception(today)


def _render_headline(tiles) -> None:
    """Fill the four tiles, or clear them when the figures cannot be computed: the landing
    page is the way in, and shows whatever happens to a price feed."""
    from src.asof import today_et
    try:
        h = _headline(today_et().isoformat())
    except Exception:
        logging.exception("the landing page's headline figures failed")
        h = None
    if h is None:
        tiles.empty()
        return

    annual = h.joins is not None
    first = date.fromisoformat(h.since)

    def bps(v: float) -> str:
        return f"{round(v * 10_000) + 0:+,d} bps"

    # Each label fits its column on a laptop, where a longer one was cut off.
    a_year = ", a year" if annual else ""
    with tiles.container():
        columns = st.columns(4)
        columns[0].metric(f"Annualized since {first.strftime('%B %Y')}" if annual else
                          f"Return since {format_long_date(first)}",
                          f"{h.total_return * 100:+.1f}%")
        columns[1].metric(f"vs. blended benchmark{a_year}", bps(h.vs_blended))
        columns[2].metric(f"vs. S&P 500{a_year}", bps(h.vs_sp500))
        columns[3].metric("Sleeves within band", f"{h.in_band} of {h.sleeves}")
        if annual:
            from src.simulated_history import POLICY_SET
            st.caption(
                f"The return of today's policy, simulated to {format_long_date(h.joins)}, and of "
                "the paper-trade portfolio after it: time-weighted, through "
                f"{format_long_date(h.through)}. The policy "
                f"took its present form in {POLICY_SET.strftime('%B %Y')}, so returns before "
                "that have the benefit of hindsight. Performance shows how each figure is built.")
        else:
            st.caption(("A simulated paper-trade portfolio" if IS_DEMO else
                        "The self-directed book")
                       + f", time-weighted, through {format_long_date(h.through)}. Performance "
                       "shows how each figure is built.")


def _landing_page_render():
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=EB+Garamond:wght@400;600&display=swap');

        .endow-title {
            font-family: 'EB Garamond', Georgia, 'Times New Roman', serif !important;
            font-weight: 600;
            font-size: 2.75rem !important;
            color: #1e3a5f !important;
            margin-bottom: 0.5rem;
            line-height: 1.15;
        }
        .endow-tagline {
            font-weight: 600;
            color: #1f2937;
            margin-bottom: 0.75rem;
        }
        .endow-byline {
            color: #1e3a5f;
            font-weight: 600;
        }
        .endow-recency {
            color: #6b7280;
            font-size: 0.875rem;
        }
        .endow-intro {
            color: #1f2937;
            line-height: 1.7;
        }
        .endow-section {
            font-family: 'EB Garamond', Georgia, 'Times New Roman', serif !important;
            font-weight: 600;
            font-size: 1.5rem !important;
            color: #1e3a5f !important;
            padding: 0.5rem 0 0;
        }

        /* A card is a link: its name is the anchor, stretched over the whole card. */
        .endow-card, [class*="st-key-endow-card-"] {
            position: relative;
            gap: 0.35rem;
            height: 100%;
            padding: 0.9rem 1rem 1rem;
            background-color: #f8fafb;
            border-left: 3px solid #1e3a5f;
            transition: background-color 0.15s;
        }
        [class*="st-key-endow-card-"] [data-testid="stMarkdownContainer"] { margin-bottom: 0; }
        [class*="st-key-endow-card-"]:hover { background-color: #eaf0f6; }
        [class*="st-key-endow-card-"]:focus-within { outline: 2px solid #1e3a5f; }
        [class*="st-key-endow-card-"] :is([data-testid="stElementContainer"], [data-testid="stPageLink"], a) {
            position: static;
        }
        [class*="st-key-endow-card-"] a[data-testid="stPageLink-NavLink"] {
            padding: 0;
            background: none;
        }
        [class*="st-key-endow-card-"] a[data-testid="stPageLink-NavLink"]::after {
            content: "";
            position: absolute;
            inset: 0;
        }
        .endow-card-header, [class*="st-key-endow-card-"] a[data-testid="stPageLink-NavLink"] p {
            font-family: 'EB Garamond', Georgia, 'Times New Roman', serif !important;
            font-weight: 600;
            font-size: 1.2rem;
            line-height: 1.25;
            color: #1e3a5f;
            white-space: normal;
        }
        .endow-card-body {
            color: #374151;
            font-size: 0.875rem;
            line-height: 1.5;
            margin: 0;
        }
        /* From 1,800px the figures stand beside the name and the text, two to a row */
        @media (min-width: 1800px) {
            .st-key-endow-hero {
                display: grid;
                grid-template-columns: minmax(0, 13fr) minmax(0, 10fr);
                column-gap: 4rem;
                row-gap: 1rem;
                align-items: start;
            }
            .st-key-endow-hero > :has(.endow-title) { grid-area: 1 / 1; }
            .st-key-endow-hero > :has(.endow-intro) { grid-area: 2 / 1; }
            .st-key-endow-hero > :has([data-testid="stMetric"]) {
                grid-area: 1 / 2 / span 2;
                background-color: #f8fafb;
                border-top: 3px solid #1e3a5f;
                padding: 1.4rem 1.6rem 0.4rem;
            }
            /* the text runs to the figures beside it, where 100ch stopped it short */
            .st-key-endow-hero [data-testid="stMarkdownContainer"] > p { max-width: none; }
            .st-key-endow-hero [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
            .st-key-endow-hero [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                min-width: calc(50% - 0.5rem) !important;
                flex: 1 1 calc(50% - 0.5rem) !important;
            }
        }
        @media (max-width: 640px) {
            .endow-title { font-size: 1.9rem !important; }
            .endow-section { font-size: 1.3rem !important; }
            .endow-intro { font-size: 0.95rem; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    # The name, the figures and the text: one block above 1,800px, where the stylesheet
    # sets the figures beside the other two.
    with st.container(key="endow-hero"):
        st.markdown(
            f"""
            <h1 class="endow-title">Investment Analytics Tracker</h1>
            <p class="endow-tagline">Multi-asset portfolio analytics: performance attribution, factor regression, and macro regime monitoring.</p>
            <p><span class="endow-byline">Built by Matt Orefice, CFA</span></p>
            <p class="endow-recency">{as_of_banner()}</p>
            """,
            unsafe_allow_html=True,
        )

        # Filled last, so the cards are up while a freshly started server prices the book.
        tiles = st.empty()
        with tiles.container():
            for column, label in zip(st.columns(4), (
                    "Annualized" if IS_DEMO else "Return since inception",
                    "vs. blended benchmark", "vs. S&P 500", "Sleeves within band")):
                column.metric(label, "…")
            st.caption("Pricing the portfolio.")

        _sleeves = _sleeve_phrase()
        from src.simulated_history import start_month
        _month = start_month()                    # the demo's; the personal book has none
        _since = f" since {_month}" if _month else ""
        st.markdown(
            f"""
            <p class="endow-intro">A {_sleeves} strategic asset allocation is the policy; the site
            measures drift, attribution, and factor exposure against it. Returns are time-weighted and
            measured against a blended benchmark at the SAA targets. Per-sleeve Fama-French
            five-factor regressions with Newey-West HAC standard errors split excess return into
            factor exposure and a residual. A macro regime dashboard gives context on growth,
            inflation, monetary policy, credit, valuation, and cross-asset returns; positions follow
            the SAA.</p>
            <p class="endow-intro">Start with Strategic Asset Allocation for the policy, then
            Performance for how it has done.</p>
            """,
            unsafe_allow_html=True,
        )

    for group, cards in _CARDS.items():
        st.markdown(f'<h2 class="endow-section">{html.escape(group)}</h2>',
                    unsafe_allow_html=True)
        per_row = 4 if len(cards) == 4 else 3
        for start in range(0, len(cards), per_row):
            columns = st.columns(per_row)
            for column, (script, name, text) in zip(columns, cards[start:start + per_row]):
                with column.container(key=f"endow-card-{pathlib.PurePath(script).stem}",
                                      height="stretch"):
                    st.page_link(script, label=name)
                    st.markdown('<p class="endow-card-body">'
                                f'{html.escape(text.format(sleeves=_sleeves, since=_since))}</p>',
                                unsafe_allow_html=True)

    _render_headline(tiles)
    render_footer()


_home = st.Page(_landing_page_render, title="Home", default=True, url_path="", visibility="hidden")
set_home_page(_home)         # every inner page's header links back to it

_page_groups = {
    "Portfolio": [
        _home,
        st.Page("pages/1_SAA.py", title="SAA"),
        st.Page("pages/2_Performance.py", title="Performance"),
        st.Page("pages/6_Benchmark_Attribution.py", title="Benchmark Attribution"),
        st.Page("pages/4_Factor_Profile.py", title="Factor Profile"),
        st.Page("pages/7_Risk.py", title="Risk"),
        # Hypothetical: the book's policy applied to history, in both modes on that
        # mode's book (#667). Not part of the quarterly report.
        st.Page("pages/16_Policy_Backtest.py", title="Policy Backtest (hypothetical)"),
    ],
    "Markets & Macro": [
        st.Page("pages/3_Macro.py", title="Macro"),
        st.Page("pages/9_Correlations.py", title="Correlations"),
        st.Page("pages/8_Research.py", title="Research"),
        st.Page("pages/5_Asset_Evaluation.py", title="Asset Evaluation"),
    ],
    "Operations": [
        st.Page("pages/10_Trade_Log.py", title="Trade Log"),
        st.Page("pages/11_Capital_Deployment.py", title="Capital Deployment"),
        st.Page("pages/12_Tax_Lots.py", title="Tax Lots"),
    ],
}

# Household View is personal-mode only; st.navigation() suppresses it
# from the sidebar entirely in demo mode (no stub needed in the nav).
if not IS_DEMO:
    _page_groups["Household"] = [
        st.Page("pages/13_Household_View.py", title="Household View"),
        st.Page("pages/14_Asset_Location.py", title="Asset Location"),
        st.Page("pages/15_Liquidity.py", title="Liquidity"),
    ]

_inject_global_styles()

# Rendered HERE — after the styles, before nav.run() — so it appears above the selected
# page's own content on EVERY page, not only the landing page. A reader who navigates
# straight to Asset Location meets it before that page raises (#217). WARNS, never
# raises: app.py calls bootstrap unwrapped, and the fix is a CSV edit outside the app,
# so a startup raise would be a lockout over a text file.
if not IS_DEMO and _unmapped_notice:
    st.warning(_unmapped_notice, icon="⚠️")

nav = st.navigation(_page_groups, expanded=True)
mark_routed()

try:
    nav.run()
except Exception as exc:
    show_page_failure(exc)
finally:
    # The personal book refreshes through each page's own reads: get_prices fetches
    # what lies past a ticker's newest stored close. After a load whose reads fetched,
    # ask again for every close the book lacks inside a ticker's history (#501); the
    # demo does the same after its daily refresh (src.demo_refresh). In a finally,
    # because a page that ends in st.stop() has refreshed the book all the same. It
    # never raises, and a load that fetched nothing costs one comparison.
    if not IS_DEMO:
        from src.price_gaps import reask_after_refresh
        reask_after_refresh()
render_sidebar_footer()
