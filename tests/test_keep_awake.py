"""scripts/keep_awake.py on fake pages (December 2026).

Streamlit Cloud shows the app inside an iframe, and the script looked for the app on the
outer page only: every wake that worked was reported as "clicked wake button but app never
rendered" (the 13 failures of December 1 to 15), and a page with no wake button five
seconds in was called awake whatever it showed. The fakes are laid out as Streamlit Cloud
is: the wake button on the outer page, the app in a frame inside it. CI does not install
Playwright, so the script's logic takes a page and the browser starts only in main().
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "keep_awake.py"


def _load():
    spec = importlib.util.spec_from_file_location("keep_awake_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ka = _load()


class _Locator:
    def __init__(self, visible, on_click=None):
        self._visible, self._on_click = visible, on_click

    def count(self):
        return 1 if self._visible() else 0

    @property
    def first(self):
        return self

    def click(self):
        self._on_click()


class _Frame:
    def __init__(self, page, inner: bool):
        self.page, self.inner = page, inner

    def locator(self, selector):
        return _Locator(lambda: self.inner and selector == ka.APP_SELECTOR
                        and self.page.app_shown())

    def get_by_role(self, role, name=None):
        return _Locator(lambda: not self.inner and role == "button"
                        and name == ka.WAKE_BUTTON_NAME and self.page.button_shown(),
                        on_click=self.page.click)


class FakePage:
    """The app's page on a clock that moves only when the visit waits.

    ``app_at``: when the app shows, on an awake page (None: never).
    ``button_at``: when the wake button shows, on a sleeping page (None: never).
    ``after_click``: how long after the click the app shows (None: never)."""

    def __init__(self, app_at=None, button_at=None, after_click=None):
        self.now = 0.0
        self.app_at, self.button_at, self.after_click = app_at, button_at, after_click
        self.clicked_at = None
        self.clicks = 0
        self.seen_at = None
        self.outer, self.inner = _Frame(self, inner=False), _Frame(self, inner=True)

    @property
    def main_frame(self):
        return self.outer

    @property
    def frames(self):
        return [self.outer, self.inner]

    def clock(self):
        return self.now

    def wait_for_timeout(self, ms):
        self.now += ms / 1000

    def click(self):
        self.clicks += 1
        self.clicked_at = self.now

    def app_shown(self):
        if self.clicked_at is not None:
            shown = self.after_click is not None and self.now >= self.clicked_at + self.after_click
        else:
            shown = self.app_at is not None and self.now >= self.app_at
        if shown and self.seen_at is None:
            self.seen_at = self.now
        return shown

    def button_shown(self):
        return (self.clicked_at is None and self.button_at is not None
                and self.now >= self.button_at)


def _visit(page):
    return ka.visit(page, clock=page.clock)


def test_the_fake_is_laid_out_as_streamlit_cloud_is():
    """Premise: on an awake page the app is in the inner frame, never on the outer page,
    so a check of the outer page alone cannot see it."""
    page = FakePage(app_at=0)
    assert page.outer.locator(ka.APP_SELECTOR).count() == 0
    assert page.inner.locator(ka.APP_SELECTOR).count() == 1


@pytest.mark.parametrize("name, make, code, starts, clicks, until", [
    ("awake", lambda: FakePage(app_at=0), 0, "OK — app awake", 0, 0),
    ("slow", lambda: FakePage(app_at=20), 0, "OK — app awake", 0, 20),
    ("asleep", lambda: FakePage(button_at=0, after_click=30), 0, "WAKE — app was asleep", 1, 30),
    ("a wake button that comes late", lambda: FakePage(button_at=12, after_click=40), 0,
     "WAKE — app was asleep", 1, 52),
], ids=["awake", "slow", "asleep", "late-button"])
def test_it_passes_once_it_has_seen_the_app_and_stayed(name, make, code, starts, clicks, until):
    page = make()
    got, line = _visit(page)
    assert (got, line.startswith(starts), page.clicks) == (code, True, clicks), (name, line)
    assert page.seen_at == pytest.approx(until), "seen as soon as it showed"
    assert page.now - page.seen_at >= ka.STAY_S, "it stays after seeing the app, so the visit counts"


def test_with_nothing_at_all_it_fails_after_the_find_window():
    page = FakePage()
    code, line = _visit(page)
    assert code == 1 and line.startswith("FAIL — neither the app nor the wake button")
    assert page.clicks == 0 and ka.FIND_S <= page.now < ka.FIND_S + 2


def test_a_wake_that_never_finishes_fails_after_the_wake_window():
    page = FakePage(button_at=0, after_click=None)
    code, line = _visit(page)
    assert code == 1 and line.startswith("FAIL — clicked the wake button; the app did not appear")
    assert page.clicks == 1 and ka.WAKE_S <= page.now - page.clicked_at < ka.WAKE_S + 2


@pytest.mark.parametrize("kwargs, code", [
    ({"app_at": 59}, 0), ({"app_at": 61}, 1),
    ({"button_at": 59, "after_click": 10}, 0), ({"button_at": 61, "after_click": 10}, 1),
    ({"button_at": 0, "after_click": 179}, 0), ({"button_at": 0, "after_click": 181}, 1),
])
def test_the_windows_are_sixty_and_one_hundred_eighty_seconds(kwargs, code):
    assert (ka.FIND_S, ka.WAKE_S) == (60, 180)
    assert _visit(FakePage(**kwargs))[0] == code


def test_it_imports_without_playwright_and_starts_the_browser_only_in_main(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    module = _load()
    page = FakePage(app_at=0)
    assert module.visit(page, clock=page.clock)[0] == 0
    with pytest.raises(ImportError):
        module.main()
