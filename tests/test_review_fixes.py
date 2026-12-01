"""Cases a second review found the tool could get wrong, each one small enough to read.

A PDF that is partly typed and partly scanned, a unit price with more decimals than cents
have, a bank statement scan that will not add up, an invoice that turns up a month after it
was paid, a bill paid straight from the bank, a payment whose memo names no invoice, and a
covering email that arrives as text.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import zipfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

import monthend.engine as engine
from monthend import cli
from monthend.cache import ReadingCache, file_hash
from monthend.engine import _does_not_add_up, _read_statements, _SecondReader
from monthend.intake import Inventory, Item, read_words, take_inventory
from monthend.models import (BalanceGap, BankLine, BankStatement, Contract, ContractTerm, InvoiceDoc, InvoiceLine,
                             Ledger, LedgerLine, TaxLine)
from monthend.money import parse_number
from monthend.profile import build_profile
from monthend.readers import ocr
from monthend.readers.ai import AIReader, invoice_from_ai, statement_from_ai
from monthend.readers.ladder import read_documents
from monthend.readers.statement import read_statement
from monthend.readers.words import pages_without_text, pdf_pages
from monthend.reconcile.contracts import check_contracts
from monthend.reconcile.payables import InvoiceRecord, build_payables
from monthend.reconcile.report import build_report
from monthend.results import MonthResult
from monthend.settings import get_settings

D = Decimal
SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
needs_ocr = pytest.mark.skipif(ocr.default_engine() is None, reason="no local OCR engine is installed")


# --------------------------------------------------------------------------- numbers that are not money


def test_quantities_and_unit_prices_keep_every_decimal_printed():
    assert parse_number("0.1212") == D("0.1212")
    assert parse_number("11,888 kWh") == D("11888")
    assert parse_number("511 m3") == D("511")
    assert parse_number("$0.4120/m3") == D("0.4120")
    assert parse_number("13%") == D("13")
    assert parse_number("9.975 %") == D("9.975")
    # Not a plain number: better no check at all than a check on the wrong figure.
    assert parse_number("2 of 3") is None and parse_number("1,5") is None and parse_number("") is None


def test_a_scanned_utility_bill_multiplies_out_at_its_own_rate():
    """Hydro is 11,888 kWh at 0.1212 and gas is 511 m3 at 0.4120. Rounded to cents the rates are 0.12 and 0.41,
    and the AI reading of a scanned bill was called wrong for lines that are right."""
    doc = invoice_from_ai({
        "document_type": "invoice", "vendor_name": "Lakeshore Hydro", "vendor_tax_number": None,
        "invoice_number": "LH-02533", "invoice_date": "2026-10-14", "due_date": "2026-11-13",
        "bill_to": "Harbourline Veterinary Group Inc., Lakeshore Clinic", "currency": "CAD",
        "line_items": [
            {"description": "Electricity, September usage", "quantity": "11,888 kWh", "unit_price": "0.1212", "amount": "1,440.83"},
            {"description": "Natural gas", "quantity": "511", "unit_price": "0.4120", "amount": "210.53"},
        ],
        "subtotal": "1,651.36", "taxes": [{"label": "HST 13%", "rate_percent": "13%", "amount": "214.68"}],
        "total": "1,866.04", "previous_balance": None, "service_period": None,
        "handwriting_and_stamps": [], "not_legible": [],
    }, "invoices/scan0021.pdf")
    assert doc.lines[0].unit_price == D("0.1212") and doc.lines[0].quantity == D("11888")
    assert doc.taxes[0].rate == D("13")
    assert doc.problems == []


def test_a_line_that_really_does_not_multiply_out_is_still_caught():
    doc = invoice_from_ai({
        "document_type": "invoice", "vendor_name": "Lakeshore Hydro", "vendor_tax_number": None,
        "invoice_number": "LH-02534", "invoice_date": "2026-10-14", "due_date": None,
        "bill_to": "Harbourline Veterinary Group Inc., Lakeshore Clinic", "currency": "CAD",
        "line_items": [{"description": "Electricity", "quantity": "11,888", "unit_price": "0.1212", "amount": "1,540.83"}],
        "subtotal": "1,540.83", "taxes": [], "total": "1,540.83", "previous_balance": None, "service_period": None,
        "handwriting_and_stamps": [], "not_legible": [],
    }, "invoices/scan0022.pdf")
    assert any("11,888 x 0.1212 is 1,440.83, not 1,540.83" in problem for problem in doc.problems)


# --------------------------------------------------------------------------- a PDF that is partly typed, partly scanned

CONTRACT_PAGE = [
    "SERVICE AGREEMENT",
    "between MedWaste Solutions Canada (the Vendor) and Harbourline Veterinary Group Inc. (the Customer)",
    "Effective date: January 1, 2026. Term: 24 months.",
    "The Customer shall pay a monthly fee of $385.00 before tax for biomedical waste pickup.",
    "The fee may be changed only by an amendment signed by both parties.",
]
AMENDMENT_PAGE = [
    "AMENDMENT NO. 1 TO THE SERVICE AGREEMENT",
    "between MedWaste Solutions Canada and Harbourline Veterinary Group Inc.",
    "Effective date: October 1, 2026.",
    "The monthly fee is amended to $410.00 before tax.",
    "Signed by both parties on September 25, 2026.",
]


def _typed(pdf, lines: list[str]) -> None:
    pdf.setFont("Helvetica", 11)
    for row, line in enumerate(lines):
        pdf.drawString(60, 720 - 18 * row, line)


def _contract_with_a_scanned_amendment(folder: Path) -> Path:
    """Page 1 is typed. Page 2 is a picture of a typed page, as a scanner would add it."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    alone = folder / "amendment_alone.pdf"
    pdf = canvas.Canvas(str(alone), pagesize=letter)
    _typed(pdf, AMENDMENT_PAGE)
    pdf.save()
    picture = folder / "amendment.png"
    ocr.render_pdf(alone)[0].save(picture)

    path = folder / "Contract_MedWaste.pdf"
    pdf = canvas.Canvas(str(path), pagesize=letter)
    _typed(pdf, CONTRACT_PAGE)
    pdf.showPage()
    pdf.drawImage(str(picture), 0, 0, width=letter[0], height=letter[1])
    pdf.showPage()
    pdf.save()
    alone.unlink()
    picture.unlink()
    return path


@needs_ocr
def test_a_scanned_page_inside_a_typed_pdf_is_read(tmp_path):
    path = _contract_with_a_scanned_amendment(tmp_path)
    typed = pdf_pages(path)
    assert pages_without_text(typed) == [2] and typed[1].picture and not typed[1].words

    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    assert how.startswith("text+ocr:") and problem == ""
    assert pages[0].lines() == CONTRACT_PAGE                    # the typed page stays exact
    second = pages[1].text()
    assert "410.00" in second and "AMENDMENT" in second.upper()
    # The scanned page is measured like the typed one, so the two can be read together.
    assert (pages[1].width, pages[1].height) == (pages[0].width, pages[0].height)
    assert max(word.x1 for word in pages[1].words) <= pages[1].width and max(w.bottom for w in pages[1].words) <= pages[1].height

    # A second look comes from the saved reading and says the same.
    again = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    assert again[0] == how and again[1][1].text() == second


def test_without_ocr_a_scanned_page_is_named_and_left_to_the_ai_reader(tmp_path, monkeypatch):
    path = _contract_with_a_scanned_amendment(tmp_path)
    monkeypatch.setattr(ocr, "default_engine", lambda: None)
    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    assert how == "text+scan" and "Page 2" in problem and "scan" in problem
    assert pages[0].lines() == CONTRACT_PAGE


def test_a_typed_pdf_with_a_short_last_page_is_still_just_typed(tmp_path):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    path = tmp_path / "two_pages.pdf"
    pdf = canvas.Canvas(str(path), pagesize=letter)
    _typed(pdf, CONTRACT_PAGE)
    pdf.showPage()
    _typed(pdf, ["Page 2 of 2"])
    pdf.showPage()
    pdf.save()
    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    assert (how, problem) == ("text", "") and pages[1].lines() == ["Page 2 of 2"]


@needs_ocr
def test_a_scan_with_a_blank_page_is_read_and_the_blank_page_is_simply_blank(tmp_path):
    """The blank back of a scanned invoice. The OCR engine answers an empty page in a shape of its own,
    which used to stop the whole file from being read."""
    from PIL import Image
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    typed = tmp_path / "typed.pdf"
    pdf = canvas.Canvas(str(typed), pagesize=letter)
    _typed(pdf, AMENDMENT_PAGE)
    pdf.save()
    front, back = tmp_path / "front.png", tmp_path / "back.png"
    ocr.render_pdf(typed)[0].save(front)
    Image.new("RGB", (1836, 2376), "white").save(back)
    path = tmp_path / "scan.pdf"
    pdf = canvas.Canvas(str(path), pagesize=letter)
    for picture in (front, back):
        pdf.drawImage(str(picture), 0, 0, width=letter[0], height=letter[1])
        pdf.showPage()
    pdf.save()

    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    assert how.startswith("ocr:") and problem == "" and len(pages) == 2
    assert "410.00" in pages[0].text() and pages[1].words == []


@pytest.fixture
def ai_settings(tmp_path):
    return dataclasses.replace(get_settings(workspace=tmp_path, use_ai=False), use_ai=True)


def test_a_contract_with_a_scanned_page_goes_to_the_ai_reader_as_pictures(ai_settings, tmp_path, monkeypatch):
    """Sent as text, the AI reader would get the typed pages only and never see the amendment."""
    sent: dict[str, list[str]] = {}

    def read_contract(self, path, name, page_texts, sha="", turns=None):
        sent[name] = page_texts
        return Contract(file=name, sha=sha, reader="ai", vendor="MedWaste Solutions Canada",
                        terms=[ContractTerm(amount=D("385.00"), effective=dt.date(2026, 1, 1))])

    monkeypatch.setattr(AIReader, "read_contract", read_contract)
    page = pdf_pages(_contract_with_a_scanned_amendment(tmp_path))[0]
    items = [
        Item(path=tmp_path / "typed.pdf", name="contracts/typed.pdf", sha="a" * 64, kind="contract", read_by="text", pages=[page]),
        Item(path=tmp_path / "mixed.pdf", name="contracts/mixed.pdf", sha="b" * 64, kind="contract",
             read_by="text+ocr:rapidocr", pages=[page]),
        Item(path=tmp_path / "scan.pdf", name="contracts/scan.pdf", sha="c" * 64, kind="contract",
             read_by="ocr:rapidocr", pages=[page]),
    ]
    read_documents(Inventory(source=tmp_path, items=items), ai_settings, ReadingCache(tmp_path / "cache"))
    assert sent["contracts/typed.pdf"] and sent["contracts/typed.pdf"][0].startswith("SERVICE AGREEMENT")
    assert sent["contracts/mixed.pdf"] == [] and sent["contracts/scan.pdf"] == []     # no text: pictures of every page


def test_the_same_file_under_two_names_is_read_by_ai_once(ai_settings, tmp_path, monkeypatch):
    calls: list[str] = []

    def read_invoice(self, path, name, sha="", turns=None, text=""):
        calls.append(name)
        return InvoiceDoc(file=name, sha=sha, reader="ai", vendor="Fresh Linen Service", number="FLS-03600",
                          date=dt.date(2026, 10, 6), bill_to="Lakeshore Clinic", subtotal=D("108.00"), total=D("108.00"),
                          lines=[InvoiceLine(description="Linen", amount=D("108.00"))])

    monkeypatch.setattr(AIReader, "read_invoice", read_invoice)
    items = [Item(path=tmp_path / name, name=name, sha="d" * 64, kind="invoice", read_by="ocr:rapidocr")
             for name in ("scan0001.pdf", "copy of scan0001.pdf")]
    readings = read_documents(Inventory(source=tmp_path, items=items), ai_settings, ReadingCache(tmp_path / "cache"))
    assert calls == ["scan0001.pdf"]
    assert sorted(doc.file for doc in readings.documents) == ["copy of scan0001.pdf", "scan0001.pdf"]


# --------------------------------------------------------------------------- an amendment sent as a file of its own


def _medwaste() -> Contract:
    return Contract(file="contracts/Contract_MedWaste.pdf", sha="1" * 64, reader="text+ai", vendor="MedWaste Solutions Canada",
                    terms=[ContractTerm(amount=D("385.00"), effective=dt.date(2024, 6, 1), page=1)],
                    change_rule="It may be changed only by a written amendment signed by both parties.",
                    needs_written_amendment=True)


def _amendment(signed: dt.date | None) -> Contract:
    """As the readers return an amendment read on its own: its one term, and a complaint that it has no original amount."""
    return Contract(file="contracts/MedWaste_Amendment_1.pdf", sha="2" * 64, reader="ocr:rapidocr+ai",
                    vendor="MedWaste Solutions Canada",
                    terms=[ContractTerm(amount=D("410.00"), effective=dt.date(2026, 10, 1), label="Amendment No. 1",
                                        signed_on=signed, page=1)],
                    problems=["The original monthly amount or its start date could not be read."])


def _month() -> MonthResult:
    return MonthResult(run_at=dt.datetime(2026, 11, 2), source="x", month="2026-10")


SIGNED = dt.date(2026, 9, 25)


def test_an_amendment_sent_as_its_own_file_joins_the_contract_on_file():
    """The agreement was read in September and is not in October's folder; the signed amendment is."""
    result = _month()
    merged = engine._merge_contracts([_amendment(SIGNED)], [_medwaste()], result)
    assert len(merged) == 1
    contract = merged[0]
    assert [(term.amount, term.effective) for term in contract.terms] == [
        (D("385.00"), dt.date(2024, 6, 1)), (D("410.00"), dt.date(2026, 10, 1))]
    assert contract.rate_for(dt.date(2026, 9, 1)).amount == D("385.00")     # September is still judged at the old price
    new_price = contract.rate_for(dt.date(2026, 10, 1))
    assert new_price.amount == D("410.00") and contract.ref(new_price).file == "contracts/MedWaste_Amendment_1.pdf"
    assert contract.problems == []       # an amendment has no original amount to read; that is not a fault in it
    assert [finding.rule for finding in result.findings] == ["contract_changed"]


def test_an_agreement_and_its_amendment_in_one_folder_are_one_contract_in_either_order():
    for files in ([_medwaste(), _amendment(SIGNED)], [_amendment(SIGNED), _medwaste()]):
        merged = engine._merge_contracts(files, [], _month())
        assert len(merged) == 1 and merged[0].file == "contracts/Contract_MedWaste.pdf"
        assert sorted(term.amount for term in merged[0].terms) == [D("385.00"), D("410.00")]


def test_the_agreement_sent_again_keeps_an_amendment_that_came_separately():
    october = engine._merge_contracts([_amendment(SIGNED)], [_medwaste()], _month())
    november = engine._merge_contracts([_medwaste()], october, _month())      # only the agreement is in the folder
    assert sorted(term.amount for term in november[0].terms) == [D("385.00"), D("410.00")]


def test_an_amendment_that_shows_no_signing_date_is_not_applied():
    """The contract changes only by a signed amendment. A draft, or a notice from the vendor, must not clear a price above contract."""
    result = _month()
    merged = engine._merge_contracts([_amendment(None)], [_medwaste()], result)
    engine._unsigned_amendment_findings(merged, result)
    assert [term.amount for term in merged[0].terms] == [D("385.00")] and [term.amount for term in merged[0].unsigned] == [D("410.00")]
    finding = next(f for f in result.findings if f.rule == "amendment_not_signed")
    assert finding.severity == "action" and finding.for_marcus
    assert "Amendment No. 1 (410.00 a month from Oct 1, 2026)" in finding.title
    assert "not shown to be signed by both parties, so it has not been applied" in finding.title
    assert "No signing date could be read from it." in finding.detail and "The price in force stays 385.00." in finding.detail
    assert "only by a written amendment signed by both parties" in finding.detail
    assert finding.sources[0].file == "contracts/MedWaste_Amendment_1.pdf"
    assert not [f for f in result.findings if f.rule == "contract_changed"]


def test_an_amendment_one_side_has_signed_is_raised_every_month_until_a_signed_copy_arrives():
    """What the readers gave for a scanned amendment signed by the vendor only: the plain reader found the new
    price on the page; the AI reader, asked for signed amendments, listed none and said why."""
    from monthend.readers.ladder import settle_contract

    july = dt.date(2026, 7, 1)
    on_the_page = Contract(file="contracts/MedWaste_Amendment_1.pdf", sha="2" * 64, reader="ocr:rapidocr",
                           vendor="MedWaste Solutions Canada",
                           terms=[ContractTerm(amount=D("410.00"), effective=july, label="Amendment No. 1", page=1)])
    by_ai = Contract(file="contracts/MedWaste_Amendment_1.pdf", sha="2" * 64, reader="ai", vendor="MedWaste Solutions Canada",
                     problems=["The original monthly amount or its start date could not be read.",
                               "Could not be read: Amendment No. 1 was signed by the Contractor but is awaiting the "
                               "Client's signature, so it is not listed as a signed amendment.."])
    settled = settle_contract(on_the_page, by_ai)
    assert settled.terms == [] and [term.amount for term in settled.unsigned] == [D("410.00")]
    assert not any("disagree" in problem for problem in settled.problems)       # the two readings are explained, not at odds

    october = _month()
    contracts = engine._merge_contracts([settled], [_medwaste()], october)
    engine._unsigned_amendment_findings(contracts, october)
    assert [term.amount for term in contracts[0].terms] == [D("385.00")] and contracts[0].problems == []
    finding = next(f for f in october.findings if f.rule == "amendment_not_signed")
    assert finding.severity == "action" and "awaiting the Client's signature" in finding.detail
    assert [f.rule for f in october.findings] == ["amendment_not_signed"]

    # November: no contract files in the folder. Still unsigned, so still raised.
    november = _month()
    contracts = engine._merge_contracts([], contracts, november)
    engine._unsigned_amendment_findings(contracts, november)
    assert [f.rule for f in november.findings] == ["amendment_not_signed"]

    # December: the copy signed by both arrives. The price applies from its date, and nothing is left to raise.
    signed = Contract(file="contracts/MedWaste_Amendment_1_signed.pdf", sha="4" * 64, reader="ocr:rapidocr+ai",
                      vendor="MedWaste Solutions Canada",
                      terms=[ContractTerm(amount=D("410.00"), effective=july, label="Amendment No. 1", signed_on=SIGNED, page=1)])
    december = _month()
    contracts = engine._merge_contracts([signed], contracts, december)
    engine._unsigned_amendment_findings(contracts, december)
    assert contracts[0].unsigned == [] and contracts[0].rate_for(dt.date(2026, 9, 1)).amount == D("410.00")
    assert [f.rule for f in december.findings] == ["contract_changed"]


def test_two_readings_that_differ_on_a_date_are_a_disagreement_not_an_unsigned_amendment():
    from monthend.readers.ladder import settle_contract

    def reading(reader: str, effective: dt.date) -> Contract:
        return Contract(file="contracts/pawprint.pdf", reader=reader, vendor="PawPrint Practice Software Ltd.", terms=[
            ContractTerm(amount=D("1450.00"), effective=dt.date(2025, 1, 1)),
            ContractTerm(amount=D("1620.00"), effective=effective, label="Amendment No. 1")])

    settled = settle_contract(reading("text", dt.date(2026, 9, 1)), reading("ai", dt.date(2026, 9, 15)))
    assert settled.unsigned == [] and any("disagree on its price terms" in problem for problem in settled.problems)


def test_a_paper_about_a_contract_with_no_price_in_it_changes_nothing_and_is_mentioned():
    notice = Contract(file="contracts/MedWaste_price_notice.pdf", sha="3" * 64, vendor="MedWaste Solutions Canada",
                      problems=["No monthly amount could be read from this contract."])
    result = _month()
    merged = engine._merge_contracts([notice], [_medwaste()], result)
    assert [term.amount for term in merged[0].terms] == [D("385.00")]
    finding = next(f for f in result.findings if f.rule == "contract_document_without_terms")
    assert finding.severity == "info" and "MedWaste_price_notice.pdf" in finding.title


def test_the_plain_reader_reads_an_amendment_sent_alone_as_an_amendment(tmp_path):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    from monthend.readers.contract_text import read_contract_text

    path = tmp_path / "MedWaste_Amendment_1.pdf"
    pdf = canvas.Canvas(str(path), pagesize=letter)
    _typed(pdf, AMENDMENT_PAGE)
    pdf.save()
    contract = read_contract_text(pdf_pages(path), "contracts/MedWaste_Amendment_1.pdf",
                                  customer_hint="Harbourline Veterinary Group Inc.")
    assert contract.vendor == "MedWaste Solutions Canada"
    assert [(t.label, t.amount, t.effective, t.signed_on) for t in contract.terms] == [
        ("Amendment No. 1", D("410.00"), dt.date(2026, 10, 1), SIGNED)]


# --------------------------------------------------------------------------- a statement that will not add up

OCTOBER_PAYROLL = {
    "bank_name": "Kestrel Bank", "account_holder": "Harbourline Veterinary Group Inc.",
    "account_name": "Payroll Account", "account_number": "100-4471-890",
    "period_start": "2026-10-01", "period_end": "2026-10-31",
    "opening_balance": "24,425.46", "closing_balance": "23,925.46",
    "total_withdrawals": "50,500.00", "total_deposits": "50,000.00", "number_of_items": 3,
    "page_numbers_printed": [1], "pages_in_statement": 1,
    "lines": [
        {"date": "2026-10-01", "description": "TRANSFER FROM OPERATING", "withdrawal": None, "deposit": "50,000.00",
         "balance": "74,425.46", "page": 1},
        {"date": "2026-10-15", "description": "PAYROLL RUN", "withdrawal": "30,000.00", "deposit": None,
         "balance": "44,425.46", "page": 1},
        # Transcribed under the wrong column; the running balance says which way it went.
        {"date": "2026-10-30", "description": "PAYROLL RUN", "withdrawal": None, "deposit": "20,500.00",
         "balance": "23,925.46", "page": 1},
    ],
    "not_legible": [],
}


def test_an_ai_reading_of_a_statement_is_held_to_the_running_balance():
    statement = statement_from_ai(OCTOBER_PAYROLL, "bank/payroll.pdf")
    assert (statement.label, statement.account, statement.reader) == ("Payroll account", "100-4471-890", "ai")
    assert [line.amount for line in statement.lines] == [D("50000.00"), D("-30000.00"), D("-20500.00")]
    assert not statement.gaps and (statement.withdrawals, statement.deposits) == (D("50500.00"), D("50000.00"))
    assert _does_not_add_up(statement) == ""

    # Leave a line out, as a careless transcription might: the balance no longer follows, and that is recorded.
    last = dict(OCTOBER_PAYROLL["lines"][2], withdrawal="20,500.00", deposit=None)
    short = dict(OCTOBER_PAYROLL, lines=[OCTOBER_PAYROLL["lines"][0], last])
    missing = statement_from_ai(short, "bank/payroll.pdf")
    assert len(missing.gaps) == 1 and missing.gaps[0].net == D("-30000.00")
    assert _does_not_add_up(missing) == "the running balance does not follow from one line to the next"


def _october() -> Ledger:
    return Ledger(file="GL.xlsx", clinic="Lakeshore Clinic", period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31))


def _unreadable_scan(tmp_path: Path) -> Inventory:
    scan = Item(path=tmp_path / "payroll.pdf", name="bank_statements/payroll.pdf", sha="e" * 64, kind="statement",
                read_by="", note="A scan or photo, and no local OCR is installed; it needs the AI reader.")
    return Inventory(source=tmp_path, items=[scan])


class _Second:
    """Stands in for the AI reader: gives back a prepared reading and counts how often it was asked."""

    def __init__(self, reading: BankStatement | None):
        self.reading, self.asked = reading, 0

    def read(self, item, default_year):
        self.asked += 1
        return self.reading


def test_a_statement_that_cannot_be_read_here_is_read_by_ai(tmp_path):
    result = MonthResult(run_at=dt.datetime(2026, 11, 2), source="x")
    second = _Second(statement_from_ai(OCTOBER_PAYROLL, "bank_statements/payroll.pdf"))
    statements = _read_statements(_unreadable_scan(tmp_path), _october(), result, second)
    assert second.asked == 1 and len(statements) == 1 and statements[0].reader == "ai" and len(statements[0].lines) == 3
    note = next(f for f in result.findings if f.rule == "statement_read_by_ai")
    assert note.severity == "info" and "no transaction lines could be read" in note.detail


def test_with_no_ai_reading_the_statement_is_reported_as_before(tmp_path):
    result = MonthResult(run_at=dt.datetime(2026, 11, 2), source="x")
    statements = _read_statements(_unreadable_scan(tmp_path), _october(), result, _Second(None))
    assert len(statements) == 1 and not statements[0].lines            # reported by the reconciliation, as it always was
    assert not [f for f in result.findings if f.rule.startswith("statement_read")]


def test_a_second_reading_that_does_not_add_up_either_is_not_used(tmp_path, monkeypatch):
    local = statement_from_ai(dict(OCTOBER_PAYROLL, lines=OCTOBER_PAYROLL["lines"][:2]), "bank_statements/payroll.pdf")
    local.reader = "ocr:rapidocr"
    assert local.gaps
    monkeypatch.setattr(engine, "read_statement", lambda *args, **kwargs: local)
    worse = statement_from_ai(dict(OCTOBER_PAYROLL, lines=OCTOBER_PAYROLL["lines"][:1]), "bank_statements/payroll.pdf")
    result = MonthResult(run_at=dt.datetime(2026, 11, 2), source="x")
    statements = _read_statements(_unreadable_scan(tmp_path), _october(), result, _Second(worse))
    assert statements == [local]
    note = next(f for f in result.findings if f.rule == "statement_second_reading")
    assert "did not add up either" in note.title and "used" in note.detail


def test_an_ai_statement_reading_is_paid_for_once(ai_settings, tmp_path):
    cache = ReadingCache(tmp_path / "cache")
    asked: list[str] = []

    def read_statement_by_ai(path, name, default_year=None, turns=None):
        asked.append(name)
        return statement_from_ai(OCTOBER_PAYROLL, name)

    item = _unreadable_scan(tmp_path).items[0]
    first = _SecondReader(ai_settings, cache)
    first.ai = SimpleNamespace(enabled=True, read_statement=read_statement_by_ai)
    assert len(first.read(item, 2026).lines) == 3 and first.from_saved == 0

    again = _SecondReader(ai_settings, cache)
    again.ai = SimpleNamespace(enabled=False, read_statement=read_statement_by_ai)      # no key this time
    renamed = dataclasses.replace(item, name="renamed.pdf")
    reading = again.read(renamed, 2026)
    assert asked == ["bank_statements/payroll.pdf"] and again.from_saved == 1
    assert reading.file == "renamed.pdf" and len(reading.lines) == 3


def test_a_missing_page_is_not_a_reason_to_ask_the_ai_reader():
    """September's operating statement is short by its page 3. No second reading can supply a page that is not there."""
    gap = BalanceGap(before_seq=1, after_seq=2, net=D("-2390.65"), missing_pages=[3])
    line = BankLine(account="100-4471-882", seq=1, date=dt.date(2026, 9, 2), description="X", deposit=D("1.00"), balance=D("1.00"))
    statement = BankStatement(file="s.pdf", reader="text", account="100-4471-882", opening=D("0.00"), closing=D("5.00"),
                              pages_expected=4, pages_seen=[1, 2, 4], lines=[line], gaps=[gap])
    assert _does_not_add_up(statement) == ""
    assert _does_not_add_up(statement.model_copy(update={"pages_seen": [1, 2, 3, 4]})) != ""


def _statement_missing_page_3(*gaps: BalanceGap, seen=(1, 2, 4), pages=(1, 2, 4)) -> BankStatement:
    lines = [BankLine(account="100-4471-882", seq=seq, date=dt.date(2026, 9, seq), description="X", deposit=D("1.00"),
                      balance=D(seq), page=page) for seq, page in enumerate(pages, 1)]
    return BankStatement(file="s.pdf", reader="ocr:rapidocr", account="100-4471-882", opening=D("0.00"), closing=D("3.00"),
                         pages_expected=4, pages_seen=list(seen), lines=lines, gaps=list(gaps))


def test_a_missing_page_does_not_excuse_a_break_somewhere_else():
    """Short by page 3 and misread on page 1: the second is a fault in the reading, and a second reading may mend it."""
    at_the_missing_page = BalanceGap(before_seq=2, after_seq=3, net=D("-2390.65"), missing_pages=[3])
    on_page_one = BalanceGap(before_seq=1, after_seq=2, net=D("-10.00"))
    assert _does_not_add_up(_statement_missing_page_3(at_the_missing_page)) == ""
    assert _does_not_add_up(_statement_missing_page_3(at_the_missing_page, on_page_one)) != ""
    # A page that is in the file but gave no lines is not a missing page.
    assert _does_not_add_up(_statement_missing_page_3(at_the_missing_page, seen=(1, 2, 3, 4))) != ""


def test_a_break_before_the_closing_balance_is_excused_only_if_the_last_page_is_missing():
    before_closing = BalanceGap(before_seq=3, after_seq=None, net=D("-500.00"))
    last_page_missing = _statement_missing_page_3(before_closing, seen=(1, 2, 3), pages=(1, 2, 3))
    assert last_page_missing.missing_pages == [4] and _does_not_add_up(last_page_missing) == ""
    assert _does_not_add_up(_statement_missing_page_3(before_closing)) != ""       # page 3 missing does not explain it


def test_an_ai_reading_with_an_unexplained_break_is_not_used_even_if_a_page_is_missing(tmp_path, monkeypatch):
    local = _statement_missing_page_3(BalanceGap(before_seq=2, after_seq=3, net=D("1.00"), missing_pages=[3]),
                                      BalanceGap(before_seq=1, after_seq=2, net=D("-10.00")))
    local.period_end = dt.date(2026, 10, 31)
    monkeypatch.setattr(engine, "read_statement", lambda *args, **kwargs: local)
    by_ai = local.model_copy(update={"reader": "ai"}, deep=True)                    # the same faults, read again
    result = MonthResult(run_at=dt.datetime(2026, 11, 2), source="x")
    statements = _read_statements(_unreadable_scan(tmp_path), _october(), result, _Second(by_ai))
    assert statements == [local]
    assert [f.rule for f in result.findings] == ["statement_second_reading"]


def test_septembers_statements_need_no_second_reading(september, workspace):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    inventory = take_inventory(SEPTEMBER / "bank_statements", ReadingCache(workspace / "readings"))
    statements = [read_statement(item.pages, item.name, item.read_by, default_year=2026) for item in inventory.of("statement")]
    assert len(statements) == 2 and all(_does_not_add_up(statement) == "" for statement in statements)
    assert september.ai_calls == 0


# --------------------------------------------------------------------------- invoices, the ledger and payments

NAMES = {
    "1000": "Operating bank account", "1300": "HST recoverable", "2000": "Accounts payable",
    "5010": "Medical supplies", "6500": "Repairs and maintenance",
}


def _books(rows: list[tuple[str, str, str, str, str, str, str]]) -> Ledger:
    """rows: (date, entry, account, payee, memo, debit, credit)."""
    lines = [
        LedgerLine(row=number, date=dt.date.fromisoformat(date), entry=entry, account=account, account_name=NAMES[account],
                   payee=payee, memo=memo, debit=D(debit or "0"), credit=D(credit or "0"))
        for number, (date, entry, account, payee, memo, debit, credit) in enumerate(rows, 10)
    ]
    return Ledger(file="GL.xlsx", entity="Harbourline Veterinary Group Inc.", clinic="Lakeshore Clinic",
                  period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31),
                  opening_balances={"1000": D("0.00")}, account_names=dict(NAMES), lines=lines)


def _invoice(vendor: str, number: str, date: str, subtotal: str, kind: str = "invoice") -> InvoiceDoc:
    before_tax = D(subtotal)
    tax = (before_tax * D("0.13")).quantize(D("0.01"))
    return InvoiceDoc(
        file=f"invoices/{number}.pdf", sha=number.lower().ljust(64, "0"), reader="text", kind=kind, vendor=vendor, number=number,
        date=dt.date.fromisoformat(date), bill_to="Harbourline Veterinary Group Inc., Lakeshore Clinic",
        lines=[InvoiceLine(description="As described", amount=before_tax)], subtotal=before_tax,
        taxes=[TaxLine(label="HST 13%", kind="HST", rate=D("13"), amount=tax)], total=before_tax + tax,
    )


def _through_payables(entry: str, date: str, payee: str, number: str, subtotal: str, account: str = "6500") -> list[tuple]:
    before_tax = D(subtotal)
    tax = (before_tax * D("0.13")).quantize(D("0.01"))
    return [
        (date, entry, account, payee, f"Invoice {number}", str(before_tax), ""),
        (date, entry, "1300", payee, f"Invoice {number}", str(tax), ""),
        (date, entry, "2000", payee, f"Invoice {number}", "", str(before_tax + tax)),
    ]


PLUMBER = "QF Plumbing & Drain"
WAITING = [(PLUMBER, "JE-4140", D("1440.75"), "2026-09")]      # booked and paid in September, invoice to follow


def _rules(payables) -> list[str]:
    return sorted(finding.rule for finding in payables.findings)


def test_an_invoice_written_later_that_names_the_day_of_the_job_is_not_counted_a_second_time():
    """The plumber wrote the invoice in October for the call-out paid in September, and says so on it."""
    ledger = _books([])
    late = _invoice(PLUMBER, "QF-2291", "2026-10-06", "1275.00")
    late.lines[0].description = "Emergency call-out, burst pipe, September 9"
    payables = build_payables(ledger, build_profile(ledger), [late], [], [], awaiting=WAITING)
    assert payables.records == [] and payables.awaited_arrived == ["JE-4140"]
    assert payables.set_aside[0].set_aside.startswith("This is the invoice for ledger entry JE-4140")
    assert _rules(payables) == ["awaited_invoice_arrived"]
    assert "says its work was done in September 2026" in payables.findings[0].detail


def test_the_same_amount_alone_does_not_make_an_invoice_last_months():
    """Dated this month, not in the ledger, nothing on it about September: it is counted, and the coincidence is pointed out."""
    ledger = _books([])
    unclear = _invoice(PLUMBER, "QF-2291", "2026-10-06", "1275.00")
    payables = build_payables(ledger, build_profile(ledger), [unclear], [], [], awaiting=WAITING)
    assert [record.number for record in payables.records] == ["QF-2291"] and payables.awaited_arrived == []
    finding = next(f for f in payables.findings if f.rule == "invoice_not_in_ledger")
    assert "also has exactly this amount, 1,440.75, booked and paid in September 2026 (ledger entry JE-4140)" in finding.detail
    assert "leave it out of this month" in finding.detail


CLEANER = "CleanSlate Janitorial Services"
CLEANING_AWAITED = [(CLEANER, "JE-4150", D("1039.60"), "2026-09")]      # September's cleaning, booked with no invoice on file


def test_a_fixed_fee_vendors_next_invoice_is_not_last_months_awaited_one():
    """Rent, cleaning, a lease: the same amount every month. October's own invoice must not answer for September's."""
    not_entered = _books([])
    october = _invoice(CLEANER, "CS-1104", "2026-10-01", "920.00")
    payables = build_payables(not_entered, build_profile(not_entered), [october], [], [], awaiting=CLEANING_AWAITED,
                              fixed_fee_vendors=[CLEANER])
    assert [record.number for record in payables.records] == ["CS-1104"] and payables.awaited_arrived == []
    assert _rules(payables) == ["invoice_not_in_ledger"] and "exactly this amount" not in payables.findings[0].detail

    entered = _books(_through_payables("JE-5030", "2026-10-03", CLEANER, "CS-1104", "920.00"))
    payables = build_payables(entered, build_profile(entered), [october], [], [], awaiting=CLEANING_AWAITED,
                              fixed_fee_vendors=[CLEANER])
    assert payables.awaited_arrived == [] and payables.findings == []       # an ordinary invoice: nothing to say

    # Even with nothing known about the vendor, the earlier entry goes on waiting for its invoice.
    payables = build_payables(entered, build_profile(entered), [october], [], [], awaiting=CLEANING_AWAITED)
    assert payables.awaited_arrived == [] and _rules(payables) == ["may_be_booked_twice"]


def test_a_fixed_fee_invoice_whose_period_starts_last_month_is_still_this_months():
    """'Cleaning, September 15 to October 14' on October's invoice mentions a September date. It is October's all the same;
    only an invoice that says it covers September is September's."""
    ledger = _books([])
    october = _invoice(CLEANER, "CS-1104", "2026-10-01", "920.00")
    october.lines[0].description = "Cleaning, September 15 to October 14"
    payables = build_payables(ledger, build_profile(ledger), [october], [], [], awaiting=CLEANING_AWAITED,
                              fixed_fee_vendors=[CLEANER])
    assert [record.number for record in payables.records] == ["CS-1104"] and payables.awaited_arrived == []

    september = _invoice(CLEANER, "CS-1098", "2026-10-02", "920.00")
    september.service_month = dt.date(2026, 9, 1)                  # "Cleaning services, September 2026", sent late
    payables = build_payables(ledger, build_profile(ledger), [september], [], [], awaiting=CLEANING_AWAITED,
                              fixed_fee_vendors=[CLEANER])
    assert payables.records == [] and payables.awaited_arrived == ["JE-4150"]


def test_a_weekly_invoice_for_the_same_amount_is_not_taken_for_an_awaited_one():
    """Linen at 122.04 a week. One week was booked last month with no invoice; this month's are this month's."""
    waiting = [("Fresh Linen Service", "JE-4199", D("122.04"), "2026-09")]
    rows = (_through_payables("JE-5041", "2026-10-07", "Fresh Linen Service", "FLS-03601", "108.00")
            + _through_payables("JE-5042", "2026-10-14", "Fresh Linen Service", "FLS-03602", "108.00"))
    ledger = _books(rows)
    docs = [_invoice("Fresh Linen Service", "FLS-03601", "2026-10-07", "108.00"),
            _invoice("Fresh Linen Service", "FLS-03602", "2026-10-14", "108.00")]
    payables = build_payables(ledger, build_profile(ledger), docs, [], [], awaiting=waiting)
    assert payables.awaited_arrived == [] and payables.findings == []


def test_an_awaited_invoice_dated_when_the_work_was_done_is_simply_noted():
    ledger = _books([])
    late = _invoice(PLUMBER, "QF-2291", "2026-09-09", "1275.00")
    payables = build_payables(ledger, build_profile(ledger), [late], [], [], awaiting=WAITING)
    assert payables.records == [] and [f.severity for f in payables.findings] == ["info"]


def test_a_new_job_by_the_same_vendor_is_counted_and_the_waiting_entry_is_mentioned():
    ledger = _books([])
    new_job = _invoice(PLUMBER, "QF-2305", "2026-10-20", "400.00")
    payables = build_payables(ledger, build_profile(ledger), [new_job], [], [], awaiting=WAITING)
    assert [record.number for record in payables.records] == ["QF-2305"] and payables.awaited_arrived == []
    finding = next(f for f in payables.findings if f.rule == "invoice_not_in_ledger")
    assert "1,440.75 booked and paid in September 2026 (ledger entry JE-4140)" in finding.detail


def test_a_late_invoice_dated_before_the_month_is_matched_even_if_its_total_differs():
    ledger = _books([])
    late = _invoice(PLUMBER, "QF-2291", "2026-09-09", "1300.00")
    payables = build_payables(ledger, build_profile(ledger), [late], [], [], awaiting=WAITING)
    assert payables.records == [] and payables.awaited_arrived == ["JE-4140"]
    assert _rules(payables) == ["awaited_invoice_differs"]


def test_two_waiting_entries_from_one_vendor_take_one_invoice_each():
    ledger = _books([])
    waiting = [(PLUMBER, "JE-4140", D("1440.75"), "2026-09"), (PLUMBER, "JE-4188", D("452.00"), "2026-09")]
    docs = [_invoice(PLUMBER, "QF-2299", "2026-09-22", "400.00"), _invoice(PLUMBER, "QF-2291", "2026-09-09", "1275.00")]
    payables = build_payables(ledger, build_profile(ledger), docs, [], [], awaiting=waiting)
    assert sorted(payables.awaited_arrived) == ["JE-4140", "JE-4188"]
    assert _rules(payables) == ["awaited_invoice_arrived", "awaited_invoice_arrived"]


def test_an_invoice_entered_again_a_month_after_it_was_paid_is_raised():
    """Paid on the day and booked in September; the invoice turns up and is entered in October as if it were new."""
    ledger = _books(_through_payables("JE-5010", "2026-10-06", PLUMBER, "QF-2291", "1275.00"))
    late = _invoice(PLUMBER, "QF-2291", "2026-09-09", "1275.00")
    payables = build_payables(ledger, build_profile(ledger), [late], [], [], awaiting=WAITING)
    assert [record.posting_entry for record in payables.records] == ["JE-5010"]     # the ledger books it here, so it counts
    finding = next(f for f in payables.findings if f.rule == "booked_in_two_months")
    assert finding.severity == "action" and "JE-5010" in finding.title and "JE-4140" in finding.title
    assert payables.awaited_arrived == ["JE-4140"]


def test_an_invoice_entered_this_month_for_the_same_amount_may_be_the_same_cost_and_both_stay_open():
    """Written and entered in October, with nothing on it about September. The tool cannot know, so it asks."""
    ledger = _books(_through_payables("JE-5010", "2026-10-06", PLUMBER, "QF-2291", "1275.00"))
    unclear = _invoice(PLUMBER, "QF-2291", "2026-10-06", "1275.00")
    payables = build_payables(ledger, build_profile(ledger), [unclear], [], [], awaiting=WAITING)
    assert [record.posting_entry for record in payables.records] == ["JE-5010"]
    assert payables.awaited_arrived == []                       # September's entry is still waiting for its invoice
    finding = payables.findings[0]
    assert finding.rule == "may_be_booked_twice" and finding.severity == "action"
    assert "it may be the same cost twice" in finding.title and "accept the September 2026 item as it is" in finding.suggestion


def test_a_late_copy_of_an_invoice_already_logged_does_not_answer_for_another_entry():
    """August's invoice turns up again in October. It was logged in August; it is not September's missing one."""
    ledger = _books([])
    copy = _invoice(CLEANER, "CS-1088", "2026-08-01", "920.00")
    payables = build_payables(ledger, build_profile(ledger), [copy], [], [], awaiting=CLEANING_AWAITED,
                              known_numbers={"cleanslate-janitorial-services:CS1088": "2026-08"})
    assert payables.awaited_arrived == [] and payables.findings == []
    assert "late copy" in payables.set_aside[0].set_aside


LOCKSMITH = "Harbour Lock & Key"
PAID_AT_THE_COUNTER = [
    ("2026-10-08", "JE-5020", "6500", LOCKSMITH, "Debit card, lock repair", "300.00", ""),
    ("2026-10-08", "JE-5020", "1300", LOCKSMITH, "Debit card, lock repair", "39.00", ""),
    ("2026-10-08", "JE-5020", "1000", LOCKSMITH, "Debit card, lock repair", "", "339.00"),
]


def test_a_bill_paid_straight_from_the_bank_is_not_called_missing_from_the_ledger():
    ledger = _books(PAID_AT_THE_COUNTER)
    profile = build_profile(ledger)
    bill = _invoice("Harbour Lock & Key Ltd.", "HLK-0118", "2026-10-08", "300.00")
    payables = build_payables(ledger, profile, [bill], [], [])
    record = payables.records[0]
    assert record.posting_entry == "JE-5020" and record.gl_accounts == ["6500 Repairs and maintenance"]
    assert record.outstanding == D("0.00") and payables.closing == []            # paid: not on the unpaid list
    assert _rules(payables) == ["paid_without_payables"]                          # no "not in the ledger", no entry to book
    assert payables.unexplained == D("0.00") and payables.booked_total == D("0.00") and payables.paid_total == D("0.00")

    report = build_report("Harbourline", "Lakeshore Clinic", "October 2026", None, [], payables, ledger, profile, payables.findings)
    assert report.report_spend == D("300.00") and not report.findings             # the bridge ties
    adjust = [line for line in report.bridge if line.kind == "adjust"]
    assert len(adjust) == 1 and "paid straight from the bank (ledger entry JE-5020)" in adjust[0].label and adjust[0].amount == D("300.00")
    assert not [line for line in report.bridge if line.kind == "info"]            # and it is not also listed as a journal


def test_a_bill_paid_straight_from_the_bank_and_then_left_out_is_still_raised():
    """The controller excludes it (a personal purchase, say). The cost is in the ledger and the money is gone."""
    ledger = _books(PAID_AT_THE_COUNTER)
    bill = _invoice("Harbour Lock & Key Ltd.", "HLK-0118", "2026-10-08", "300.00")
    payables = build_payables(ledger, build_profile(ledger), [bill], [], [], excluded={bill.sha: "Not the clinic's cost."})
    assert payables.records == [] and payables.direct == []
    finding = payables.findings[0]
    assert finding.rule == "excluded_but_in_ledger" and "paid straight from the bank (ledger entry JE-5020, 339.00)" in finding.title
    assert [(debit, credit) for _, debit, credit in finding.entry.lines] == [
        (D("339.00"), D("0.00")), (D("0.00"), D("300.00")), (D("0.00"), D("39.00"))]
    assert payables.corrections == [] and payables.unexplained == D("0.00")       # payables themselves were never touched


def test_a_bank_payment_for_another_amount_is_not_taken_for_the_invoice():
    ledger = _books(PAID_AT_THE_COUNTER)
    bill = _invoice("Harbour Lock & Key Ltd.", "HLK-0118", "2026-10-08", "310.00")
    payables = build_payables(ledger, build_profile(ledger), [bill], [], [])
    assert payables.direct == [] and _rules(payables) == ["invoice_not_in_ledger"]


ATLAS = "Atlas Animal Health Distribution"


def test_a_payment_that_names_no_invoice_is_matched_to_the_items_it_adds_up_to():
    """Two invoices less a credit note, paid in one transfer whose memo says only 'EFT'."""
    rows = (_through_payables("JE-5030", "2026-10-05", ATLAS, "AAH-05001", "500.00", "5010")
            + _through_payables("JE-5031", "2026-10-09", ATLAS, "AAH-05002", "200.00", "5010")
            + [("2026-10-12", "JE-5032", "2000", ATLAS, "Credit note AAH-CN-0012", "113.00", ""),
               ("2026-10-12", "JE-5032", "5010", ATLAS, "Credit note AAH-CN-0012", "", "100.00"),
               ("2026-10-12", "JE-5032", "1300", ATLAS, "Credit note AAH-CN-0012", "", "13.00"),
               ("2026-10-20", "JE-5040", "2000", ATLAS, "EFT payment", "678.00", ""),
               ("2026-10-20", "JE-5040", "1000", ATLAS, "EFT payment", "", "678.00")])
    ledger = _books(rows)
    credit = _invoice(ATLAS, "AAH-CN-0012", "2026-10-12", "100.00", kind="credit_note")
    credit.subtotal, credit.total = -credit.subtotal, -credit.total
    credit.lines[0].amount, credit.taxes[0].amount = D("-100.00"), D("-13.00")
    docs = [_invoice(ATLAS, "AAH-05001", "2026-10-05", "500.00"), _invoice(ATLAS, "AAH-05002", "2026-10-09", "200.00"), credit]
    payables = build_payables(ledger, build_profile(ledger), docs, [], [])
    assert payables.closing == [] and payables.unexplained == D("0.00")
    assert all(record.outstanding == D("0.00") for record in payables.records)
    assert not [f for f in payables.findings if f.family == "payments"]
    assert any("equals these of the vendor's open items together" in note for note in payables.records[0].notes)


def test_a_payment_that_fits_no_set_of_items_still_goes_to_the_oldest_first():
    rows = (_through_payables("JE-5030", "2026-10-05", ATLAS, "AAH-05001", "500.00", "5010")
            + _through_payables("JE-5031", "2026-10-09", ATLAS, "AAH-05002", "200.00", "5010")
            + [("2026-10-20", "JE-5040", "2000", ATLAS, "EFT payment", "600.00", ""),
               ("2026-10-20", "JE-5040", "1000", ATLAS, "EFT payment", "", "600.00")])
    ledger = _books(rows)
    docs = [_invoice(ATLAS, "AAH-05001", "2026-10-05", "500.00"), _invoice(ATLAS, "AAH-05002", "2026-10-09", "200.00")]
    payables = build_payables(ledger, build_profile(ledger), docs, [], [])
    assert [(item.number, item.total) for item in payables.closing] == [("AAH-05002", D("191.00"))]


def test_paid_this_month_counts_an_earlier_invoice_paid_this_month():
    """September's waste pickup invoice, unpaid at month-end and paid in October, is cash paid in October."""
    contract = Contract(file="contracts/medwaste.pdf", vendor="MedWaste Solutions Canada",
                        terms=[ContractTerm(amount=D("385.00"), effective=dt.date(2026, 1, 1))])
    october = InvoiceRecord(key="medwaste:MW05070", vendor="MedWaste Solutions Canada", number="MW-05070",
                            date=dt.date(2026, 10, 1), subtotal=D("385.00"), total=D("435.05"), spend=D("385.00"))
    rows, _, _ = check_contracts([contract], [october], None, dt.date(2026, 10, 1), dt.date(2026, 10, 31),
                                 paid_on_earlier=[("MedWaste Solutions Canada", "MW-05055", D("463.30")),
                                                  ("Fresh Linen Service", "FLS-03558", D("122.04"))])
    assert rows[0].paid == D("463.30")
    assert "Paid this month includes MW-05055 (463.30) from an earlier month." in rows[0].note


def test_opening_items_paid_this_month_reach_the_contract_table(september):
    """In September no contract vendor had an earlier invoice unpaid, so the table is unchanged by the rule."""
    opening_vendors = {item.vendor for item in september.payables.opening}
    for row in september.report.contract_rows:
        assert row.vendor not in opening_vendors and "from an earlier month" not in row.note


# --------------------------------------------------------------------------- a covering email that is not a PDF

EMAIL_TEXT = (
    "From: Dana Whitfield <dana@harbourlinevet.example>\n"
    "To: Implementation lead\n"
    "Subject: Lakeshore October files\n"
    "\n"
    "Hi,\n"
    "\n"
    "October's files are attached. PawPrint billed the new rate this month.\n"
    "\n"
    "Dana\n"
)


def test_a_covering_email_saved_as_text_is_shown_and_a_read_me_is_not(tmp_path):
    month = tmp_path / "October"
    month.mkdir()
    # Saved the way Notepad on Windows saves it: two characters at the end of every line.
    (month / "Email_from_Dana.txt").write_bytes(EMAIL_TEXT.replace("\n", "\r\n").encode("utf-8"))
    (month / "README.txt").write_text("Files for October, as exported.", encoding="utf-8")
    items = {item.name: item for item in take_inventory(month, ReadingCache(tmp_path / "cache")).items}
    email = items["Email_from_Dana.txt"]
    assert email.kind == "cover_note" and "for reference only" in email.note
    assert email.text == EMAIL_TEXT.strip()                       # as written, paragraphs and all
    assert items["README.txt"].kind == "info"


def test_a_covering_email_saved_from_a_mail_program_is_shown_with_its_attachments_named(tmp_path):
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = "Dana Whitfield <dana@harbourlinevet.example>"
    message["To"] = "implementation@alderpoint.example"
    message["Subject"] = "Lakeshore October files"
    message.set_content("Hi,\n\nOctober's files are attached.\n\nDana\n")
    message.add_attachment(b"%PDF-1.4 not really", maintype="application", subtype="pdf", filename="Invoice_QF-2291.pdf")
    month = tmp_path / "October"
    month.mkdir()
    (month / "Lakeshore October files.eml").write_bytes(message.as_bytes())
    item = take_inventory(month, ReadingCache(tmp_path / "cache")).items[0]
    assert item.kind == "cover_note"
    assert item.text.startswith("From: Dana Whitfield") and "Subject: Lakeshore October files" in item.text
    assert "October's files are attached." in item.text
    assert "1 attachment (Invoice_QF-2291.pdf)" in item.note and "save them into the month's folder" in item.note


# --------------------------------------------------------------------------- looking at two zips in a row


def test_looking_at_a_second_zip_does_not_list_the_first_ones_files(tmp_path, capsys):
    for name in ("September", "October"):
        with zipfile.ZipFile(tmp_path / f"{name}.zip", "w") as bundle:
            bundle.writestr(f"{name}_notes.txt", f"Files for {name}.")
    workspace = tmp_path / "workspace"
    assert cli.main(["preflight", str(tmp_path / "September.zip"), "--workspace", str(workspace)]) == 0
    capsys.readouterr()
    assert cli.main(["preflight", str(tmp_path / "October.zip"), "--workspace", str(workspace)]) == 0
    listed = capsys.readouterr().out
    assert "October_notes.txt" in listed and "September_notes.txt" not in listed
    assert not (workspace / "staging").exists()


# --------------------------------------------------------------------------- Windows will not replace a file someone is reading


def _refuse(times: int, monkeypatch):
    """Make the next ``times`` attempts to put a file in place fail the way Windows fails them."""
    import os

    from monthend import files

    real, left = os.replace, [times]

    def replace(source, target):
        if left[0] > 0:
            left[0] -= 1
            raise PermissionError(5, "Access is denied", str(target))
        return real(source, target)

    monkeypatch.setattr(files.os, "replace", replace)
    monkeypatch.setattr(files, "PAUSE", 0.001)
    return left


def test_a_file_is_put_in_place_once_windows_lets_go_of_it(tmp_path, monkeypatch):
    from monthend import files

    path = tmp_path / "status.json"
    files.write_text(path, "first")
    left = _refuse(3, monkeypatch)
    files.write_text(path, "second")
    assert path.read_text(encoding="utf-8") == "second" and left[0] == 0
    assert files.read_text(tmp_path / "not there.json") is None

    # Refused for longer than it is worth waiting: the old file is left whole, and the caller is told.
    _refuse(1000, monkeypatch)
    monkeypatch.setattr(files, "TRIES", 3)
    with pytest.raises(PermissionError):
        files.write_text(path, "third")
    assert path.read_text(encoding="utf-8") == "second"


def test_a_look_at_a_runs_progress_at_the_wrong_moment_does_not_fail_the_run(rehearsal, tmp_path, monkeypatch):
    """On Windows the screen reading status.json at the instant it is replaced made the write fail,
    and the failed write took the month's run down with it. Seen once in the automated Windows run."""
    import os
    import time

    from monthend import files, service

    real, calls, given_up = os.replace, [0], [0]

    def replace(source, target):
        if str(target).endswith("status.json"):
            calls[0] += 1
            if calls[0] % 3:                # two attempts in three are refused: with two tries, every other note is lost
                given_up[0] += calls[0] % 3 == 2
                raise PermissionError(5, "Access is denied", str(target))
        return real(source, target)

    monkeypatch.setattr(files.os, "replace", replace)
    monkeypatch.setattr(files, "TRIES", 2)
    monkeypatch.setattr(files, "PAUSE", 0.001)
    settings = dataclasses.replace(rehearsal.settings, workspace=tmp_path / "workspace")
    run_id = service.start_run(settings, Path(rehearsal.october.source))
    status = None
    for _ in range(1200):
        status = service.get_status(settings, run_id)
        if status and status.state != "running":
            break
        time.sleep(0.05)
    assert status is not None and status.state == "done", status.error if status else "no status"
    assert status.month == "2026-10" and given_up[0] >= 1          # notes about progress were lost; the month was not

