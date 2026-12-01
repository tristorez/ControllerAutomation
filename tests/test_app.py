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
SCREENS = ["run_page", "summary_page", "exceptions_page", "report_page", "bank_page", "invoices_page", "contracts_page",
           "setup_page"]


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


def _decide(at: AppTest, status: str, note: str) -> AppTest:
    """Fill in the decision for the exception on screen and save it."""
    next(radio for radio in at.radio if radio.label == "Status").set_value(status)
    at.text_area[0].input(note)
    next(button for button in at.button if button.label == "Save and update the month").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def test_saving_a_decision_updates_the_month(app_workspace):
    at = _open("exceptions_page", "2026-10")
    table = at.dataframe[0].value
    title = table["Exception"][0]
    assert table["Status"][0] == "New"
    _decide(at, "Accepted", "Agreed with the vendor for this quarter.")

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


def test_working_through_the_list_moves_on_to_the_next(app_workspace):
    """The Exceptions screen opens on what is still to look at; a saved item leaves that list and the next one opens."""
    at = _open("exceptions_page", "2026-10")
    table = at.dataframe[0].value
    assert set(table["Status"]) <= {"New", "Changed", "Review due"}
    saved, following = table["Exception"][0], table["Exception"][1]
    _decide(at, "Open", "Asked the vendor for a credit note.")
    table = at.dataframe[0].value
    assert saved not in list(table["Exception"])
    assert table["Exception"][0] == following
    assert any(f"Saved as Open. Next up: {following[:40]}" in str(toast.value) for toast in at.toast)


def test_when_every_exception_is_looked_at_the_next_step_is_download(app_workspace):
    settings = get_settings(workspace=app_workspace)
    result = service.load_result(settings, "lakeshore-clinic", "2026-10")
    for finding in result.report.exceptions:
        if finding.status in {"New", "Changed", "Review due"}:
            service.save_review(settings, result, finding.identity, "Open", "Looked at.", user="test")
    service.rerun(settings, result)
    at = _open("exceptions_page", "2026-10")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("Every exception has been looked at" in str(element.value) for element in at.markdown)
    assert at.button(key="next-exceptions").label == "Download and send"
    at = _open("report_page", "2026-10")
    assert any("Every exception has been looked at" in str(element.value) for element in at.markdown)


def test_open_on_the_summary_shows_that_exception(app_workspace):
    at = AppTest.from_file(str(UI), default_timeout=60)
    at.session_state["just_ran"] = "a finished run"          # a finished run hands over to the month's Summary
    at.run()
    assert at.title[0].value == "Summary"
    settings = get_settings(workspace=app_workspace)
    result = service.load_result(settings, "lakeshore-clinic", "2026-10")
    waiting = [f for f in result.report.exceptions if f.status in {"New", "Changed", "Review due"}]
    at.button(key=f"open-{waiting[2].identity}").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "Exceptions"
    headings = [str(element.value).replace("\\", "") for element in at.markdown if str(element.value).startswith("#### ")]
    assert headings == [f"#### {waiting[2].title}"]


def test_the_run_screen_checks_a_folder_before_running(app_workspace, tmp_path):
    at = _open("run_page", None)
    at.segmented_control(key="how").set_value("A folder on this computer").run()
    at.text_input(key="folder-path").input(str(tmp_path / "not-there")).run()
    assert any("Nothing was found at" in error.value for error in at.error)
    assert at.button(key="run-month").proto.disabled

    folder = tmp_path / "no-ledger"
    folder.mkdir()
    (folder / "invoice.pdf").write_bytes(b"%PDF-1.4\n")
    at.text_input(key="folder-path").input(str(folder)).run()
    assert not at.error
    assert any("ledger export" in warning.value for warning in at.warning)
    assert not at.button(key="run-month").proto.disabled

    at.text_input(key="folder-path").input(str(folder / "invoice.pdf")).run()
    assert any("is a single file" in error.value for error in at.error)
    assert at.button(key="run-month").proto.disabled


def test_files_and_readings_are_described_in_words():
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui_words", UI)
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    assert ui.how_read("text") == "Typed text"
    assert ui.how_read("ocr:rapidocr+ai") == "Text recognition and AI"
    assert ui.how_read("text+ocr:tesseract") == "Typed text and text recognition"
    assert ui.how_read("") == "Not read"
    assert ui.read_phrase("ai") == "read by AI"
    assert ui.file_mix(["GL.xlsx", "bank/a.pdf", "b.pdf", "IMG_1.jpg"]) == ("4 files: 1 spreadsheet, 2 PDFs, 1 photo", True)
    assert ui.file_mix(["a.pdf"]) == ("1 file: 1 PDF", False)
    assert ui.md("Fees_2026 [draft] $5") == "Fees\\_2026 \\[draft\\] \\$5"
