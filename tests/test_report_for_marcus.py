"""What the operating partner's page says about contracts, and what must never be missing from it.

Marcus tracks a cost plan across the clinics and cares about anything above contract. A price
rise with no signed amendment is flagged in red with what it adds up to over a year, and leads
the list whatever status the controller gives it. A bill below contract, or a catch-up for an
earlier month, is not counted as above. A contract notice date and a document the controller
left out are printed on the page. An item that is in a table and in the exception list shows
the same amount both ways, before HST and with it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest

from monthend import service
from monthend.engine import run_month
from monthend.models import Finding, SourceRef
from monthend.outputs import report_pdf, write_outputs
from monthend.reconcile.contracts import ContractRow, _row_findings
from monthend.reconcile.payables import InvoiceRecord
from monthend.reconcile.report import _exception_order
from monthend.settings import get_settings

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"


def _text(pdf: Path) -> str:
    """The page's text with every run of spaces and line breaks as one space, so wrapped lines still match."""
    import pypdfium2

    document = pypdfium2.PdfDocument(str(pdf))
    try:
        return " ".join(document[0].get_textpage().get_text_range().split())
    finally:
        document.close()


@pytest.fixture(scope="module")
def page(september, tmp_path_factory) -> str:
    return _text(write_outputs(september, tmp_path_factory.mktemp("marcus"))["report"])


def _rows(result) -> dict[str, ContractRow]:
    return {row.vendor: row for row in result.report.contract_rows}


def test_a_price_rise_without_a_signed_amendment_is_flagged_with_its_cost_over_a_year(september, page):
    medwaste = _rows(september)["MedWaste Solutions Canada"]
    assert medwaste.flag == "price_rise"
    assert medwaste.note.startswith("Price rise without a signed amendment: 25.00 a month above contract")
    assert "(300.00 a year if it continues)" in medwaste.note
    # At the top of the page, counted and named for what it is.
    assert "1 of 5" in page
    assert "Above contract: MedWaste Solutions Canada, a price rise with no signed amendment: 25.00 a month, 300.00 a year" in page
    # And first on the list, named the same way whether or not the controller has written a note.
    first = september.report.exceptions[0]
    assert first.rule == "above_contract" and first.status == "New" and not first.note
    assert first.title == ("MedWaste Solutions Canada: a price rise with no signed amendment, invoiced 410.00 against a "
                           "contract price of 385.00 (25.00 above)")
    assert "1 MedWaste Solutions Canada: a price rise with no signed amendment, invoiced 410.00" in page


def test_a_price_rise_stays_flagged_whatever_the_controller_marks_it(september):
    """Resolved moves it down the list, but the table and the figures at the top still show it in red."""
    medwaste = _rows(september)["MedWaste Solutions Canada"]
    report = SimpleNamespace(contract_rows=september.report.contract_rows)
    # The figures at the top and the table work from the contract rows, never from a status.
    assert medwaste in report_pdf._above_contract(report)
    assert report_pdf._variance(medwaste).lower() == '<font color="#b42318"><b>25.00</b></font>'


def test_a_bill_below_contract_is_not_counted_as_above(september, page):
    rows = _rows(september)
    assert rows["PawPrint Practice Software Ltd."].flag == "below"
    assert [row.vendor for row in report_pdf._above_contract(september.report)] == ["MedWaste Solutions Canada"]
    assert {rows[vendor].flag for vendor in ("Lakeshore Property Holdings", "CleanSlate Janitorial Services",
                                             "Brightline Equipment Leasing")} == {""}
    assert "Below: PawPrint Practice Software Ltd. 170.00, a catch-up is expected." in page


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
    report = SimpleNamespace(contract_rows=[row])
    assert report_pdf._above_contract(report) == []
    assert report_pdf._variance(row) == "170.00"               # plain: not red, not amber
    assert "catches up an earlier month" in report_pdf._contract_caption(report)


def test_a_price_above_contract_leads_whatever_status_the_controller_gives_it():
    """Whether a price rise stands is the operating partner's question, so her status does not move it down his page."""
    def finding(rule: str, status: str, family: str = "contracts", for_marcus: bool = True) -> Finding:
        return Finding(rule=rule, family=family, identity=f"{rule}:{status}", title=rule, status=status, for_marcus=for_marcus)

    listed = [finding("bank_only", "New", family="bank", for_marcus=False), finding("below_contract", "New"),
              finding("above_contract", "Accepted")]
    assert [f.rule for f in sorted(listed, key=_exception_order)] == ["above_contract", "below_contract", "bank_only"]
    # Only marking it resolved moves it down.
    resolved = finding("above_contract", "Resolved")
    assert sorted(listed + [resolved], key=_exception_order)[-1] is resolved


def test_the_next_contract_notice_date_is_on_the_page(page):
    assert "Nov 1, 2026" in page
    assert ("Last day to give notice: PawPrint Practice Software Ltd.'s term ends Dec 31, 2026 and renews for 12 months "
            "at 1,620.00 a month.") in page


def test_an_item_in_a_table_and_in_the_list_shows_the_same_amount_both_ways(september):
    rows = {row.code: row for row in september.report.category_rows}
    assert "442.48 too high in the ledger before HST, 500.00 with HST" in rows["5020"].note     # the list says 500.00
    assert "(1,440.75 with HST)" in rows["6300"].note                                          # the list says 1,440.75
    assert "(108.00 each before HST, 122.04 with HST)" in rows["6340"].note                    # the list says 122.04 each


def test_the_page_adds_up(page):
    # Contract vendors and other spend, each with its own total, then the two together.
    assert "10,120.00" in page and "32,120.34" in page and "42,240.34" in page


def test_sources_are_short_but_still_name_the_file_and_the_page():
    contract = "contracts/Contract_PawPrint_Practice_Software_Ltd.pdf"
    refs = [SourceRef(kind="file", file=contract, page=2, locator="Amendment No. 1"),
            SourceRef(kind="file", file="invoices/Invoice_PP-03092.pdf", page=1)]
    nbsp = " "
    assert report_pdf._refs(refs, contract_file=contract) == (f"Contract p.{nbsp}2 (Amendment No. 1); "
                                                              f"Invoice_PP-03092.pdf p.{nbsp}1")
    assert report_pdf._refs(refs).startswith(f"Contract_PawPrint_Practice_Software_Ltd.pdf p.{nbsp}2 (Amendment No. 1)")
    original = SourceRef(kind="file", file=contract, page=1, locator="Original agreement")
    assert report_pdf._refs([original], contract_file=contract) == f"Contract p.{nbsp}1"
    # A bank line's wording is already in the text it supports.
    bank = SourceRef(kind="bank", file="bank_statements/Kestrel_Operating.pdf", page=4, locator="Sep 29 MERCHANT SERVICES FEES")
    assert report_pdf._refs([bank]) == f"Kestrel_Operating.pdf p.{nbsp}4"
    assert report_pdf._refs([SourceRef(kind="ledger", locator="JE-4136")]) == "Ledger entry JE-4136"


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
    return again, _text(write_outputs(again, own / "outputs")["report"])


def test_a_document_left_out_prints_its_reason_on_the_page(left_out):
    result, page = left_out
    linen = next(row for row in result.report.category_rows if row.code == "6340")
    assert (linen.invoiced, linen.count) == (D("108.00"), 1)
    # Beside the figure it changed, and listed for information with the operating partner's other items.
    assert ("Fresh Linen Service FLS-03567 (108.00 before HST) is left out of this report. Excluded by the controller: "
            "A copy of FLS-03561; the vendor confirmed one delivery.") in linen.note
    assert "For information: Fresh Linen Service FLS-03567 (122.04) is left out of this month." in page
    assert "the vendor confirmed one delivery" in page


def _tile(value: str, caption: str, color=None) -> tuple[str, str]:
    return value, caption


def test_the_operating_partners_items_are_never_cut_from_the_page():
    """A heavy month shortens the list to fit the page, but only the controller's items go."""
    def finding(rule: str, for_marcus: bool) -> Finding:
        return Finding(rule=rule, family="contracts" if for_marcus else "bank", identity=rule, title=rule, for_marcus=for_marcus)

    marcus = [finding(f"contract_{number}", True) for number in range(7)]
    dana = [finding(f"bank_{number}", False) for number in range(30)]
    report = SimpleNamespace(exceptions=marcus + dana)
    assert report_pdf._shown(report, 4) == marcus                     # the tightest step shows 4; all 7 of his stay
    assert report_pdf._shown(report, 9) == marcus + dana[:2]
    # Only as a last resort, when even the smallest type cannot hold them, are his cut too.
    assert report_pdf._shown(report, 4, keep_marcus=False) == marcus[:4]


def test_a_renewal_letters_new_price_is_given_beside_its_notice_date():
    """PawPrint renews unless told by Nov 1, and its letter says the renewal is at 1,780.00, not the 1,620.00 in force."""
    notice = Finding(rule="contract_notice_date", family="contracts", severity="info", for_marcus=True,
                     identity="contract_notice_date:pawprint:2026-11-01", facts={"deadline": "2026-11-01"},
                     amount=D("1620.00"), title=("PawPrint Practice Software Ltd.: the current term ends Dec 31, 2026 and "
                                                  "renews for 12 months unless notice is given by Nov 1, 2026"))
    letter = Finding(rule="price_change_notice", family="contracts", for_marcus=True, amount=D("1780.00"),
                     identity="price_change_notice:pawprint:1780.00",
                     facts={"new": "1780.00", "from": "2027-01-01", "deadline": "2026-11-01"},
                     title="PawPrint Practice Software Ltd.: a letter announces a new price of 1,780.00 a month from Jan 1, 2027")
    value, caption = report_pdf._notice_tile(SimpleNamespace(notes=[notice], exceptions=[letter]), _tile, dt.date(2026, 10, 31))
    assert value == "Nov 1, 2026"
    assert caption == ("Last day to give notice: PawPrint Practice Software Ltd.'s term ends Dec 31, 2026 and renews for 12 "
                       "months at 1,620.00 a month. Their letter puts it up to 1,780.00 a month from Jan 1, 2027.")


def test_a_letters_own_deadline_is_a_notice_date_until_it_has_passed():
    letter = Finding(rule="price_change_notice", family="contracts", for_marcus=True, amount=D("450.00"),
                     identity="price_change_notice:medwaste:450.00",
                     facts={"new": "450.00", "from": "2027-01-01", "deadline": "2026-11-30"},
                     title="MedWaste Solutions Canada: a letter announces a new price of 450.00 a month from Jan 1, 2027")
    in_force = ContractRow(vendor="MedWaste Solutions Canada", contract_amount=D("410.00"))
    report = SimpleNamespace(notes=[], exceptions=[letter], contract_rows=[in_force])
    value, caption = report_pdf._notice_tile(report, _tile, dt.date(2026, 10, 31))
    assert value == "Nov 30, 2026"
    assert "MedWaste Solutions Canada's letter puts the price up to 450.00 a month from Jan 1, 2027 unless notice" in caption
    # Once the day has passed, the figure no longer offers it as a date to act by. The letter stays on the list.
    assert report_pdf._notice_tile(report, _tile, dt.date(2026, 12, 31))[0] == "None"


def test_a_letter_announcing_a_lower_price_does_not_read_as_a_rise():
    """A letter is raised for any price other than the one in force, so its wording follows the direction."""
    letter = Finding(rule="price_change_notice", family="contracts", for_marcus=True, amount=D("390.00"),
                     identity="price_change_notice:medwaste:390.00",
                     facts={"new": "390.00", "from": "2027-01-01", "deadline": "2026-11-30"},
                     title="MedWaste Solutions Canada: a letter announces a new price of 390.00 a month from Jan 1, 2027")
    in_force = ContractRow(vendor="MedWaste Solutions Canada", contract_amount=D("410.00"))
    _, caption = report_pdf._notice_tile(SimpleNamespace(notes=[], exceptions=[letter], contract_rows=[in_force]), _tile,
                                         dt.date(2026, 10, 31))
    assert "MedWaste Solutions Canada's letter puts the price down to 390.00 a month from Jan 1, 2027" in caption
    # With no price in force to compare it with, the figure says what the letter says, and no more.
    _, caption = report_pdf._notice_tile(SimpleNamespace(notes=[], exceptions=[letter]), _tile, dt.date(2026, 10, 31))
    assert "MedWaste Solutions Canada's letter puts the price at 390.00 a month from Jan 1, 2027" in caption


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
    assert report_pdf._contract_note(row, report) == (
        "Price rise without a signed amendment: 25.00 a month above contract (300.00 a year if it continues). "
        "MedWaste_Amendment_No1_signed.pdf is in the folder, but no price signed by both parties could be read from it.")
    assert report_pdf._variance(row).lower().startswith('<font color="#b42318">')        # still red
    assert report_pdf._contract_note(ContractRow(vendor="CleanSlate Janitorial Services"), report) == ""


def test_category_notes_read_as_sentences_when_the_totals_agree_or_there_is_no_invoice_number():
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
    note = rows["5010"].note
    assert "FVL-2210 is 41.90 too low in the ledger (entry JE-4284); this figure is from the invoice." in note
    assert "with HST" not in note
    assert "Dr. A. Patel (employee) is split across accounts in the ledger; shown here in full." in note
