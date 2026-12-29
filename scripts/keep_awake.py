"""
Keeps the public Streamlit Cloud demo awake by visiting it with a real
headless browser (Chromium via Playwright) and clicking the wake button
if the app has gone to sleep.

Why a real browser? Streamlit Community Cloud's free tier sleeps an app
after ~12h of inactivity. A plain HTTP GET does NOT wake it — the request
gets a 200 static shell while the Python backend stays asleep. Only a real
browser that runs the page JS and opens the app's WebSocket counts as
activity and resets the idle timer (and, if already asleep, exposes the
"Yes, get this app back up!" wake button).

Streamlit Cloud shows the app inside an iframe (title "streamlitApp", src
"/~/+/"), so the app's [data-testid="stApp"] is never on the outer page. The
script looked there only. Every wake that worked was reported as "clicked wake
button but app never rendered", which is what the 13 failures of December 1 to
15, 2026 were. And when no wake button showed within five seconds it said "app
already awake", whatever was on the page. It now reads every frame, and passes
only once it has seen the app.

This script is run on a cron schedule by .github/workflows/keep-awake.yml.

Usage (from repo root):
    python scripts/keep_awake.py

Requirements:
    pip install playwright, at the version .github/workflows/keep-awake.yml pins
    python -m playwright install chromium

Playwright is imported only where the browser starts (main), so the logic below
runs, and is tested, on fake pages without it: CI's test job does not install it.

Exit codes:
    0  the app was seen (awake already, or woken), and the visit stayed STAY_S
       more seconds so that it counts as traffic
    1  navigation failed, neither the app nor the wake button appeared within
       FIND_S, or the app did not follow the wake button within WAKE_S
"""

import sys
import time

APP_URL = "https://mattorefice-investment.streamlit.app/"

# A real desktop UA so Streamlit Cloud treats us like a normal browser and
# follows its auth redirect (303) cleanly.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

NAV_TIMEOUT_MS = 120_000   # a cold wake is slow
FIND_S = 60                # wait this long for the app or the wake button
WAKE_S = 180               # after clicking wake, wait this long for the app
STAY_S = 5                 # stay this long once the app is seen, so the visit counts
POLL_MS = 1_000

APP_SELECTOR = '[data-testid="stApp"]'   # Streamlit mounts it once the app runs
WAKE_BUTTON_NAME = "Yes, get this app back up!"


def look(page):
    """What the page shows, read in every frame: ("app", None) when any frame holds the
    app, ("button", the wake button) when none does and a frame holds the button, else
    (None, None). A frame that goes away while it is read (the page reloads after a
    wake) is passed over; the next look reads the new one."""
    button = None
    try:
        frames = list(page.frames)
    except Exception:
        return None, None
    for frame in frames:
        try:
            if frame.locator(APP_SELECTOR).count() > 0:
                return "app", None
            if button is None:
                found = frame.get_by_role("button", name=WAKE_BUTTON_NAME)
                if found.count() > 0:
                    button = found.first
        except Exception:
            continue
    return ("button", button) if button is not None else (None, None)


def wait_for(page, wanted, timeout_s, clock=time.monotonic):
    """look() until it shows one of ``wanted`` ("app", "button"), for up to timeout_s.
    Returns look()'s answer, or (None, None) when the time runs out."""
    deadline = clock() + timeout_s
    while True:
        kind, button = look(page)
        if kind in wanted:
            return kind, button
        if clock() >= deadline:
            return None, None
        page.wait_for_timeout(POLL_MS)


def visit(page, clock=time.monotonic):
    """The visit, on a page that has loaded APP_URL: (exit code, the line to print).

    Waits up to FIND_S for the app or the wake button. The button is clicked, and the
    app then waited for up to WAKE_S. Once the app is seen the visit stays STAY_S more
    seconds and passes. Neither appearing, or the app not following the button, fails."""
    kind, button = wait_for(page, ("app", "button"), FIND_S, clock)
    if kind is None:
        return 1, f"FAIL — neither the app nor the wake button appeared within {FIND_S} s"
    woke = kind == "button"
    if woke:
        button.click()
        kind, _ = wait_for(page, ("app",), WAKE_S, clock)
        if kind is None:
            return 1, f"FAIL — clicked the wake button; the app did not appear within {WAKE_S} s"
    page.wait_for_timeout(STAY_S * 1_000)
    if woke:
        return 0, f"WAKE — app was asleep; woke it, saw it, and stayed {STAY_S} s"
    return 0, f"OK — app awake; saw it and stayed {STAY_S} s"


def main() -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_context(user_agent=USER_AGENT).new_page()
            try:
                page.goto(APP_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            except Exception as exc:  # navigation never completed — real failure
                print(f"FAIL — navigation to {APP_URL} failed: {exc}")
                return 1
            code, line = visit(page)
            print(line)
            return code
        finally:
            browser.close()


if __name__ == "__main__":
    sys.exit(main())
