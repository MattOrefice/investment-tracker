"""A page that breaks: the public demo says so in a sentence, and the rest of the site stays.

An unhandled error reached a visitor as Streamlit's own box: a traceback, or on Community
Cloud directions to the app owner's logs, with the sidebar's contact footer never drawn.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SENTENCE = "This page did not finish loading."


def _broken_landing_page(monkeypatch, hide: str, demo: bool = True):
    from streamlit.testing.v1 import AppTest
    import src.asof as asof
    from tests.conftest import _pin_mode
    # Both ways: the local harness runs in personal mode from .env, so a test that only
    # assumed demo mode met the personal book's page there.
    _pin_mode(monkeypatch, "demo" if demo else "personal")
    if not demo:
        monkeypatch.setattr("src.bootstrap.bootstrap_personal_db",
                            lambda: {"unmapped_holdings": None})
        monkeypatch.setattr("src.bootstrap.unmapped_holdings_notice", lambda _check: None)
    monkeypatch.setenv("DEMO_HIDE_ERRORS", hide)

    def _breaks(*_a, **_k):
        raise RuntimeError("the banner broke")

    monkeypatch.setattr(asof, "as_of_banner", _breaks)
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=300).run()


def test_the_demo_says_so_in_a_sentence_and_logs_the_error(monkeypatch, caplog):
    with caplog.at_level(logging.ERROR):
        at = _broken_landing_page(monkeypatch, hide="1")
    assert not at.exception
    assert [e.value for e in at.error] == [
        SENTENCE + " Reload it to try again, or open another page from the menu."]
    assert "the banner broke" not in " ".join(str(m.value) for m in at.markdown)
    assert "the banner broke" in caplog.text, "the traceback is in the log"
    contact = [m.value for m in at.sidebar.markdown if "linkedin.com" in m.value]
    assert len(contact) == 1, "the footer is drawn all the same"


def test_the_personal_book_shows_what_broke(monkeypatch):
    at = _broken_landing_page(monkeypatch, hide="1", demo=False)
    assert ["the banner broke"] == [e.value for e in at.exception]
    assert not at.error


def test_the_suite_still_sees_a_page_break(monkeypatch):
    """conftest turns the sentence off: with it on, ``not at.exception`` would pass over a
    page that shows nothing but an apology."""
    assert os.environ["DEMO_HIDE_ERRORS"] == "0"
    at = _broken_landing_page(monkeypatch, hide="0")
    assert ["the banner broke"] == [e.value for e in at.exception]


@pytest.mark.parametrize("ends", ["st.stop()", "st.rerun(scope='app')"])
def test_a_page_that_stops_or_reruns_is_not_a_failure(monkeypatch, ends):
    """Streamlit ends a run by raising, and app.py must let that through."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("DEMO_HIDE_ERRORS", "1")
    script = f"""
import streamlit as st
from src.ui_helpers import show_page_failure
try:
    if "again" not in st.session_state:
        st.session_state["again"] = True
        {ends}
    st.write("second run")
except Exception as exc:
    show_page_failure(exc)
"""
    at = AppTest.from_string(script, default_timeout=60).run()
    assert not at.exception and not at.error
