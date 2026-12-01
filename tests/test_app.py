"""The web app's screens, driven without a browser.

Each screen is rendered against a copy of the two-month rehearsal workspace. A screen that
raises an error fails here, on Windows and on Mac, before anyone opens it.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from monthend import service  # noqa: E402
from monthend.settings import get_settings  # noqa: E402

UI = Path(__file__).resolve().parent.parent / "app" / "ui.py"
SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
SCREENS = ["run_page", "exceptions_page", "review_page", "bank_page", "invoices_page", "contracts_page", "setup_page"]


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
    assert at.title[0].value == "Add the month's files"
    assert at.sidebar.selectbox[0].value == ("lakeshore-clinic", "2026-10")      # the latest month is chosen


def test_the_cover_note_is_beside_the_exceptions_for_reference_only(app_workspace):
    at = _open("exceptions_page", "2026-10")
    assert any("Cover note that came with the files" in expander.label for expander in at.expander)
    text = " ".join(str(element.value) for element in list(at.caption) + list(at.markdown))
    assert "Nothing in it changes a figure" in text


def _choose(at: AppTest, choice: str) -> AppTest:
    """Choose what happens next to the exception on screen: "Fix it", "Waiting on someone" or "Accept as is"."""
    next(group for group in at.button_group if group.label == "What happens next?").set_value(choice).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _decide(at: AppTest, status: str, note: str) -> AppTest:
    """Save the exception on screen as Waiting or Accepted, with an explanation."""
    _choose(at, "Waiting on someone" if status == "Waiting" else "Accept as is")
    next(box for box in at.text_area if box.label == "Explanation *").input(note)
    at.button(key=f"save-{status.lower()}").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _on_show(at: AppTest) -> str:
    """The title of the exception on show."""
    return next(str(element.value)[5:].replace("\\", "") for element in at.markdown if str(element.value).startswith("#### "))


def _exceptions(workspace: Path, month: str) -> list:
    return service.load_result(get_settings(workspace=workspace), "lakeshore-clinic", month).report.exceptions


def _to_look_at(workspace: Path, month: str) -> list[str]:
    return [f.title for f in _exceptions(workspace, month) if f.status == "To look at"]


def test_saving_a_decision_updates_the_month(app_workspace):
    at = _open("exceptions_page", "2026-10")
    title = _on_show(at)
    assert title == _to_look_at(app_workspace, "2026-10")[0]
    _decide(at, "Accepted", "Agreed with the vendor for this quarter.")

    settings = get_settings(workspace=app_workspace)
    result = service.load_result(settings, "lakeshore-clinic", "2026-10")
    finding = next(f for f in result.report.exceptions if f.title == title)
    assert finding.status == "Accepted" and finding.note == "Agreed with the vendor for this quarter."
    # The screen says what was saved.
    assert any("Accepted as is." in str(toast.value) for toast in at.toast)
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
    assert at.title[0].value == "Exceptions"       # it went straight on to the month's exceptions,
    assert any("October 2026's files are processed" in str(element.value) for element in at.success)    # and how it went


def test_exceptions_are_worked_through_one_at_a_time(app_workspace):
    """The page opens on the first one still to look at; Next and Previous step through them all, numbered as in the
    workbook; saving opens the next one still to look at."""
    every = [f.title for f in _exceptions(app_workspace, "2026-10")]
    waiting = _to_look_at(app_workspace, "2026-10")
    at = _open("exceptions_page", "2026-10")
    first = every.index(waiting[0])
    assert _on_show(at) == waiting[0]
    assert any(str(element.value) == f"**No. {first + 1}** of {len(every)}" for element in at.markdown)
    at.button(key="next").click().run()
    assert _on_show(at) == every[first + 1]
    at.button(key="previous").click().run()
    assert _on_show(at) == waiting[0]
    _decide(at, "Waiting", "Asked the vendor for a credit note.")
    assert _on_show(at) == waiting[1]
    assert waiting[0] not in _to_look_at(app_workspace, "2026-10")
    assert any(f"Marked as waiting on someone. Next: {waiting[1][:40]}" in str(toast.value) for toast in at.toast)
    # One list of them all under the exception on show, in the same order and with the same words.
    summary = next(element.value for element in at.dataframe if "Exception" in element.value.columns)
    assert list(summary["Exception"]) == [f.title for f in _exceptions(app_workspace, "2026-10")]
    assert {status.split(" ", 1)[1] for status in summary["Status"]} <= {"To look at", "Waiting on someone", "Accepted as is"}


def test_a_decision_needs_an_explanation(app_workspace):
    at = _open("exceptions_page", "2026-10")
    title = _on_show(at)
    _choose(at, "Accept as is")
    next(box for box in at.text_area if box.label == "Explanation *").input("   ")
    at.button(key="save-accepted").click().run()
    assert any("Write an explanation first" in str(error.value) for error in at.error)
    assert title in _to_look_at(app_workspace, "2026-10")           # nothing was saved
    assert _on_show(at) == title


def test_when_every_exception_is_looked_at_the_next_step_is_review(app_workspace):
    settings = get_settings(workspace=app_workspace)
    result = service.load_result(settings, "lakeshore-clinic", "2026-10")
    for finding in result.report.exceptions:
        if finding.status == "To look at":
            service.save_review(settings, result, finding.identity, "Waiting", "Looked at.", user="test")
    service.rerun(settings, result)
    at = _open("exceptions_page", "2026-10")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("Nothing left to look at" in str(element.value) for element in at.markdown)
    assert at.button(key="next-exceptions").label == "Review and send"
    at = _open("review_page", "2026-10")
    assert any("No exception left to look at" in str(element.value) for element in at.markdown)


def test_an_unfinished_month_is_offered_before_the_next_is_run(app_workspace):
    at = AppTest.from_file(str(UI), default_timeout=60).run()
    assert at.title[0].value == "Add the month's files"
    assert any("October 2026** still has" in str(element.value) for element in at.markdown)
    # Before any files are chosen, the page already says which month comes next.
    assert any("Next up: Lakeshore Clinic, November 2026" in str(element.value) for element in at.markdown)
    at.button(key="continue").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "Exceptions"


def _shown(at) -> str:
    """Everything the page says in text, unescaped, for looking things up."""
    parts = [element.value for kind in (at.markdown, at.caption, at.error, at.warning, at.info, at.success)
             for element in kind]
    return "\n".join(str(part) for part in parts).replace("\\", "")


def test_the_run_screen_checks_a_folder_before_running(app_workspace, tmp_path):
    at = _open("run_page", None)
    assert "run-month" not in [button.key for button in at.button]      # nothing chosen, nothing to process
    at.button(key="how-path").click().run()
    at.text_input(key="folder-path").input(str(tmp_path / "not-there")).run()
    assert any("Nothing was found at" in error.value for error in at.error)
    assert "run-month" not in [button.key for button in at.button]

    folder = tmp_path / "no-ledger"
    folder.mkdir()
    (folder / "invoice.pdf").write_bytes(b"%PDF-1.4\n")
    at.text_input(key="folder-path").input(str(folder)).run()
    assert not at.error
    assert any("ledger export" in warning.value for warning in at.warning)
    assert at.button(key="run-month").proto.disabled          # without a ledger export the month cannot be run

    at.text_input(key="folder-path").input(str(folder / "invoice.pdf")).run()
    assert any("is a single file" in error.value for error in at.error)
    assert "run-month" not in [button.key for button in at.button]

    empty = tmp_path / "empty"
    empty.mkdir()
    at.text_input(key="folder-path").input(str(empty)).run()
    assert any("has no files in it" in error.value for error in at.error)

    broken = tmp_path / "October.zip"
    broken.write_bytes(b"not a zip at all")
    at.text_input(key="folder-path").input(str(broken)).run()
    assert any("zip file cannot be opened" in error.value for error in at.error)

    # A spreadsheet that is not a ledger export (the tracking workbook) is not taken for one...
    shutil.copy(SEPTEMBER / "Tracking_Workbook_Lakeshore.xlsx", folder)
    at.text_input(key="folder-path").input(str(folder)).run()
    assert any("None of them is a ledger export" in warning.value for warning in at.warning)
    # ...and once the ledger export is there, the page says whose month the files are, before anything is run.
    shutil.copy(SEPTEMBER / "GL_Export_Sep2026.xlsx", folder)
    at.text_input(key="folder-path").input(str(folder)).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    shown = _shown(at)
    assert "Lakeshore Clinic · September 2026" in shown
    assert "The ledger export is GL_Export_Sep2026.xlsx" in shown
    assert "September 2026 is already processed" in shown and "October 2026 then asks to be updated" in shown
    assert at.button(key="run-month").label == "Process September 2026"
    assert not at.button(key="run-month").proto.disabled


def test_an_already_processed_month_can_be_opened_instead(app_workspace):
    at = AppTest.from_file(str(UI), default_timeout=60).run()
    at.button(key="how-path").click().run()
    at.text_input(key="folder-path").input(str(SEPTEMBER)).run()
    at.button(key="open-instead").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "Exceptions"
    assert at.session_state["month_choice"] == ("lakeshore-clinic", "2026-09")


def test_the_page_says_where_a_month_falls_among_those_remembered():
    ui = _ui()
    known = [service.MonthSummary("lakeshore-clinic", month) for month in ("2026-08", "2026-09")]

    def place(month: str, remembered=known, clinic: str = "Lakeshore Clinic") -> tuple[str, str]:
        found = ui.Found(file="GL.xlsx", clinic=clinic, key=clinic.lower().replace(" ", "-"), month=month, entries=1)
        return ui.place_in_order(found, remembered)

    assert place("2026-10") == ("green", "Carries on from September 2026.")
    colour, text = place("2026-11")
    assert colour == "orange" and "October 2026 is missing" in text and "Add October 2026 first" in text
    colour, text = place("2027-01")
    assert "October 2026 to December 2026 are missing" in text
    colour, text = place("2026-09")
    assert colour == "orange" and text.startswith("September 2026 is already processed")
    assert "asks to be updated" not in text                       # nothing after it
    colour, text = place("2026-07")
    assert colour == "orange" and "July 2026 comes before September 2026" in text
    colour, text = place("2026-10", remembered=[])
    assert colour == "gray" and text.startswith("Nothing is remembered yet")
    colour, text = place("2026-10", clinic="Harbourview Clinic")
    assert colour == "gray" and "No month is remembered for Harbourview Clinic" in text
    assert ui._following("2026-12") == "2027-01" and ui._following("2026-09") == "2026-10"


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
    assert ui.file_mix(["GL.xlsx", "bank/a.pdf", "b.pdf", "IMG_1.jpg"]) == "4 files: 1 spreadsheet, 2 PDFs, 1 photo"
    assert ui.file_mix(["a.pdf"]) == "1 file: 1 PDF"
    assert ui.md("Fees_2026 [draft] $5") == "Fees\\_2026 \\[draft\\] \\$5"


def _ui():
    """The app's module, loaded for its plain functions."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui_parts", UI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_month_folders_beside_the_tool_are_offered_earliest_first(tmp_path):
    ui = _ui()
    ledger = SEPTEMBER / "GL_Export_Sep2026.xlsx"
    for name in ("October_2026_Lakeshore", "September_2026_Lakeshore", "2026-11 Lakeshore", "Dec-2026", "Spare copy",
                 "app", "workspace"):
        (tmp_path / name).mkdir()
        shutil.copy(ledger, tmp_path / name)
    (tmp_path / "Backups").mkdir()                 # a spreadsheet, but not a ledger export
    shutil.copy(SEPTEMBER / "Tracking_Workbook_Lakeshore.xlsx", tmp_path / "Backups")
    (tmp_path / "Empty").mkdir()
    found = [Path(folder).name for folder in ui._month_folders(str(tmp_path))]
    assert found == ["September_2026_Lakeshore", "October_2026_Lakeshore", "2026-11 Lakeshore", "Dec-2026", "Spare copy"]


def test_the_first_run_offers_the_month_already_in_the_tools_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "empty"))
    started = []
    monkeypatch.setattr(service, "start_run", lambda settings, source, run_id=None, refresh=False: started.append(
        (Path(source), settings.use_ai, refresh)) or "a-run")
    at = _open("run_page", None)
    assert "Lakeshore Clinic's September 2026 files are already here" in _shown(at)
    starter = at.button(key=f"starter-{SEPTEMBER.name}")
    assert starter.label == "Process September 2026"
    starter.click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    [(source, use_ai, refresh)] = started
    assert (use_ai, refresh) == (False, False)             # no AI calls without a key, saved readings reused
    # The run reads the tool's own copy, kept in its memory, so the tool's folder can move afterwards.
    assert source.is_relative_to(tmp_path / "empty" / "runs") and source.name == SEPTEMBER.name
    assert (source / "GL_Export_Sep2026.xlsx").read_bytes() == (SEPTEMBER / "GL_Export_Sep2026.xlsx").read_bytes()
    assert at.session_state["run"] == source.parents[1].name      # the run that copy belongs to


def _set_up_then_add_files(ui: str) -> None:
    """Runs inside the test browser: the Set up page, then (once asked) the Add files page, in one session."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (module.run_page if st.session_state.get("add_files") else module.setup_page)()


def test_a_reading_choice_on_set_up_applies_to_the_next_run_only(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "empty"))
    started = []
    monkeypatch.setattr(service, "start_run", lambda settings, source, run_id=None, refresh=False: started.append(
        refresh) or "a-run")
    at = AppTest.from_function(_set_up_then_add_files, kwargs={"ui": str(UI)}, default_timeout=60).run()
    at.checkbox(key="refresh-box").check().run()
    at.session_state["add_files"] = True
    at.run()                                            # the box itself is gone; the choice is kept
    at.button(key=f"starter-{SEPTEMBER.name}").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert started == [True]
    assert "refresh_next" not in at.session_state       # used up by that run


def test_leaving_a_document_out_keeps_it_on_screen(app_workspace):
    """Leaving a document out moves its row; the screen must still show that document, not the one now in its row."""
    at = _open("invoices_page", "2026-10")
    heading = next(str(element.value) for element in at.markdown if str(element.value).startswith("#### "))
    next(box for box in at.text_input if box.label == "Reason *").input("Sent twice by the vendor.")
    next(button for button in at.button if button.label == "Leave it out and update the month").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert next(str(element.value) for element in at.markdown if str(element.value).startswith("#### ")) == heading
    assert any(button.label == "Put it back" for button in at.button)


def test_decisions_wait_while_the_month_files_are_missing(app_workspace):
    import json

    stored = app_workspace / "clinics" / "lakeshore-clinic" / "months" / "2026-10" / "result.json"
    data = json.loads(stored.read_text(encoding="utf-8"))
    data["source"] = str(app_workspace / "moved-away")
    stored.write_text(json.dumps(data), encoding="utf-8")
    at = _open("exceptions_page", "2026-10")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("files are no longer where they were read from" in str(element.value) for element in at.markdown)
    _choose(at, "Waiting on someone")
    assert at.button(key="save-waiting").proto.disabled


def test_what_happens_next_opens_on_what_was_decided_or_on_the_fix(app_workspace):
    """One saved as Waiting opens on that choice, with the explanation kept; one a file clears opens on Fix it."""
    from monthend.fixes import fix_for

    settings = get_settings(workspace=app_workspace)
    result = service.load_result(settings, "lakeshore-clinic", "2026-10")
    looking = [f for f in result.report.exceptions if f.status == "To look at"]
    decided = next(f for f in looking if fix_for(f) is None)
    service.save_review(settings, result, decided.identity, "Waiting", "The vendor is checking.", user="test")
    service.rerun(settings, result)
    at = AppTest.from_function(_screen, kwargs={"name": "exceptions_page", "ui": str(UI),
                                                "month": ("lakeshore-clinic", "2026-10")}, default_timeout=60)
    at.session_state["exceptions-focus"] = decided.identity
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert next(group for group in at.button_group if group.label == "What happens next?").value == "Waiting on someone"
    assert next(box for box in at.text_area if box.label == "Explanation *").value == "The vendor is checking."
    fixable = next((f for f in looking if fix_for(f) is not None), None)
    if fixable is not None:
        at.session_state["exceptions-focus"] = fixable.identity
        at.run()
        assert next(group for group in at.button_group if group.label == "What happens next?").value == "Fix it"
        assert any(button.label.startswith(("Add", "Replace")) for button in at.button)


def test_a_run_finishing_shows_every_stage_ticked():
    ui = _ui()
    last = len(ui.RUN_STAGES) - 1
    assert ui.stage_position("Starting") == 0
    assert ui.stage_position("Second reading by AI") == ui.RUN_STAGES.index("Reading invoices and contracts")
    assert ui.stage_position("Done") == last
    assert ui.stage_position("Something new") is None


def test_the_report_is_shown_as_a_spreadsheet_with_septembers_figures(app_workspace):
    at = _open("review_page", "2026-09")
    assert not at.exception, [str(e.value) for e in at.exception]
    grids = [element.value for element in at.dataframe]
    contracts = next(grid for grid in grids if "Contract vendor" in grid.columns)
    above = dict(zip(contracts["Contract vendor"], contracts["Above / (below) contract"]))
    assert above["PawPrint Practice Software Ltd."] == "(170.00)"
    assert above["MedWaste Solutions Canada"] == "25.00"
    spend = next(grid for grid in grids if "Other spend by category" in grid.columns)
    total = spend[spend["Other spend by category"] == "Total vendor spend this month (before HST)"]
    assert list(total["Invoiced this month"]) == ["42,240.34"]
    exceptions = next(grid for grid in grids if "Exception" in grid.columns)
    assert len(exceptions) == 9 and "Notes" in exceptions.columns
    assert not any(str(note).startswith("Suggested step") for note in exceptions["Notes"])
    # The renewal to decide on top, as on the sheet; and no PDF any more.
    renewals = next(grid for grid in grids if "Decide by" in grid.columns)
    assert list(renewals["Vendor"]) == ["PawPrint Practice Software Ltd."]
    assert list(renewals["Decide by"]) == ["Nov 1, 2026"]
    assert not any("PDF" in expander.label for expander in at.expander)


def test_a_month_processed_before_the_report_became_a_sheet_offers_to_make_it(app_workspace):
    """Such a month keeps only its old report.pdf. Its PDF is not offered as the report: the page offers to remake it."""
    month = app_workspace / "clinics" / "lakeshore-clinic" / "months" / "2026-09"
    (month / "report.xlsx").rename(month / "report.pdf")
    at = _open("review_page", "2026-09")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("before the report became an Excel sheet" in str(caption.value) for caption in at.caption)
    assert any(button.label == "Make the report" for button in at.button)


def _close_button(at: AppTest):
    return next(button for button in at.sidebar.button if button.label == "Close the tool")


def test_close_the_tool_stops_it_and_says_how_to_start_it_again(app_workspace, monkeypatch):
    """The tool runs in the background, so the page is where it is closed. In the tests it only says it would be."""
    from monthend import launcher

    monkeypatch.setenv("MONTHEND_KEEP_RUNNING", "1")
    closed = launcher.state_folder() / "closed"
    closed.unlink(missing_ok=True)
    at = AppTest.from_file(str(UI), default_timeout=60).run()
    _close_button(at).click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    page = " ".join(element.value for element in at.html)
    assert "The month-end tool is closed" in page and "To start the tool again" in page
    assert "<h1" not in page and "<p>" not in page, "Streamlit drops a script that holds an HTML tag"
    for _ in range(50):
        if closed.exists():
            break
        time.sleep(0.1)
    assert closed.exists(), "the tool was not closed"


def test_the_tool_is_not_closed_while_a_month_is_being_processed(app_workspace, monkeypatch):
    from monthend import launcher

    monkeypatch.setenv("MONTHEND_KEEP_RUNNING", "1")
    closed = launcher.state_folder() / "closed"
    closed.unlink(missing_ok=True)
    finish = threading.Event()
    run = threading.Thread(target=finish.wait, name="month-end-run:20261201-090000-abcdef", daemon=True)
    run.start()
    try:
        at = AppTest.from_file(str(UI), default_timeout=60).run()
        _close_button(at).click().run()
        assert any("A month is being processed" in warning.value for warning in at.warning)
        time.sleep(2)
        assert not closed.exists()
    finally:
        finish.set()
