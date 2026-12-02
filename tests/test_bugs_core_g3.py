"""Group 3 changes in the core: a skipped month is said, `monthend note` and `monthend exclude` take --clinic and
--month, and a document left out takes no part in finding duplicates.

Each test failed on 93fe8d4.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from monthend import service
from monthend.engine import clinic_memory, run_month
from monthend.outputs import write_outputs
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"
MONTHS = {7: ("July", 31), 8: ("August", 31), 9: ("September", 30), 10: ("October", 31)}


def _settings(tmp_path: Path):
    return dataclasses.replace(get_settings(workspace=tmp_path / "memory", use_ai=False), model="claude-opus-5-5")


def _month(folder: Path, number: int = 10, clinic: str = "Harbourline Veterinary Group Inc., Lakeshore Clinic",
           rows: list[str] | None = None, opening: bool = True) -> Path:
    """A month's files at their smallest: a CSV ledger export, by default with one rent invoice entered."""
    name, last = MONTHS[number]
    rows = rows or [f"2026-{number:02d}-05,JE-1,AP,6100,Rent,Lakeshore Property Holdings,Rent,10.00,",
                    f"2026-{number:02d}-05,JE-1,AP,2000,Accounts payable,Lakeshore Property Holdings,Rent,,10.00"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "GL_Export.csv").write_text("\n".join([
        f'"{clinic}"',
        f'"Activity for {name} 1 to {name} {last}, 2026"',
        f'"Opening balances at {name} 1: account 1000 Operating bank account 10,000.00."' if opening else '""',
        "Date,Entry,Source,Account,Account name,Payee / payer,Memo,Debit,Credit",
        *rows,
    ]) + "\n", encoding="utf-8")
    return folder


def _statement(path: Path, number: int, opening: str, lines: list[tuple[int, str, str]]) -> None:
    """A typed statement in the Kestrel layout the tests use, for account 100-4471-882 and any month."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    name, last = MONTHS[number]
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=letter)
    balance, out, came = Decimal(opening), Decimal("0.00"), Decimal("0.00")
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(46, 740, "Kestrel Commercial Bank")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(360, 740, "Business Account Statement")
    pdf.drawString(46, 716, "Harbourline Veterinary Group Inc.")
    pdf.drawString(330, 716, "Operating account 100-4471-882")
    pdf.drawString(330, 702, f"Statement period: {name} 1 to {name} {last}, 2026")
    pdf.drawString(330, 688, "Page 1 of 1")
    pdf.drawString(46, 666, "Opening balance")
    pdf.drawRightString(566, 666, f"${balance:,.2f}")
    y = 648
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawString(46, y, "Date")
    pdf.drawString(100, y, "Description")
    for x, label in ((400, "Withdrawals"), (480, "Deposits"), (566, "Balance")):
        pdf.drawRightString(x, y, label)
    pdf.setFont("Helvetica", 9)
    for day, description, amount in lines:
        y -= 16
        value = Decimal(amount)
        balance += value
        pdf.drawString(46, y, f"{name[:3]} {day:02d}")
        pdf.drawString(100, y, description)
        if value < 0:
            out -= value
            pdf.drawRightString(400, y, f"{-value:,.2f}")
        else:
            came += value
            pdf.drawRightString(480, y, f"{value:,.2f}")
        pdf.drawRightString(566, y, f"{balance:,.2f}")
    pdf.drawString(46, y - 22, "Closing balance")
    pdf.drawRightString(566, y - 22, f"${balance:,.2f}")
    pdf.drawString(46, y - 38, f"Total withdrawals: ${out:,.2f}")
    pdf.drawString(220, y - 38, f"Total deposits: ${came:,.2f}")
    pdf.drawString(380, y - 38, f"Number of items: {len(lines)}")
    pdf.showPage()
    pdf.save()


# --------------------------------------------------------------------------- a skipped month


def test_a_skipped_month_is_named_on_the_controllers_list_and_on_marcuss_report(tmp_path):
    settings = _settings(tmp_path)
    run_month(_month(tmp_path / "August", 8), settings)
    october = run_month(_month(tmp_path / "October", 10), settings)
    assert october.previous_month == "2026-08"                         # still built on August's close, as before
    skipped = next(f for f in october.findings if f.rule == "months_not_processed")
    assert skipped.title == ("September 2026 has not been processed, so October starts from August's close: unpaid "
                             "invoices and open bank items are as they stood then")
    assert skipped.suggestion == "Process September 2026, then October again."
    assert skipped.identity == "months_not_processed:lakeshore-clinic:2026-09"
    assert skipped.for_marcus and skipped.severity == "action" and skipped in october.report.exceptions
    report = openpyxl.load_workbook(write_outputs(october, tmp_path / "outputs")["report"]).active
    assert any("September 2026 has not been processed" in str(value)
               for row in report.iter_rows(values_only=True) for value in row if value)


def test_every_skipped_month_is_named(tmp_path):
    settings = _settings(tmp_path)
    run_month(_month(tmp_path / "July", 7), settings)
    october = run_month(_month(tmp_path / "October", 10), settings)
    skipped = next(f for f in october.findings if f.rule == "months_not_processed")
    assert skipped.title.startswith("August 2026 and September 2026 have not been processed, so October starts from "
                                    "July's close")
    assert skipped.suggestion == "Process August 2026 and September 2026, then October again."
    assert skipped.identity == "months_not_processed:lakeshore-clinic:2026-08+2026-09"
    run_month(_month(tmp_path / "August", 8), settings)                      # the months filled in, in order
    september = run_month(_month(tmp_path / "September", 9), settings)
    assert not any(f.rule == "months_not_processed" for f in september.findings)
    assert [m.month for m in service.list_months(settings) if m.stale] == ["2026-10"]


def test_a_skipped_month_does_not_lend_its_closing_balance_as_the_opening_balance(tmp_path):
    settings = _settings(tmp_path)
    rent = [(10, "Rent", "-100.00")]
    august = _month(tmp_path / "August", 8, rows=["2026-08-10,JE-1,CD,6100,Rent,X,Rent,100.00,",
                                                   "2026-08-10,JE-1,CD,1000,Operating bank account,X,Rent,,100.00"])
    _statement(august / "bank" / "august.pdf", 8, "10000.00", rent)
    assert run_month(august, settings).reconciled_count == 1
    october = _month(tmp_path / "October", 10, opening=False,             # this export gives no opening balance
                     rows=["2026-10-10,JE-9,CD,6100,Rent,X,Rent,100.00,",
                           "2026-10-10,JE-9,CD,1000,Operating bank account,X,Rent,,100.00"])
    _statement(october / "bank" / "october.pdf", 10, "5000.00", rent)
    result = run_month(october, settings)
    assert not any(f.rule == "opening_balance_from_last_month" for f in result.findings)     # August's 9,900.00 is not used
    missing = next(f for f in result.findings if f.rule == "opening_balance_missing")
    assert missing.detail == ("The tool's memory holds no closing balance for this account from September 2026 to use "
                              "instead.")


# --------------------------------------------------------------------------- --clinic and --month


@pytest.fixture()
def three_months(tmp_path):
    """Riverside's September and October, then Bayview's October (processed last); Riverside's September has a bill."""
    from monthend.cli import main

    memory = str(tmp_path / "memory")
    september = _month(tmp_path / "Riverside-September", 9, clinic="Harbourline Inc., Riverside Clinic")
    (september / "invoices").mkdir()
    (september / "invoices" / "QS-08986.pdf").write_bytes((SEPTEMBER / "invoices" / "QuickShip_QS-08986.pdf").read_bytes())
    for folder in (september, _month(tmp_path / "Riverside-October", 10, clinic="Harbourline Inc., Riverside Clinic"),
                   _month(tmp_path / "Bayview-October", 10, clinic="Harbourline Inc., Bayview Clinic")):
        assert main(["run", str(folder), "--workspace", memory]) == 0
    settings = dataclasses.replace(_settings(tmp_path), workspace=Path(memory))
    return settings, memory


def _decisions(settings, clinic: str) -> list:
    return clinic_memory(settings, clinic).log()


@pytest.mark.parametrize("clinic, month", [("Riverside Clinic", "2026-09"), ("RIVERSIDE-CLINIC", "2026-10")])
def test_a_note_goes_to_the_clinic_and_month_named(three_months, clinic, month):
    from monthend.cli import main

    settings, memory = three_months
    assert main(["note", "1", "--note", "Invoice to follow.", "--clinic", clinic, "--month", month,
                 "--workspace", memory]) == 0
    assert [(d.kind, d.month) for d in _decisions(settings, "riverside-clinic")] == [("decision", month)]
    assert not _decisions(settings, "bayview-clinic")


@pytest.mark.parametrize("option, value, listed", [("--clinic", "riverside clinic", ["September 2026", "October 2026"]),
                                                   ("--month", "2026-10", ["Riverside Clinic", "Bayview Clinic"])])
def test_one_option_that_fits_several_months_lists_them_and_records_nothing(three_months, capsys, option, value, listed):
    from monthend.cli import main

    settings, memory = three_months
    capsys.readouterr()
    assert main(["note", "1", "--note", "Invoice to follow.", option, value, "--workspace", memory]) == 1
    said = capsys.readouterr().err
    assert "nothing was recorded" in said and all(words in said for words in listed)
    assert not _decisions(settings, "riverside-clinic") and not _decisions(settings, "bayview-clinic")


def test_an_option_that_fits_no_month_says_so(three_months, capsys):
    from monthend.cli import main

    settings, memory = three_months
    capsys.readouterr()
    assert main(["exclude", "QS-08986.pdf", "--reason", "Not ours.", "--month", "2026-01", "--workspace", memory]) == 1
    said = capsys.readouterr().err
    assert "No month processed fits --month 2026-01" in said and "monthend status" in said
    assert not _decisions(settings, "riverside-clinic")


def test_a_document_is_left_out_of_and_put_back_into_the_month_named(three_months):
    from monthend.cli import main

    settings, memory = three_months
    named = ["--clinic", "Riverside Clinic", "--month", "2026-09", "--workspace", memory]
    assert main(["exclude", "QS-08986.pdf", "--reason", "Billed to Bayview.", *named]) == 0
    assert list(clinic_memory(settings, "riverside-clinic").exclusions().values())[0].month == "2026-09"
    assert main(["exclude", "QS-08986.pdf", "--undo", *named]) == 0
    assert clinic_memory(settings, "riverside-clinic").exclusions() == {}
    assert not _decisions(settings, "bayview-clinic")


# --------------------------------------------------------------------------- a document left out and its corrected copy


@pytest.mark.parametrize("left_out", [0, 1], ids=["first invoice in the scan", "second invoice in the scan"])
def test_a_document_left_out_takes_no_part_in_finding_duplicates(tmp_path, left_out):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    import make_october

    bills = [make_october.bill("AAH-05002"), make_october.bill("NPW-07650")]
    # The paper in the scan charges 15% where HST is 13%; the vendor's corrected copy charges 13% on a new amount.
    wrong = bills[left_out] = dataclasses.replace(bills[left_out], tax=str(bills[left_out].subtotal * Decimal("0.15")))
    amount = str(wrong.subtotal + 100)
    corrected = dataclasses.replace(wrong, lines=[("Corrected order", 1, amount, amount)], tax=make_october.hst(amount))
    counted = [corrected if b is wrong else b for b in bills]
    rows = []
    for entry, b in enumerate(counted, 1):
        day = f"2026-10-{b.date.day:02d}"
        rows += [f"{day},JE-{entry},AP,5010,Medical supplies,{b.vendor},{b.number},{b.subtotal},",
                 f"{day},JE-{entry},AP,1300,HST recoverable,{b.vendor},{b.number},{b.tax},",
                 f"{day},JE-{entry},AP,2000,Accounts payable,{b.vendor},{b.number},,{b.total}"]
    folder = _month(tmp_path / "October", 10, rows=rows)
    pdf = canvas.Canvas(str(folder / "scan0042.pdf"), pagesize=letter)        # one file holding both invoices
    for b in bills:
        make_october._standard_bill(pdf, b)
    pdf.save()
    settings = _settings(tmp_path)
    first = run_month(folder, settings)
    assert [d.number for d in first.documents] == [b.number for b in bills]
    assert [f.rule for f in first.findings if f.rule == "tax_overcharged"] == ["tax_overcharged"]

    service.exclude_document(settings, first, first.documents[left_out].file, "The vendor sent a corrected copy.")
    make_october.write_bill(folder / "scan0042_corrected.pdf", corrected)     # named after the scan: read after it
    after = run_month(folder, settings)
    assert not any(f.rule in {"same_number_different_amount", "same_invoice_twice", "tax_overcharged"}
                   for f in after.findings)                             # the paper left out raises nothing now
    assert [d.file for d in after.documents if d.sha in clinic_memory(settings, "Lakeshore Clinic").exclusions()] == \
        [first.documents[left_out].file]                                # and is listed as before
    assert sorted((r.number, r.total) for r in after.payables.records if r.counts_this_month) == \
        sorted((b.number, b.total) for b in counted)
    assert any(f.rule == "document_excluded" for f in after.findings)          # still listed as left out
