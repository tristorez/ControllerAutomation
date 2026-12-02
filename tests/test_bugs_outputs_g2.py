"""Dana's workbook as she keeps it, bills that name no foreign currency, and dates and names as printed.

A checklist tab that mentions the report is not the report. Last month's unpaid list is the one
dated last month, whatever the order of the tabs, and its invoices are found by their heading.
A lab test (PT/INR), a defibrillator (AED), a glove size or a plan letter beside a "$" is not a
currency. A memory folder named from the home folder ("~/...") is in the home folder. "30 Sep 26"
is September 30, 2026. A vendor printed in the plural on one paper and the singular on another is one vendor.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import openpyxl
import pytest

from monthend import currency
from monthend.dates import parse_date
from monthend.names import same_vendor
from monthend.outputs.workbook import write_workbook
from monthend.readers.workbook import read_workbook
from monthend.settings import get_settings

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
TEMPLATE = SEPTEMBER / "Tracking_Workbook_Lakeshore.xlsx"


def _danas(tmp_path: Path, change) -> Path:
    """Dana's September workbook with one change made to it, saved as a new file."""
    book = openpyxl.load_workbook(str(TEMPLATE))
    change(book)
    path = tmp_path / "Tracking_Workbook_Lakeshore.xlsx"
    book.save(str(path))
    return path


# --------------------------------------------------------------------------- Dana's workbook


def test_a_checklist_tab_that_mentions_the_report_is_left_as_dana_wrote_it(september, tmp_path):
    def checklist(book):
        sheet = book.create_sheet("Checklist", 0)
        sheet["A1"] = "Month-end checklist"
        sheet["A2"] = "1. Reconcile both bank accounts"
        sheet["A3"] = "2. Send the vendor spend report to Marcus by the 5th"

    template = _danas(tmp_path, checklist)
    assert read_workbook(template, month_start=dt.date(2026, 9, 1)).sheets["report"] == "Vendor spend report"
    book = openpyxl.load_workbook(str(write_workbook(september, template, tmp_path / "out")))
    assert [book["Checklist"].cell(row=row, column=1).value for row in (1, 2, 3)] == [
        "Month-end checklist", "1. Reconcile both bank accounts", "2. Send the vendor spend report to Marcus by the 5th"]
    report = book["Vendor spend report"]
    assert report["A1"].value == september.report.title
    assert "Every number names its source" in report["A2"].value          # the report itself, not the blank layout


def _newest_first(book):
    """Dana keeps her lists of unpaid invoices newest first: Aug 31, then an older Jul 31."""
    august = book["Open payables Aug 31"]
    july = book.copy_worksheet(august)
    july.title = "Open payables Jul 31"
    july["B2"] = "LH-02490"
    book.move_sheet(july, offset=book.index(august) + 1 - book.index(july))


def test_last_months_list_is_the_one_dated_last_month_whatever_the_order_of_the_tabs(september, tmp_path):
    template = _danas(tmp_path, _newest_first)
    read = read_workbook(template, month_start=dt.date(2026, 9, 1))
    assert (read.sheets["open_payables"], read.open_payables_as_of) == ("Open payables Aug 31", dt.date(2026, 8, 31))
    assert "LH-02507" in [item.number for item in read.open_payables]
    book = openpyxl.load_workbook(str(write_workbook(september, template, tmp_path / "out")))
    assert [name for name in book.sheetnames if name.startswith("Open payables")] == ["Open payables Aug 31",
                                                                                       "Open payables Sep 30"]
    assert "Payment entry" in [cell.value for cell in book["Open payables Aug 31"][1]]


def test_last_months_invoices_are_marked_paid_whatever_the_order_of_her_columns(september, tmp_path):
    def number_first(book):
        for row in book["Open payables Aug 31"].iter_rows():
            row[0].value, row[1].value = row[1].value, row[0].value      # Invoice no. | Vendor | ...

    sheet = openpyxl.load_workbook(str(write_workbook(september, _danas(tmp_path, number_first), tmp_path / "out")))[
        "Open payables Aug 31"]
    headings = [cell.value for cell in sheet[1]]
    paid, entry = headings.index("Amount paid") + 1, headings.index("Payment entry") + 1
    marked = {sheet.cell(row=row, column=1).value: sheet.cell(row=row, column=entry).value
              for row in range(2, sheet.max_row + 1) if sheet.cell(row=row, column=paid).value is not None}
    assert marked == {number: ", ".join(a.payment_entry for a in paid_with)
                      for number, paid_with in september.payables.opening_paid.items()}


# --------------------------------------------------------------------------- currency


# A currency printed against the amounts still decides: before them, after them, or a single letter against its sign.
PRINTED = [(["Total due USD 1,234.56"], "USD"), (["Widgets 1,234.56 EUR", "Total 1,234.56"], "EUR"),
           (["Prices in GBP", "Widgets 100.00", "Total 100.00"], "GBP"), (["Subtotal A$90.00", "Total A$100.00"], "AUD"),
           (["Total S$ 100.00"], "SGD"), (["Balance due (CAD) $1,039.60"], "CAD")]


@pytest.mark.parametrize("line", [
    "PT/INR coagulation panel 85.00",            # a lab test: International Normalised Ratio
    "AED pads, adult 2 x 89.00 178.00",          # a defibrillator
    "Nitrile exam gloves, size S $45.00",        # a glove size
    "Plan A $250.00",                            # a plan letter
    "Vitamin A $12.40",
    "Pimobendan for CHF 3 x 40.00 120.00",       # congestive heart failure
])
def test_a_lab_test_a_defibrillator_a_size_or_a_plan_letter_is_not_a_currency(line):
    assert currency.from_text(["Clearwater Diagnostics Lab", "Toronto, ON M5J 2N8", line, "Total $1,234.56"], "CAD") == (
        "CAD", "")
    assert [currency.from_text(rows, "CAD")[0] for rows, _ in PRINTED] == [code for _, code in PRINTED]


# --------------------------------------------------------------------------- the memory folder, dates


def test_a_memory_folder_named_from_the_home_folder_is_in_the_home_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_WORKSPACE", "~/Month-end close (test)")
    monkeypatch.chdir(tmp_path)
    assert get_settings().workspace == Path.home() / "Month-end close (test)"


def test_a_day_month_and_two_digit_year_is_read_as_that_day():
    assert parse_date("30 Sep 26", default_year=2026) == dt.date(2026, 9, 30)
    assert parse_date("Paid 1 Oct 26", near=dt.date(2026, 9, 30)) == dt.date(2026, 10, 1)
    # A month and a day with a full year after them is read as it was.
    assert parse_date("Page 1 September 26, 2026", default_year=2026) == dt.date(2026, 9, 26)
    assert parse_date("Sep 26", default_year=2026) == dt.date(2026, 9, 26)


def test_a_vendor_printed_in_the_plural_on_one_paper_is_the_same_vendor():
    assert same_vendor("Fresh Linen Service", "Fresh Linen Services Ltd.")
    assert same_vendor("CleanSlate Janitorial Services Inc.", "CLEANSLATE JANITORIAL SERVICE")
    assert same_vendor("Clearwater Diagnostics Labs", "Clearwater Diagnostics Lab")
    # Other companies stay apart.
    assert not same_vendor("Fresh Linen Services", "Fresh Linen Supply")
    assert not same_vendor("Harbour Glass", "Harbour Gas")
