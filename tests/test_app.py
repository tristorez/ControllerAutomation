"""The web app's screens, driven without a browser.

Each screen is rendered against a copy of the two-month rehearsal workspace. A screen that
raises an error fails here, on Windows and on Mac, before anyone opens it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from monthend import service  # noqa: E402
from monthend.settings import get_settings  # noqa: E402

UI = Path(__file__).resolve().parent.parent / "app" / "ui.py"
SCREENS = ["run_page", "summary_page", "exceptions_page", "bank_page", "invoices_page", "report_page", "setup_page"]


def _screen(name: str, ui: str, month: tuple[str, str] | None) -> None:
    """Runs inside the test browser: load the app's file and draw one screen."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if month:
        st.session_state.setdefault("month_choice", tuple(month))
    getattr(module, name)()


@pytest.fixture()
def app_workspace(rehearsal, tmp_path, monkeypatch):
    """A copy of the rehearsal workspace, so saving a decision here changes nothing for other tests."""
    copy = tmp_path / "workspace"
    shutil.copytree(rehearsal.settings.workspace, copy)
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(copy))
    monkeypatch.setenv("MONTHEND_USE_AI", "0")
    return copy


def _open(name: str, month: str | None) -> AppTest:
    choice = ("lakeshore-clinic", month) if month else None
    at = AppTest.from_function(_screen, kwargs={"name": name, "ui": str(UI), "month": choice}, default_timeout=60)
    return at.run()


@pytest.mark.parametrize("name", SCREENS)
@pytest.mark.parametrize("month", ["2026-09", "2026-10"])
def test_every_screen_draws_for_both_months(app_workspace, name, month):
    at = _open(name, month)
    assert not at.exception, [str(e.value) for e in at.exception]
    assert not at.error, [e.value for e in at.error]


@pytest.mark.parametrize("name", SCREENS)
def test_every_screen_draws_before_any_month_has_been_run(tmp_path, monkeypatch, name):
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "empty"))
    at = _open(name, None)
    assert not at.exception, [str(e.value) for e in at.exception]


def test_the_whole_app_starts(app_workspace):
    at = AppTest.from_file(str(UI), default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "Run a month"
    assert at.sidebar.selectbox[0].value == ("lakeshore-clinic", "2026-10")      # the latest month is chosen


def test_summary_shows_the_cover_note_for_reference_only(app_workspace):
    at = _open("summary_page", "2026-10")
    text = " ".join(str(element.value) for element in list(at.caption) + list(at.markdown))
    assert "Nothing in it changes a figure" in text
    assert "Billed above contract" in text and "110.00" in text


def test_saving_a_decision_updates_the_month(app_workspace):
    at = _open("exceptions_page", "2026-10")
    table = at.dataframe[0].value
    title = table["Exception"][0]
    assert table["Status"][0] == "New"
    at.selectbox[0].set_value("Accepted")
    at.text_area[0].input("Agreed with the vendor for this quarter.")
    at.button[0].click().run()
    assert not at.exception, [str(e.value) for e in at.exception]

    settings = get_settings(workspace=app_workspace)
    result = service.load_result(settings, "lakeshore-clinic", "2026-10")
    finding = next(f for f in result.report.exceptions if f.title == title)
    assert finding.status == "Accepted" and finding.note == "Agreed with the vendor for this quarter."
    # It stays on the list (accepting never hides it), and the screen says what was saved.
    assert any("Saved as Accepted" in str(element.value) for element in at.success)
    # The month's workbook was rewritten with the decision in it.
    import io

    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(service.month_output(settings, result, "workbook")))
    cells = [str(cell.value) for row in book["Exceptions"].iter_rows() for cell in row if cell.value]
    assert "Agreed with the vendor for this quarter." in cells


def test_a_finished_run_leaves_the_run_page_free(app_workspace, rehearsal):
    """Regression: a finished run's id used to be restored from the page address, trapping the Run page."""
    settings = get_settings(workspace=app_workspace)
    run_id = service.start_run(settings, Path(rehearsal.october.source))
    import time

    for _ in range(600):
        status = service.get_status(settings, run_id)
        if status and status.state != "running":
            break
        time.sleep(0.1)
    assert status.state == "done", status.error
    assert (status.clinic_key, status.month) == ("lakeshore-clinic", "2026-10")
    at = AppTest.from_file(str(UI), default_timeout=60)
    at.query_params["run"] = run_id
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert "run" not in at.session_state
    assert run_id in at.session_state["finished_runs"]
    assert at.title[0].value == "Summary"          # it went on to the month's summary
