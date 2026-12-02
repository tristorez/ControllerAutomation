"""Group 2 reader bugs: wrong figures, or false or missed exceptions, on realistic files. Each test failed on 93fe8d4."""

from __future__ import annotations

import datetime as dt
import zipfile
from decimal import Decimal as D
from pathlib import Path

from monthend.readers.words import Page, Word

# --------------------------------------------------------------------------- pages of words


def _page(rows, number: int = 1) -> Page:
    """A page from rows of (x, text) cells, each cell's words set left to right."""
    words = []
    for r, cells in enumerate(rows):
        for x, text in cells:
            for token in text.split():
                words.append(Word(text=token, x0=x, x1=x + 6 * len(token), top=40 + 14 * r, bottom=50 + 14 * r))
                x += 6 * len(token) + 3
    return Page(number=number, width=612, height=792, words=words)


def _right(x_right: float, text: str):
    """A cell right-aligned at ``x_right``."""
    return (x_right - (6 * len(text.replace(" ", "")) + 3 * (len(text.split()) - 1)), text)


_HEAD = [(40, "Date"), (100, "Description"), _right(400, "Withdrawals"), _right(480, "Deposits"), _right(560, "Balance")]
_TOP = [[(40, "Kestrel Bank")], [(40, "Lakeshore Clinic Operating account no. 100-4471-882")],
        [(40, "Statement period: September 1 to September 30, 2026")]]


def _statement(*pages: Page):
    from monthend.readers.statement import read_statement

    return read_statement(list(pages), "statement.pdf", "text", default_year=2026)


def _invoice(*header, totals=None):
    from monthend.readers.invoice_text import read_invoice

    rows = [[(40, "Northshore Medical Supply Ltd.")], [(40, "INVOICE")], *header, [(40, "Invoice No.: 10234")],
            [(40, "Invoice Date: 2026-09-14")], [(40, "Bill To: Lakeshore Veterinary Clinic")],
            [(40, "Description"), (300, "Qty"), (380, "Price"), _right(560, "Amount")],
            [(40, "Exam gloves"), (300, "10"), _right(420, "12.00"), _right(560, "120.00")],
            [(380, "Subtotal"), _right(560, "120.00")], [(380, "HST 13%"), _right(560, "15.60")],
            *(totals or [[(380, "Total"), _right(560, "135.60")]])]
    return read_invoice([_page(rows)], "invoice.pdf", "text")


# --------------------------------------------------------------------------- bank statements


def test_dated_opening_and_closing_balance_rows_are_not_read_as_deposits():
    """Repro: 'Sep 01 Opening balance 1,000.00' and 'Sep 30 Closing balance 900.00' as dated rows, as many Canadian
    statements print them. On 93fe8d4 both became deposits, with two false gaps in the running balance."""
    s = _statement(_page(_TOP + [_HEAD, [(40, "Sep 01"), (100, "Opening balance"), _right(560, "1,000.00")],
                                 [(40, "Sep 03"), (100, "Cheque 101"), _right(400, "100.00"), _right(560, "900.00")],
                                 [(40, "Sep 30"), (100, "Closing balance"), _right(560, "900.00")]]))
    assert [(line.description, line.withdrawal) for line in s.lines] == [("Cheque 101", D("100.00"))]
    assert (s.opening, s.closing, s.gaps) == (D("1000.00"), D("900.00"), [])


def test_statement_lines_dated_month_and_day_without_a_year_are_read():
    """Repro: lines dated '09/03' (no year). On 93fe8d4 no line could be read: 'No transaction lines could be read'."""
    s = _statement(_page(_TOP + [[(40, "Opening balance"), _right(560, "1,000.00")], _HEAD,
                                 [(40, "09/03"), (100, "Cheque 101"), _right(400, "100.00"), _right(560, "900.00")],
                                 [(40, "15/09"), (100, "Deposit"), _right(480, "50.00"), _right(560, "950.00")],
                                 [(40, "Closing balance"), _right(560, "950.00")]]))
    assert [(line.date, line.amount) for line in s.lines] == [(dt.date(2026, 9, 3), D("-100.00")),
                                                              (dt.date(2026, 9, 15), D("50.00"))]
    assert not s.problems and not s.gaps


def test_statement_pages_scanned_out_of_order_are_read_in_printed_order():
    """Repro: a three-page scan fed in as pages 1, 3, 2. On 93fe8d4 the running balance broke twice and
    Cheque 102 (a 25.00 withdrawal) was booked as a deposit."""
    first = _TOP + [[(40, "Opening balance"), _right(560, "1,000.00")], _HEAD,
                    [(40, "Sep 03"), (100, "Cheque 101"), _right(400, "100.00"), _right(560, "900.00")],
                    [(400, "Page 1 of 3")]]
    second = [_HEAD, [(40, "Sep 10"), (100, "Deposit"), _right(480, "50.00"), _right(560, "950.00")], [(400, "Page 2 of 3")]]
    third = [_HEAD, [(40, "Sep 20"), (100, "Cheque 102"), _right(400, "25.00"), _right(560, "925.00")],
             [(40, "Closing balance"), _right(560, "925.00")], [(400, "Page 3 of 3")]]
    s = _statement(_page(first, 1), _page(third, 2), _page(second, 3))
    assert [(line.description, line.amount) for line in s.lines] == [
        ("Cheque 101", D("-100.00")), ("Deposit", D("50.00")), ("Cheque 102", D("-25.00"))]
    assert not s.gaps


# --------------------------------------------------------------------------- invoices


def test_the_invoice_number_is_taken_over_a_reference_number_printed_above_it():
    """Repro: 'Reference No.: PO-7781' above 'Invoice No.: 10234'. On 93fe8d4 the invoice was logged as PO-7781."""
    assert _invoice([(40, "Reference No.: PO-7781")]).number == "10234"


def test_an_invoice_headed_invoice_stays_an_invoice_whatever_its_header_mentions():
    """Repro: an invoice headed INVOICE whose header says 'As per Quote Q-2231', 'Past due amount: 0.00' or
    'Please note our updated banking information'. On 93fe8d4 each was 'not an invoice' and was not logged."""
    for line in ("As per Quote Q-2231", "Past due amount: 0.00", "Please note our updated banking information below"):
        doc = _invoice([(40, line)])
        assert (doc.kind, doc.total, doc.problems) == ("invoice", D("135.60"), []), line
    # A stamp that is a title of its own still says what the paper is.
    assert _invoice([(40, "PAST DUE")]).kind == "reminder"


def test_a_paid_invoice_reads_its_billed_total_not_the_balance_left():
    """Repro: 'Total 135.60', then 'Payment received (135.60)' and 'Balance due 0.00'. On 93fe8d4 the total was
    read as 0.00 and a correctly printed invoice failed its own check."""
    doc = _invoice(totals=[[(380, "Total"), _right(560, "135.60")], [(380, "Payment received"), _right(560, "(135.60)")],
                           [(380, "Balance due"), _right(560, "0.00")]])
    assert (doc.total, doc.problems) == (D("135.60"), [])


def test_an_ai_read_invoice_with_its_tax_labelled_tax_hst_counts_it_as_hst():
    """Repro: the AI reader returns the tax line as 'Tax (HST)'. On 93fe8d4 it was 'other' tax: recoverable HST 0.00."""
    from monthend.readers.ai import invoice_from_ai

    doc = invoice_from_ai({"document_type": "invoice", "vendor_name": "Northshore", "invoice_number": "10234",
                           "invoice_date": "2026-09-14", "bill_to": "Lakeshore",
                           "line_items": [{"description": "Gloves", "amount": "200.00"}], "subtotal": "200.00",
                           "taxes": [{"label": "Tax (HST)", "rate_percent": "13", "amount": "26.00"}], "total": "226.00"},
                          "invoice.jpg")
    assert (doc.recoverable_tax, doc.other_tax) == (D("26.00"), D("0.00"))


# --------------------------------------------------------------------------- Word and Excel files


def test_an_excel_invoice_with_a_row_of_headings_is_counted_as_one_bill(tmp_path):
    """Repro: an Excel invoice laid out as Office's invoice templates are: 'Invoice # | Date | Customer ID | Terms'
    with the values in the row under it. On 93fe8d4 it was taken for a list of invoices and not counted."""
    import openpyxl

    from monthend.readers import office

    book = openpyxl.Workbook()
    for row in [["Northshore Medical Supply Ltd."], ["INVOICE"], ["Invoice #", "Date", "Customer ID", "Terms"],
                ["10234", "2026-09-14", "LAK01", "Net 30"], ["Bill To", "Lakeshore Veterinary Clinic, 12 Harbour St"],
                ["Description", "Qty", "Unit price", "Amount"], ["Exam gloves", 10, 12, 120], ["Suture kit", 2, 40, 80],
                [None, None, "Total", 200]]:
        book.active.append(row)
    book.save(tmp_path / "invoice.xlsx")
    assert office.why_not_one_invoice(office.read(tmp_path / "invoice.xlsx")) == ""


def test_an_excel_invoice_total_worked_out_by_a_formula_is_read_as_printed(tmp_path):
    """Repro: a total cell holding =SUM(...), saved by Excel as 65.300000000000011 and shown as 65.3. On 93fe8d4 it
    read as '65.30000000000001', not an amount, so the subtotal and total were worked out instead of read."""
    import openpyxl

    from monthend.readers import office
    from monthend.readers.invoice_text import read_invoice

    book = openpyxl.Workbook()
    for row in [["Northshore Medical Supply Ltd."], ["INVOICE"], ["Invoice No.", "10234"], ["Invoice Date", "2026-09-14"],
                ["Bill To", "Lakeshore Veterinary Clinic, 12 Harbour St"], [], ["Description", "Qty", "Price", "Amount"],
                ["Exam gloves", 1, 45.1, 45.1], ["Suture kit", 1, 20.2, 20.2], ["Subtotal", None, None, 65.3],
                ["Total", None, None, 65.3]]:
        book.active.append(row)
    saved = tmp_path / "saved.xlsx"
    book.save(saved)
    as_excel = tmp_path / "invoice.xlsx"     # the cached results written to 17 digits, as Excel writes them
    with zipfile.ZipFile(saved) as source, zipfile.ZipFile(as_excel, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                for cell in (b"D10", b"D11"):
                    data = data.replace(b'r="' + cell + b'" t="n"><v>65.3</v>', b'r="' + cell + b'" t="n"><v>65.300000000000011</v>')
            target.writestr(item, data)
    layout = office.read(as_excel)
    assert "Total | 65.30" in layout.text.splitlines()
    doc = read_invoice(layout.pages, "invoice.xlsx", "text")
    assert (doc.subtotal, doc.total, doc.computed, doc.problems) == (D("65.30"), D("65.30"), [], [])


def test_a_page_break_in_a_word_file_starts_a_new_page(tmp_path):
    """Repro: two invoices in one Word file, a page break typed after the first. On 93fe8d4 they were one page."""
    from monthend.readers import office

    namespace = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = ('<w:p><w:r><w:t>INVOICE one</w:t></w:r><w:r><w:br w:type="page"/></w:r></w:p>'
            '<w:p><w:r><w:t>INVOICE two</w:t></w:r></w:p>')
    path = tmp_path / "two.docx"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("[Content_Types].xml",
                        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                        'officedocument.wordprocessingml.document.main+xml"/></Types>')
        bundle.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {namespace}><w:body>{body}</w:body></w:document>')
    assert [page.text().strip() for page in office.read(path).pages] == ["INVOICE one", "INVOICE two"]


def test_a_ledger_export_with_its_dates_left_as_numbers_is_read(tmp_path):
    """Repro: a ledger export whose Date cells are in General format, so they hold Excel's day counts (46268).
    On 93fe8d4 every row was skipped and the month stopped: 'the ledger table has a header row but no entries'."""
    import openpyxl

    from monthend.readers.ledger import read_ledger

    book = openpyxl.Workbook()
    for row in [["Lakeshore Veterinary Clinic"], ["Activity for September 1 to September 30, 2026"],
                ["Date", "Entry", "Account", "Debit", "Credit"], [46268, "JE-1", "6100", 10.0, None],
                [46268, "JE-1", "1000", None, 10.0]]:
        book.active.append(row)
    book.save(tmp_path / "gl.xlsx")
    ledger = read_ledger(tmp_path / "gl.xlsx")
    assert [line.date for line in ledger.lines] == [dt.date(2026, 9, 3)] * 2 and not ledger.problems


# --------------------------------------------------------------------------- the AI service's answers


def _ask_once(answer_text: str, stop_reason: str):
    """One AI call through the real client, answered by a stand-in for the service (no network)."""
    import anthropic
    import httpx2

    from monthend.readers.ai import AIReader, _Invoice
    from monthend.settings import get_settings

    body = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": answer_text}], "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 5000, "output_tokens": 300}}
    reader = AIReader(get_settings(use_ai=True, ai_enabled=True))
    reader.enabled = True
    reader._client = anthropic.Anthropic(api_key="test", max_retries=0, http_client=httpx2.Client(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=body))))
    return reader._ask([{"type": "text", "text": "x"}], _Invoice, "invoice.pdf"), reader


def test_an_ai_refusal_is_reported_as_declined_and_its_cost_counted():
    """Repro: the service declines and answers in words. On 93fe8d4 the failure read 'the AI answer could not be
    used (ValidationError)' and the billed call was not counted (0 calls, cost 0.00)."""
    answer, reader = _ask_once("I can't help with transcribing this document.", "refusal")
    assert answer is None
    assert reader.failures == ["invoice.pdf: the AI service declined to read this document."]
    assert (reader.calls, reader.input_tokens, reader.output_tokens) == (1, 5000, 300)


def test_an_ai_answer_cut_off_short_is_reported_and_its_cost_counted():
    answer, reader = _ask_once('{"document_type": "invoice", "vendor_name": "Acme', "max_tokens")
    assert answer is None and "cut off" in reader.failures[0]
    assert (reader.calls, reader.input_tokens, reader.output_tokens) == (1, 5000, 300)

