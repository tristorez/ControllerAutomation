"""A page missing from a document is pointed out as soon as the files are chosen, with what to ask for.

It holds nothing up. The rule (readers/statement.py): the pages a document says it has, from
its pages' own numbering ("Page 2 of 4" printed as a piece of text of its own), less the pages
it holds. On every statement it agrees with the run's reading of that statement.
"""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

import pytest

from monthend.readers.statement import looks_like_statement, missing_pages, read_statement
from monthend.readers.words import pdf_pages

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"
OPERATING = SEPTEMBER / "bank_statements" / "Kestrel_Operating_100-4471-882_Sep2026.pdf"
PAYROLL = SEPTEMBER / "bank_statements" / "Kestrel_Payroll_100-4471-890_Sep2026_scanned.pdf"


def _ui():
    spec = importlib.util.spec_from_file_location("monthend_ui_pages", REPO / "app" / "ui.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _typed_pdf(path: Path, pages: list[str], heading: str = "", body: tuple[str, ...] = ()) -> Path:
    """A typed PDF: per page a line at the foot (the given text), or, with ``heading``, a heading line with the
    given text set at its right-hand end, as an invoice prints its page number."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    drawing = canvas.Canvas(str(path), pagesize=letter)
    for text in pages:
        lines = body or ("QF Plumbing and Heating Ltd. Invoice INV-2207 for work at the Lakeshore Clinic",
                         "Labour, parts and the call-out charge, as agreed on the phone with the clinic")
        for row, line in enumerate(lines):
            drawing.drawString(72, 700 - 20 * row, line)
        if heading:
            drawing.drawString(72, 750, heading)
            drawing.drawRightString(540, 750, text)
        elif text:
            drawing.drawString(72, 60, text)
        drawing.showPage()
    drawing.save()
    return path


def test_the_page_rule_agrees_with_the_runs_on_every_statement(figures):
    october, _ = figures
    compared = 0
    for path in [*SEPTEMBER.rglob("*.pdf"), *october.rglob("*.pdf")]:
        try:
            pages = pdf_pages(path)
        except Exception:
            continue                       # a damaged file, on purpose: the run reports it
        text = "\n".join(page.text() for page in pages)
        if pages and all(page.words for page in pages) and looks_like_statement(text):
            assert missing_pages(pages) == read_statement(pages, path.name, "text").missing_pages, path.name
            compared += 1
    assert compared >= 3
    assert missing_pages(pdf_pages(OPERATING)) == [3]


def test_a_letter_that_mentions_a_page_of_another_document_is_not_missing_pages(tmp_path):
    ui = _ui()
    email = _typed_pdf(tmp_path / "Email_from_Dana_Dec2.pdf", [""], body=(
        "From: Dana Whitfield", "Subject: RE: September statement",
        "Hi, you are right that page 3 of 4 was left out of the operating statement.",
        "Page 3 of 4 is missing, so I have asked Kestrel for the full copy.", "Dana"))
    assert missing_pages(pdf_pages(email)) == []
    assert ui._pdf_pages_summary(email.read_bytes()) is None


def test_a_page_number_at_the_end_of_a_heading_line_counts(tmp_path):
    ui = _ui()
    invoice = _typed_pdf(tmp_path / "Invoice_AAH-05031.pdf", ["Page 1 of 3", "Page 3 of 3"],
                         heading="Atlas Animal Health Distribution")
    assert ui._pdf_pages_summary(invoice.read_bytes()) == ([2], 3, "")


def test_septembers_operating_statement_is_flagged_and_the_scanned_payroll_one_is_not():
    ui = _ui()
    assert ui._pdf_pages_summary(OPERATING.read_bytes()) == ([3], 4, "100-4471-882")
    assert ui._pdf_pages_summary(PAYROLL.read_bytes()) is None       # a scan: the run reads it and judges it


def test_any_document_that_prints_its_page_count_is_judged(tmp_path):
    ui = _ui()
    first_middle_last = [("Page 1 of 4", "Page 2 of 4", "Page 4 of 4"), ("Page 2 of 3", "Page 3 of 3"),
                         ("Page 1 of 3", "Page 2 of 3")]
    for number, printed in enumerate(first_middle_last):
        data = _typed_pdf(tmp_path / f"invoice{number}.pdf", list(printed)).read_bytes()
        assert ui._pdf_pages_summary(data) == ([[3], [1], [3]][number], [4, 3, 3][number], "")
    whole = _typed_pdf(tmp_path / "whole.pdf", ["Page 1 of 2", "Page 2 of 2"]).read_bytes()
    assert ui._pdf_pages_summary(whole) == ([], 2, "")
    unnumbered = _typed_pdf(tmp_path / "plain.pdf", ["Thank you for your business", "Terms: 30 days"]).read_bytes()
    assert ui._pdf_pages_summary(unnumbered) is None                  # nothing printed to judge by


def test_a_statement_with_a_whole_copy_among_the_files_is_not_asked_for():
    ui = _ui()
    torn = ("bank/Operating_Sep.pdf", [3], 4, "100-4471-882")
    whole = ("bank/Operating_Sep_full.pdf", [], 4, "100-4471-882")
    worse = ("bank/Operating_Sep_copy.pdf", [2, 3], 4, "100-4471-882")
    invoice = ("bills/INV-2207.pdf", [2], 3, "")
    assert ui.pages_to_ask_for([torn, whole, invoice]) == [invoice]
    assert ui.pages_to_ask_for([worse, torn, invoice]) == [torn, invoice]     # the run uses the most complete copy
    assert ui.pages_phrase([3]) == "page 3" and ui.pages_phrase([2, 3, 5]) == "pages 2, 3 and 5"


@pytest.fixture()
def empty_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))


def test_the_add_files_page_asks_for_the_missing_page_and_still_lets_the_month_be_processed(empty_workspace):
    from streamlit.testing.v1 import AppTest

    from test_app import UI, _shown

    at = AppTest.from_file(str(UI), default_timeout=60).run()
    at.button(key="how-path").click().run()
    at.text_input(key="folder-path").input(str(SEPTEMBER)).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    shown = _shown(at)
    assert "A page is missing." in shown
    assert "Kestrel_Operating_100-4471-882_Sep2026.pdf** is missing page 3 of 4. Ask the bank for the full statement." in shown
    assert "Kestrel_Payroll" not in shown
    assert at.button(key="run-month").label == "Process September 2026"
    assert not at.button(key="run-month").proto.disabled


def test_a_zip_of_the_month_gets_the_same_notice(empty_workspace, tmp_path):
    from streamlit.testing.v1 import AppTest

    from test_app import UI, _shown

    zipped = tmp_path / "September.zip"
    with zipfile.ZipFile(zipped, "w") as bundle:
        bundle.write(SEPTEMBER / "GL_Export_Sep2026.xlsx", "September/GL_Export_Sep2026.xlsx")
        bundle.write(OPERATING, "September/bank_statements/" + OPERATING.name)
    at = AppTest.from_file(str(UI), default_timeout=60).run()
    at.button(key="how-path").click().run()
    at.text_input(key="folder-path").input(str(zipped)).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert OPERATING.name + "** is missing page 3 of 4." in _shown(at)
