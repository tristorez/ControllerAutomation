"""What the operating partner's report says about contracts, and what must never be missing from it.

Marcus's report is one Excel sheet in his own layout, written as a file of its own and as the
report tab of Dana's workbook. A price rise with no signed amendment is red, with what it adds
up to over a year, and leads the exceptions whatever status the controller gives it. A bill
below contract, or a catch-up for an earlier month, is not counted as above. A fixed-term
contract that renews unless notice is given is listed on top once the last day for notice is
within 60 days, with a renewal letter's new price, up or down. A document the controller left
out prints its reason, an unapplied contract paper is named beside its vendor, and every one of
the operating partner's own items is on the sheet: a sheet has no page to run out of.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

from monthend import service
from monthend.engine import run_month
from monthend.models import Contract, ContractTerm, Finding, SourceRef
from monthend.outputs import report_sheet, write_outputs
from monthend.reconcile.contracts import ContractRow, Renewal, _row_findings, renewals_due
from monthend.reconcile.payables import InvoiceRecord
from monthend.reconcile.report import _exception_order
from monthend.settings import get_settings

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
RED, AMBER = "00B42318", "00B54708"


@pytest.fixture(scope="module")
def written(september, tmp_path_factory) -> dict[str, Path]:
    return write_outputs(september, tmp_path_factory.mktemp("marcus"))


@pytest.fixture(scope="module")
def sheet(written):
    return openpyxl.load_workbook(str(written["report"])).active


def _lines(sheet) -> list[list]:
    """Each row's values, left to right, without the empty cells."""
    return [[value for value in row if value is not None] for row in sheet.iter_rows(values_only=True)]


def _row(sheet, first: str) -> tuple:
    """The cells of the row whose first cell is ``first``."""
    return next(row for row in sheet.iter_rows() if row[0].value == first)


def _section(sheet, header: str) -> dict[str, tuple]:
    """The rows under a section's heading, by their first cell, down to the blank row that ends it."""
    rows = list(sheet.iter_rows())
    start = next(index for index, row in enumerate(rows) if row[0].value == header)
    found = {}
    for row in rows[start + 1:]:
        if row[0].value is None:
            break
        found[row[0].value] = row
    return found


def _contract(sheet, vendor: str) -> tuple:
    return _section(sheet, "Contract vendor")[vendor]


def _text(sheet) -> str:
    return " | ".join(" ".join(str(value) for value in line) for line in _lines(sheet))


def _rows(result) -> dict[str, ContractRow]:
    return {row.vendor: row for row in result.report.contract_rows}


def test_a_price_rise_without_a_signed_amendment_is_flagged_with_its_cost_over_a_year(september, sheet):
    medwaste = _rows(september)["MedWaste Solutions Canada"]
    assert medwaste.flag == "price_rise"
    assert medwaste.note.startswith("Price rise without a signed amendment: 25.00 a month above contract")
    assert "(300.00 a year if it continues)" in medwaste.note
    # In the table: red, with what it adds up to over a year beside it.
    cells = _contract(sheet, "MedWaste Solutions Canada")
    assert cells[3].value == 25 and cells[3].font.color.rgb == RED
    assert "300.00 a year" in cells[6].value
    # And first among the exceptions, named the same way whether or not the controller has written a note.
    first = september.report.exceptions[0]
    assert first.rule == "above_contract" and first.status == "To look at" and not first.note
    assert first.title == ("MedWaste Solutions Canada: a price rise with no signed amendment, invoiced 410.00 against a "
                           "contract price of 385.00 (25.00 above)")
    assert any(str(line[0]).startswith("1. MedWaste Solutions Canada: a price rise with no signed amendment, invoiced 410.00")
               for line in _lines(sheet) if line)


def test_a_price_rise_stays_flagged_whatever_the_controller_marks_it(september, tmp_path):
    """Accepting it moves it down her list, but the table still shows it in red, and the notes say it is accepted."""
    month = september.model_copy(deep=True)
    rise = next(f for f in month.report.exceptions if f.rule == "above_contract")
    rise.status, rise.note = "Accepted", "Marcus accepted the new price; amendment to follow."
    page = openpyxl.load_workbook(str(report_sheet.write_report_xlsx(month, tmp_path))).active
    assert _contract(page, "MedWaste Solutions Canada")[3].font.color.rgb == RED
    line = next(row for row in page.iter_rows() if str(row[0].value).endswith(rise.title))
    assert line[6].value == "Accepted as is. Marcus accepted the new price; amendment to follow."


def test_a_bill_below_contract_is_not_counted_as_above(september, sheet):
    rows = _rows(september)
    assert rows["PawPrint Practice Software Ltd."].flag == "below"
    assert {rows[vendor].flag for vendor in ("Lakeshore Property Holdings", "CleanSlate Janitorial Services",
                                             "Brightline Equipment Leasing")} == {""}
    pawprint = _contract(sheet, "PawPrint Practice Software Ltd.")
    assert pawprint[3].value == -170 and pawprint[3].font.color.rgb == AMBER          # amber, not red
    assert "Expect a catch-up invoice." in pawprint[6].value
    cleanslate = _contract(sheet, "CleanSlate Janitorial Services")[3].font.color
    assert cleanslate is None or cleanslate.rgb not in {RED, AMBER}


def test_a_catch_up_is_not_a_price_above_contract():
    # October's PawPrint invoice: 1,790.00 against 1,620.00, which nets September's 170.00 shortfall to nil.
    row = ContractRow(vendor="PawPrint Practice Software Ltd.", contract_amount=D("1620.00"), invoiced=D("1790.00"),
                      variance=D("170.00"), running_variance=D("0.00"), months_tracked=2, term_label="Amendment No. 1",
                      term_effective=dt.date(2026, 9, 1))
    mine = [InvoiceRecord(key="pawprint:pp-03120", vendor="PawPrint Practice Software Ltd.", number="PP-03120",
                          subtotal=D("1790.00"), date=dt.date(2026, 10, 1))]
    findings = _row_findings(row, None, None, mine, dt.date(2026, 10, 1), dt.date(2026, 10, 31), "pawprint")
    assert [(f.rule, f.severity) for f in findings] == [("contract_caught_up", "info")]
    assert row.flag == "caught_up" and row.note.startswith("Catch-up for an earlier month")
    assert report_sheet._variance_font(row) is None              # plain: not red, not amber
    # Shown beside its vendor, so it is not listed again as a line of its own.
    assert "contract_caught_up" in report_sheet._SHOWN_ELSEWHERE


def test_a_price_above_contract_leads_whatever_the_controller_records():
    """Whether a price rise stands is the operating partner's question, so nothing she records moves it down his list:
    only a paper signed by both parties clears it."""
    def finding(rule: str, status: str, family: str = "contracts", for_marcus: bool = True) -> Finding:
        return Finding(rule=rule, family=family, identity=f"{rule}:{status}", title=rule, status=status, for_marcus=for_marcus)

    listed = [finding("bank_only", "To look at", family="bank", for_marcus=False), finding("below_contract", "To look at"),
              finding("above_contract", "Accepted")]
    assert [f.rule for f in sorted(listed, key=_exception_order)] == ["above_contract", "below_contract", "bank_only"]
    # An earlier version's "Resolved" reads as Accepted, so it leads too: no word takes a price rise off his page.
    resolved = finding("above_contract", "Resolved")
    assert resolved.status == "Accepted"
    assert sorted(listed + [resolved], key=_exception_order)[-1].rule == "bank_only"


def test_a_renewal_due_within_60_days_is_on_top(sheet):
    header = _row(sheet, "Upcoming renewals (notice due in the next 60 days)")
    assert [cell.value for cell in header[1:5]] == ["Decide by", "Current term ends", "A year at the contract price",
                                                   "What to decide"]
    pawprint = sheet.cell(row=header[0].row + 1, column=1).row
    values = [sheet.cell(row=pawprint, column=column).value for column in range(1, 6)]
    assert values[0] == "PawPrint Practice Software Ltd."
    assert values[1].date() == dt.date(2026, 11, 1) and values[2].date() == dt.date(2026, 12, 31)
    assert values[3] == 19440
    assert values[4] == ("Renew, renegotiate or give notice. Without notice it renews for another 12 months at "
                         "1,620.00 a month.")
    # The only one: CleanSlate's notice is due Jan 29, 2027, too far off for September.
    assert sheet.cell(row=pawprint + 1, column=1).value is None


def _fixed_term(vendor: str, start: dt.date, initial: int | None, renewal: int | None, notice: int | None) -> Contract:
    return Contract(file=f"contracts/{vendor}.pdf", vendor=vendor, initial_term_months=initial, renewal_months=renewal,
                    notice_days=notice, terms=[ContractTerm(effective=start, amount=D("100.00"), label="Original agreement")])


def test_only_fixed_term_contracts_that_renew_are_listed_once_notice_is_due_within_60_days():
    pawprint = _fixed_term("PawPrint", dt.date(2025, 1, 1), 24, 12, 60)        # notice by Nov 1, 2026
    cleanslate = _fixed_term("CleanSlate", dt.date(2025, 3, 1), 12, 12, 30)    # notice by Jan 29, 2027
    medwaste = _fixed_term("MedWaste", dt.date(2024, 6, 1), None, None, 90)     # no fixed term: ends on notice
    lease = _fixed_term("Brightline", dt.date(2025, 9, 1), 48, None, None)      # fixed term that simply ends
    ends = _fixed_term("Ends", dt.date(2025, 12, 1), 12, None, 30)              # ends Nov 30, 2026; no renewal to decide
    everything = [pawprint, cleanslate, medwaste, lease, ends]

    def due(period_end: dt.date) -> list[tuple[str, dt.date]]:
        return [(renewal.vendor, renewal.deadline) for renewal in renewals_due(everything, period_end)]

    assert due(dt.date(2026, 9, 30)) == [("PawPrint", dt.date(2026, 11, 1))]           # 32 days
    assert due(dt.date(2026, 10, 31)) == [("PawPrint", dt.date(2026, 11, 1))]          # 1 day; CleanSlate at 90 is not yet
    assert due(dt.date(2026, 11, 30)) == [("CleanSlate", dt.date(2027, 1, 29))]        # exactly 60; PawPrint's has passed
    assert due(dt.date(2026, 11, 29)) == []                                            # CleanSlate at 61 days
    renewal = renewals_due([pawprint], dt.date(2026, 9, 30))[0]
    assert (renewal.term_end, renewal.renewal_months, renewal.monthly) == (dt.date(2026, 12, 31), 12, D("100.00"))


def test_no_renewal_due_says_so(september, tmp_path):
    month = september.model_copy(deep=True)
    month.contracts = []
    page = openpyxl.load_workbook(str(report_sheet.write_report_xlsx(month, tmp_path))).active
    header = _row(page, "Upcoming renewals (notice due in the next 60 days)")
    assert page.cell(row=header[0].row + 1, column=1).value == "None in the next 60 days."


def _pawprint_renewal() -> Renewal:
    return Renewal(vendor="PawPrint Practice Software Ltd.", deadline=dt.date(2026, 11, 1), term_end=dt.date(2026, 12, 31),
                   renewal_months=12, monthly=D("1620.00"))


def _letter(new: str) -> Finding:
    return Finding(rule="price_change_notice", family="contracts", for_marcus=True, amount=D(new),
                   identity=f"price_change_notice:pawprint:{new}",
                   facts={"new": new, "from": "2027-01-01", "deadline": "2026-11-01"},
                   title=f"PawPrint Practice Software Ltd.: a letter announces a new price of {new} a month from Jan 1, 2027")


def test_a_renewal_letters_new_price_is_given_beside_its_notice_date():
    """PawPrint renews unless told by Nov 1, and its letter says the renewal is at 1,780.00, not the 1,620.00 in force."""
    assert report_sheet.what_to_decide(_pawprint_renewal(), [_letter("1780.00")]) == (
        "Renew, renegotiate or give notice. Without notice it renews for another 12 months at 1,620.00 a month. "
        "Their letter puts it up to 1,780.00 a month from Jan 1, 2027.")


def test_a_letter_announcing_a_lower_price_does_not_read_as_a_rise():
    """A letter is raised for any price other than the one in force, so its wording follows the direction."""
    assert report_sheet.what_to_decide(_pawprint_renewal(), [_letter("1500.00")]).endswith(
        "Their letter puts it down to 1,500.00 a month from Jan 1, 2027.")
    # With no price in force to compare it with, it says what the letter says, and no more.
    assert report_sheet._new_price(_letter("1500.00"), None) == "at 1,500.00 a month from Jan 1, 2027"
    # A letter's own deadline does not add a renewal of its own: the list on top is the contracts' renewals.
    # The letter itself is an exception, so it is on the sheet with the others.
    assert _letter("1500.00").severity == "action"


def test_category_notes_are_the_operating_partners_and_agree_with_the_list(september):
    rows = {row.code: row for row in september.report.category_rows}
    assert "(1,440.75 with HST)" in rows["6300"].note                                          # the list says 1,440.75
    assert "(108.00 each before HST, 122.04 with HST)" in rows["6340"].note                    # the list says 122.04 each
    # The ledger's 500.00 on CDL-06120 and the insurance's unrecoverable tax are the controller's: her invoice log
    # notes each against its invoice, and the Bridge tab ties the ledger. They are not on his report.
    assert rows["5020"].note == "" and rows["6600"].note == ""


def test_the_sheet_adds_up(september, sheet):
    contracts = [row.invoiced for row in september.report.contract_rows]
    categories = [row.invoiced for row in september.report.category_rows]
    assert sum(contracts) == D("10120.00") and sum(categories) == D("32120.34")
    total = _row(sheet, "Total vendor spend this month (before HST)")
    assert total[1].value == 42240.34
    contract_cells = [_contract(sheet, row.vendor)[2].value for row in september.report.contract_rows]
    categories = _section(sheet, "Other spend by category")
    category_cells = [categories[row.label][1].value for row in september.report.category_rows]
    assert round(sum(contract_cells) + sum(category_cells), 2) == total[1].value


def test_sources_are_short_but_still_name_the_file_and_the_page():
    contract = "contracts/Contract_PawPrint_Practice_Software_Ltd.pdf"
    refs = [SourceRef(kind="file", file=contract, page=2, locator="Amendment No. 1"),
            SourceRef(kind="file", file="invoices/Invoice_PP-03092.pdf", page=1)]
    nbsp = " "
    assert report_sheet.sources(refs, contract_file=contract) == (f"Contract p.{nbsp}2 (Amendment No. 1); "
                                                                f"Invoice_PP-03092.pdf p.{nbsp}1")
    assert report_sheet.sources(refs).startswith(f"Contract_PawPrint_Practice_Software_Ltd.pdf p.{nbsp}2 (Amendment No. 1)")
    original = SourceRef(kind="file", file=contract, page=1, locator="Original agreement")
    assert report_sheet.sources([original], contract_file=contract) == f"Contract p.{nbsp}1"
    # A bank line's wording is already in the text it supports.
    bank = SourceRef(kind="bank", file="bank_statements/Kestrel_Operating.pdf", page=4, locator="Sep 29 MERCHANT SERVICES FEES")
    assert report_sheet.sources([bank]) == f"Kestrel_Operating.pdf p.{nbsp}4"
    assert report_sheet.sources([SourceRef(kind="ledger", locator="JE-4136")]) == "Ledger entry JE-4136"


def test_the_notes_column_holds_the_controllers_notes_and_no_suggested_step(september, tmp_path):
    month = september.model_copy(deep=True)
    plumbing = next(f for f in month.report.exceptions if f.rule == "no_invoice_on_file")
    plumbing.status, plumbing.note = "Waiting", "Dana (Oct 1 email): an emergency on the 9th. She will dig out the invoice."
    page = openpyxl.load_workbook(str(report_sheet.write_report_xlsx(month, tmp_path))).active
    header = _row(page, "Exceptions the controller needs to look at")
    assert header[5].value == "Source" and header[6].value == "Notes"
    notes = {str(row[0].value): row[6].value for row in page.iter_rows(min_row=header[0].row + 1)}
    line = next(text for text in notes if text.endswith(f". {plumbing.title}"))
    assert notes[line] == plumbing.note                                            # "Waiting" adds nothing to say
    assert not any(str(note).startswith("Suggested step") for note in notes.values() if note)


def test_text_that_excel_cannot_hold_does_not_lose_the_file(september, tmp_path):
    month = september.model_copy(deep=True)
    month.report.exceptions[0].note = "Spoke to the rep\x0bno amendment yet\x00"
    page = openpyxl.load_workbook(str(report_sheet.write_report_xlsx(month, tmp_path))).active
    line = next(row for row in page.iter_rows() if str(row[0].value).startswith("1. "))
    assert line[6].value == "Spoke to the rep\nno amendment yet"          # a pasted line break stays one


def test_text_that_starts_with_an_equals_sign_is_text_not_a_formula(september, tmp_path):
    """A vendor's name as a document prints it, or a note the controller types, is written as typed: never as a
    formula, which could put a live link into the operating partner's spreadsheet or show blank where her note is."""
    month = september.model_copy(deep=True)
    note = "=the rep agreed this by phone"
    name = '=HYPERLINK("http://example.invalid/x","PawPrint Practice Software Ltd.")'
    month.report.exceptions[0].status, month.report.exceptions[0].note = "Waiting", note
    month.report.contract_rows[0].vendor, month.report.contract_rows[0].note = name, "+1 month free; -170.00 to come"
    written = write_outputs(month, tmp_path)
    for output in ("report", "workbook"):
        book = openpyxl.load_workbook(str(written[output]))
        assert [(sheet.title, cell.coordinate) for sheet in book.worksheets for row in sheet.iter_rows() for cell in row
                if cell.data_type == "f"] == [], output
        shown = openpyxl.load_workbook(str(written[output]), data_only=True)     # what a viewer that does not calculate shows
        values = {cell.value for sheet in shown.worksheets for row in sheet.iter_rows() for cell in row}
        assert note in values and name in values, output
    report = {cell.value for row in openpyxl.load_workbook(str(written["report"])).active.iter_rows() for cell in row}
    assert "+1 month free; -170.00 to come" in report


@pytest.fixture(scope="module")
def left_out(september, workspace, tmp_path_factory):
    """September again in a workspace of its own, with the controller leaving out the second linen invoice.

    ``september`` has run by now, so the session's saved readings include the OCR of the scans.
    """
    own = tmp_path_factory.mktemp("left-out")
    shutil.copytree(workspace / "readings", own / "readings")
    settings = dataclasses.replace(get_settings(workspace=own, use_ai=False), model="claude-opus-5-5")
    first = run_month(SEPTEMBER, settings)
    linen = next(doc for doc in first.documents if doc.file.endswith("FreshLinen_FLS-03567.pdf"))
    service.exclude_document(settings, first, linen.file, "A copy of FLS-03561; the vendor confirmed one delivery.",
                             user="test")
    again = run_month(SEPTEMBER, settings)
    page = openpyxl.load_workbook(str(write_outputs(again, own / "outputs")["report"])).active
    return again, page


def test_a_document_left_out_prints_its_reason_on_the_sheet(left_out):
    result, page = left_out
    linen = next(row for row in result.report.category_rows if row.code == "6340")
    assert (linen.invoiced, linen.count) == (D("108.00"), 1)
    # Beside the figure it changed, and listed for information with the operating partner's other items.
    reason = ("Fresh Linen Service FLS-03567 (108.00 before HST) is left out of this report. Excluded by the controller: "
              "A copy of FLS-03561; the vendor confirmed one delivery.")
    assert reason in linen.note and reason in _section(page, "Other spend by category")["6340 Linen"][6].value
    assert "For information: Fresh Linen Service FLS-03567 (122.04) is left out of this month." in _text(page)


def test_every_one_of_the_operating_partners_items_is_on_the_sheet(september, tmp_path):
    """The PDF had to cut its list to fit a page. A sheet has no page to run out of: nothing of his is cut, nor of hers."""
    def finding(rule: str, for_marcus: bool, severity: str = "action") -> Finding:
        return Finding(rule=rule, family="contracts" if for_marcus else "bank", identity=rule, title=f"Item {rule}",
                       for_marcus=for_marcus, severity=severity)

    month = september.model_copy(deep=True)
    marcus = [finding(f"contract_{number}", True) for number in range(7)]
    dana = [finding(f"bank_{number}", False) for number in range(30)]
    noted = [finding("document_excluded", True, "info"), finding("contract_notice_date", True, "info"),
             finding("bank_note", False, "info")]
    month.report.exceptions, month.report.notes = marcus + dana, noted
    text = _text(openpyxl.load_workbook(str(report_sheet.write_report_xlsx(month, tmp_path))).active)
    assert all(f"{number}. {item.title}" in text for number, item in enumerate(marcus + dana, 1))
    assert "For information: Item document_excluded" in text
    # A notice date is shown in the renewals on top, inside 60 days; and the controller's own notes stay hers.
    assert "Item contract_notice_date" not in text and "Item bank_note" not in text


def test_a_contract_paper_that_could_not_be_applied_is_named_beside_its_vendor():
    """An amendment only the vendor has signed changes nothing, but the operating partner sees that it is there."""
    row = ContractRow(vendor="MedWaste Solutions Canada", contract_amount=D("385.00"), invoiced=D("410.00"),
                      variance=D("25.00"), flag="price_rise",
                      note="Price rise without a signed amendment: 25.00 a month above contract (300.00 a year if it continues).")
    paper = Finding(rule="contract_document_without_terms", family="contracts", severity="info", scope="document",
                    identity="contract_document_without_terms:medwaste:0123",
                    title=("MedWaste Solutions Canada: MedWaste_Amendment_No1_signed.pdf is about this contract, but no signed "
                           "price could be read from it, so the contract on file is unchanged"),
                    sources=[SourceRef(kind="file", file="MedWaste_Amendment_No1_signed.pdf")])
    report = SimpleNamespace(notes=[paper])
    assert report_sheet.contract_note(row, report) == (
        "Price rise without a signed amendment: 25.00 a month above contract (300.00 a year if it continues). "
        "MedWaste_Amendment_No1_signed.pdf is in the folder, but no price signed by both parties could be read from it.")
    assert report_sheet._variance_font(row).color.rgb == RED                     # still red
    assert report_sheet.contract_note(ContractRow(vendor="CleanSlate Janitorial Services"), report) == ""


def test_controller_only_notes_stay_off_the_report():
    """Tax that cannot be recovered, an invoice split across accounts, a ledger entry that differs: hers, not his."""
    from monthend.readers.workbook import Category
    from monthend.reconcile.payables import ExpenseLeg, Payables, Posting
    from monthend.reconcile.report import _categories

    # Quebec sales tax booked as recoverable: the ledger's expense is 41.90 short, but its total is the invoice's.
    booked = Posting(entry="JE-4284", date=dt.date(2026, 10, 9), total=D("361.90"), tax=D("41.90"),
                     expense=[ExpenseLeg(account="5010", name="Medical supplies", amount=D("320.00"))])
    invoice = InvoiceRecord(key="laurier:fvl-2210", vendor="Fournitures Laurier", number="FVL-2210",
                            doc_file="bills/FVL-2210.pdf", posting_entry="JE-4284", gl_accounts=["5010 Medical supplies"],
                            subtotal=D("320.00"), other_tax=D("41.90"), total=D("361.90"), spend=D("361.90"))
    # An expense claim has no invoice number; this one is split across two accounts.
    claim = InvoiceRecord(key="patel:claim", vendor="Dr. A. Patel (employee)", doc_file="bills/claim.pdf",
                          gl_accounts=["5010 Medical supplies", "6360 Office supplies"], subtotal=D("24.00"),
                          total=D("24.00"), spend=D("24.00"))
    rows = {row.code: row for row in _categories([Category(code="5010", name="Medical supplies")],
                                                Payables(records=[invoice, claim], postings=[booked]), [])}
    assert rows["5010"].invoiced == D("385.90") and rows["5010"].note == ""


def test_the_report_is_one_sheet_and_the_workbooks_report_tab_is_the_same(written):
    assert written["report"].suffix == ".xlsx" and "errors" not in written
    report = openpyxl.load_workbook(str(written["report"]))
    assert report.sheetnames == ["Vendor spend report"]
    tab = openpyxl.load_workbook(str(written["workbook"]))["Vendor spend report"]
    assert _lines(report.active) == _lines(tab)
    page = report.active.page_setup
    assert page.orientation == "landscape" and page.fitToWidth == 1 and report.active.sheet_properties.pageSetUpPr.fitToPage
