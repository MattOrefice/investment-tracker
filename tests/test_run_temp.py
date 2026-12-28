"""A test run removes what it makes in the OS temp directory (#715).

Every interpreter that imported tests/conftest.py made a demo-runtime-cache folder there
and none removed it, and the PDF tests' Chrome left its scoped_dir folders and extension
downloads beside them. One CI-style run at 970ff99 left 8 of those folders (142 MiB), 17
scoped_dir folders (497 MiB) and 51 of Chrome's .tmp files (149 MiB) on December 28, 2026.

Each interpreter's folder is now its own temp folder: the runtime cache sits in it, and so
does CHILD_TEMP, which TMP, TEMP and TMPDIR name for every process it starts, Chrome among
them. It is removed when the interpreter exits: a pytest session, an xdist worker, or a
plain interpreter that imports conftest. A stand-in child makes a scoped_dir folder where
Chrome would.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import tests.conftest as conftest

ROOT = Path(__file__).resolve().parent.parent

# A child process that leaves a folder in its temp directory, as Chrome leaves scoped_dir.
_CHILD = ("import os, tempfile; "
          "os.mkdir(os.path.join(tempfile.gettempdir(), 'scoped_dir715_1'))")


def test_the_runs_children_get_its_own_temp_folder_and_this_process_keeps_the_os_one():
    assert tempfile.gettempdir() == conftest.SYSTEM_TEMP
    assert conftest.RUN_TEMP.parent == Path(conftest.SYSTEM_TEMP)
    assert conftest.CHILD_TEMP.parent == conftest.RUN_TEMP and conftest.CHILD_TEMP.is_dir()
    assert Path(os.environ["DEMO_RUNTIME_CACHE"]).parent == conftest.RUN_TEMP
    assert {name: os.environ[name] for name in ("TMP", "TEMP", "TMPDIR")} == dict.fromkeys(
        ("TMP", "TEMP", "TMPDIR"), str(conftest.CHILD_TEMP))
    seen = subprocess.run([sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"],
                          capture_output=True, text=True, check=True, timeout=120).stdout
    assert Path(seen.strip()) == conftest.CHILD_TEMP


def test_an_interpreter_that_imports_conftest_removes_its_folder_at_exit():
    code = ("import subprocess, sys, tests.conftest as c\n"
            f"subprocess.run([sys.executable, '-c', {_CHILD!r}], check=True)\n"
            "assert (c.CHILD_TEMP / 'scoped_dir715_1').is_dir()\n"
            "print(c.RUN_TEMP)\n")
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                          text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-3000:]
    folder = Path(proc.stdout.strip().splitlines()[-1])
    assert folder.parent == Path(conftest.SYSTEM_TEMP), "under the OS temp, not ours"
    assert folder != conftest.RUN_TEMP
    assert not folder.exists(), f"left behind: {sorted(p.name for p in folder.rglob('*'))}"
    assert "cleanup left entries in use" not in proc.stderr


@pytest.mark.parametrize("workers", [[], ["-n", "1"]], ids=["serial", "xdist-worker"])
def test_a_pytest_session_removes_its_folder_when_it_ends(tmp_path, workers):
    record = tmp_path / "run_temp.txt"
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_records_its_temp.py").write_text(
        "import os, subprocess, sys\n"
        "def test_records_its_temp():\n"
        "    import tests.conftest as c\n"
        f"    subprocess.run([sys.executable, '-c', {_CHILD!r}], check=True)\n"
        "    assert (c.CHILD_TEMP / 'scoped_dir715_1').is_dir()\n"
        "    with open(os.environ['RUN_TEMP_RECORD'], 'w') as f:\n"
        "        f.write(str(c.RUN_TEMP))\n", encoding="utf-8")
    env = {**os.environ, "RUN_TEMP_RECORD": str(record)}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tests.conftest",
         "-c", str(tmp_path / "pytest.ini"), "--rootdir", str(tmp_path), *workers,
         str(tmp_path / "test_records_its_temp.py")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-3000:]
    folder = Path(record.read_text(encoding="utf-8"))
    assert folder.parent == Path(conftest.SYSTEM_TEMP) and folder != conftest.RUN_TEMP
    assert not folder.exists(), f"left behind: {sorted(p.name for p in folder.rglob('*'))}"
