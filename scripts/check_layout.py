"""
Checks the layout of every page of a running app in a real browser, and saves a picture of
each. Run it after a change to a page or to assets/site.css, then look at the pictures.

A picture shrunk to fit a screen hides a label that runs into its neighbour, a figure cut
off by two pixels and a phone page that slides sideways. This found six of those on pages
that had been looked at (December 2026). It reports:

    an exception
    a page that scrolls sideways
    text printed over other text
    text cut off by its box, by its chart's edge or by the edge of the page
    a line of a chart drawn through one of its labels
    a column with no width, whose figures are on the page and nowhere to be seen
    a table wider than its column, except in a narrow window, where it scrolls

Usage (from repo root), with the app already running:
    python scripts/check_layout.py [--port 8501] [--out DIR] [--sizes 3408x1640,390x844] [Page ...]

The pages are the ones in the app's own menu. The exit code is 1 if it finds anything. The
pictures go to a new temporary folder unless --out names one. The personal book's hold its
figures: keep them out of the repo.

Requirements:
    pip install playwright
    python -m playwright install chromium
"""

import argparse
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

# The owner's monitor (2,560 pixels at 75% zoom), the same monitor at 100%, the first width
# with two columns, a laptop, and a phone.
SIZES = "3408x1640,2560x1440,1700x1000,1440x900,390x844"
TABLES_SCROLL_BELOW = 1300      # assets/site.css: under this width a table may scroll
TALLEST = 30000                 # Chromium draws no taller picture

SETTLED = """() => {
  const app = document.querySelector('[data-testid="stApp"]');
  const main = document.querySelector('[data-testid="stMain"]');
  return !!app && !!main && app.getAttribute('data-test-script-state') === 'notRunning'
    && main.innerText.length > 300
    && !document.querySelector('[data-testid="stSkeleton"], [data-stale="true"]');
}"""

FAULTS = r"""() => {
  const main = document.querySelector('[data-testid="stMain"]');
  const page = main.getBoundingClientRect(), found = [];
  const say = (what, ...parts) => found.push(what + ': ' + parts.map(p =>
    typeof p === 'number' ? Math.round(p) : '"' + p.trim().slice(0, 48) + '"').join(', '));

  // On screen: not hidden, not in a closed expander, not a label kept for a screen reader.
  const onScreen = element => {
    if (element.closest('details:not([open])') && !element.closest('summary')) return false;
    for (let e = element; e && e !== main; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.visibility === 'hidden' || s.display === 'none' || +s.opacity === 0) return false;
      if ((s.overflow !== 'visible' || s.clip !== 'auto' || s.clipPath !== 'none')
          && (e.offsetWidth <= 2 || e.offsetHeight <= 2)) return false;
    }
    return true;
  };

  // Every line of text, with the box it fills and, inside a scrolling table, what shows of it.
  const lines = [], text = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  while (text.nextNode()) {
    const said = text.currentNode.textContent, inside = text.currentNode.parentElement;
    if (!said.trim() || inside.closest('style, script, [data-testid="stDataFrame"], .modebar, '
        + '.katex-mathml, [data-testid="stElementToolbar"]') || !onScreen(inside)) continue;
    const range = document.createRange();
    range.selectNodeContents(text.currentNode);
    const table = inside.closest('[data-testid="stTable"]');
    for (const box of range.getClientRects()) {
      if (box.width > 1 && box.height > 1)
        lines.push({said, inside, table, x: box.left, y: box.top, right: box.right, foot: box.bottom});
    }
  }
  lines.sort((a, b) => a.y - b.y);
  lines.forEach((a, i) => {
    for (let j = i + 1; j < lines.length && lines[j].y < a.foot; j++) {
      const b = lines[j];
      const across = Math.min(a.right, b.right) - Math.max(a.x, b.x);
      const down = Math.min(a.foot, b.foot) - Math.max(a.y, b.y);
      if (a.inside !== b.inside && across > 2
          && down > 0.35 * Math.min(a.foot - a.y, b.foot - b.y))
        say('text over text', a.said, b.said, a.x, a.y + main.scrollTop);
    }
    if (!a.table && (a.right > page.right + 1 || a.x < page.left - 1))
      say('past the edge of the page', a.said, a.x, a.right);
  });

  for (const e of main.querySelectorAll('*')) {
    if (e.children.length || !e.textContent.trim() || !e.clientWidth || !onScreen(e)) continue;
    if (e.scrollWidth > e.clientWidth + 1 && ['hidden', 'clip'].includes(getComputedStyle(e).overflowX))
      say('cut off', e.textContent, e.clientWidth, e.scrollWidth);
  }
  for (const chart of main.querySelectorAll('svg.main-svg')) {
    const edge = chart.getBoundingClientRect();
    for (const label of chart.querySelectorAll('text')) {
      const b = label.getBoundingClientRect();
      if (b.width && (b.right > edge.right + 1.5 || b.left < edge.left - 1.5
                      || b.bottom > edge.bottom + 1.5 || b.top < edge.top - 1.5))
        say("past its chart's edge", label.textContent, b.left - edge.left, b.right - edge.right);
    }
  }
  // A label with a series drawn through it. Each line is walked four pixels at a time.
  for (const chart of main.querySelectorAll('.js-plotly-plot')) {
    const labels = [...chart.querySelectorAll('.textpoint text, .annotation text')]
      .map(t => [t.textContent, t.getBoundingClientRect()]).filter(([, b]) => b.width);
    for (const line of labels.length ? chart.querySelectorAll('.scatterlayer path.js-line') : []) {
      const place = line.getScreenCTM(), long = line.getTotalLength(), crossed = new Map();
      for (let along = 0; along < long; along += 4) {
        const p = line.getPointAtLength(along).matrixTransform(place);
        for (const [said, b] of labels)
          if (p.x > b.left + 1 && p.x < b.right - 1 && p.y > b.top + 3 && p.y < b.bottom - 3)
            crossed.set(said, (crossed.get(said) || 0) + 1);
      }
      for (const [said, times] of crossed) if (times > 1) say('a line through a label', said);
    }
  }
  for (const table of main.querySelectorAll('[data-testid="stTable"]')) {
    if (!onScreen(table)) continue;
    for (const heading of table.querySelectorAll('thead th'))
      if (heading.textContent.trim() && heading.clientWidth < 2)
        say('a column with no width', heading.textContent);
    const box = [table, ...table.querySelectorAll('*')].find(e =>
      e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'visible');
    if (box && innerWidth >= SCROLL_BELOW)
      say('a table wider than its column', table.textContent, box.clientWidth, box.scrollWidth);
  }
  if (main.scrollWidth > main.clientWidth) say('scrolls sideways', main.scrollWidth - main.clientWidth);
  for (const e of document.querySelectorAll('[data-testid="stException"]')) say('exception', e.innerText);
  return [found, main.scrollHeight];
}""".replace("SCROLL_BELOW", str(TABLES_SCROLL_BELOW))


def _settle(page, still: int = 5, tries: int = 300) -> None:
    """Wait until the script has finished and nothing has been redrawn for two seconds."""
    seen = 0
    for _ in range(tries):
        time.sleep(0.4)
        seen = seen + 1 if page.evaluate(SETTLED) else 0
        if seen == still:
            return
    raise TimeoutError(f"{page.url} did not finish loading")


def main() -> int:
    ask = argparse.ArgumentParser(description="Check every page's layout in a real browser.")
    ask.add_argument("pages", nargs="*", help="names from the address bar, Home for the first page")
    ask.add_argument("--port", type=int, default=8501)
    ask.add_argument("--sizes", default=SIZES)
    ask.add_argument("--out", type=Path, default=None)
    asked = ask.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")        # a page prints signs a Windows console lacks
    out = asked.out or Path(tempfile.mkdtemp(prefix="layout-"))
    out.mkdir(parents=True, exist_ok=True)
    site, faults = f"http://localhost:{asked.port}/", 0

    with sync_playwright() as p:
        browser = p.chromium.launch()
        home = browser.new_page(viewport={"width": 1440, "height": 900})
        home.goto(site, wait_until="domcontentloaded")
        _settle(home)
        menu = home.eval_on_selector_all('[data-testid="stSidebarNavLink"]',
                                         "links => links.map(a => a.pathname.slice(1))")
        home.close()
        pages = asked.pages or ["Home", *(name for name in menu if name)]
        for size in asked.sizes.split(","):
            width, height = map(int, size.split("x"))
            for name in pages:
                page = browser.new_page(viewport={"width": width, "height": height})
                page.goto(site + ("" if name == "Home" else name), wait_until="domcontentloaded")
                _settle(page)
                # As tall as the page is, so every chart is drawn and the picture has all of it.
                _, tall = page.evaluate(FAULTS)
                page.set_viewport_size({"width": width, "height": min(TALLEST, max(height, tall + 30))})
                time.sleep(1.5)
                _settle(page, still=3)
                found, tall = page.evaluate(FAULTS)
                page.screenshot(path=str(out / f"{name}_{width}.png"))
                print(f"{size:>10}  {name:24} {'ok' if not found else len(found)}", flush=True)
                for fault in found[:12]:
                    print(f"{'':12}{fault}", flush=True)
                faults += len(found)
                page.close()
        browser.close()
    print(f"{faults or 'No'} fault{'s' if faults != 1 else ''}. Pictures: {out}")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
