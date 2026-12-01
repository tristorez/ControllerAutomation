"""A gap in the tool must never become a hard stop in the month's work.

Whatever slips through, the controller can put the item right in the tool or leave it out, and
still send a report whose figures are right and which says what was not done. Each test here
is a way the tool used to stop, go quiet, or leave her with no way to fix an item.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from monthend import engine, service
from monthend.engine import NoLedgerError, run_month
from monthend.outputs import write_outputs
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"
OPERATING = "bank_statements/Kestrel_Operating_100-4471-882_Sep2026.pdf"


@pytest.fixture()
def own(september, workspace, tmp_path):
    """Settings with a memory of their own, holding the session's saved readings, so a month runs in about a second."""
    folder = tmp_path / "memory"
    shutil.copytree(workspace / "readings", folder / "readings")
    return dataclasses.replace(get_settings(workspace=folder, use_ai=False), model="claude-opus-5-5")


def _month(tmp_path: Path, change=None) -> Path:
    """A copy of September's files, changed as a test needs."""
    folder = tmp_path / "September"
    shutil.copytree(SEPTEMBER, folder)
    if change:
        change(folder)
    return folder


def _report_text(written: dict) -> str:
    """The operating partner's report, row by row: every word and figure on the sheet."""
    sheet = openpyxl.load_workbook(written["report"]).active
    return "\n".join(" ".join(str(value) for value in row if value is not None) for row in sheet.iter_rows(values_only=True))


def _password_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """A zip whose files are marked as protected with a password, made without a zip program (Windows has none)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, data in entries:
            bundle.writestr(name, data)
    raw = bytearray(buffer.getvalue())
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):     # local and central headers: the flags
        at = raw.find(signature)
        while at != -1:
            raw[at + offset] |= 0x1
            at = raw.find(signature, at + 4)
    return bytes(raw)


# --------------------------------------------------------------------------- the files


def test_a_damaged_zip_inside_the_folder_is_one_file_not_used(own, tmp_path):
    folder = _month(tmp_path, lambda f: (f / "invoices" / "from_the_vendor.zip").write_bytes(b"PK\x03\x04 not really a zip"))
    result = run_month(folder, own, staging=tmp_path / "unpacked")
    row = next(row for row in result.inventory if row.name.endswith("from_the_vendor.zip"))
    assert row.kind == "other" and "could not be opened" in row.note
    assert result.report.exceptions                    # the month itself ran as usual


def test_a_zip_with_a_password_inside_the_folder_is_named_and_the_month_runs(own, tmp_path):
    folder = _month(tmp_path, lambda f: (f / "invoices" / "pack.zip").write_bytes(
        _password_zip([("Invoice_X-1.pdf", (SEPTEMBER / "invoices" / "Invoice_PP-03092.pdf").read_bytes())])))
    result = run_month(folder, own, staging=tmp_path / "unpacked")
    row = next(row for row in result.inventory if row.name.endswith("Invoice_X-1.pdf"))
    assert "protected with a password" in row.note and row.kind == "other"


def test_a_months_zip_with_a_password_says_so(own, tmp_path):
    archive = tmp_path / "September.zip"
    archive.write_bytes(_password_zip([(p.relative_to(SEPTEMBER).as_posix(), p.read_bytes())
                                       for p in SEPTEMBER.rglob("*") if p.is_file()]))
    with pytest.raises(NoLedgerError, match="protected with a password"):
        run_month(archive, own, staging=tmp_path / "unpacked")


def test_the_add_files_page_says_a_zip_has_a_password_instead_of_failing(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui_check", REPO / "app" / "ui.py")
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    archive = tmp_path / "September.zip"
    archive.write_bytes(_password_zip([("GL_Export_Sep2026.xlsx", (SEPTEMBER / "GL_Export_Sep2026.xlsx").read_bytes())]))
    names, sheets, pdfs, problem = ui.chosen_files(archive, [])
    assert problem == ui.ZIP_PASSWORD and not names


def test_a_damaged_ledger_export_is_named_when_no_ledger_can_be_read(own, tmp_path):
    def damage(folder: Path) -> None:
        ledger = folder / "GL_Export_Sep2026.xlsx"
        ledger.write_bytes(ledger.read_bytes()[:3000])
    with pytest.raises(NoLedgerError, match="GL_Export_Sep2026.xlsx could not be opened at all"):
        run_month(_month(tmp_path, damage), own)


# --------------------------------------------------------------------------- the outputs


def test_a_note_pasted_from_word_does_not_lose_the_workbook(own, tmp_path):
    """A line break typed with Shift+Enter in Word or Outlook pastes as a vertical tab, which a workbook cannot hold."""
    folder = _month(tmp_path)
    first, _ = service.run_now(own, folder)
    medwaste = next(f for f in first.findings if f.rule == "above_contract")
    service.save_review(own, first, medwaste.identity, "Open", "Rep called.\x0bCredit to follow.")
    _, written = service.run_now(own, folder)
    assert "errors" not in written
    sheet = openpyxl.load_workbook(written["workbook"])["Exceptions"]
    notes = [cell.value for row in sheet.iter_rows() for cell in row if isinstance(cell.value, str) and "Rep called" in cell.value]
    assert notes == ["Rep called.\nCredit to follow."]


def test_an_output_that_cannot_be_remade_is_said_and_the_copy_kept_is_dated(own, tmp_path, monkeypatch):
    folder = _month(tmp_path)
    first, _ = service.run_now(own, folder)
    before = service.month_output(own, first, "workbook")
    assert service.output_problems(own, first) == {}

    import monthend.outputs.workbook as workbook

    def broken(*args, **kwargs):
        raise RuntimeError("the template has a shape the tool cannot fill")
    monkeypatch.setattr(workbook, "write_workbook", broken)
    second, written = service.run_now(own, folder)
    problems = service.output_problems(own, second)
    assert set(problems) == {"workbook"}
    assert "cannot fill" in problems["workbook"]["problem"]
    assert problems["workbook"]["made"] == first.run_at.isoformat()      # the copy still offered, and when it was made
    assert service.month_output(own, second, "workbook") == before
    assert "report" in written                                            # the report was still made

    monkeypatch.undo()
    third, _ = service.run_now(own, folder)
    assert service.output_problems(own, third) == {}                      # put right by the next run that works


def test_a_runaway_exception_title_does_not_lose_the_report(september, tmp_path):
    result = september.model_copy(deep=True)
    result.report.exceptions[0].title = "word " * 3000
    written = write_outputs(result, tmp_path)
    assert "errors" not in written
    sheet = openpyxl.load_workbook(written["report"]).active
    line = next(row for row in sheet.iter_rows() if str(row[0].value).startswith("1. word word"))
    assert sheet.row_dimensions[line[0].row].height <= 409                # Excel's tallest row: taller is refused


# --------------------------------------------------------------------------- the memory


@pytest.mark.parametrize("damaged", ["snapshot", "profile", "contracts", "result"])
def test_one_damaged_file_in_the_memory_never_stops_the_tool(own, tmp_path, damaged):
    folder = _month(tmp_path)
    first, _ = service.run_now(own, folder)
    base = own.workspace / "clinics" / first.clinic_key
    path = {"snapshot": base / "months" / first.month / "snapshot.json", "profile": base / "profile.json",
            "contracts": base / "contracts.json", "result": base / "months" / first.month / "result.json"}[damaged]
    path.write_text('{"made_at": "not a date", "terms": 5', encoding="utf-8")

    months = service.list_months(own)                     # every screen starts with this
    assert [m.month for m in months] == [first.month]
    if damaged == "result":
        assert service.load_result(own, first.clinic_key, first.month) is None
        assert service.result_unreadable(own, first.clinic_key, first.month)
    again, written = service.run_now(own, folder)
    assert "report" in written and "workbook" in written
    if damaged in {"profile", "contracts"}:
        lost = next(f for f in again.findings if f.rule == "memory_unreadable")
        assert path.name in lost.detail
        assert path.with_name(path.name + ".damaged").exists()      # kept for whoever supports the tool
    assert service.load_result(own, first.clinic_key, first.month) is not None


# --------------------------------------------------------------------------- a fault in the tool, kept small


def test_a_check_that_fails_is_skipped_and_said(own, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("payroll")
    monkeypatch.setattr(engine, "payroll_findings", broken)
    result, written = service.run_now(own, _month(tmp_path))
    failed = next(f for f in result.findings if f.rule == "step_failed")
    assert "checking payroll" in failed.title and "KeyError" in failed.detail
    assert "report" in written and "workbook" in written


def test_a_document_the_tool_fails_on_is_set_aside_and_its_ledger_entry_counts(own, september, tmp_path, monkeypatch):
    target = next(d for d in september.documents if d.number == "QS-08988")
    real = engine.build_payables

    def trips(ledger, profile, documents, *args, **kwargs):
        if any(d.number == target.number for d in documents):
            raise ZeroDivisionError("a figure the tool did not expect")
        return real(ledger, profile, documents, *args, **kwargs)
    monkeypatch.setattr(engine, "build_payables", trips)
    result, written = service.run_now(own, _month(tmp_path))

    failed = next(f for f in result.findings if f.rule == "document_failed")
    assert failed.for_marcus and "QuickShip_QS-08988.pdf" in failed.title
    assert [d.number for d in result.failed_documents] == ["QS-08988"]
    record = next(r for r in result.payables.records if r.number == "QS-08988" or "QS-08988" in (r.posting_entry or ""))
    assert record.amounts_from != "document"             # counted from the ledger, so the month's spend still holds
    assert result.report.report_spend == september.report.report_spend
    assert "report" in written


def test_a_contract_the_tool_fails_on_is_set_aside_and_the_total_holds(own, september, tmp_path, monkeypatch):
    real = engine.check_contracts

    def trips(contracts, *args, **kwargs):
        if any(c.vendor.startswith("MedWaste") for c in contracts):
            raise ValueError("an amendment the tool did not expect")
        return real(contracts, *args, **kwargs)
    monkeypatch.setattr(engine, "check_contracts", trips)
    result, _ = service.run_now(own, _month(tmp_path))
    failed = next(f for f in result.findings if f.rule == "contract_failed")
    assert failed.for_marcus and failed.title.startswith("MedWaste")
    assert result.contracts_checked and result.contracts_not_checked == 1
    # The contract file is out of the check; the workbook's contract tab, which lists MedWaste, stands in, as it does
    # for a contract that cannot be read.
    medwaste = next(row for row in result.report.contract_rows if row.vendor.startswith("MedWaste"))
    assert medwaste.contract_file is None and medwaste.contract_amount == Decimal("385.00")
    assert result.report.report_spend == september.report.report_spend


def test_with_no_contract_to_blame_the_month_goes_without_the_contract_table_and_says_so(own, september, tmp_path,
                                                                                         monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("always")
    monkeypatch.setattr(engine, "check_contracts", broken)
    result, written = service.run_now(own, _month(tmp_path))
    assert result.report.contract_rows == []
    assert result.report.report_spend == september.report.report_spend   # contract vendors counted with the other spend
    failed = next(f for f in result.findings if f.rule == "step_failed")
    assert failed.for_marcus and "contract" in failed.title and "no contract table this month" in failed.detail
    text = _report_text(written)
    assert "could not finish checking the contract vendors" in text
    assert "Not checked" in text                         # the contract table never reads as a clean check


def test_with_no_document_to_blame_the_run_stops_rather_than_report_wrong_figures(own, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("always")
    monkeypatch.setattr(engine, "build_payables", broken)
    with pytest.raises(ValueError, match="always"):
        run_month(_month(tmp_path), own)


# --------------------------------------------------------------------------- runs


def test_a_run_left_running_by_a_closed_tool_reads_as_stopped(own):
    run_id, _ = service.new_run_folder(own)
    service._write_status(own, service.RunStatus(run_id=run_id, runner="1-closed", stage="Reading invoices and contracts"))
    status = service.get_status(own, run_id)
    assert status.state == "failed" and status.error == service.STOPPED
    mine = service.RunStatus(run_id=run_id, runner=service.runner_token())
    service._write_status(own, mine)
    assert service.get_status(own, run_id).state == "running"


def test_a_run_that_stops_on_a_fault_says_where_and_keeps_the_details(own, tmp_path, monkeypatch):
    import time

    def broken(*args, **kwargs):
        raise ValueError("always")
    monkeypatch.setattr(engine, "build_payables", broken)
    run_id = service.start_run(own, _month(tmp_path))
    for _ in range(300):
        status = service.get_status(own, run_id)
        if status.state != "running":
            break
        time.sleep(0.1)
    assert status.state == "failed" and "always" in status.error
    assert status.stage == "Tying invoices to the ledger and to payments"
    assert Path(status.details).read_text(encoding="utf-8").startswith("While: Tying invoices")


# --------------------------------------------------------------------------- the bank


def test_marcus_is_not_told_1_of_1_when_one_of_two_accounts_had_no_statement(own, tmp_path):
    result, written = service.run_now(own, _month(tmp_path, lambda f: (f / OPERATING).unlink()))
    assert (result.reconciled_count, result.bank_accounts_count) == (1, 2)
    assert result.unreconciled_accounts == ["1000 Operating bank account"]
    # The report has no bank count since it became Marcus's layout in Excel: it never says "1 of 1". The account
    # with no statement reaches him through its exception, which no limit on the list can cut.
    text = _report_text(written)
    assert "1 of 1" not in text
    missing = next(f for f in result.report.exceptions if "1000" in f.title or "Operating" in f.title)
    assert not missing.for_marcus and missing.title in text


def _without_opening_balances(ledger: Path) -> None:
    book = openpyxl.load_workbook(ledger)
    sheet = book.worksheets[0]
    line = next(cell for cell in sheet["A"] if isinstance(cell.value, str) and cell.value.startswith("Opening balances"))
    line.value = None              # (sheet.cell(..., value=None) would leave it as it is)
    book.save(ledger)


def test_without_an_earlier_month_a_missing_opening_balance_says_how_to_add_it(own, tmp_path):
    result, _ = service.run_now(own, _month(tmp_path, lambda f: _without_opening_balances(f / "GL_Export_Sep2026.xlsx")))
    missing = [f for f in result.findings if f.rule == "opening_balance_missing"]
    assert len(missing) == 2 and "Opening balances at September 1: account 1000" in missing[0].suggestion


def test_a_missing_opening_balance_is_taken_from_last_months_close(own, figures, tmp_path):
    service.run_now(own, SEPTEMBER)
    folder, _ = figures
    october = tmp_path / "October"
    shutil.copytree(folder, october)
    ledger = next(path for path in october.rglob("*.xlsx") if "GL" in path.name or "ledger" in path.name.lower())
    as_sent, _ = service.run_now(own, folder)
    _without_opening_balances(ledger)
    result, _ = service.run_now(own, october)
    taken = [f for f in result.findings if f.rule == "opening_balance_from_last_month"]
    assert len(taken) == 2
    assert [a.reconciled for a in result.accounts] == [a.reconciled for a in as_sent.accounts]
    assert [a.difference for a in result.accounts] == [a.difference for a in as_sent.accounts]


# --------------------------------------------------------------------------- the controller's corrections


def test_figures_typed_in_must_add_up():
    with pytest.raises(ValueError, match="do not add up"):
        service.check_figures("100.00", "13.00", "", "114.00")
    with pytest.raises(ValueError, match="not an amount"):
        service.check_figures("one hundred", "13.00", "", "113.00")
    with pytest.raises(ValueError, match="vendor"):
        service.check_figures("100.00", "13.00", "", "113.00", need_vendor=True)
    figures = service.check_figures("1,000.00", "130.00", "", "1,130.00", date="2026-09-15", number="X-1", vendor="V")
    assert figures == {"subtotal": "1000.00", "tax": "130.00", "other_tax": "0.00", "total": "1130.00",
                       "number": "X-1", "vendor": "V", "date": "2026-09-15"}


def test_an_invoice_read_wrong_can_be_corrected_and_the_correction_taken_back(own, tmp_path):
    folder = _month(tmp_path)
    first, _ = service.run_now(own, folder)
    document = next(d for d in first.documents if d.number == "QS-08988")
    figures = service.check_figures(f"{document.subtotal - 10}", f"{document.recoverable_tax}", "",
                                    f"{document.total - 10}", number=document.number)
    with pytest.raises(ValueError, match="reason"):
        service.correct_document(own, first, document.file, figures, " ")
    service.correct_document(own, first, document.file, figures, "The paper copy says 10.00 less.")
    corrected, written = service.run_now(own, folder)
    record = next(r for r in corrected.payables.records if r.number == "QS-08988")
    assert record.total == document.total - 10 and record.amounts_from == "document"
    note = next(f for f in corrected.findings if f.rule == "document_corrected")
    assert note.for_marcus and "The paper copy says 10.00 less." in note.title
    assert f"the tool read a total of {document.total:,.2f}" in note.title     # what was replaced, on Marcus's page
    assert "The paper copy says 10.00 less." in _report_text(written)
    log = openpyxl.load_workbook(written["workbook"])["Invoice log"]
    row = next(r for r in log.iter_rows(values_only=True) if r[2] == "QS-08988")
    assert row[7] == float(document.total - 10) and "Figures entered by the controller" in row[14]
    assert service.corrected_files(own, corrected) == {document.file: service.corrected_files(own, corrected)[document.file]}

    service.undo_correction(own, corrected, document.file)
    back, _ = service.run_now(own, folder)
    assert next(r for r in back.payables.records if r.number == "QS-08988").total == document.total
    assert not any(f.rule == "document_corrected" for f in back.findings)


def test_a_photo_that_could_not_be_read_can_have_its_figures_entered(own, september, tmp_path):
    read = next(d for d in september.documents if d.file.endswith("IMG_2202.jpg"))
    off = dataclasses.replace(own, ai_enabled=False, ocr_enabled=False)
    folder = _month(tmp_path)
    first, _ = service.run_now(off, folder)
    unread = next(f for f in first.findings if f.rule == "document_unreadable" and "IMG_2202.jpg" in f.title)
    figures = service.check_figures(f"{read.subtotal}", f"{read.recoverable_tax}", f"{read.other_tax}", f"{read.total}",
                                    date=f"{read.date}", number=read.number, vendor=read.vendor, need_vendor=True)
    service.correct_document(off, first, unread.sources[0].file, figures, "Typed in from the photo.")
    entered, _ = service.run_now(off, folder)
    assert not any(f.identity == unread.identity for f in entered.findings)
    record = next(r for r in entered.payables.records if r.doc_file and r.doc_file.endswith("IMG_2202.jpg"))
    assert record.total == read.total and record.posting_entry       # matched to its ledger entry like any invoice
    assert not any(f.rule == "no_invoice_on_file" and record.posting_entry in f.title for f in entered.findings)


def test_a_file_taken_for_a_contract_can_be_left_out_and_put_back(own, tmp_path):
    folder = _month(tmp_path)
    first, _ = service.run_now(own, folder)
    contract = next(c for c in first.contracts if c.vendor.startswith("CleanSlate"))
    service.exclude_document(own, first, contract.file, "Not a contract: a price list.")
    left, written = service.run_now(own, folder)
    assert not any(c.vendor.startswith("CleanSlate") for c in left.contracts)
    note = next(f for f in left.findings if f.rule == "contract_left_out")
    assert note.for_marcus and "price list" in note.title
    assert service.excluded_files(own, left) == {contract.file: "Not a contract: a price list."}

    service.include_document(own, left, contract.file)
    back, _ = service.run_now(own, folder)
    assert any(c.vendor.startswith("CleanSlate") for c in back.contracts)


# --------------------------------------------------------------------------- the screens


def _draw(name: str, ui: str, month: tuple[str, str], focus: str = "") -> None:
    """Runs inside the test browser: draw one screen of the app for a month, with an exception in view."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    st.session_state.setdefault("month_choice", tuple(month))
    if focus:
        st.session_state.setdefault("exceptions-focus", focus)
    getattr(module, name)()


def _screen(own, monkeypatch, name: str, result, focus: str = ""):
    streamlit_testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(own.workspace))
    at = streamlit_testing.AppTest.from_function(
        _draw, kwargs={"name": name, "ui": str(REPO / "app" / "ui.py"), "month": (result.clinic_key, result.month),
                       "focus": focus}, default_timeout=60)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def test_a_file_the_tool_could_not_read_offers_its_figures_to_be_entered(own, tmp_path, monkeypatch):
    off = dataclasses.replace(own, ai_enabled=False, ocr_enabled=False)
    result, _ = service.run_now(off, _month(tmp_path))
    unread = next(f for f in result.findings if f.rule == "document_unreadable")
    at = _screen(own, monkeypatch, "exceptions_page", result, focus=unread.identity)
    assert "Enter this invoice's figures" in [expander.label for expander in at.expander]


def test_review_and_send_says_when_an_output_could_not_be_remade(own, tmp_path, monkeypatch):
    result, _ = service.run_now(own, _month(tmp_path))
    engine.memory_of(own, result).save_output_status(result.month, {
        "workbook": {"made": result.run_at.isoformat(), "problem": "IllegalCharacterError: a character a workbook cannot hold"},
        "report": {"made": result.run_at.isoformat(), "problem": ""}})
    at = _screen(own, monkeypatch, "review_page", result)
    message = " ".join(error.value for error in at.error)
    assert "The workbook could not be brought up to date" in message and "before your latest changes" in message


def test_a_stopped_run_is_explained_by_why_it_stopped():
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui_advice", REPO / "app" / "ui.py")
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    fault = service.RunStatus(run_id="x", state="failed", error="ValueError: always",
                              stage="Tying invoices to the ledger and to payments", details="/runs/x/error.txt")
    advice = ui.failure_advice(fault)
    assert "fault in the tool" in advice and "tying invoices to the ledger" in advice and "/runs/x/error.txt" in advice
    assert "ledger export was not among" not in advice
    no_ledger = service.RunStatus(run_id="x", state="failed", error="No ledger export could be read from these files")
    assert "fault in the tool" not in ui.failure_advice(no_ledger)


def test_notice_dates_not_checked_read_as_not_checked(own, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("always")
    monkeypatch.setattr(engine, "key_date_findings", broken)
    result, written = service.run_now(own, _month(tmp_path))
    assert not result.notice_dates_checked and result.contracts_checked      # what any report of the month reads
    text = _report_text(written)
    assert "Not checked" in text and "None in the next 60 days" not in text
    assert "Contract notice dates are not checked" in next(f for f in result.findings if f.rule == "step_failed").detail


def test_marcus_is_told_when_earlier_open_exceptions_could_not_be_brought_forward(own, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("always")
    monkeypatch.setattr(engine, "_earlier_open_items", broken)
    result, _ = service.run_now(own, _month(tmp_path))
    failed = next(f for f in result.findings if f.rule == "step_failed")
    assert failed.for_marcus and "not listed this month" in failed.detail
    assert failed in result.report.exceptions or any(f.identity == failed.identity for f in result.report.exceptions)


def _workbook_cells(path) -> dict:
    """Every cell of a completed workbook but the run's own time, for comparing two runs."""
    book = openpyxl.load_workbook(path)
    return {(sheet.title, cell.coordinate): cell.value for sheet in book.worksheets for row in sheet.iter_rows()
            for cell in row if not (sheet.title == "Run notes" and cell.column == 2 and cell.row <= 4)}


def _without_run_time(text: str) -> str:
    import re
    return re.sub(r"Produced \w+ \d+, \d+", "Produced", text)


@pytest.mark.parametrize("what", ["invoice", "contract"])
def test_taking_a_correction_back_restores_the_month_exactly(own, tmp_path, what):
    folder = _month(tmp_path)
    service.run_now(own, folder)
    # Compared with a second run of the month: a first run notes the bank wordings it learns ("remembered as ..."),
    # which a later run of the same month already knows (so on 326b6e0 too), and that is not what this test is about.
    before, written = service.run_now(own, folder)
    report, cells = _without_run_time(_report_text(written)), _workbook_cells(written["workbook"])
    if what == "invoice":
        document = next(d for d in before.documents if d.number == "QS-08988")
        figures = service.check_figures(f"{document.subtotal - 10}", f"{document.recoverable_tax}", "",
                                        f"{document.total - 10}", number=document.number)
        service.correct_document(own, before, document.file, figures, "Probe.")
        changed, _ = service.run_now(own, folder)
        service.undo_correction(own, changed, document.file)
    else:
        service.record_contract_price(own, before, "MedWaste Solutions Canada", "410.00", "2026-08-01", "Probe.")
        changed, _ = service.run_now(own, folder)
        service.take_back_contract_price(own, changed, "MedWaste Solutions Canada")
    after, written = service.run_now(own, folder)
    assert _without_run_time(_report_text(written)) == report
    assert _workbook_cells(written["workbook"]) == cells
    assert sorted((f.identity, f.title) for f in after.findings) == sorted((f.identity, f.title) for f in before.findings)


@pytest.mark.parametrize("how", ["damaged", "not readable just now"])
def test_memory_that_could_not_be_read_is_never_saved_over(own, figures, tmp_path, monkeypatch, how):
    """Review by session 53: a file read as missing was written over at the end of the same run, so four signed
    contracts left the memory for good, and silently from the month after. A sync client holding the file (OneDrive),
    or antivirus, makes it unreadable for a moment; that is not the same as missing."""
    from monthend import files

    service.run_now(own, SEPTEMBER)
    folder, _ = figures
    service.run_now(own, folder)
    base = next((own.workspace / "clinics").iterdir())
    contracts, profile = base / "contracts.json", base / "profile.json"
    held = {contracts: contracts.read_text(encoding="utf-8"), profile: profile.read_text(encoding="utf-8")}
    if how == "damaged":
        for path, text in held.items():
            path.write_text(text[: len(text) // 2], encoding="utf-8")
        damaged = {path: path.read_text(encoding="utf-8") for path in held}
    else:
        real = files.read_text

        def locked(path, *args, **kwargs):
            if Path(path) in held:
                raise PermissionError(13, "The process cannot access the file because it is being used by another process")
            return real(path, *args, **kwargs)
        monkeypatch.setattr(files, "read_text", locked)
    october, written = service.run_now(own, folder)                 # the month is still made
    monkeypatch.undo()
    assert "report" in written
    lost = next(f for f in october.findings if f.rule == "memory_unreadable")
    assert "contracts.json" in lost.detail and "profile.json" in lost.detail and "nothing was saved over" in lost.detail
    for path, text in held.items():                                   # and nothing in the memory was lost
        assert path.read_text(encoding="utf-8") == (damaged[path] if how == "damaged" else text)
    if how == "damaged":
        assert contracts.with_name("contracts.json.damaged").read_text(encoding="utf-8") == damaged[contracts]
    else:
        again, _ = service.run_now(own, folder)                       # readable again: as if nothing had happened
        assert not any(f.rule == "memory_unreadable" for f in again.findings)
        assert len(again.report.contract_rows) == 5


def test_a_month_made_without_last_months_close_asks_to_be_updated(own, figures, tmp_path):
    september, _ = service.run_now(own, SEPTEMBER)
    snapshot = own.workspace / "clinics" / september.clinic_key / "months" / september.month / "snapshot.json"
    good = snapshot.read_text(encoding="utf-8")
    snapshot.write_text(good[:100], encoding="utf-8")
    folder, _ = figures
    october, _ = service.run_now(own, folder)
    lost = next(f for f in october.findings if f.rule == "memory_unreadable")
    assert lost.for_marcus and "September 2026's close is one of them" in lost.detail
    assert not any(f.rule == "no_earlier_month" for f in october.findings)
    assert [m.month for m in service.list_months(own) if m.stale] == ["2026-10"]
    snapshot.write_text(good, encoding="utf-8")                       # September reads again: October still asks
    assert [m.month for m in service.list_months(own) if m.stale] == ["2026-10"]


def test_contracts_that_could_not_be_combined_are_not_checked_against_anything_else(own, september, tmp_path,
                                                                                      monkeypatch):
    """Review by session 53: with the contracts not combined, the table was checked against the workbook's contract
    tab instead (PawPrint in line, Lakeshore Property a price rise in red), and the notice tile read None."""
    def broken(*args, **kwargs):
        raise ValueError("always")
    monkeypatch.setattr(engine, "_merge_contracts", broken)
    result, written = service.run_now(own, _month(tmp_path))
    assert result.report.contract_rows == [] and result.contracts == []
    assert not result.contracts_checked and not result.notice_dates_checked
    assert result.report.report_spend == september.report.report_spend
    text = _report_text(written)
    assert text.count("Not checked") == 2                             # the contract table and the renewals
    assert "None in the next 60 days" not in text and "Price rise" not in text
    contracts = own.workspace / "clinics" / result.clinic_key / "contracts.json"
    assert not contracts.exists()                                     # nothing saved in place of what was not combined


# --------------------------------------------------------------------------- a contract price the controller records


PHONED = "The rep said prices went up and I agreed on the phone."


def _contract_row_in_workbook(written: dict, vendor: str) -> tuple:
    """A contract vendor's row in the contract table of the workbook's Vendor spend report tab (the renewals above it
    can name the same vendor)."""
    rows = list(openpyxl.load_workbook(written["workbook"])["Vendor spend report"].iter_rows(values_only=True))
    start = next(index for index, row in enumerate(rows) if row[0] == "Contract vendor")
    return next(row for row in rows[start + 1:] if isinstance(row[0], str) and row[0].startswith(vendor))


def _row_note_in_workbook(written: dict, vendor: str) -> str:
    """A contract vendor's note on the workbook's Vendor spend report tab: the Note column of its row."""
    return _contract_row_in_workbook(written, vendor)[6]


def _medwaste(result):
    return next(row for row in result.report.contract_rows if row.vendor.startswith("MedWaste"))


def test_a_recorded_contract_price_changes_no_figure_and_is_shown_beside_the_price_read(own, tmp_path):
    """The user's decision: "Keep it, but don't let it clear the flag. The row and the top figure keep measuring against
    the price the tool read (385.00); her price and reason show beside it." The tool cannot tell a contract it read wrong
    from a price agreed by phone, so it never chooses."""
    folder = _month(tmp_path)
    first, before = service.run_now(own, folder)
    rise = next(f for f in first.findings if f.rule == "above_contract")
    service.save_review(own, first, rise.identity, "Open", "Asked MedWaste for the signed amendment.")
    second, _ = service.run_now(own, folder)
    service.record_contract_price(own, second, "MedWaste Solutions Canada", "410.00", "2026-08-01", PHONED)
    recorded, written = service.run_now(own, folder)

    row, was = _medwaste(recorded), _medwaste(second)
    assert (row.contract_amount, row.invoiced, row.variance, row.flag) == (Decimal("385.00"), Decimal("410.00"),
                                                                        Decimal("25.00"), "price_rise")
    assert row.note.startswith(was.note) and "300.00 a year" in row.note       # the cost over a year stays
    assert "records the contract price as 410.00 a month" in row.note and PHONED in row.note and "385.00" in row.note
    assert [r.flag for r in recorded.report.contract_rows] == [r.flag for r in second.report.contract_rows]
    item = next(f for f in recorded.report.exceptions if f.rule == "above_contract")
    assert item.identity == rise.identity and item.status == "Waiting" and item.note == "Asked MedWaste for the signed amendment."
    assert PHONED in item.detail                                               # beside it, not a second problem
    assert [f.identity for f in recorded.report.exceptions] == [f.identity for f in second.report.exceptions]
    mine = next(f for f in recorded.findings if f.rule == "contract_price_recorded")
    assert mine.severity == "info" and not mine.for_marcus
    assert _contract_row_in_workbook(written, "MedWaste")[3] == 25             # still 25.00 above contract on his sheet
    # Marcus reads it in the row's note, which a report prints as the month made it (a narrow PDF column wraps it).
    assert _row_note_in_workbook(written, "MedWaste") == f"{was.note} The controller records the contract price as " \
        f"410.00 a month from Aug 1, 2026 (the price read from the contract on file is 385.00). Reason: {PHONED} This " \
        "changes no figure: the price in force changes only with a paper signed by both parties."


def _signed_medwaste_amendment(folder: Path) -> None:
    from make_october import write_document

    write_document(
        folder / "contracts" / "MedWaste_Amendment_No1_countersigned.pdf", ["MedWaste Solutions Canada"],
        "AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT", [], [], None,
        ["Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),",
         "amending their agreement dated June 1, 2024.",
         "",
         "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.",
         "2. This amendment takes effect on August 1, 2026.",
         "3. All other terms of the agreement remain in effect."],
        ["For the Contractor:", "/s/ R. Delgado, Account Manager        Date: October 16, 2026", "",
         "For the Client:", "/s/ Dana Whitfield, Controller        Date: October 20, 2026"])


def test_a_recorded_price_carries_into_the_next_month_until_a_signed_paper_makes_it_moot(own, figures, tmp_path):
    september, _ = service.run_now(own, SEPTEMBER)
    service.record_contract_price(own, september, "MedWaste Solutions Canada", "410.00", "2026-08-01", PHONED)
    folder, _ = figures
    october, written = service.run_now(own, folder)
    assert PHONED in _medwaste(october).note and PHONED in _row_note_in_workbook(written, "MedWaste")
    assert _medwaste(october).contract_amount == Decimal("385.00")

    # The amendment, signed by both parties, arrives with September's files (as a6's "Add the signed amendment" adds it).
    signed = _month(tmp_path, _signed_medwaste_amendment)
    settled, written = service.run_now(own, signed)
    assert _medwaste(settled).contract_amount == Decimal("410.00")              # the paper changed the price in force
    assert PHONED not in _medwaste(settled).note and PHONED not in _row_note_in_workbook(written, "MedWaste")
    moot = next(f for f in settled.findings if f.rule == "contract_price_recorded")
    assert "no longer needed" in moot.title and not moot.for_marcus


def test_a_countersigned_amendment_added_beside_the_vendor_signed_copy_changes_the_price(own, figures, tmp_path):
    """Found while building the recorded price: the rehearsal October holds MedWaste's Amendment No. 1 signed by the
    vendor only. Adding the copy both parties signed beside it (as "Add the signed amendment" does) changed nothing:
    of two copies of one change, whichever was read first was kept, and the vendor's copy sorts first."""
    from monthend.engine import _one_contract_per_vendor
    from monthend.models import Contract, ContractTerm

    signed = ContractTerm(amount=Decimal("410.00"), effective=dt.date(2026, 8, 1), label="Amendment No. 1",
                          signed_on=dt.date(2026, 10, 20))
    vendors = Contract(file="a.pdf", vendor="MedWaste Solutions Canada", terms=[signed.model_copy(update={"signed_on": None})])
    both = Contract(file="b.pdf", vendor="MedWaste Solutions Canada", terms=[signed])
    for order in ([vendors, both], [both, vendors]):
        [joined] = _one_contract_per_vendor(order)
        assert [(term.amount, term.signed_on) for term in joined.terms] == [(Decimal("410.00"), signed.signed_on)]

    service.run_now(own, SEPTEMBER)
    folder, _ = figures
    october = tmp_path / "October"
    shutil.copytree(folder, october)
    _signed_medwaste_amendment(october)
    result, _ = service.run_now(own, october)
    assert _medwaste(result).contract_amount == Decimal("410.00")
    assert not any(f.rule in {"amendment_not_signed", "above_contract"} and "MedWaste" in f.title for f in result.findings)

