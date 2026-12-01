"""Fixes from a review of the tool with the AI reader on, and of some edges nothing else covered.

Each test names the case. The month's own tests run with saved readings and no AI calls, so
what happens when the AI reader is really asked is covered here, with the reader faked.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import importlib.util
import threading
import zipfile
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest

from monthend import files, service
from monthend.cache import ReadingCache
from monthend.engine import _does_not_add_up
from monthend.intake import Inventory, Item, take_inventory
from monthend.models import BankLine, BankStatement, Finding, InvoiceDoc, InvoiceLine, Ledger, LedgerLine, SourceRef
from monthend.outputs import previews
from monthend.readers.ai import AIReader
from monthend.readers.ladder import ask_ai_about, read_documents
from monthend.readers.words import Page, Word
from monthend.reconcile.bank import _share_in_ledger
from monthend.reconcile.payables import Allocation, InvoiceRecord, Payables, _claimants_payment
from monthend.results import MonthResult
from monthend.rules.invoices import _against_vendor_statements, read_once_note
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent


def _page(number: int, *lines: str) -> Page:
    """A typed page: one row of words per line, as a PDF's text layer gives them."""
    words = []
    for row, line in enumerate(lines):
        x = 50.0
        for text in line.split():
            words.append(Word(text=text, x0=x, x1=x + 6 * len(text), top=100 + 18 * row, bottom=110 + 18 * row))
            x += 6 * len(text) + 5
    return Page(number=number, width=600, height=800, words=words)


def _ui():
    spec = importlib.util.spec_from_file_location("monthend_ui_review", REPO / "app" / "ui.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- what goes to the AI reader


def test_what_is_sent_to_the_ai_reader():
    bill = InvoiceDoc(file="a.pdf", kind="invoice", problems=["Could not read the total."])
    sound = InvoiceDoc(file="a.pdf", kind="invoice")
    letter = InvoiceDoc(file="a.pdf", kind="other", problems=["Could not read the invoice number."])
    claim = InvoiceDoc(file="a.pdf", kind="expense_claim")
    assert ask_ai_about(bill, image_only=False, several=False) == "yes"
    assert ask_ai_about(sound, image_only=False, several=False) == "no"
    assert ask_ai_about(sound, image_only=True, several=False) == "yes"          # a scan always gets a second reading
    assert ask_ai_about(None, image_only=False, several=False) == "yes"
    for kind in ("statement_of_account", "reminder", "quote", "receipt", "other"):
        typed = letter.model_copy(update={"kind": kind})
        assert ask_ai_about(typed, image_only=False, several=False) == "no", kind    # typed, and plainly not a bill
        assert ask_ai_about(typed, image_only=True, several=False) == "yes", kind    # a scan's heading may be misread
    assert ask_ai_about(claim, image_only=True, several=False) == "never"
    assert ask_ai_about(bill, image_only=True, several=True) == "never"


@pytest.fixture
def ai_on(tmp_path):
    return dataclasses.replace(get_settings(workspace=tmp_path, use_ai=False), use_ai=True)


def test_with_the_ai_reader_on_a_typed_statement_of_account_and_an_expense_claim_keep_their_own_reading(
        ai_on, tmp_path, monkeypatch):
    asked: list[str] = []

    def read_invoice(self, path, name, sha="", turns=None, text=""):
        asked.append(name)
        return InvoiceDoc(file=name, sha=sha, reader="ai", kind="invoice", vendor="QF Plumbing and Heating",
                          number="2207", date=dt.date(2026, 10, 6), bill_to="Lakeshore Clinic", subtotal=D("100.00"),
                          total=D("100.00"), lines=[InvoiceLine(description="Call-out", amount=D("100.00"))])

    monkeypatch.setattr(AIReader, "read_invoice", read_invoice)
    statement = Item(path=tmp_path / "soa.pdf", name="bills/soa.pdf", sha="a" * 64, kind="invoice", read_by="text",
                     pages=[_page(1, "Atlas Animal Health Distribution", "STATEMENT OF ACCOUNT",
                                  "Invoice AAH-05015 1,200.00", "Balance due 1,200.00")])
    claim = Item(path=tmp_path / "claim.pdf", name="bills/claim.pdf", sha="b" * 64, kind="invoice",
                 read_by="text+ocr:rapidocr",
                 pages=[_page(1, "Harbourline Veterinary Group Inc.: employee expense claim",
                              "Employee: Dr. Amrita Patel, DVM", "Office supplies 45.00", "Total claimed 45.00"),
                        _page(2, "STAPLES receipt", "45.00")])
    torn = Item(path=tmp_path / "inv.pdf", name="bills/inv.pdf", sha="c" * 64, kind="invoice", read_by="text",
                pages=[_page(1, "QF Plumbing and Heating", "Invoice 2207")])
    scanned_claim = Item(path=tmp_path / "claim2.pdf", name="bills/claim2.pdf", sha="d" * 64, kind="invoice",
                         read_by="ocr:rapidocr", pages=[_page(1, "Employee expense claim", "Employee: Dr. Li Wu",
                                                              "Parking 18.00", "Total claimed 18.00")])
    two_in_one = Item(path=tmp_path / "scan0027.pdf", name="bills/scan0027.pdf", sha="e" * 64, kind="invoice",
                      read_by="ocr:rapidocr",
                      pages=[_page(1, "Fresh Linen Service", "Invoice No. FLS-03600", "Linen 108.00", "Total 108.00"),
                             _page(2, "Fresh Linen Service", "Invoice No. FLS-03611", "Linen 54.00", "Total 54.00")])
    readings = read_documents(Inventory(source=tmp_path, items=[statement, claim, torn, scanned_claim, two_in_one]),
                              ai_on, ReadingCache(tmp_path / "cache"))
    assert asked == ["bills/inv.pdf"]                    # only the bill the computer could not read cleanly
    by_file = {doc.file: doc for doc in readings.documents}
    assert by_file["bills/soa.pdf"].kind == "statement_of_account"
    assert by_file["bills/claim.pdf"].kind == "expense_claim"
    assert "receipts behind it" in by_file["bills/claim.pdf"].reading_note
    assert {"bills/scan0027.pdf", "bills/scan0027.pdf#p2"} <= set(by_file)
    # Read once, all three: the scanned claim and the file of two invoices on purpose (an AI key would not change
    # them); the claim with a typed form was read from its typed form, so it is in neither list.
    assert readings.read_alone == ["bills/claim2.pdf", "bills/scan0027.pdf"]
    assert "bills/claim.pdf" not in readings.single_readings + readings.read_alone


def test_the_read_once_note_gives_the_right_advice_for_each_kind_of_file():
    key_would_help = read_once_note(["bills/IMG_5120.jpg"], [], dt.date(2026, 10, 31))
    assert key_would_help.suggestion == "Run again with the AI key in place for a second reading and for any handwriting."
    on_purpose = read_once_note([], ["bills/scan0027.pdf"], dt.date(2026, 10, 31))
    assert on_purpose.title.startswith("1 scan(s)")
    assert "an AI key would not give it a second reading" in on_purpose.detail
    assert on_purpose.suggestion == "Check that file against the paper."
    both = read_once_note(["bills/IMG_5120.jpg", "bills/IMG_5203.jpg"], ["bills/scan0027.pdf"], dt.date(2026, 10, 31))
    assert both.title.startswith("3 scan(s)") and both.facts["files"] == "IMG_5120.jpg,IMG_5203.jpg,scan0027.pdf"
    assert both.suggestion.endswith("Check that file against the paper.") and "AI key in place" in both.suggestion
    assert read_once_note([], [], dt.date(2026, 10, 31)) is None


# --------------------------------------------------------------------------- leaving out an invoice in a file of several


def test_leaving_out_a_later_invoice_in_a_file_of_several_leaves_out_that_invoice():
    ui = _ui()
    result = MonthResult(run_at=dt.datetime(2026, 11, 2), source="x", month="2026-10", documents=[
        InvoiceDoc(file="bills/scan0027.pdf", number="1"), InvoiceDoc(file="bills/scan0027.pdf#p2", number="2")])

    def about(*sources: SourceRef) -> Finding:
        return Finding(rule="x", family="invoices", identity="x", title="x", sources=list(sources))

    second = InvoiceDoc(file="bills/scan0027.pdf#p2").ref()
    assert ui.finding_document(result, about(second)) == "bills/scan0027.pdf#p2"
    # A later invoice that runs over two pages: a source on its second page is still that invoice.
    assert ui.finding_document(result, about(SourceRef(kind="file", file="bills/scan0027.pdf", page=3))) \
        == "bills/scan0027.pdf#p2"
    assert ui.finding_document(result, about(InvoiceDoc(file="bills/scan0027.pdf").ref())) == "bills/scan0027.pdf"
    assert ui.finding_document(result, about(SourceRef(kind="ledger", locator="JE-1"), second)) == "bills/scan0027.pdf#p2"
    assert ui.finding_document(result, about(SourceRef(kind="file", file="bills/elsewhere.pdf"))) is None


# --------------------------------------------------------------------------- an expense claim's payment


def test_an_expense_claim_is_paid_only_to_its_claimant_or_as_a_claim():
    claim = InvoiceDoc(file="bills/claim.pdf", kind="expense_claim", vendor="Dr. Amrita Patel, DVM")

    def paid(payee: str, memo: str = "") -> bool:
        return _claimants_payment(claim, SimpleNamespace(payee=payee, memo=memo))

    assert paid("Dr. A. Patel (employee)")
    assert paid("Staff", "Expense claim, October: office supplies")
    assert paid("A. Patel", "")
    assert paid("Staff reimbursements", "")
    assert not paid("QF Plumbing and Heating Ltd.", "Invoice 2207")
    assert not paid("Dr. B. Singh (employee)", "Mileage")
    # A two-letter surname paid under an initial, and an apostrophe a ledger leaves out.
    wu = InvoiceDoc(file="bills/claim2.pdf", kind="expense_claim", vendor="Dr. Li Wu (employee)")
    assert _claimants_payment(wu, SimpleNamespace(payee="L. Wu", memo=""))
    oneil = InvoiceDoc(file="bills/claim3.pdf", kind="expense_claim", vendor="Sam O'Neil (staff)")
    assert _claimants_payment(oneil, SimpleNamespace(payee="S ONeil", memo=""))
    assert not _claimants_payment(oneil, SimpleNamespace(payee="De La Cruz Landscaping", memo="Invoice 77"))


# --------------------------------------------------------------------------- whose statement it is


def _ledger(opening: str) -> Ledger:
    return Ledger(file="GL.xlsx", period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31),
                  opening_balances={"1010": D(opening)},
                  lines=[LedgerLine(row=index, date=dt.date(2026, 10, index), entry=f"JE-{index}", account="1010",
                                    debit=D(f"{1000 + index}.00")) for index in range(1, 7)])


def _deposits(opening: str | None) -> BankStatement:
    return BankStatement(file="bank/receipts.pdf", reader="text", account="100-4471-905",
                         opening=D(opening) if opening is not None else None,
                         lines=[BankLine(account="100-4471-905", seq=index, date=dt.date(2026, 10, index),
                                         description="CARD SETTLEMENT", deposit=D(f"{970 + index}.37"))
                                for index in range(1, 7)])


def test_a_statement_that_opens_at_the_accounts_own_balance_is_not_set_aside():
    # Card settlements paid in net of fees; the ledger books the sales gross: no amount repeats.
    assert _share_in_ledger(_deposits("18250.40"), _ledger("18250.40"), "1010") == 0.0
    assert _share_in_ledger(_deposits("38210.77"), _ledger("18250.40"), "1010") is None    # another clinic's
    assert _share_in_ledger(_deposits("0.00"), _ledger("0.00"), "1010") is None          # nil proves nothing
    assert _share_in_ledger(_deposits(None), _ledger("18250.40"), "1010") is None


# --------------------------------------------------------------------------- a second reading of a statement


def _short(seen: list[int], opening: str | None, closing: str | None) -> BankStatement:
    return BankStatement(file="bank/op.pdf", reader="ocr:rapidocr", account="100-4471-882", pages_expected=4,
                         pages_seen=seen, opening=D(opening) if opening else None, closing=D(closing) if closing else None,
                         lines=[BankLine(account="100-4471-882", seq=1, date=dt.date(2026, 10, 2), description="FEE",
                                         withdrawal=D("12.00"))])


def test_a_balance_not_read_from_a_page_that_is_there_asks_for_a_second_reading():
    assert _does_not_add_up(_short([1, 2, 4], None, "100.00")) == "the opening balance could not be read"
    assert _does_not_add_up(_short([2, 3, 4], None, "100.00")) == ""            # page 1 is the one missing
    assert _does_not_add_up(_short([1, 3, 4], "50.00", None)) == "the closing balance could not be read"
    assert _does_not_add_up(_short([1, 2, 3], "50.00", None)) == ""             # the last page is the one missing
    assert _does_not_add_up(_short([1, 2, 4], "50.00", "100.00")) == ""


# --------------------------------------------------------------------------- a vendor's statement of account


def test_a_vendors_statement_is_checked_against_that_vendors_invoices_only():
    paid = [Allocation(payment_entry="JE-4410", amount=D("500.00"), ledger_date=dt.date(2026, 10, 9))]
    plumber = InvoiceRecord(key="qf-1001", vendor="QF Plumbing and Heating", number="INV-1001", total=D("500.00"),
                            payments=paid)
    statement = InvoiceDoc(file="bills/atlas_statement.pdf", kind="statement_of_account",
                           vendor="Atlas Animal Health Distribution", date=dt.date(2026, 10, 31),
                           lines=[InvoiceLine(description="Invoice INV-1001", amount=D("500.00"))])
    rules = {finding.rule for finding in _against_vendor_statements([statement], Payables(records=[plumber]))}
    # Another vendor's paid invoice of the same number is not a payment Atlas never received...
    assert "statement_shows_paid_invoice_owing" not in rules
    # ...and Atlas's own invoice 1001 is in neither the folder nor the ledger.
    assert "statement_shows_unknown_invoice" in rules
    atlas = plumber.model_copy(update={"key": "atlas-1001", "vendor": "Atlas Animal Health"})
    rules = {finding.rule for finding in _against_vendor_statements([statement], Payables(records=[atlas]))}
    assert rules == {"statement_shows_paid_invoice_owing"}


# --------------------------------------------------------------------------- writing a file from two places at once


def test_two_writers_of_one_file_never_trip_over_each_other(tmp_path):
    target = tmp_path / "result.json"
    failures: list[BaseException] = []

    def write(writer: int) -> None:
        try:
            for turn in range(40):
                files.write_text(target, f"writer {writer} turn {turn}")
        except BaseException as error:       # noqa: BLE001 - any failure is the test's answer
            failures.append(error)

    threads = [threading.Thread(target=write, args=(writer,)) for writer in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not failures, failures
    assert target.read_text(encoding="utf-8").startswith("writer ")
    assert not list(tmp_path.glob("*.tmp"))


# --------------------------------------------------------------------------- a zip inside the month's folder


def test_a_zip_inside_the_months_files_is_unpacked_beside_the_runs_own_copy(tmp_path):
    folder = tmp_path / "run" / "inputs" / "October"
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / "bills.zip", "w") as bundle:
        bundle.writestr("note.txt", "Thank you for your order.")
    staging = tmp_path / "run" / "unpacked"
    inventory = take_inventory(folder, ReadingCache(tmp_path / "cache"), staging=staging)
    [note] = [item for item in inventory.items if item.name.endswith("note.txt")]
    assert note.path.is_relative_to(tmp_path / "run" / "unpacked-zips")
    assert note.path.read_text(encoding="utf-8") == "Thank you for your order."


# --------------------------------------------------------------------------- a scanner's multi-page TIFF


def test_a_multi_page_tiff_is_shown_page_by_page(tmp_path):
    from PIL import Image

    pages = [Image.new("RGB", (40, 30), colour) for colour in ((200, 0, 0), (0, 200, 0), (0, 0, 200))]
    scan = tmp_path / "scan0031.tif"
    pages[0].save(scan, save_all=True, append_images=pages[1:])
    assert previews.page_count(scan) == 3
    assert previews.page_image(scan, 2).getpixel((5, 5)) == (0, 200, 0)
    assert previews.page_image(scan, 9).getpixel((5, 5)) == (0, 0, 200)         # past the end: the last page
    assert previews.page_count(tmp_path / "photo.jpg") == 1


# --------------------------------------------------------------------------- settings written by a shell


def test_an_export_line_in_the_settings_file_is_the_same_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    (tmp_path / ".env").write_text("export ANTHROPIC_API_KEY=sk-ant-old\nGEMINI_API_KEY=gm-test\n", encoding="utf-8")
    service.save_api_key("sk-ant-new")
    assert (tmp_path / ".env").read_text(encoding="utf-8").splitlines() == ["GEMINI_API_KEY=gm-test",
                                                                            "ANTHROPIC_API_KEY=sk-ant-new"]


# --------------------------------------------------------------------------- the Add files page's missing-page notice


def test_nothing_in_the_missing_page_notice_can_stop_the_add_files_page():
    ui = _ui()

    def changed_since_listed() -> bytes:
        raise zipfile.BadZipFile("File is not a zip file")

    ui.missing_pages_notice({"October.zip/bank/op.pdf": changed_since_listed})     # nothing raised, nothing shown
    assert ui._pdf_pages_summary(b"%PDF-1.4 not really a PDF") is None
