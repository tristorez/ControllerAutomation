"""Group 3 reader decisions: day and month order in all-number dates, and invoice numbers printed in groups.

Each test failed on 93fe8d4. The ones that pass ``month=`` to ``read_invoice`` use an argument 93fe8d4 does not have.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path

from monthend.readers.words import Page, Word

SEPTEMBER = (dt.date(2026, 9, 1), dt.date(2026, 9, 30))


def _page(rows, number: int = 1) -> Page:
    """A page from rows of (x, text) cells, each cell's words set left to right a word's space apart."""
    words = []
    for r, cells in enumerate(rows):
        for x, text in cells:
            for token in text.split():
                words.append(Word(text=token, x0=x, x1=x + 6 * len(token), top=40 + 14 * r, bottom=50 + 14 * r))
                x += 6 * len(token) + 3
    return Page(number=number, width=612, height=792, words=words)


def _invoice_page(*dates, number: str = "10234", number_row=None, page: int = 1) -> Page:
    rows = [[(40, "Northshore Medical Supply Ltd.")], [(40, "INVOICE")], number_row or [(40, f"Invoice No.: {number}")],
            *[[(40, line)] for line in dates], [(40, "Bill To: Lakeshore Veterinary Clinic")],
            [(40, "Description"), (300, "Qty"), (380, "Price"), (520, "Amount")],
            [(40, "Exam gloves"), (300, "10"), (390, "12.00"), (524, "120.00")],
            [(380, "Subtotal"), (524, "120.00")], [(380, "HST 13%"), (530, "15.60")], [(380, "Total"), (524, "135.60")]]
    return _page(rows, page)


def _read(*dates, month=None):
    from monthend.readers.invoice_text import read_invoice

    extra = {"month": month} if month is not None else {}
    return read_invoice([_invoice_page(*dates)], "invoice.pdf", "text", **extra)


def _ledger(tmp_path: Path, period_line: str, dates: list[str]):
    from monthend.readers.ledger import read_ledger

    rows = [f"{date},JE-{n},6100,10.00,\n{date},JE-{n},1000,,10.00\n" for n, date in enumerate(dates, 1)]
    path = tmp_path / "gl.csv"
    path.write_text("Lakeshore Veterinary Clinic\n" + period_line + "Date,Entry,Account,Debit,Credit\n" + "".join(rows))
    return read_ledger(path)


def _invoice_pdf(path: Path) -> Path:
    """A typed invoice dated 03/09/2026: September 3 or March 9."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    pdf = canvas.Canvas(str(path), pagesize=letter)
    y = 740
    for line in ["Northshore Medical Supply Ltd.", "INVOICE", "Invoice No.: 10234", "Invoice Date: 03/09/2026",
                 "Bill To: Lakeshore Veterinary Clinic, 12 Harbour St", ""]:
        pdf.drawString(50, y, line)
        y -= 18
    for cells in [("Description", "Qty", "Price", "Amount"), ("Exam gloves", "10", "12.00", "120.00")]:
        pdf.drawString(50, y, cells[0])
        pdf.drawString(300, y, cells[1])
        pdf.drawRightString(420, y, cells[2])
        pdf.drawRightString(560, y, cells[3])
        y -= 18
    for label, amount in [("Subtotal", "120.00"), ("HST 13%", "15.60"), ("Total", "135.60")]:
        pdf.drawString(380, y, label)
        pdf.drawRightString(560, y, amount)
        y -= 18
    pdf.save()
    return path


# --------------------------------------------------------------------------- the ledger: one order for the whole file


def test_a_day_first_ledger_reads_every_date_the_same_way(tmp_path):
    """Repro: a CSV export in day-first order (as QuickBooks Online Canada writes it): 03/09/2026 and 15/09/2026.
    On 93fe8d4 the first was read as March 9 and the second as September 15, and the entry was 'outside the period'."""
    ledger = _ledger(tmp_path, "Activity for September 1 to September 30, 2026\n", ["03/09/2026", "15/09/2026"])
    assert sorted({line.date for line in ledger.lines}) == [dt.date(2026, 9, 3), dt.date(2026, 9, 15)]
    assert not ledger.problems


def test_a_ledger_whose_dates_could_be_either_way_takes_the_order_that_puts_them_in_its_period(tmp_path):
    ledger = _ledger(tmp_path, "Activity for September 1 to September 30, 2026\n", ["03/09/2026", "05/09/2026"])
    assert sorted({line.date for line in ledger.lines}) == [dt.date(2026, 9, 3), dt.date(2026, 9, 5)]
    assert not ledger.problems


def test_a_ledger_with_no_period_takes_the_order_that_puts_its_entries_in_one_month(tmp_path):
    ledger = _ledger(tmp_path, "", ["03/09/2026", "05/09/2026", "07/09/2026"])
    assert sorted({line.date for line in ledger.lines}) == [dt.date(2026, 9, 3), dt.date(2026, 9, 5), dt.date(2026, 9, 7)]
    assert (ledger.period_start, ledger.period_end) == SEPTEMBER


def test_a_ledger_writing_its_dates_both_ways_reads_each_as_it_stands_and_says_so(tmp_path):
    ledger = _ledger(tmp_path, "Activity for September 1 to September 30, 2026\n", ["15/09/2026", "09/16/2026"])
    assert sorted({line.date for line in ledger.lines}) == [dt.date(2026, 9, 15), dt.date(2026, 9, 16)]
    assert any("day first (15/09/2026)" in problem and "month first (09/16/2026)" in problem for problem in ledger.problems)


# --------------------------------------------------------------------------- invoices: their own dates first, then the month


def test_an_invoice_whose_own_dates_show_day_first_reads_its_date_day_first():
    """Repro: 'Invoice Date: 03/09/2026', 'Due Date: 18/09/2026'. On 93fe8d4 the invoice was dated March 9."""
    doc = _read("Invoice Date: 03/09/2026", "Due Date: 18/09/2026")
    assert (doc.date, doc.due_date, doc.computed) == (dt.date(2026, 9, 3), dt.date(2026, 9, 18), [])
    # Its own dates settle it even when the ledger's month would say otherwise; no note is needed.
    doc = _read("Invoice Date: 08/09/2026", "Service period: 01/08/2026 to 31/08/2026", month=SEPTEMBER)
    assert (doc.date, doc.computed) == (dt.date(2026, 9, 8), [])


def test_an_invoice_whose_dates_could_be_either_way_takes_the_ledgers_month_and_says_so():
    """Uses read_invoice(month=...), which 93fe8d4 does not have."""
    note = "invoice date (day and month order taken from the ledger's month)"
    doc = _read("Invoice Date: 03/09/2026", "Due Date: 03/10/2026", month=SEPTEMBER)
    assert (doc.date, doc.due_date, doc.computed, doc.problems) == (dt.date(2026, 9, 3), dt.date(2026, 10, 3), [note], [])
    doc = _read("Invoice Date: 09/03/2026", month=SEPTEMBER)
    assert (doc.date, doc.computed) == (dt.date(2026, 9, 3), [note])
    # A date that reads the same either way needs nothing settled.
    assert _read("Invoice Date: 09/09/2026", month=SEPTEMBER).computed == []


def test_an_invoice_dated_03_09_in_a_september_month_is_dated_september_3(tmp_path):
    """The whole month run: a day-first ledger for September and a typed invoice dated 03/09/2026. On 93fe8d4 the
    invoice was dated March 9, 2026."""
    from monthend.engine import run_month
    from monthend.settings import get_settings

    month = tmp_path / "September"
    (month / "invoices").mkdir(parents=True)
    (month / "gl.csv").write_text(
        "Lakeshore Veterinary Clinic\nActivity for September 1 to September 30, 2026\nDate,Entry,Account,Payee,Debit,Credit\n"
        "03/09/2026,JE-1,5010,Northshore Medical Supply,135.60,\n03/09/2026,JE-1,2000,Northshore Medical Supply,,135.60\n")
    _invoice_pdf(month / "invoices" / "Northshore_10234.pdf")
    settings = dataclasses.replace(get_settings(workspace=tmp_path / "memory", use_ai=False), model="claude-opus-5-5")
    [doc] = run_month(month, settings).documents
    assert doc.date == dt.date(2026, 9, 3)
    assert doc.computed == ["invoice date (day and month order taken from the ledger's month)"]


def test_show_reads_a_file_as_it_would_in_the_month_given(tmp_path, capsys):
    """``monthend show <file> --month 2026-09``: the same reading the month's run gives. Uses an option 93fe8d4 does
    not have."""
    from monthend import cli

    path = _invoice_pdf(tmp_path / "Northshore_10234.pdf")
    assert cli.main(["show", str(path), "--month", "2026-09", "--workspace", str(tmp_path / "memory")]) == 0
    shown = capsys.readouterr().out
    assert "dated 2026-09-03" in shown and "taken from the ledger's month" in shown
    assert cli.main(["show", str(path), "--month", "Sept", "--workspace", str(tmp_path / "memory")]) == 1
    assert "such as 2026-09" in capsys.readouterr().err


# --------------------------------------------------------------------------- invoice numbers printed in groups


def test_an_invoice_number_printed_in_groups_is_read_whole():
    """Repro: 'Invoice No. 2026 0042'. On 93fe8d4 it was read as '2026', so two invoices from one vendor
    (2026 0042 and 2026 0043) looked like the same invoice billed twice."""
    from monthend.reconcile.payables import norm_number

    doc = _read("Invoice Date: 2026-09-14")
    assert doc.number == "10234"
    from monthend.readers.invoice_text import read_invoice

    doc = read_invoice([_invoice_page("Invoice Date: 2026-09-14", number="2026 0042")], "invoice.pdf", "text")
    assert doc.number == "2026 0042" and norm_number(doc.number) == "20260042"


def test_a_number_further_along_the_invoice_number_row_is_not_pulled_in():
    from monthend.readers.invoice_text import read_invoice

    def number(row):
        return read_invoice([_invoice_page("Invoice Date: 2026-09-14", number_row=row)], "invoice.pdf", "text").number

    # A customer number in a column of its own, a wide gap away.
    assert number([(40, "Invoice No. 2026 0042"), (300, "4471")]) == "2026 0042"
    # A word between them ends the number.
    assert number([(40, "Invoice No. 10234 Customer 4471")]) == "10234"
    assert number([(40, "Invoice No. 2026 0042 Date 2026-09-14")]) == "2026 0042"


def test_two_invoices_numbered_in_groups_in_one_scan_are_kept_apart():
    """Repro: one file holding invoices 2026 0042 and 2026 0043. On 93fe8d4 both pages read as '2026' and were
    taken for one invoice."""
    from monthend.readers.invoice_text import split_invoices

    pages = [_invoice_page("Invoice Date: 2026-09-14", number="2026 0042", page=1),
             _invoice_page("Invoice Date: 2026-09-15", number="2026 0043", page=2)]
    assert [len(group) for group in split_invoices(pages)] == [1, 1]
