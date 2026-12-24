"""Investment Analytics Tracker — entry point and router."""
import streamlit as st

st.set_page_config(
    page_title="Investment Analytics Tracker",
    page_icon="📈",
    layout="wide",
)

from src.asof import as_of_banner
from src.config import IS_DEMO
from src.db import initialize_db
from src.ui_helpers import render_footer, render_sidebar_footer, set_home_page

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
    # when due (the next close after a success, a timer after a failure) and returns
    # at once otherwise; the banner reports what it served and whether it failed.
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
        [data-testid="stMain"] .block-container {
            max-width: 68rem;
            margin: 0 auto;
            padding: 3.75rem 2.5rem 4rem;
        }
        /* a page of wide tables asks for more (ui_helpers.wide_page) */
        [data-testid="stMain"] .block-container:has(.st-key-endow-wide-page) {
            max-width: 90rem;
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
            /* dataframes: slightly denser so more columns fit before scroll */
            [data-testid="stDataFrame"] { font-size: 0.85rem; }
            /* landing endow classes (harmless globally — only exist on landing) */
            .endow-title { font-size: 1.75rem !important; }
            .endow-card-header { font-size: 1.25rem !important; }
            .endow-card { margin-bottom: 0.75rem; }
            .endow-intro { font-size: 0.95rem; }
            /* cards STACK on mobile (no columns to equalize), so the desktop
               3-line clamp just truncates body text mid-word — unclamp it */
            .endow-card-body-clamp {
                display: block;
                -webkit-line-clamp: unset;
                overflow: visible;
            }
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


def _landing_page_render():
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=EB+Garamond:wght@400;600&display=swap');

        .endow-title {
            font-family: 'EB Garamond', Georgia, 'Times New Roman', serif !important;
            font-weight: 600;
            font-size: 2.75rem;
            color: #1e3a5f;
            margin-bottom: 0.5rem;
            line-height: 1.15;
        }
        .endow-tagline {
            font-weight: 600;
            color: #1f2937;
            margin-bottom: 1.25rem;
        }
        .endow-byline {
            color: #1e3a5f;
            font-weight: 600;
        }
        .endow-recency {
            color: #6b7280;
            font-style: italic;
            margin-top: 0.25rem;
        }
        .endow-rule {
            border: none;
            border-top: 1px solid #e5e7eb;
            margin: 1.75rem 0;
        }
        .endow-intro {
            color: #1f2937;
            line-height: 1.7;
        }

        /* Equal-height cards: force Streamlit columns to be flex columns */
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            display: flex;
            flex-direction: column;
        }

        .endow-card {
            background-color: #f8fafb;
            border-left: 3px solid #1e3a5f;
            padding: 1rem 1.25rem;
            flex: 1 1 auto;
            display: flex;
            flex-direction: column;
        }
        .endow-card-header {
            font-family: 'EB Garamond', Georgia, 'Times New Roman', serif !important;
            font-weight: 600;
            font-size: 1.5rem;
            color: #1e3a5f;
            margin-top: 0;
            margin-bottom: 0.5rem;
            line-height: 1.2;
        }
        .endow-card-body {
            color: #374151;
            font-size: 0.9375rem;
            line-height: 1.55;
            margin-bottom: 0;
            flex: 1 1 auto;
        }
        .endow-card-body-clamp {
            display: -webkit-box;
            -webkit-line-clamp: 3;
            -webkit-box-orient: vertical;
            overflow: hidden;
        }

        /* Open buttons (st.page_link) */
        a[data-testid="stPageLink-NavLink"] {
            background-color: #1e3a5f;
            color: #ffffff !important;
            padding: 0.375rem 1rem;
            border-radius: 0.375rem;
            text-decoration: none;
            font-weight: 500;
            font-size: 0.875rem;
            line-height: 1.25;
            display: inline-block;
            transition: background-color 0.2s;
        }
        a[data-testid="stPageLink-NavLink"]:hover {
            background-color: #152a48;
        }
        /* Force label text white — st.page_link renders label inside <p> */
        a[data-testid="stPageLink-NavLink"] p,
        a[data-testid="stPageLink-NavLink"] span {
            color: #ffffff !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""
        <h1 class="endow-title">Investment Analytics Tracker</h1>
        <p class="endow-tagline">Multi-asset portfolio analytics: performance attribution, factor regression, and macro regime monitoring.</p>
        <p><span class="endow-byline">Built by Matt Orefice, CFA</span></p>
        <p class="endow-recency"><em>{as_of_banner()}</em></p>
        <hr class="endow-rule">
        """,
        unsafe_allow_html=True,
    )

    _sleeves = _sleeve_phrase()
    st.markdown(
        f"""
        <p class="endow-intro">A {_sleeves} strategic asset allocation is the policy; the site
        measures drift, attribution, and factor exposure against it. Returns are time-weighted and
        measured against a blended benchmark at the SAA targets. Per-sleeve Fama-French
        five-factor regressions with Newey-West HAC standard errors split excess return into
        factor exposure and residual selection. A macro regime dashboard gives context on growth,
        inflation, monetary policy, credit, valuation, and cross-asset returns; positions follow
        the SAA.</p>
        <hr class="endow-rule">
        """,
        unsafe_allow_html=True,
    )

    r1c1, r1c2, r1c3 = st.columns(3, vertical_alignment="top")

    with r1c1:
        st.markdown(
            f"""
            <div class="endow-card">
                <h3 class="endow-card-header">Strategic Asset Allocation</h3>
                <p class="endow-card-body endow-card-body-clamp">{_sleeves} SAA policy with target weights
                and tolerance bands; the bands set when rebalancing is warranted, and positions
                follow the targets.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.page_link("pages/1_SAA.py", label="Open")

    with r1c2:
        st.markdown(
            """
            <div class="endow-card">
                <h3 class="endow-card-header">Performance</h3>
                <p class="endow-card-body endow-card-body-clamp">Time-weighted return against the
                blended SAA benchmark: summary, cumulative return chart, and Brinson-Fachler
                attribution by period.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.page_link("pages/2_Performance.py", label="Open")

    with r1c3:
        st.markdown(
            """
            <div class="endow-card">
                <h3 class="endow-card-header">Benchmark Attribution</h3>
                <p class="endow-card-body endow-card-body-clamp">An OLS regression of portfolio excess
                return on the custom blended benchmark and three style factors, with Newey-West HAC
                standard errors. Alpha is the return left after benchmark beta and style tilts.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.page_link("pages/6_Benchmark_Attribution.py", label="Open")

    r2c1, r2c2, r2c3 = st.columns(3, vertical_alignment="top")

    with r2c1:
        st.markdown(
            """
            <div class="endow-card">
                <h3 class="endow-card-header">Factor Profile</h3>
                <p class="endow-card-body endow-card-body-clamp">Fama-French five-factor regressions
                for US Equity and International Core, and a TERM/CREDIT decomposition for Fixed Income.
                Equity style and fixed-income duration views support them.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.page_link("pages/4_Factor_Profile.py", label="Open")

    with r2c2:
        st.markdown(
            """
            <div class="endow-card">
                <h3 class="endow-card-header">Macro</h3>
                <p class="endow-card-body endow-card-body-clamp">Regime classification, with CAPE, ECY,
                the yield curve, credit spreads, labor, and growth read against their historical
                percentiles.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.page_link("pages/3_Macro.py", label="Open")

    with r2c3:
        st.markdown(
            """
            <div class="endow-card">
                <h3 class="endow-card-header">Asset Evaluation</h3>
                <p class="endow-card-body endow-card-body-clamp">A candidate-asset framework applied to
                Bitcoin: univariate statistics, regime-conditional correlation with the SAA sleeves,
                and mean-variance contribution.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.page_link("pages/5_Asset_Evaluation.py", label="Open")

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

try:
    nav.run()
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
