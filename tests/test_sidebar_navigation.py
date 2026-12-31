"""Tests for Phase 29 / 29.1 st.navigation() migration and page header.

Verifies:
- app.py uses st.navigation() with expanded=True and a hidden landing page
- Every page file on disk is registered in the navigation (derived from the
  pages/ directory, not a hardcoded list) and three section headers declared
- render_page_header callable and called by every inner page
- Landing page does not call render_page_header (it is the router itself)
- The site's name, at the top of the sidebar, is the way Home, never a raw anchor
- No page still references the removed render_sidebar_header helper
- A direct link to an inner page on a fresh server runs app.py's router
"""
from __future__ import annotations

import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGES_DIR = REPO_ROOT / "pages"
APP_PY    = REPO_ROOT / "app.py"

_EXPECTED_SECTIONS = ["Portfolio", "Markets & Macro", "Operations"]


# ── Test 1: app.py uses st.navigation ────────────────────────────────────────

def test_app_py_uses_st_navigation():
    src = APP_PY.read_text(encoding="utf-8")
    assert "st.navigation(" in src, "st.navigation() call missing from app.py"


# ── Test 2: expanded=True to prevent View N more collapse ────────────────────

def test_navigation_uses_expanded_true():
    src = APP_PY.read_text(encoding="utf-8")
    assert "expanded=True" in src, (
        "expanded=True missing from st.navigation() in app.py — "
        "nav list may auto-collapse and hide pages"
    )


# ── Test 3: landing page is hidden from the nav widget ───────────────────────

def test_landing_page_is_hidden():
    src = APP_PY.read_text(encoding="utf-8")
    assert 'visibility="hidden"' in src, (
        'visibility="hidden" missing from landing page st.Page() in app.py'
    )


# ── Test 4: every page file on disk is registered in the navigation ──────────
# Derived from the pages/ directory, NOT a hardcoded list, so a page that is
# built and import-clean but never wired into st.navigation (the failure mode
# that left the Risk page invisible behind a passing render test) fails CI.
# app.py passes an explicit page list to st.navigation(), which disables
# Streamlit's pages/ folder auto-discovery — registration is manual and must be
# asserted here.
#
# Special cases handled without an exclusion list:
#   - The hidden Home/landing page is _landing_page_render (not a pages/ file),
#     so the [0-9]*.py glob never enumerates it.
#   - pages/13_Household_View.py is registered conditionally (personal mode only,
#     inside `if not IS_DEMO:`), but its path literal is always present in app.py
#     source, so this source-text check covers it in both modes.

def test_every_page_file_is_registered_in_navigation():
    src = APP_PY.read_text(encoding="utf-8")
    page_files = sorted(PAGES_DIR.glob("[0-9]*.py"))
    assert page_files, "No page files found under pages/ — glob pattern wrong?"
    missing = [
        f"pages/{p.name}" for p in page_files
        if f"pages/{p.name}" not in src
    ]
    assert not missing, (
        "Page file(s) exist on disk but are NOT registered in app.py's "
        f"st.navigation list: {', '.join(missing)}. A page can import cleanly "
        "and pass its render test yet be invisible in the sidebar if it is never "
        "added to _page_groups — register it in app.py."
    )


# ── Test 5: three section headers present ────────────────────────────────────

def test_navigation_has_three_sections():
    src = APP_PY.read_text(encoding="utf-8")
    missing = [s for s in _EXPECTED_SECTIONS if s not in src]
    assert not missing, (
        f"Section headers missing from app.py navigation: {', '.join(missing)}"
    )


# ── Test 6: render_page_header importable ────────────────────────────────────

def test_render_page_header_exists():
    # Not reloaded under a mock Streamlit, as it was: when an earlier test had loaded the
    # module, the mock stayed in it, and every page a later test rendered had no header.
    from src.ui_helpers import render_page_header
    assert callable(render_page_header)


# ── Test 7: every inner page calls render_page_header ────────────────────────

def test_all_pages_call_render_page_header():
    page_files = sorted(PAGES_DIR.glob("[0-9]*.py"))
    assert len(page_files) >= 11, (
        f"Expected at least 11 page files, found {len(page_files)}"
    )
    missing = [
        p.name for p in page_files
        if "render_page_header()" not in p.read_text(encoding="utf-8")
    ]
    assert not missing, (
        f"render_page_header() call missing from: {', '.join(missing)}"
    )


# ── Test 8: landing page does NOT call render_page_header ────────────────────

def test_landing_does_not_call_render_page_header():
    src = APP_PY.read_text(encoding="utf-8")
    assert "render_page_header" not in src, (
        "render_page_header referenced in app.py — it hands a page over to the router, "
        "which app.py is"
    )


# ── Test 9: no page imports the removed render_sidebar_header helper ─────────

def test_no_render_sidebar_header_imports():
    page_files = sorted(PAGES_DIR.glob("[0-9]*.py"))
    violating = [
        p.name for p in page_files
        if "render_sidebar_header" in p.read_text(encoding="utf-8")
    ]
    assert not violating, (
        f"render_sidebar_header still referenced in: {', '.join(violating)}"
    )


# ── Test 10: the site's name is the way Home, inside the app ─────────────────
#
# Each page's header was <a href="/" target="_self">. Streamlit Cloud serves the app in a
# frame, so the click loaded the whole site again inside that frame: the address bar kept the
# old page, a second badge appeared, and every click nested one frame deeper. It became a
# st.page_link, and since December 2026 the site's name at the top of the sidebar is a
# st.logo: with no link of its own, Streamlit makes it one to the app's default page.

def _calls(name: str) -> list:
    import ast
    return [n for n in ast.walk(ast.parse(APP_PY.read_text(encoding="utf-8")))
            if isinstance(n, ast.Call) and ast.unparse(n.func) == name]


def test_the_sites_name_is_the_way_home():
    [logo] = _calls("st.logo")
    assert "link" not in {k.arg for k in logo.keywords}, "a link of its own opens the site again"
    default = [c for c in _calls("st.Page") if any(
        k.arg == "default" and getattr(k.value, "value", None) is True for k in c.keywords)]
    assert len(default) == 1 and "_landing_page_render" in {getattr(a, "id", "") for a in default[0].args}


def test_the_name_is_drawn_for_the_sidebar_and_for_the_page():
    """Two files: white on the sidebar's navy, and navy on the page when the sidebar is shut."""
    for name, ink in (("name-sidebar.svg", "#ffffff"), ("name-page.svg", "#1e3a5f")):
        svg = (REPO_ROOT / "assets" / name).read_text(encoding="utf-8")
        assert 'aria-label="Investment Analytics Tracker"' in svg and f'fill="{ink}"' in svg
        assert name in APP_PY.read_text(encoding="utf-8")


def test_a_page_draws_no_header_of_its_own():
    from streamlit.testing.v1 import AppTest

    def _alone():
        from src.ui_helpers import render_page_header
        render_page_header()

    at = AppTest.from_function(_alone, default_timeout=60).run()
    assert not at.exception, at.exception
    assert not at.get("page_link") and not at.markdown


def test_no_page_links_to_the_site_root_with_an_anchor():
    files = [APP_PY, *sorted(PAGES_DIR.glob("*.py")), *sorted((REPO_ROOT / "src").rglob("*.py"))]
    hits = [p.name for p in files if '<a href="/' in p.read_text(encoding="utf-8")
            or "<a href='/" in p.read_text(encoding="utf-8")]
    assert not hits, f"a raw link to the site root nests the app in its own frame: {hits}"


# ── Test 11: a direct link on a fresh server goes through the router ─────────
#
# AppTest starts every run as a fresh server process does: with Streamlit's own handling
# of pages/ on, until st.navigation is called.

def test_a_direct_link_on_a_fresh_server_runs_the_router():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP_PY), default_timeout=300)
    at.switch_page("pages/10_Trade_Log.py").run()
    assert not at.exception, at.exception
    assert [t.value for t in at.title] == ["Trade Log & Theses"], "it lands on the page asked for"
    contact = [m.value for m in at.sidebar.markdown if "linkedin.com" in m.value]
    assert len(contact) == 1, "app.py ran: it is what renders the contact footer"


def test_so_does_one_opened_at_the_same_moment_as_another(monkeypatch):
    """Streamlit's switch is the whole process's. Of two visitors to a fresh server, the
    first one's hand-over turned it off for both, and the second, already on the bare page,
    stayed there: no stylesheet, and a menu naming the private pages."""
    from streamlit.runtime.pages_manager import PagesManager
    from streamlit.runtime.scriptrunner import script_runner
    from streamlit.testing.v1 import AppTest

    bare_page, started = script_runner._mpa_v1, []

    def _another_visitor_was_first(main_script_path):
        started.append(main_script_path)
        PagesManager.uses_pages_directory = False
        bare_page(main_script_path)

    monkeypatch.setattr(script_runner, "_mpa_v1", _another_visitor_was_first)
    at = AppTest.from_file(str(APP_PY), default_timeout=300)
    at.switch_page("pages/10_Trade_Log.py").run()
    assert len(started) == 1, "premise: Streamlit started the page by itself, once"
    assert not at.exception, at.exception
    assert [t.value for t in at.title] == ["Trade Log & Theses"]
    assert [m for m in at.sidebar.markdown if "linkedin.com" in m.value], "app.py did not run"


def test_every_page_draws_its_header_before_it_does_anything_else():
    """The hand-over runs in render_page_header, so whatever a page does before it has
    already happened outside the router: only its imports and its page title may."""
    import ast

    for path in sorted(PAGES_DIR.glob("[0-9]*.py")):
        body = ast.parse(path.read_text(encoding="utf-8")).body
        at = next(i for i, n in enumerate(body) if isinstance(n, ast.Expr)
                  and isinstance(n.value, ast.Call)
                  and ast.unparse(n.value) == "render_page_header()")
        early = [ast.unparse(n).split("(")[0] for n in body[:at]
                 if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)]
        assert early in ([], ["st.set_page_config"]), f"{path.name}: {early} before the header"
