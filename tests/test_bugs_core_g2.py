"""Group 2 fixes in the core: files taken for what they are not, a correction not counted, decisions attached to the
wrong exception, a month not flagged for running again, and cleared exceptions listed again.

Each test failed on 93fe8d4.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
import time
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from monthend import engine, files, service
from monthend.cache import ReadingCache
from monthend.engine import clinic_memory, run_month
from monthend.intake import take_inventory
from monthend.outputs import write_outputs
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"


def _settings(tmp_path: Path):
    return dataclasses.replace(get_settings(workspace=tmp_path / "memory", use_ai=False), model="claude-opus-5-5")


def _month(folder: Path, name: str = "October", number: int = 10, last: int = 31,
           clinic: str = "Harbourline Veterinary Group Inc., Lakeshore Clinic") -> Path:
    """A month's files at their smallest: a CSV ledger export with one rent invoice entered."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "GL_Export.csv").write_text("\n".join([
        f'"{clinic}"',
        f'"Activity for {name} 1 to {name} {last}, 2026"',
        f'"Opening balances at {name} 1: account 1000 Operating bank account 10,000.00."',
        "Date,Entry,Source,Account,Account name,Payee / payer,Memo,Debit,Credit",
        f"2026-{number:02d}-05,JE-1,AP,6100,Rent,Lakeshore Property Holdings,Rent,10.00,",
        f"2026-{number:02d}-05,JE-1,AP,2000,Accounts payable,Lakeshore Property Holdings,Rent,,10.00",
    ]) + "\n", encoding="utf-8")
    return folder


def _payroll_fails(monkeypatch, why: Exception):
    def broken(*args, **kwargs):
        raise why
    monkeypatch.setattr(engine, "payroll_findings", broken)


# --------------------------------------------------------------------------- 3, 8a, 8b: what a file is


def test_the_workbook_the_tool_completed_is_read_as_the_tracking_workbook(september, tmp_path):
    completed = write_outputs(september, tmp_path / "outputs")["workbook"]
    folder = tmp_path / "September"
    shutil.copytree(SEPTEMBER, folder)
    shutil.copy(completed, folder / "Tracking_Workbook_Lakeshore.xlsx")      # Dana carries on in the completed one
    kinds = {item.name: item.kind for item in take_inventory(folder, ReadingCache(tmp_path / "readings")).items}
    assert kinds["Tracking_Workbook_Lakeshore.xlsx"] == "workbook"
    assert kinds["GL_Export_Sep2026.xlsx"] == "ledger"


def test_the_banks_download_with_debit_and_credit_columns_is_not_taken_for_a_ledger(tmp_path):
    folder = _month(tmp_path / "October")
    (folder / "Activity_Nov1-5.csv").write_text("Account Number,Date,Description,Debit,Credit,Balance\n"
                                               "100-4471-882,2026-11-02,CHQ 1234,6200.00,,3800.00\n"
                                               "100-4471-882,2026-11-03,DEPOSIT,,500.00,4300.00\n", encoding="utf-8")
    result = run_month(folder, _settings(tmp_path))
    download = next(row for row in result.inventory if row.name == "Activity_Nov1-5.csv")
    assert download.kind == "other" and "items in transit" in download.note
    assert not any(f.rule == "extra_ledger_export" for f in result.findings)


def test_a_photo_in_a_zip_in_the_invoices_folder_is_an_invoice(tmp_path):
    folder = _month(tmp_path / "October")
    (folder / "invoices").mkdir()
    with zipfile.ZipFile(folder / "invoices" / "photos.zip", "w") as bundle:
        bundle.write(SEPTEMBER / "invoices" / "IMG_2202.jpg", "IMG_2202.jpg")
    items = take_inventory(folder, ReadingCache(tmp_path / "readings"), staging=tmp_path / "staging", use_ocr=False).items
    photo = next(item for item in items if item.name.endswith("IMG_2202.jpg"))
    assert (photo.name, photo.kind) == ("invoices/photos/IMG_2202.jpg", "invoice")


# --------------------------------------------------------------------------- 4: the controller's figures


def test_a_correction_counts_when_the_same_invoice_was_saved_twice(tmp_path):
    settings = _settings(tmp_path)
    folder = _month(tmp_path / "October")
    (folder / "invoices").mkdir()
    for name in ("QS-08986.pdf", "QS-08986 (1).pdf"):
        shutil.copy(SEPTEMBER / "invoices" / "QuickShip_QS-08986.pdf", folder / "invoices" / name)
    first = run_month(folder, settings)
    document = first.documents[0]
    figures = service.check_figures("10.00", "1.30", "", "11.30", number=document.number, vendor=document.vendor)
    service.correct_document(settings, first, "QS-08986.pdf", figures, "The paper says 11.30.")
    after = run_month(folder, settings)
    assert [d.total for d in after.documents] == [Decimal("11.30")]
    assert not any(f.rule == "same_number_different_amount" for f in after.findings)
    assert [f.rule for f in after.findings if f.rule.startswith("document_corrected")] == ["document_corrected"]


# --------------------------------------------------------------------------- 5: a decision on the exception it was made on


def test_a_note_from_the_command_line_goes_to_the_month_processed_last(tmp_path):
    from monthend.cli import main

    memory = str(tmp_path / "memory")
    main(["run", str(_month(tmp_path / "Riverside", clinic="Harbourline Inc., Riverside Clinic")), "--workspace", memory])
    time.sleep(1.1)                                     # a run's time is kept to the second
    main(["run", str(_month(tmp_path / "Bayview", clinic="Harbourline Inc., Bayview Clinic")), "--workspace", memory])
    assert main(["note", "1", "--note", "Invoice to follow.", "--workspace", memory]) == 0
    settings = dataclasses.replace(_settings(tmp_path), workspace=Path(memory))
    assert clinic_memory(settings, "bayview-clinic").decisions()
    assert not clinic_memory(settings, "riverside-clinic").decisions()


def test_accepting_a_step_that_failed_in_september_does_not_accept_it_failing_in_october(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    _payroll_fails(monkeypatch, KeyError("september's fault"))
    september = run_month(_month(tmp_path / "September", "September", 9, 30), settings)
    step = next(f for f in september.findings if f.rule == "step_failed")
    service.save_review(settings, september, step.identity, "Accepted", "Payroll checked by hand for September.")
    assert next(f for f in run_month(_month(tmp_path / "September", "September", 9, 30), settings).findings
                if f.rule == "step_failed").status == "Accepted"                # the same month: still her decision
    _payroll_fails(monkeypatch, ZeroDivisionError("another fault"))
    october = run_month(_month(tmp_path / "October"), settings)
    failed = next(f for f in october.findings if f.rule == "step_failed")
    assert failed.status == "To look at" and not failed.note


def test_each_invoice_in_a_file_of_several_has_an_exception_of_its_own():
    from monthend.memory import Decision, apply_decisions
    from monthend.models import InvoiceDoc, Ledger
    from monthend.profile import Profile
    from monthend.reconcile.payables import Payables
    from monthend.rules.invoices import invoice_findings

    sha = "ab" * 32
    documents = [
        InvoiceDoc(file="invoices/scan0013.pdf", sha=sha, vendor="QuickShip Courier", number="QS-1",
                   total=Decimal("51.70"), problems=["The lines do not add up to the subtotal."]),
        InvoiceDoc(file="invoices/scan0013.pdf#p3", sha=f"{sha}#p3", vendor="Northpaw Wholesale", number="NPW-9",
                   total=Decimal("812.00"), problems=["The lines do not add up to the subtotal."]),
    ]
    ledger = Ledger(file="gl.csv", period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31))
    found = [f for f in invoice_findings(documents, Payables(), Profile(), ledger, {}, [], None)
             if f.rule == "reading_not_reliable"]
    assert found[0].identity == f"reading_not_reliable:{sha[:16]}"           # a single invoice's is as it was
    checked = found[0]
    apply_decisions(found, {checked.identity: Decision(identity=checked.identity, status="Accepted", note="Checked by eye.",
                                                       facts_hash=checked.facts_hash, at=dt.datetime(2026, 11, 2))},
                    None, "2026-10")
    assert [f.status for f in found] == ["Accepted", "To look at"]


# --------------------------------------------------------------------------- 6b, 7: months in order


def test_a_month_processed_before_the_month_it_follows_is_flagged_once_that_month_is_processed(tmp_path):
    settings = _settings(tmp_path)
    run_month(_month(tmp_path / "October"), settings)
    run_month(_month(tmp_path / "September", "September", 9, 30), settings)
    assert [m.month for m in service.list_months(settings) if m.stale] == ["2026-10"]
    run_month(_month(tmp_path / "October"), settings)                            # processed again: built on September
    assert not any(m.stale for m in service.list_months(settings))


def test_an_exception_cleared_in_september_is_not_listed_as_cleared_again_in_october(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    _payroll_fails(monkeypatch, KeyError("august's fault"))
    run_month(_month(tmp_path / "August", "August", 8, 31), settings)
    monkeypatch.undo()
    september = run_month(_month(tmp_path / "September", "September", 9, 30), settings)
    assert [memo.rule for memo in september.resolved] == ["step_failed"]
    october = run_month(_month(tmp_path / "October"), settings)
    assert october.resolved == []


# --------------------------------------------------------------------------- the copy kept of a damaged file


def test_a_damaged_copy_that_cannot_be_opened_is_not_reported_or_saved_over(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    folder = _month(tmp_path / "October")
    first = run_month(folder, settings)
    profile = settings.workspace / "clinics" / first.clinic_key / "profile.json"
    profile.write_text('{"clinic": ', encoding="utf-8")                         # damaged again
    kept = profile.with_name("profile.json.damaged")
    kept.write_text("the copy kept the first time", encoding="utf-8")
    real_text, real_bytes = files.read_text, files.read_bytes

    def held(real):
        def read(path, *args, **kwargs):
            if str(path).endswith(".damaged"):                                    # a sync client holding it
                raise PermissionError(13, "The process cannot access the file")
            return real(path, *args, **kwargs)
        return read
    monkeypatch.setattr(files, "read_text", held(real_text))
    monkeypatch.setattr(files, "read_bytes", held(real_bytes))
    again = run_month(folder, settings)
    monkeypatch.undo()
    lost = next(f for f in again.findings if f.rule == "memory_unreadable")
    assert "profile.json could not be read" in lost.detail and ".damaged could not" not in lost.detail
    assert kept.read_text(encoding="utf-8") == "the copy kept the first time"


def test_an_acceptance_saved_by_an_earlier_version_holds_for_its_own_month_only(tmp_path, monkeypatch):
    """Earlier versions filed a failed step under the step alone; such a decision is read as the month it was made in."""
    from monthend.memory import Decision
    from monthend.models import Finding

    settings = _settings(tmp_path)
    _payroll_fails(monkeypatch, KeyError("a fault"))
    september_files = _month(tmp_path / "September", "September", 9, 30)
    run_month(september_files, settings)
    facts = Finding(rule="step_failed", family="inputs", identity="-", title="-", facts={"step": "checking payroll"})
    memory = clinic_memory(settings, "Lakeshore Clinic")
    memory.record(Decision(identity="step_failed:checking-payroll", status="Accepted", facts_hash=facts.facts_hash,
                           note="Payroll checked by hand for September.", title="The tool could not finish checking payroll",
                           by="dana", at=dt.datetime(2026, 10, 2, 9, 0), month="2026-09"))      # as saved before
    log = settings.workspace / "clinics" / "lakeshore-clinic" / "decisions.jsonl"
    saved = log.read_bytes()

    september = run_month(september_files, settings)
    failed = next(f for f in september.findings if f.rule == "step_failed")
    assert (failed.status, failed.note) == ("Accepted", "Payroll checked by hand for September.")
    october = run_month(_month(tmp_path / "October"), settings)
    assert next(f for f in october.findings if f.rule == "step_failed").status == "To look at"
    assert log.read_bytes() == saved                                                # read, never rewritten
