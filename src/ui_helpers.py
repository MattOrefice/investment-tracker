"""Shared Streamlit UI helpers used across all pages."""
import logging
import os
import pathlib
import re

import streamlit as st

from src.build_info import render_build_caption


# The most rows a table shows before it scrolls inside its own frame.
TABLE_ROWS_SHOWN = 25
_ROW_PX = 35             # Streamlit's own height for a table row, and for the header


def table_height(rows: int) -> "str | int":
    """The height= of a table that can run long: every row up to TABLE_ROWS_SHOWN, then
    a scroll. A table of a fixed length (one row a sleeve, a factor, a scenario) passes
    height="content". Left out, st.dataframe shows ten rows and hides the rest with no
    mark that they exist, which cut two sleeves off every twelve-sleeve table."""
    return "content" if rows <= TABLE_ROWS_SHOWN else _ROW_PX * (TABLE_ROWS_SHOWN + 1) + 3


def to_cents(table, *columns):
    """``table`` with those dollar columns rounded to the cent, so a figure a fraction of a
    cent below zero prints $0.00 and not -$0.00."""
    return table.assign(**{c: table[c].round(2) + 0.0 for c in columns})


_FIGURE = re.compile(r"(?!\d{4}-\d\d-\d\d)[<+\-−]?\$?\d")          # and not a date


def figures_right(table, config: "dict | None" = None) -> dict:
    """``config``, a st.dataframe's column_config, with every text column of figures set
    flush right, as Streamlit sets a column of numbers. A figure formatted before it
    reached the table ("+0.747", "-7.4 pp", "85.8%") is text to Streamlit, which set it at
    the left, so its digits did not line up with those above and below. A column whose
    figures carry significance stars stays at the left, where the stars trail them."""
    out = dict(config or {})
    data = getattr(table, "data", table)             # a Styler holds its frame there
    for column in data.columns:
        shown = [v for v in data[column].dropna() if v not in ("", "—")]
        if (column not in out and shown
                and all(isinstance(v, str) and _FIGURE.match(v) and "*" not in v
                        for v in shown)):
            out[column] = st.column_config.TextColumn(alignment="right")
    return out


def loading_column() -> dict:
    """The width of a regression table's loadings, for figures_right: its first row holds
    the alpha with its interval ("-262 bps/yr [-701, +177]"), which a phone cut off."""
    return {"Loading (β)": st.column_config.TextColumn(width="medium", alignment="right")}


# A dollar column with no cents: NumberColumn(**WHOLE_DOLLARS) over whole numbers, which
# the caller rounds first, since the step drops a fraction rather than rounding it. A
# printf format ("$%d") leaves out the commas and puts the minus after the sign.
WHOLE_DOLLARS = {"format": "dollar", "step": 1}


def render_footer() -> None:
    """Render the standard page footer with deployed build SHA (skipped when SHOW_BUILD_HASH is unset)."""
    caption = render_build_caption()
    if caption:
        st.caption(caption)


def show_page_failure(exc: Exception) -> None:
    """What app.py does with an error a page did not handle. The public demo says so in a
    sentence and logs the traceback: Streamlit's own box prints the traceback to the
    visitor, or, on Community Cloud, directions to the app owner's logs, and the footer
    below it is never drawn. The personal book raises, so its one reader sees what broke.

    DEMO_HIDE_ERRORS=0 makes the demo raise too; the test suite sets it, so a page that
    breaks still fails its test."""
    from src.config import IS_DEMO
    if not IS_DEMO or os.environ.get("DEMO_HIDE_ERRORS", "1") == "0":
        raise exc
    logging.error("a page failed in the demo", exc_info=exc)
    st.error("This page did not finish loading. Reload it to try again, or open another "
             "page from the menu.")


# Where app.py leaves the Home page for the header to link to.
_HOME_PAGE_KEY = "_home_page"


def set_home_page(page) -> None:
    """Hand the header the Home page. app.py calls this on every run, before a page renders."""
    st.session_state[_HOME_PAGE_KEY] = page


_APP_PY = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_ROUTED = "_app_py_ran"          # in a visitor's session: app.py has run in it


def mark_routed() -> None:
    """app.py's, before it runs a page: what _hand_over_to_the_router looks for."""
    st.session_state[_ROUTED] = True


def _hand_over_to_the_router() -> None:
    """Run app.py, with this page inside it, when Streamlit has started the page by itself.

    Streamlit (1.57, streamlit/runtime/pages_manager.py) runs each file in pages/ as an
    app of its own until st.navigation has been called once in the server's process. So
    the first visitor to a freshly started server who opened an inner page's address got
    that file alone: a menu naming every file in pages/, the personal-mode pages among
    them, and nothing app.py does first (the demo's runtime cache and daily price refresh,
    the personal book's bootstrap, the site's styles, the contact footer).
    st.navigation turns that off for the process. This does the same and starts the run
    again, which goes through app.py and lands on the same page.

    It looks in the visitor's own session, where app.py leaves a mark, and not at
    Streamlit's switch, which is the whole process's. Of two visitors who opened pages at
    once, the first turned the switch off for both, and the second stayed on the bare page
    (December 2026). A page that is itself the app, as the render tests run one, has no
    router to go to.
    """
    from streamlit.runtime.pages_manager import PagesManager
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    ctx = get_script_run_ctx()
    if (ctx is not None and pathlib.Path(ctx.main_script_path).resolve() == _APP_PY
            and _ROUTED not in st.session_state):
        PagesManager.uses_pages_directory = False
        st.rerun()


def render_page_header() -> None:
    """Render the home-link header at the top of every inner page's main content area.

    Call once near the top of each page script in pages/ (after imports, before
    any st.* content calls). Do NOT call on the landing page — it would be self-referential.

    The link is st.page_link, never an <a href="/">. Streamlit Cloud serves the app in a
    frame, and a plain link to "/" loads the whole site again inside that frame: the
    address bar keeps the old page and each click nests one frame deeper. A page run on
    its own, as the render tests run them, has no Home to link to and shows the name only.
    """
    _hand_over_to_the_router()
    home = st.session_state.get(_HOME_PAGE_KEY)
    name = "" if home else '<div class="endow-page-header">Investment Analytics Tracker</div>'
    st.markdown(
        """
        <style>
        .endow-page-header, .st-key-endow-page-header {
            margin: 0 0 1.25rem 0;
            padding-bottom: 0.5rem;
            border-bottom: 1px solid #e5e7eb;
        }
        .endow-page-header, .st-key-endow-page-header p {
            color: #1e3a5f;
            font-weight: 600;
            font-size: 0.95rem;
        }
        .st-key-endow-page-header a[data-testid="stPageLink-NavLink"] {
            padding: 0;
            background: none;
        }
        .st-key-endow-page-header a:hover p {
            text-decoration: underline;
        }
        </style>
        """ + name,
        unsafe_allow_html=True,
    )
    if home:
        with st.container(key="endow-page-header"):
            st.page_link(home, label="← Investment Analytics Tracker")


def wide_page() -> None:
    """Widen this page's frame for its tables (app.py's stylesheet reads the mark). A page
    of prose and charts keeps the frame every page has, whose lines stay readable."""
    with st.container(key="endow-wide-page"):        # an empty container is not rendered
        st.markdown("<span></span>", unsafe_allow_html=True)


def heading_anchor(heading: str) -> str:
    """The id Streamlit gives a heading: "Inflation & Real Rates" is
    #inflation-and-real-rates."""
    return re.sub(r"[^a-z0-9]+", "-", heading.lower().replace("&", " and ")).strip("-")


def jump_links(*headings: str) -> None:
    """A line of links to a long page's own headings, under its opening captions. Each
    name is a heading's text as the page prints it."""
    # A number stays on its title's line: "4." ended one line and its title began the next.
    st.caption("Jump to: " + " · ".join(
        f"[{h.replace('. ', '.' + chr(160), 1)}](#{heading_anchor(h)})" for h in headings))


def render_sidebar_footer() -> None:
    """Persistent contact footer at the bottom of the sidebar on every page.

    Call once at the END of each page script so it renders below any
    page-specific sidebar widgets.
    """
    with st.sidebar:
        st.markdown(
            "**Matt Orefice, CFA**  \n"
            "[mattorefice0@gmail.com](mailto:mattorefice0@gmail.com)  \n"
            "[LinkedIn](https://www.linkedin.com/in/matthew-orefice-cfa-83536b190/)  \n"
            "[GitHub](https://github.com/MattOrefice/investment-tracker)"
        )


# A page built from the trade ledger, on a book the portfolio-account lookup resolves
# nothing in: what it says in place of its figures. The lookup's reason goes in the
# gap; the hint follows only when that reason is a book with no trade logged.
NO_PORTFOLIO_YET = ("This page is built from the portfolio's trade ledger, and there is "
                    "none to read: {reason}.")
FIRST_TRADE_HINT = "Record a trade on the Trade Log page and this page will build from it."


def require_portfolio_account(title: str) -> dict:
    """The portfolio account this page's figures are scoped to, or, when the lookup
    resolves none, the page's empty state: its title, the as-of banner, the lookup's
    own reason, and nothing below it (#510).

    Called once, right after render_page_header(). Seven pages took their scope from
    holdings.get_portfolio_account() at the top of the script and raised with it, so a
    clean clone's first personal launch, before any trade is logged, showed a
    traceback on each of them. The lookup still raises for every caller that computes
    a figure: a page that stops here computes none."""
    from src.asof import as_of_banner
    from src.holdings import (NO_TRADE_LEDGER, PortfolioAccountUnresolved,
                              get_portfolio_account)
    try:
        return get_portfolio_account()
    except PortfolioAccountUnresolved as exc:
        st.title(title)
        st.caption(as_of_banner())
        hint = f" {FIRST_TRADE_HINT}" if exc.reason == NO_TRADE_LEDGER else ""
        st.info(NO_PORTFOLIO_YET.format(reason=exc.reason) + hint)
        st.stop()


def demo_portfolio_phrase(simulated_from: "str | None" = None) -> str:
    """What a page that reads the portfolio ledger is describing, in demo mode: the
    paper-trade book, one simulated taxable account. Personal mode keeps each page's
    own scope line (the self-directed book, and where the household's other accounts
    are); the demo has no other accounts and no Household View, so it names neither.
    ``simulated_from`` is the month its simulated years start, given by a page that
    measures it over them ('October 2021', src/simulated_history.py)."""
    from src.config import demo_inception_month
    from src.holdings import get_portfolio_account
    return (f"**{get_portfolio_account()['display_name']}**, a simulated taxable account "
            f"traded from {demo_inception_month()}"
            + (f", with today's policy simulated from {simulated_from} to its first day"
               if simulated_from else ""))


def write_guard_toast() -> None:
    """Emit a demo-mode toast when a write action is blocked."""
    st.toast(
        "Demo mode — trades not written. "
        "This is a public demo; write actions are disabled.",
        icon="🔒",
    )
