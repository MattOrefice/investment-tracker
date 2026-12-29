"""Every pip install in the workflows is pinned or reads a requirements file (December
2026).

Every direct dependency of the app is pinned exactly (decided by the owner on October 22,
2026), and CI and the live-data job install from the requirements files. The keep-awake
job installed `playwright` bare, so each scheduled wake could take a release no run had
tried. It names the version its last green run installed now, and this test holds every
workflow to the same rule: each package a `pip install` names is `name==version`, and
the only other thing it may name is a requirements file that exists.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
PINNED = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?==[0-9][A-Za-z0-9.+!-]*")


def _installs() -> "list[tuple[str, list[str]]]":
    """(file, the arguments after `pip install`) for every pip install a workflow runs,
    in a `run:` line or a `run: |` block, with YAML comments left out."""
    found = []
    for path in WORKFLOWS:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                continue
            for m in re.finditer(r"\bpip3? install\b([^;&|#]*)", line):
                found.append((path.name, shlex.split(m[1])))
    return found


def _unpinned(args: "list[str]") -> "list[str]":
    """What one install names that is neither pinned nor a requirements file."""
    bad, i = [], 0
    while i < len(args):
        arg = args[i]
        if arg in ("-r", "--requirement"):
            if i + 1 >= len(args) or not (ROOT / args[i + 1]).is_file():
                bad.append(" ".join(args[i:i + 2]))
            i += 2
            continue
        if not arg.startswith("-") and not PINNED.fullmatch(arg):
            bad.append(arg)
        i += 1
    return bad


def test_every_pip_install_in_the_workflows_is_pinned_or_reads_a_requirements_file():
    installs = _installs()
    # The premise: CI's, the live-data job's and keep-awake's are all found, so the scan
    # is not passing on nothing.
    assert {name for name, _ in installs} >= {"ci.yml", "live-data.yml", "keep-awake.yml"}, installs
    assert [(name, _unpinned(args)) for name, args in installs if _unpinned(args)] == []


def test_keep_awake_installs_the_playwright_its_last_green_run_did():
    assert [args for name, args in _installs() if name == "keep-awake.yml"] == [
        ["playwright==1.66.1"]]


def test_the_rule_tells_a_pin_from_a_bare_name():
    """The check itself: a bare name, a range and a missing requirements file fail."""
    assert _unpinned(["playwright"]) == ["playwright"]
    assert _unpinned(["playwright>=1.66"]) == ["playwright>=1.66"]
    assert _unpinned(["-r", "requirements-missing.txt"]) == ["-r requirements-missing.txt"]
    assert _unpinned(["-q", "playwright==1.66.1", "-r", "requirements.txt"]) == []
