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
from src.prose_helpers import signed
from src.ui_helpers import (
    figures_table, mark_routed, page_head, panel_head, panels, render_footer,
    render_sidebar_footer, show_chart, show_legend, show_page_failure,
)

_ASSETS = pathlib.Path(__file__).parent / "assets"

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
    """Put the site's one stylesheet, assets/site.css, on the page: once, at the router, whose
    script runs before every page's."""
    st.markdown(f"<style>{(_ASSETS / 'site.css').read_text(encoding='utf-8')}</style>",
                unsafe_allow_html=True)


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


def _figures(slot, figures: "list[tuple[str, str]]") -> None:
    """The key figures, each over its label, in one row."""
    with slot.container():
        for column, (label, value) in zip(st.columns(len(figures)), figures):
            column.metric(label, value)


def _render_headline(figures, note, growth, policy) -> None:
    """Fill the figures, the chart and the policy, or clear them when they cannot be
    computed: the landing page is the way in, and shows whatever happens to a price feed."""
    from src.asof import today_et
    from src.charts import growth_chart, growth_key
    from src.simulated_history import POLICY_SET, years_or_reason
    try:
        h = _headline(today_et().isoformat())
    except Exception:
        logging.exception("the landing page's headline figures failed")
        h = None
    if h is None:
        for slot in (figures, note, growth, policy):
            slot.empty()
        return

    annual = h.joins is not None
    first = date.fromisoformat(h.since)
    a_year = ", a year" if annual else ""

    def bps(v: float) -> str:
        return f"{round(v * 10_000) + 0:+,d} bps"

    _figures(figures, [
        (f"Annualized since {first.strftime('%B %Y')}" if annual else
         f"Return since {format_long_date(first)}", f"{signed(h.total_return * 100, 1)}%"),
        (f"vs. blended benchmark{a_year}", bps(h.vs_blended)),
        (f"vs. S&P 500{a_year}", bps(h.vs_sp500)),
        (f"{h.through[:4]} to date", f"{signed(h.ytd * 100, 1)}%"),
        ("Maximum drawdown", f"{h.drawdown * 100:.1f}%"),
        ("Sleeves within band", f"{h.in_band} of {h.sleeves}"),
    ])
    if annual:
        note.caption(
            f"The return of today's policy, simulated to {format_long_date(h.joins)}, and of "
            "the paper-trade portfolio after it: time-weighted, through "
            f"{format_long_date(h.through)}. The policy "
            f"took its present form in {POLICY_SET.strftime('%B %Y')}, so returns before "
            "that have the benefit of hindsight. Performance shows how each figure is built.")
    else:
        note.caption(("A simulated paper-trade portfolio" if IS_DEMO else "The self-directed book")
                     + f", time-weighted, through {format_long_date(h.through)}. Performance "
                     "shows how each figure is built.")
    with growth.container():
        since = first.strftime("%B %Y") if annual else format_long_date(first)
        show_legend(growth_key(h.growth), into=panel_head(f"Cumulative Return Since {since}"))
        show_chart(growth_chart(h.growth, years_or_reason(h.joins or h.since)[0], POLICY_SET),
                   "home-growth")
    with policy.container():
        panel_head("Policy and Positions")
        figures_table(h.policy.apply(lambda c: c.map(
            (lambda v: f"{signed(v * 10_000)} bps") if c.name == "Drift" else
            (lambda v: f"{v * 100:.1f}%"))).rename_axis("Sleeve"), "home-policy")


def _landing_page_render():
    status = page_head(
        "Investment Analytics Tracker",
        "Multi-asset portfolio analytics: performance attribution, factor regression, and macro "
        "regime monitoring. Built by Matt Orefice, CFA.")
    status.caption(as_of_banner())

    # The slots, in reading order. The figures are filled last, so the pages' list is up
    # while a freshly started server prices the book.
    strip = st.container(key="fs-figures-home")
    figures, note = strip.empty(), st.empty()
    _figures(figures, [(label, "…") for label in (
        "Annualized" if IS_DEMO else "Return since inception", "vs. blended benchmark",
        "vs. S&P 500", "This year to date", "Maximum drawdown", "Sleeves within band")])
    note.caption("Pricing the portfolio.")
    growth, policy = (panel.empty() for panel in panels("lead", "home", "growth", "policy"))

    sleeves = _sleeve_phrase()
    from src.simulated_history import start_month
    month = start_month()                    # the demo's; the personal book has none
    since = f" since {month}" if month else ""
    columns = panels("thirds", "home-pages", "portfolio", "markets", "operations")
    for n, (group, cards) in enumerate(_CARDS.items()):
        with columns[min(n, 2)]:             # Household, a personal page's group, under Operations
            panel_head(group)
            for script, name, text in cards:
                with st.container(key=f"fs-entry-{pathlib.PurePath(script).stem}"):
                    st.page_link(script, label=name)
                    st.markdown(f'<p>{html.escape(text.format(sleeves=sleeves, since=since))}</p>',
                                unsafe_allow_html=True)

    _render_headline(figures, note, growth, policy)
    render_footer()


_home = st.Page(_landing_page_render, title="Home", default=True, url_path="", visibility="hidden")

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

# The site's name, at the top of the sidebar and, when that is closed, of the page. It is a
# link to Home on every page.
st.logo(str(_ASSETS / "name-sidebar.svg"), icon_image=str(_ASSETS / "name-page.svg"), size="large")

# Rendered HERE — after the styles, before nav.run() — so it appears above the selected
# page's own content on EVERY page, not only the landing page. A reader who navigates
# straight to Asset Location meets it before that page raises (#217). WARNS, never
# raises: app.py calls bootstrap unwrapped, and the fix is a CSV edit outside the app,
# so a startup raise would be a lockout over a text file.
if not IS_DEMO and _unmapped_notice:
    st.warning(_unmapped_notice, icon="⚠️")

nav = st.navigation(_page_groups, expanded=True)
render_sidebar_footer()      # before the page: one that ends in st.stop() has it too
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
