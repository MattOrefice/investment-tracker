"""Frontier helpers, staleness surface, read-only loaders, and the refresh
tool's four-state reporting.

Expectations are literals and injected values — never the modules' own
constants read back — so no test here restates its implementation.
"""
from __future__ import annotations

import pathlib
import sys
from datetime import date, timedelta

import pandas as pd
import pytest

_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from src.asof import staleness_note  # noqa: E402


# ── staleness_note ─────────────────────────────────────────────────────────────

# The age is counted from New York's date (asof.today_et). The two tests below staged
# their frontier from the machine's date, a day ahead on a UTC machine from 00:00 UTC
# until midnight in New York. There the first read 9 days against a 45-day threshold,
# no boundary at all, and the second read 44, one day inside the threshold it names
# (#493). Both are staged from New York's date, on a pinned UTC machine in the morning
# and in the evening (the new_york_day fixture).

def test_staleness_note_fresh_returns_none(new_york_day):
    """Fresh data renders nothing, through the threshold's last day, and the day after
    it renders the note: both sides of the boundary."""
    assert staleness_note("X", new_york_day - timedelta(days=10), 45) is None
    assert staleness_note("X", new_york_day - timedelta(days=45), 45) is None
    past = staleness_note("X", new_york_day - timedelta(days=46), 45)
    assert past is not None and "(46 days ago)" in past


def test_staleness_note_at_threshold_is_still_fresh(new_york_day):
    """Exactly 45 days old at a 45-day threshold. That it is 45 to the day, and not one
    day inside, is read off the note the same frontier gets at a 44-day threshold."""
    frontier = new_york_day - timedelta(days=45)
    assert staleness_note("X", frontier, 45) is None
    assert "(45 days ago)" in staleness_note("X", frontier, 44)


def test_staleness_note_fires_with_day_count_and_date(monkeypatch, new_york_day):
    """The 2026-09-25 audit's one wording: the end date, its age, and that the end
    is this app's last refresh, never a claim about the source's publication. The
    maintainer's command renders in personal mode only.

    The age is counted from New York's date. The frontier was staged from the machine's
    date, a day ahead on a UTC machine from 00:00 UTC until midnight in New York, where
    the note then read 132 days (#493). It is staged from New York's date, on a pinned
    UTC machine in the morning and in the evening (the new_york_day fixture)."""
    import src.config as config
    from src.asof import format_long_date
    frontier = new_york_day - timedelta(days=133)
    monkeypatch.setattr(config, "IS_DEMO", False)
    note = staleness_note("Fama-French factor", frontier, 70)
    assert note.startswith(f"Fama-French factor data ends {format_long_date(frontier)} "
                           "(133 days ago), as of this app's last refresh.")
    assert "tools/refresh_market_data.py" in note
    assert "publication" not in note and "refresh cycle" not in note
    monkeypatch.setattr(config, "IS_DEMO", True)
    demo = staleness_note("Fama-French factor", frontier, 70)
    assert demo == (f"Fama-French factor data ends {format_long_date(frontier)} "
                    "(133 days ago), as of this app's last refresh.")


def test_staleness_note_missing_frontier_is_loud_not_none():
    """Absence must never present as freshness."""
    note = staleness_note("Trailing P/E", None, 45)
    assert note is not None and "missing or unreadable" in note
    import src.config as config
    if config.IS_DEMO:
        assert "tools/" not in note, "no maintainer command renders on the public demo"


# ── frontier helpers read the DATA, not mtime ─────────────────────────────────

def test_factor_frontier_reads_last_data_row(tmp_path, monkeypatch):
    import src.factors as factors

    csv = tmp_path / "ff.csv"
    pd.DataFrame(
        {"Mkt-RF": [0.01, 0.02], "RF": [0.0, 0.0]},
        index=pd.to_datetime(["2026-01-05", "2026-02-06"]),
    ).to_csv(csv)
    monkeypatch.setitem(factors._FACTOR_CONFIG, "us", {"cache": csv, "url": "unused"})
    assert factors.factor_frontier("us") == date(2026, 2, 6)


def test_cape_frontier_reads_last_data_row(tmp_path, monkeypatch):
    import src.shiller as shiller

    csv = tmp_path / "cape.csv"
    pd.DataFrame(
        {"date": ["2026-04-01", "2026-05-01"], "cape": [39.1, 40.9]}
    ).to_csv(csv, index=False)
    monkeypatch.setattr(shiller, "_CACHE_CSV", csv)
    assert shiller.cape_frontier() == date(2026, 5, 1)


def test_trailing_pe_frontier_uses_month_column(tmp_path, monkeypatch):
    import src.trailing_pe as tpe

    csv = tmp_path / "pe.csv"
    pd.DataFrame({
        "date": ["2026-06-01", "2026-07-01"],
        "pe": [28.1, 28.9],
        "obs_date": ["2026-06-15", "2026-07-21"],
        "earnings_through": ["2026-03-01", "2026-03-01"],
    }).to_csv(csv, index=False)
    monkeypatch.setattr(tpe, "_CACHE_CSV", csv)
    # Month-start basis (matches cape_frontier), NOT the fresher obs_date.
    assert tpe.trailing_pe_frontier() == date(2026, 7, 1)


# ── loaders are read-only and fail loud on a missing committed file ───────────

@pytest.mark.parametrize("setup", [
    ("factors", "us"),
    ("shiller", None),
    ("trailing_pe", None),
])
def test_loader_raises_pointing_at_the_tool_when_file_missing(setup, tmp_path, monkeypatch):
    kind, region = setup
    missing = tmp_path / "absent.csv"
    if kind == "factors":
        import src.factors as m
        monkeypatch.setitem(m._FACTOR_CONFIG, "us", {"cache": missing, "url": "unused"})
        call = lambda: m.load_factors(region)
    elif kind == "shiller":
        import src.shiller as m
        monkeypatch.setattr(m, "_CACHE_CSV", missing)
        call = m.get_cape_series
    else:
        import src.trailing_pe as m
        monkeypatch.setattr(m, "_CACHE_CSV", missing)
        call = m.get_trailing_pe
    with pytest.raises(FileNotFoundError, match="refresh_market_data"):
        call()


# ── the tool's four distinct outcomes ─────────────────────────────────────────

def _fake_target(tmp_path, fetch, name="t.csv"):
    path = tmp_path / name
    frame = pd.DataFrame({"date": ["2026-08-01"], "v": [1.0]})

    def write(df):
        df.to_csv(path, index=False)

    def frontier():
        return date(2026, 8, 1) if path.exists() else None

    return path, (path, fetch or (lambda: frame), write, frontier), frame


def test_tool_reports_refreshed_on_success(tmp_path, monkeypatch, capsys):
    import tools.refresh_market_data as tool

    path, target, _ = _fake_target(tmp_path, None)
    monkeypatch.setattr(tool, "_TARGETS", {"fake": target})
    failures = tool.refresh(["fake"])
    out = capsys.readouterr().out
    assert failures == 0
    assert "REFRESHED" in out and path.exists()


def test_tool_reports_fetch_failed_distinctly(tmp_path, monkeypatch, capsys):
    import tools.refresh_market_data as tool

    def boom():
        raise ConnectionError("dartmouth down")

    path, target, _ = _fake_target(tmp_path, boom)
    monkeypatch.setattr(tool, "_TARGETS", {"fake": target})
    failures = tool.refresh(["fake"])
    out = capsys.readouterr().out
    assert failures == 1
    assert "FETCH FAILED" in out and "file untouched" in out
    assert "WRITE FAILED" not in out
    assert not path.exists()


def test_tool_reports_write_failed_without_masking_the_successful_fetch(
    tmp_path, monkeypatch, capsys
):
    """The defect the old in-loader refresh had: a blocked write reported
    'refresh failed ... using cached data' and silently discarded the fetched
    frame. The tool must say the fetch SUCCEEDED, what was fetched, and that
    the write — a local problem — is what failed."""
    import tools.refresh_market_data as tool

    path, (p, fetch, _write, frontier), frame = _fake_target(tmp_path, None)

    def blocked_write(df):
        raise PermissionError("read-only filesystem")

    monkeypatch.setattr(tool, "_TARGETS", {"fake": (p, fetch, blocked_write, frontier)})
    failures = tool.refresh(["fake"])
    out = capsys.readouterr().out
    assert failures == 1
    assert "WRITE FAILED" in out
    assert "fetched 1 rows through 2026-08-01 successfully" in out
    assert "could not write" in out
    assert "FETCH FAILED" not in out


def _target_on_file(tmp_path, fetched_through, on_file=date(2026, 10, 1)):
    """A target whose file ends ``on_file`` (None: no file yet) and whose source answers
    with data through ``fetched_through``."""
    path = tmp_path / "t.csv"
    if on_file is not None:
        path.write_text("on file")
    frame = pd.DataFrame({"date": pd.to_datetime([fetched_through]), "v": [1.0]})
    return path, (path, lambda: frame, lambda df: path.write_text("written"), lambda: on_file)


def test_tool_refuses_data_that_ends_before_the_files(tmp_path, monkeypatch, capsys):
    """CAPE's fallback was Yale's old copy, which ends in September 2023. Behind a source
    that had stopped answering, it would have replaced three years of readings and been
    reported as a refresh."""
    import tools.refresh_market_data as tool

    path, target = _target_on_file(tmp_path, "2023-09-01")
    monkeypatch.setattr(tool, "_TARGETS", {"fake": target})
    assert tool.refresh(["fake"]) == 1
    out = capsys.readouterr().out
    assert "REFUSED" in out and "ends 2023-09-01, before the file's 2026-10-01" in out
    assert "file untouched" in out and "REFRESHED" not in out
    assert path.read_text() == "on file"


@pytest.mark.parametrize("fetched_through, on_file", [
    ("2026-10-01", date(2026, 10, 1)),      # the same end: a revision
    ("2026-11-01", date(2026, 10, 1)),      # a later one
    ("2023-09-01", None),                   # nothing on file to take away
])
def test_tool_takes_data_that_ends_no_earlier(tmp_path, monkeypatch, capsys,
                                              fetched_through, on_file):
    import tools.refresh_market_data as tool

    path, target = _target_on_file(tmp_path, fetched_through, on_file)
    monkeypatch.setattr(tool, "_TARGETS", {"fake": target})
    assert tool.refresh(["fake"]) == 0
    assert path.read_text() == "written" and "REFUSED" not in capsys.readouterr().out


def test_every_targets_end_is_a_date_the_tool_can_compare():
    """The refusal reads a fetched frame's end off the frame. Each committed file, read
    back as its fetch would give it, has the end its frontier reports."""
    import src.factors as factors
    import src.shiller as shiller
    import src.trailing_pe as trailing_pe
    import tools.refresh_market_data as tool
    frames = {
        "ff_us": factors.load_factors("us"),
        "ff_developed_exus": factors.load_factors("developed_exus"),
        "ff_umd": factors.load_umd_factor(),
        "beme": factors.load_beme_breakpoints(),
        "cape": shiller.get_cape_readings().reset_index(names="date"),
        "pe": trailing_pe.get_trailing_pe(),
    }
    assert set(frames) == set(tool._TARGETS)
    for key, frame in frames.items():
        end, frontier = tool._frontier_of(frame), tool._TARGETS[key][3]()
        assert end == frontier.isoformat(), key
        assert not tool._ends_before(end, frontier)
        assert tool._ends_before(end, frontier + timedelta(days=1)), key
