"""Each keep-awake run starts the next visit (December 2026).

GitHub ran the hourly schedule once in its first 16 slots (December 28 to 29, 2026), and
Streamlit puts an app to sleep after 12 hours without traffic, so the schedule cannot keep
the demo awake by itself. The workflow's "next" job runs after the visit, waits on the
keep-awake-timer environment's wait timer (set in the repository's settings, not in the
file), and then dispatches the workflow on main, unless a newer run of it exists. Only the
newest run carries on, so two runs never keep two chains going. The schedule stays, to
restart the chain if a link is ever missed (tests/test_keep_awake_schedule.py).

The step's shell is run here as the runner runs it, with `gh` replaced by a stand-in that
records each call and answers `gh run list` with a given run id.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "keep-awake.yml"
REPO = "example-owner/example-repo"
SEP = "\x1f"


def _text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _block(text: str, header: str, indent: int) -> "list[str]":
    """The lines under `header` at `indent` spaces, up to the next line at that indent or
    less, with comments and blank lines left out."""
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if ln == " " * indent + header]
    assert len(starts) == 1, f"premise: one {header!r} at indent {indent}: {starts}"
    body = []
    for ln in lines[starts[0] + 1:]:
        if ln.strip() and not ln.lstrip().startswith("#") and len(ln) - len(ln.lstrip()) <= indent:
            break
        body.append(ln)
    return [ln.strip() for ln in body if ln.strip() and not ln.lstrip().startswith("#")]


def _jobs(text: str) -> "list[str]":
    return re.findall(r"^  ([A-Za-z0-9_-]+):\s*$", text.split("\njobs:\n", 1)[1], flags=re.M)


def _next_job() -> "list[str]":
    return _block(_text(), "next:", 2)


def _step_script() -> str:
    """The `run: |` block of the "next" job's one step, as the runner's shell receives it."""
    lines = _text().splitlines()
    [start] = [i for i, ln in enumerate(lines) if ln == "  next:"]
    runs = [i for i, ln in enumerate(lines) if i > start and ln.strip() == "run: |"]
    assert runs, "premise: the \"next\" job's step runs a shell block"
    head = lines[runs[0]]
    indent = len(head) - len(head.lstrip())
    body = []
    for ln in lines[runs[0] + 1:]:
        if ln.strip() and len(ln) - len(ln.lstrip()) <= indent:
            break
        body.append(ln)
    return textwrap.dedent("\n".join(body)).strip() + "\n"


def _run_step(tmp_path: Path, newest: str, run_id: str) -> "tuple[list[list[str]], str]":
    """Run the step under `bash -e`, the shell GitHub's runner gives it (its log reads
    `shell: /usr/bin/bash -e {0}`, run 52523942564), with `gh` a shell function that writes
    its arguments to stderr and prints `newest` for `gh run list`.
    PATH names an empty folder, so a real gh cannot be reached if the stand-in were lost."""
    bash = shutil.which("bash")
    assert bash, "premise: a bash to run the step with, as the runner does"
    stand_in = (
        "gh() {\n"
        '  { printf "GH"; for a in "$@"; do printf "\\037%s" "$a"; done; printf "\\n"; } >&2\n'
        '  case "$*" in "run list"*) printf "%s\\n" "$FAKE_NEWEST" ;; esac\n'
        "}\n"
    )
    empty = tmp_path / "no-gh-here"
    empty.mkdir()
    env = dict(os.environ, PATH=str(empty), FAKE_NEWEST=newest, GITHUB_RUN_ID=run_id,
               GITHUB_REPOSITORY=REPO)
    proc = subprocess.run([bash, "-e", "-c", stand_in + _step_script()],
                          env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    calls = [ln.split(SEP)[1:] for ln in proc.stderr.splitlines() if ln.startswith("GH" + SEP)]
    return calls, proc.stdout


LIST_CALL = ["run", "list", "--repo", REPO, "--workflow", "keep-awake.yml", "--limit", "1",
             "--json", "databaseId", "--jq", ".[0].databaseId"]


def test_the_workflow_can_be_dispatched_and_keeps_its_schedule():
    """The "next" job starts its successor through workflow_dispatch, and the schedule stays
    to restart the chain."""
    on = _block(_text(), "on:", 0)
    assert [ln for ln in on if re.fullmatch(r"[a-z_]+:.*", ln)] == [
        "schedule:", "workflow_dispatch: {}"], on


def test_the_next_job_comes_after_the_visit_and_runs_even_when_it_failed():
    assert _jobs(_text()) == ["wake", "next"]
    job = _next_job()
    assert "needs: wake" in job, job
    # !cancelled(), not always(): a failed wake still starts the next visit, a cancelled
    # run starts nothing.
    assert "if: ${{ !cancelled() }}" in job, job
    assert "timeout-minutes: 5" in job, job


def test_the_next_job_waits_on_the_timer_environment_and_makes_no_deployment():
    job = _next_job()
    i = job.index("environment:")
    assert job[i:i + 3] == ["environment:", "name: keep-awake-timer", "deployment: false"], job


def test_the_next_job_may_write_actions_and_nothing_else():
    job = _next_job()
    i = job.index("permissions:")
    assert job[i:i + 2] == ["permissions:", "actions: write"], job
    assert job[i + 2] == "steps:", f"one permission only: {job[i:]}"
    assert "GH_TOKEN: ${{ github.token }}" in job, job


def test_the_newest_run_starts_the_next_visit_on_main(tmp_path):
    calls, out = _run_step(tmp_path, newest="1001", run_id="1001")
    assert calls == [LIST_CALL, ["workflow", "run", "keep-awake.yml", "--repo", REPO,
                                 "--ref", "main"]], calls
    assert "Nothing started" not in out, out


def test_an_older_run_starts_nothing(tmp_path):
    calls, out = _run_step(tmp_path, newest="1002", run_id="1001")
    assert calls == [LIST_CALL], calls
    assert out.strip() == "Run 1002 is newer and carries on. Nothing started.", out


def test_the_stand_in_records_calls_and_answers_run_list(tmp_path, monkeypatch):
    """The harness itself: with the step replaced by known calls, the stand-in records
    them in order, keeps an argument with a space whole, and answers only `gh run list`."""
    monkeypatch.setattr(sys.modules[__name__], "_step_script",
                        lambda: 'x=$(gh run list a); y=$(gh other "two words"); echo "got $x/$y"\n')
    calls, out = _run_step(tmp_path, newest="7", run_id="0")
    assert calls == [["run", "list", "a"], ["other", "two words"]], calls
    assert out.strip() == "got 7/", out
