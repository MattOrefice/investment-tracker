"""Nothing in the repository says these returns meet the GIPS standards (December 2026).

The Performance page's method help, the PDF's methodology, two docs and returns.py called
the daily-linked return "GIPS-compliant". Only a firm or asset owner that meets every
requirement can claim compliance, and a claim made for one method or one portfolio is
barred, so a personal tracker has none to make. The method is described instead.

The scan covers every tracked text file. CHANGELOG.md is history and keeps its entries.
"""
from __future__ import annotations

import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXEMPT = {"CHANGELOG.md", "tests/test_no_gips_claim.py"}
_TEXT = {".py", ".md", ".html", ".txt", ".toml", ".yml", ".yaml", ".json"}


def test_no_tracked_text_file_mentions_the_standards():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.splitlines()
    assert "pages/2_Performance.py" in files
    hits = [f for f in files
            if f not in EXEMPT and pathlib.Path(f).suffix in _TEXT
            and "GIPS" in (ROOT / f).read_text(encoding="utf-8", errors="ignore")]
    assert not hits, hits
