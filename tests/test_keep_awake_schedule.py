"""The keep-awake job runs every hour, off the hour (December 2026).

Streamlit puts an app to sleep after 12 hours without traffic. The job was set for every 3
hours at minute 0, which GitHub's docs name as a busy time, when scheduled runs are delayed
or dropped: from December 1 to 15, 2026 GitHub ran it 25 times instead of 120, up to 28
hours apart.

Every hour did not fix it: GitHub ran the hourly schedule once in its first 16 slots. Each
run now starts the next visit itself (tests/test_keep_awake_starts_its_next_visit.py), and
the schedule stays to restart that chain if a link is ever missed.
"""
from __future__ import annotations

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "keep-awake.yml"


def _crons(text: str) -> "list[str]":
    return re.findall(r"""^\s*-\s*cron:\s*["']([^"']+)["']\s*$""", text, flags=re.M)


def test_the_keep_awake_job_runs_every_hour_and_not_at_minute_0():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^on:\s*$", text, flags=re.M) and "schedule:" in text, (
        "premise: the job is scheduled")
    crons = _crons(text)
    assert len(crons) == 1, crons
    minute, hour, day, month, weekday = crons[0].split()
    assert (hour, day, month, weekday) == ("*", "*", "*", "*"), f"every hour: {crons[0]}"
    assert minute.isdigit() and 1 <= int(minute) <= 59, f"once an hour, not at minute 0: {crons[0]}"
