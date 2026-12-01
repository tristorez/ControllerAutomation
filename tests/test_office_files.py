"""Invoices sent as Word or Excel files, from a controller's side: what a vendor really sends.

A vendor with no accounting system types its invoice in Word or Excel and emails the file
itself, not a PDF. The tool reads it like a typed PDF: the same reader, the same checks, the
same figures. What it cannot read it says, with what to do.
"""

from __future__ import annotations

import datetime as dt
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from office_samples import Sample, excel_invoice, paragraph, picture_run, png, word_document, word_invoice

from monthend.cache import ReadingCache
from monthend.intake import take_inventory
from monthend.outputs import previews
from monthend.readers import ocr, office
from monthend.readers.invoice_text import read_invoice
from monthend.readers.ladder import _typed_text
from monthend.readers.words import pdf_pages

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER_INVOICES = REPO / "September_2026_Lakeshore" / "invoices"


def read(path: Path, home: str = "CAD"):
    return read_invoice(office.read(path).pages, path.name, "text", home=home)


def inventory_of(folder: Path, tmp_path: Path, use_ocr: bool = True):
    found = take_inventory(folder, ReadingCache(tmp_path / "cache"), use_ocr=use_ocr)
    return {item.name.rsplit("/", 1)[-1]: item for item in found.items}


def figures(doc) -> dict:
    return dict(vendor=doc.vendor, number=doc.number, date=doc.date, due=doc.due_date, tax_number=doc.vendor_tax_number,
                lines=[(line.description, line.quantity, line.unit_price, line.amount) for line in doc.lines],
                subtotal=doc.subtotal, tax=doc.tax_total, total=doc.total, currency=doc.currency, problems=doc.problems)


EXPECTED = dict(vendor="Clearwater Diagnostics Lab", number="CDL-06138", date=dt.date(2026, 9, 23), due=dt.date(2026, 10, 23),
                tax_number="78270 8138 RT0001",
                lines=[("Fecal flotation", Decimal("12"), Decimal("26.75"), Decimal("321.00")),
                       ("Chemistry panel 17", Decimal("10"), Decimal("54.00"), Decimal("540.00")),
                       ("Heartworm antigen", Decimal("14"), Decimal("38.00"), Decimal("532.00")),
                       ("Urinalysis, complete", Decimal("7"), Decimal("31.25"), Decimal("218.75"))],
                subtotal=Decimal("1611.75"), tax=Decimal("209.53"), total=Decimal("1821.28"), currency="CAD", problems=[])


# --------------------------------------------------------------------------- Word


def test_an_invoice_typed_in_word_reads_like_the_same_invoice_as_a_pdf(tmp_path):
    assert figures(read(word_invoice(tmp_path / "CDL-06138.docx"))) == EXPECTED


def test_a_word_invoice_is_found_among_the_months_files_and_read_as_typed(tmp_path):
    folder = tmp_path / "October"
    folder.mkdir()
    word_invoice(folder / "Invoice from Clearwater.docx")
    item = inventory_of(folder, tmp_path)["Invoice from Clearwater.docx"]
    assert (item.kind, item.read_by) == ("invoice", "text")
    assert figures(read_invoice(item.pages, item.name, item.read_by)) == EXPECTED


def test_what_word_keeps_but_does_not_print_is_left_out(tmp_path):
    """A letterhead in the page header, a text box with a stamp's words, a deleted line kept as a tracked change,
    hidden text and a page-number field: the page as printed, and nothing else."""
    path = word_invoice(tmp_path / "busy.docx", letterhead_in_header=True, with_text_box=True, tracked_change=True,
                        hidden_note=True)
    layout = office.read(path)
    text = "\n".join(page.text() for page in layout.pages)
    assert "Freight" not in text and "999.99" not in text and "margin" not in text      # deleted, hidden
    assert "PAGE" not in text and "Page 1" in text                                          # a field's result, not its code
    assert text.count("PAID BY CHEQUE") == 1                                                # the text box, once
    assert text.splitlines()[0].startswith("Clearwater Diagnostics Lab")                    # the letterhead on top
    assert figures(read(path)) == EXPECTED


def test_totals_set_out_in_a_table_read_the_same_as_on_tab_stops(tmp_path):
    assert figures(read(word_invoice(tmp_path / "table.docx", totals_on_tabs=False))) == EXPECTED


def test_a_long_description_stays_on_its_own_row(tmp_path):
    """Word would wrap a long description in its cell; the reader needs the line's amounts on the line's row."""
    sample = Sample(lines=[("Nightly cleaning, 5 nights a week, September 2026, including all common areas", 1,
                            "920.00", "920.00")], subtotal="920.00", taxes=[("HST 13%", "119.60")], total="1039.60")
    doc = read(word_invoice(tmp_path / "long.docx", sample))
    assert [line.amount for line in doc.lines] == [Decimal("920.00")]
    assert doc.total == Decimal("1039.60") and doc.problems == []


def test_every_typed_september_invoice_as_a_word_file_and_as_a_spreadsheet_reads_as_its_pdf(tmp_path):
    """September's typed invoices, each written out as Word and as Excel: the same figures as from the PDF."""
    if not SEPTEMBER_INVOICES.exists():
        pytest.skip("September files are not in this checkout")
    tried = 0
    for pdf in sorted(SEPTEMBER_INVOICES.glob("*.pdf")):
        pages = pdf_pages(pdf)
        if sum(len(page.words) for page in pages) < 20:
            continue                                   # a scan
        doc = read_invoice(pages, pdf.name, "text")
        if doc.kind != "invoice" or doc.problems:
            continue
        sample = Sample(vendor=doc.vendor, number=doc.number, date=doc.date, due=doc.due_date or doc.date,
                        bill_to=[part.strip() for part in doc.bill_to.split(",")],
                        lines=[(line.description, "" if line.quantity is None else line.quantity,
                                "" if line.unit_price is None else str(line.unit_price), str(line.amount)) for line in doc.lines],
                        subtotal=str(doc.subtotal if doc.subtotal is not None else doc.total - doc.tax_total),
                        taxes=[(tax.label, str(tax.amount)) for tax in doc.taxes], total=str(doc.total),
                        tax_number=doc.vendor_tax_number or "78270 8138 RT0001")
        for made in (word_invoice(tmp_path / f"{pdf.stem}.docx", sample), excel_invoice(tmp_path / f"{pdf.stem}.xlsx", sample)):
            got = read(made)
            assert (got.vendor, got.number, got.date, [line.amount for line in got.lines], got.tax_total, got.total,
                    got.problems) == (doc.vendor, doc.number, doc.date, [line.amount for line in doc.lines], doc.tax_total,
                                      doc.total, []), made.name
            tried += 1
    assert tried >= 40


def test_a_scan_pasted_into_a_word_file_is_read_by_ocr(tmp_path):
    if ocr.default_engine() is None:
        pytest.skip("no local OCR on this computer")
    scan = ocr.render_pdf(SEPTEMBER_INVOICES / "Invoice_CDL-06128.pdf", scale=2.0)[0]
    import io

    buffer = io.BytesIO()
    scan.save(buffer, format="PNG")
    folder = tmp_path / "October"
    folder.mkdir()
    word_document(folder / "scan in word.docx", paragraph("") + f"<w:p>{picture_run('rIdscan.png')}</w:p>",
                  media={"scan.png": buffer.getvalue()})
    item = inventory_of(folder, tmp_path)["scan in word.docx"]
    assert item.kind == "invoice" and item.read_by.startswith("ocr:")
    doc = read_invoice(item.pages, item.name, item.read_by)
    assert doc.number == "CDL-06128" and doc.total is not None


def test_a_scan_pasted_into_a_word_file_with_ocr_off_says_why_it_was_not_read(tmp_path):
    folder = tmp_path / "October" / "invoices"
    folder.mkdir(parents=True)
    word_document(folder / "scan in word.docx", f"<w:p>{picture_run('rIdscan.png')}</w:p>",
                  media={"scan.png": png(1200, 1600, "INVOICE")})
    item = inventory_of(folder.parent, tmp_path, use_ocr=False)["scan in word.docx"]
    assert item.read_by == "" and "pasted into this file" in item.note and "switched off" in item.note
    # Not from its folder: what it is must come from its own words, so it says how to have it read.
    assert item.kind == "other" and "as a PDF" in item.note


def test_a_logo_does_not_make_a_typed_invoice_a_picture(tmp_path):
    path = word_invoice(tmp_path / "logo.docx")
    with zipfile.ZipFile(path, "a") as bundle:
        bundle.writestr("word/media/logo.png", png(400, 120))
    assert not office.is_pictures(office.read(path))


# --------------------------------------------------------------------------- Excel


def test_an_invoice_made_in_excel_reads_like_the_same_invoice_as_a_pdf(tmp_path):
    assert figures(read(excel_invoice(tmp_path / "CDL-06138.xlsx"))) == EXPECTED


def test_an_excel_invoice_is_found_among_the_months_files_and_a_hidden_sheet_is_not_read(tmp_path):
    folder = tmp_path / "October"
    folder.mkdir()
    excel_invoice(folder / "CDL-06138.xlsx", extra_hidden_sheet=True)
    item = inventory_of(folder, tmp_path)["CDL-06138.xlsx"]
    assert (item.kind, item.read_by) == ("invoice", "text")
    assert "99,999.99" not in item.text and "99999.99" not in item.text


def test_a_spreadsheet_whose_formulas_were_never_worked_out_says_so(tmp_path):
    """openpyxl, like many programs, saves formulas without their results: Excel would show them, the file does not."""
    folder = tmp_path / "October"
    folder.mkdir()
    excel_invoice(folder / "made by a program.xlsx", formulas=True)
    item = inventory_of(folder, tmp_path)["made by a program.xlsx"]
    assert item.kind == "invoice"
    assert "never worked out" in item.note and "save it" in item.note


@pytest.mark.parametrize("number_format, currency", [
    ('"$"#,##0.00', "CAD"), ("[$$-409]#,##0.00", "USD"), ("[$€-407]#,##0.00", "EUR"), ("[$USD] #,##0.00", "USD"),
    ("£#,##0.00", "GBP"), ('_("$"* #,##0.00_);_("$"* \\(#,##0.00\\);_("$"* "-"??_);_(@_)', "CAD"),
])
def test_an_excel_invoice_takes_its_currency_from_its_cells_format(tmp_path, number_format, currency):
    doc = read(excel_invoice(tmp_path / "priced.xlsx", number_format=number_format))
    assert doc.currency == currency and doc.total == Decimal("1821.28") and doc.problems == []


@pytest.mark.parametrize("value, number_format, shown", [
    (1248.5, "#,##0.00", "1,248.50"), (-1248.5, "#,##0.00;(#,##0.00)", "(1,248.50)"), (-1248.5, "#,##0.00", "-1,248.50"),
    (1248.5, "[$$-1009]#,##0.00", "CA$1,248.50"), (1248.5, "#,##0.00 [$€-1]", "1,248.50 €"), (0.13, "0%", "13%"),
    (26.7, "General", "26.70"), (0.1212, "General", "0.1212"), (12, "General", "12"), (12.0, "0", "12"),
    (dt.datetime(2026, 9, 15), "mmm d, yyyy", "2026-09-15"),
])
def test_a_cell_is_written_as_excel_shows_it(value, number_format, shown):
    assert office._shown(value, number_format) == shown


def test_a_bank_statement_made_in_excel_is_not_used_as_one(tmp_path):
    import openpyxl

    folder = tmp_path / "October"
    folder.mkdir()
    book = openpyxl.Workbook()
    rows = [["Kestrel Bank", "", "", ""], ["Account statement", "", "", ""], ["Account number", "100-4471-882", "", ""],
            ["Statement period", "October 1 to October 31, 2026", "", ""], ["Opening balance", "", "", 61842.17],
            ["Date", "Description", "Withdrawals", "Deposits"], ["2026-10-02", "PAYROLL", 1200.00, None],
            ["Closing balance", "", "", 60642.17]]
    for row in rows:
        book.active.append(row)
    book.save(folder / "statement.xlsx")
    item = inventory_of(folder, tmp_path)["statement.xlsx"]
    assert item.kind == "other" and "bank statement" in item.note and "bank's own PDF" in item.note


# --------------------------------------------------------------------------- what is not read, and why


@pytest.mark.parametrize("name, better", [("old.doc", ".docx"), ("letter.rtf", ".docx"), ("invoice.odt", ".docx"),
                                          ("invoice.pages", ".docx"), ("invoice.xls", ".xlsx"), ("prices.numbers", ".xlsx")])
def test_a_format_the_tool_does_not_read_asks_for_one_it_does(tmp_path, name, better):
    folder = tmp_path / "October"
    folder.mkdir()
    (folder / name).write_bytes(b"\xd0\xcf\x11\xe0 an old file")
    item = inventory_of(folder, tmp_path)[name]
    assert item.kind == "other" and f"save it as {better}" in item.note and "PDF" in item.note


def test_a_file_named_docx_that_is_not_one_is_listed_with_the_reason(tmp_path):
    folder = tmp_path / "October"
    folder.mkdir()
    (folder / "invoice.docx").write_bytes(b"%PDF-1.4 actually a pdf")
    item = inventory_of(folder, tmp_path)["invoice.docx"]
    assert item.kind == "other" and "not a Word file inside" in item.note


def test_a_word_file_with_unsafe_xml_or_an_enormous_part_is_not_opened(tmp_path, monkeypatch):
    path = tmp_path / "entities.docx"
    word_document(path, paragraph("Invoice"))
    with zipfile.ZipFile(path) as bundle:
        parts = {name: bundle.read(name) for name in bundle.namelist()}
    parts["word/document.xml"] = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>' + parts["word/document.xml"].split(b"?>", 1)[1]
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in parts.items():
            bundle.writestr(name, data)
    with pytest.raises(office.NotReadable):
        office.read(path)
    monkeypatch.setattr(office, "MOST_BYTES", 1000)
    with pytest.raises(office.NotReadable, match="far more"):
        office.read(word_invoice(tmp_path / "big.docx"))


# --------------------------------------------------------------------------- the AI reader and the screen


def test_the_ai_reader_is_given_a_typed_word_files_words_with_its_cells_apart(tmp_path):
    folder = tmp_path / "October"
    folder.mkdir()
    word_invoice(folder / "odd layout.docx")
    item = inventory_of(folder, tmp_path)["odd layout.docx"]
    text = _typed_text(item)
    assert "Fecal flotation | 12 | $26.75 | $321.00" in text


def test_a_word_or_excel_invoice_can_be_shown_beside_its_figures(tmp_path):
    for path in (word_invoice(tmp_path / "w.docx"), excel_invoice(tmp_path / "x.xlsx")):
        assert previews.can_preview(path) and previews.page_count(path) == 1
        image = previews.page_image(path, 1)
        assert image is not None and image.width > 600


def test_word_files_are_counted_as_such_when_the_files_are_chosen():
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui_office", REPO / "app" / "ui.py")
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    assert ui.file_mix(["GL.xlsx", "a.pdf", "Invoice 12.docx", "IMG_1.jpg"]) == "4 files: 1 spreadsheet, 1 PDF, 1 Word file, 1 photo"


def test_a_september_pdf_copied_into_a_word_files_place_changes_nothing_for_september(tmp_path):
    """Adding Word and Excel reading leaves a month of PDFs, scans and spreadsheets as it was."""
    if not SEPTEMBER_INVOICES.exists():
        pytest.skip("September files are not in this checkout")
    folder = tmp_path / "September"
    shutil.copytree(SEPTEMBER_INVOICES.parent, folder)
    kinds = {name: item.kind for name, item in inventory_of(folder, tmp_path, use_ocr=False).items()}
    assert kinds["GL_Export_Sep2026.xlsx"] == "ledger" and kinds["Tracking_Workbook_Lakeshore.xlsx"] == "workbook"


# --------------------------------------------------------------------------- working papers are not bills

# What a controller keeps in a month's folder as spreadsheets: none of them is a bill.
AGED = [["Harbourline Veterinary, Lakeshore Clinic"], ["Aged payables at October 31, 2026"], [],
        ["Vendor", "Invoice number", "Invoice date", "Due date", "Amount"],
        ["Atlas Animal Health Distribution", "AAH-05002", "2026-10-03", "2026-11-02", 2706.52],
        ["Northline Pharma Wholesale", "NPW-07650", "2026-10-06", "2026-11-05", 1695.00],
        ["Fresh Linen Service", "FLS-03574", "2026-10-07", "2026-11-06", 61.02],
        [None, None, None, "Total", 4462.54]]
PRICES = [["Atlas Animal Health Distribution"], ["Price list effective October 1, 2026"], [],
          ["Item", "Description", "Unit price"], ["GL-100", "Nitrile gloves, box of 100", 17.90],
          ["GZ-200", "Gauze 4x4, sleeve", 4.50], ["SY-050", "Syringes 3 ml, box of 50", 22.00]]
PAYROLL = [["Lakeshore Clinic payroll register"], ["Pay period Oct 16 to Oct 31, 2026"], [],
           ["Employee", "Gross", "CPP", "EI", "Income tax", "Net pay"],
           ["Dr. A. Patel", 5200.00, 280.10, 86.32, 1210.00, 3623.58], ["M. Okafor", 2100.00, 112.30, 34.86, 310.00, 1642.84],
           [None, "Total", None, None, None, 5266.42]]
ORDER = [["Purchase order PO-2291"], ["To: Vetronix Equipment Canada"], ["Bill to: Harbourline Veterinary Group Inc."], [],
         ["Description", "Qty", "Unit price", "Amount"], ["Ultrasound probe cover", 2, 180.00, 360.00],
         [None, None, "Subtotal", 360.00], [None, None, "HST 13%", 46.80], [None, None, "Total", 406.80]]
PLAN = [["Lakeshore Clinic cost plan 2027"], [], ["Category", "Jan", "Feb", "Mar", "Total"],
        ["5010 Medical supplies", 17000, 17000, 17500, 51500], ["6210 Utilities", 1800, 1800, 1700, 5300]]
REAL = [["Vetronix Equipment Canada"], ["INVOICE"], ["Invoice number: VX-40131"], ["Invoice date: October 12, 2026"],
        ["Bill to: Harbourline Veterinary Group Inc., Lakeshore Clinic"], [],
        ["Description", "Qty", "Unit price", "Amount"], ["Ultrasound probe cover", 2, 180.00, 360.00],
        [None, None, "Subtotal", 360.00], [None, None, "HST 13%", 46.80], [None, None, "Total due", 406.80]]
PAPERS = {"Aged payables Oct.xlsx": AGED, "Atlas price list.xlsx": PRICES, "Payroll register Oct 31.xlsx": PAYROLL,
          "PO-2291.xlsx": ORDER, "Cost plan 2027.xlsx": PLAN}


def _sheet(path: Path, rows) -> Path:
    import openpyxl

    path.parent.mkdir(parents=True, exist_ok=True)
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)
    return path


def _word(path: Path, rows) -> Path:
    """The same rows as paragraphs of a Word file, cells apart on tab stops, amounts typed with their cents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(paragraph("\t".join("" if cell is None else f"{cell:,.2f}" if isinstance(cell, float) else str(cell)
                                       for cell in row)) for row in rows)
    return word_document(path, body)


@pytest.mark.parametrize("where", ["", "bills/", "invoices/"])
def test_working_papers_in_word_or_excel_are_not_taken_for_bills_wherever_they_are(tmp_path, where):
    month = tmp_path / "October"
    for name, rows in PAPERS.items():
        _sheet(month / where / name, rows)
        _word(month / where / name.replace(".xlsx", ".docx"), rows)
    _sheet(month / where / "Invoice VX-40131.xlsx", REAL)
    _word(month / where / "Invoice VX-40131.docx", REAL)
    items = inventory_of(month, tmp_path, use_ocr=False)
    for name in PAPERS:
        for paper in (name, name.replace(".xlsx", ".docx")):
            assert items[paper].kind == "other" and items[paper].pages == [], paper
            assert "not counted" in items[paper].note, (paper, items[paper].note)
    assert "lists several invoices" in items["Aged payables Oct.xlsx"].note
    assert "as a PDF into the month's invoices folder" in items["Payroll register Oct 31.xlsx"].note
    for real in ("Invoice VX-40131.xlsx", "Invoice VX-40131.docx"):
        assert items[real].kind == "invoice", items[real].note
        doc = read_invoice(items[real].pages, real, items[real].read_by)
        assert (doc.number, doc.total, doc.problems) == ("VX-40131", Decimal("406.80"), []), real


def test_a_working_paper_is_never_offered_to_the_ai_reader(tmp_path, monkeypatch):
    """A payroll register or an aged listing must never leave the computer as an invoice to be read."""
    import dataclasses

    from monthend.readers.ai import AIReader
    from monthend.readers.ladder import read_documents
    from monthend.settings import get_settings

    asked: list[str] = []

    def read_invoice_by_ai(self, path, name, sha="", turns=None, text=""):
        asked.append(name)
        return None

    monkeypatch.setattr(AIReader, "read_invoice", read_invoice_by_ai)
    settings = dataclasses.replace(get_settings(workspace=tmp_path / "memory", use_ai=False), use_ai=True)
    month = tmp_path / "October"
    for name, rows in PAPERS.items():
        _sheet(month / "bills" / name, rows)
        _word(month / "invoices" / name.replace(".xlsx", ".docx"), rows)
        _sheet(month / f"top {name}", rows)
    # A real invoice whose figures do not add up, so the AI reader is asked for it: the path is live.
    _sheet(month / "bills" / "Invoice VX-40132.xlsx", [["INVOICE"], ["Invoice number: VX-40132"], [],
                                                        ["Description", "Qty", "Unit price", "Amount"],
                                                        ["Ultrasound probe cover", 2, 180.00, 360.00],
                                                        [None, None, "Subtotal", 350.00], [None, None, "Total due", 395.50]])
    inventory = take_inventory(month, ReadingCache(tmp_path / "cache"), use_ocr=False)
    read_documents(inventory, settings, ReadingCache(tmp_path / "cache"))
    assert asked == ["bills/Invoice VX-40132.xlsx"]


def test_working_papers_added_to_a_month_change_nothing_on_the_report(rehearsal, figures, tmp_path):
    """October with an aged payables list at the top and a payroll register among the bills: the same figures."""
    from monthend.engine import run_month

    folder, _ = figures
    month = tmp_path / "October with papers"
    shutil.copytree(folder, month)
    _sheet(month / "Aged payables Oct.xlsx", AGED)
    _sheet(month / "bills" / "Payroll register Oct 31.xlsx", PAYROLL)
    before = rehearsal.october
    after = run_month(month, rehearsal.settings, remember=False)
    assert after.report.report_spend == before.report.report_spend
    assert len(after.payables.records) == len(before.payables.records)
    assert after.payables.documents_closing == before.payables.documents_closing
    assert not [r for r in after.payables.records if r.doc_file and ("Aged" in r.doc_file or "Payroll" in r.doc_file)]


def test_an_expense_claim_made_in_excel_is_read_as_one(tmp_path):
    month = tmp_path / "October"
    _sheet(month / "claim.xlsx", [["Harbourline Veterinary Group Inc.: employee expense claim"],
                                  ["Employee: Dr. Amrita Patel, DVM"], [], ["Date", "Description", "Amount"],
                                  ["2026-10-15", "Parking, CE seminar", 24.00], ["2026-10-16", "Office supplies", 45.00],
                                  [None, "Total claimed", 69.00]])
    item = inventory_of(month, tmp_path, use_ocr=False)["claim.xlsx"]
    assert item.kind == "invoice"
    doc = read_invoice(item.pages, item.name, item.read_by)
    assert doc.kind == "expense_claim" and doc.total == Decimal("69.00")
