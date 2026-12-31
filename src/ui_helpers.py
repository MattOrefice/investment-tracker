"""Shared Streamlit UI helpers used across all pages."""
import html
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
    the personal book's bootstrap, the site's stylesheet, the contact footer).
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
    """Hand a page opened on its own to the router. The way home is the sidebar's."""
    _hand_over_to_the_router()


# ── The page's grid ──────────────────────────────────────────────────────────
#
# Every page is set on one grid: three columns on a big monitor, two on a wide window, one on
# a laptop or a phone (assets/site.css, by these keys). A page opens with its head, then
# its key figures if it has any, then its notes; each section after that is a panel, which
# opens on a navy rule, and the panels of a row start on the same line.

def page_head(title: str, lede: str):
    """Open a page: its name, one line on what it shows, and a slot on the right for how
    current it is. Returns the slot, which a page fills once it knows its prices' date."""
    with st.container(key="fs-head"):
        st.title(title)
        st.markdown(f'<p class="fs-lede">{lede}</p>', unsafe_allow_html=True)
        return st.empty()


def key_figures(page: str, figures: "list[tuple]") -> None:
    """The page's key figures in one ruled row: (label, value), then, where given, a line of
    small text under it and its help. Six fill the three columns two to each."""
    with st.container(key=f"fs-figures-{page}"):
        for column, (label, value, *more) in zip(st.columns(len(figures)), figures):
            note, help_text = (*more, None, None)[:2]
            column.metric(label, value, help=help_text)
            if note:
                column.caption(note)


def page_notes(page: str, *notes: str):
    """The small print under a page's head or figures, a column to a note. Returns the column
    after them, for what opens: how to read the page, a report to generate."""
    row = st.container(key=f"fs-row-thirds-{page}-notes")
    for n, note in enumerate(notes):
        row.container(key=f"fs-note-{page}-{n}").caption(note)
    return row.container(key=f"fs-note-{page}-more")


def panels(kind: str, key: str, *names: str) -> list:
    """A row of sections, as one container each: "thirds" (three alike), "even" (two alike),
    "lead" (two columns and one, the wide one a chart or a table as tall as the other) or
    "span" (two columns and one, the wide one itself an "even" row)."""
    row = st.container(key=f"fs-row-{kind}-{key}")
    return [row.container(key=f"fs-panel-{key}-{name}") for name in names]


def panel_head(title: str):
    """Open a section: a navy rule, its name, and, for the caller to write in a ``with``, the
    controls that change what it shows, at the right on the same line."""
    head = st.container(key=f"fs-panel-head-{heading_anchor(title)}", horizontal=True,
                        horizontal_alignment="distribute", vertical_alignment="center", gap="small")
    head.subheader(title)
    return head


def panel_asks(head, key: str):
    """A place at the right of a section's heading line for what the section asks."""
    return head.container(key=f"fs-asks-{key}", horizontal=True, gap="medium",
                          horizontal_alignment="right", vertical_alignment="center")


def ask(asks, label: str, help: "str | None" = None):
    """One question on that line: its words, and beside them, for the page to add, the widget
    that answers it (with its own label collapsed: it is there for a screen reader). The two
    go onto a new line together."""
    pair = asks.container(horizontal=True, gap="small", vertical_alignment="center",
                          width="content")
    pair.markdown(label, help=help)
    return pair


def reading_head(title: str):
    """Open one reading's panel inside a section: its name at the left and, for the page to
    write with ``.metric``, the reading at the right, over the end of its line. The metric's
    label repeats the name, so it is there for a screen reader and not drawn."""
    head = st.container(key=f"fs-reading-{heading_anchor(title)}", horizontal=True,
                        horizontal_alignment="distribute", vertical_alignment="bottom", gap="small")
    head.markdown(f"#### {title}")
    return head


def chart_legend(entries: "dict[str, str | None]") -> str:
    """A chart's key, for the line above it: each name after a stroke of its color, and a name
    with no color as words alone (what the chart measures). In the page's own type, which a
    chart's own legend cannot take."""
    return '<p class="fs-legend">' + "".join(
        "<span>" + (f'<i style="background:{color}"></i>' if color else "")
        + html.escape(name) + "</span>" for name, color in entries.items()) + "</p>"


def show_legend(entries: "dict[str, str | None]", into=None) -> None:
    """Write chart_legend's key: in a panel's head, given as ``into``, or where the page is."""
    (into or st).markdown(chart_legend(entries), unsafe_allow_html=True)


def show_chart(fig, key: str, *, short: bool = False, **kwargs):
    """Draw a chart in a box of the grid's height, or of the row's where the row is a lead or
    an even one, in place of a height of its own. ``short`` is for a few bars or one line of
    context."""
    fig.update_layout(height=None)
    with st.container(key=f"fs-chart-{'short-' if short else ''}{key}"):
        return st.plotly_chart(fig, width="stretch", height="stretch", **kwargs)


# What Markdown would read as formatting. st.table takes every cell as Markdown, where three
# stars alone are a rule across the cell and two dollar signs a formula between them.
_MARKDOWN = re.compile(r"([\\`*_\[\]$~<>:#])")


def _as_printed(value) -> str:
    return _MARKDOWN.sub(r"\\\1", str(value))


def figures_table(table, key: str, *, strong=(), left=(), rule_above=(), widths=(),
                  wrap: bool = False) -> None:
    """A small table in the page's own type: names at the left, figures and their headings at
    the right, a hairline between rows. ``strong`` columns are the ones the table is for;
    ``left`` ones hold words; a row in ``rule_above`` starts a second group; ``widths`` gives
    the columns' shares in percent, the names' first, where equal ones do not fit; ``wrap``
    lets a cell of words take a second line."""
    # assets/site.css sets how every such table looks. What differs from one to the next is
    # rules for that table alone: a Styler reaches neither the names' column nor the headings,
    # and refuses a table whose names repeat.
    key = f"fs-table-{'words-' if wrap else ''}{key}"
    here, names, columns = f".st-key-{key}", list(table.index), list(table.columns)
    rules = [f"{here} tbody td:nth-child({columns.index(column) + 2}) "
             "{ font-weight: 600; color: var(--navy); }" for column in strong]
    rules += [f"{here} tr > :nth-child({columns.index(column) + 2}) "
              "{ text-align: left !important; padding-left: min(1.75rem, 2vw) !important; }" for column in left]
    # In a narrow window a name takes a second line, where a figure or a date does not
    longest = max((len(str(name)) for name in names), default=0)
    rules.append(f"{here} tbody th {{ min-width: {min(7.5, 0.55 * longest):.1f}rem; }}")
    rules += [f"{here}{here}{here} tbody td:nth-child({columns.index(column) + 2}) "
              "{ min-width: 9rem; } "
              f"{here}{here}{here} tbody td:nth-child({columns.index(column) + 2}) * "
              "{ white-space: normal; }" for column in left
              if table[column].astype(str).str.len().max() > 16]
    rules += [f"{here} tbody tr:nth-child({names.index(row) + 1}) > * "
              "{ border-top: 1px solid var(--slate); }" for row in rule_above]
    rules += [f"{here} thead th:nth-child({n}) {{ width: {share}% !important; }}"
              for n, share in enumerate(widths, 1)]
    if wrap:
        rules.append(f"{here} :is(th, td) {{ vertical-align: top; }}")
    with st.container(key=key):
        st.markdown("<style>" + "\n".join(rules) + "</style>", unsafe_allow_html=True)
        st.table(table.style.format(_as_printed), border="horizontal")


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
    """The contact lines at the foot of the sidebar, on every page."""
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
