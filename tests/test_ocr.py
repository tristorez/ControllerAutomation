"""Scans and photos as they arrive in a real month, not only as September's arrived.

A page fed into the scanner sideways or upside down, a scanner's "searchable PDF" with its
own OCR hidden behind the scan, a multi-page TIFF, a picture with a transparent background,
and a minus sign printed as the true minus. Each was read wrongly, or not at all, before.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from monthend.cache import ReadingCache, file_hash
from monthend.intake import read_words
from monthend.money import is_printed_amount, parse_money
from monthend.names import same_vendor
from monthend.readers import ai, ocr
from monthend.readers.invoice_text import read_invoice
from monthend.readers.words import Page, Word, fit_to_page

D = Decimal
INVOICES = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore" / "invoices"
needs_ocr = pytest.mark.skipif(ocr.default_engine() is None, reason="no local OCR engine is installed")


def _read(path: Path, tmp_path: Path):
    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    return how, pages, problem, read_invoice(pages, path.name, how) if pages else None


# --------------------------------------------------------------------------- the right way up


@needs_ocr
@pytest.mark.parametrize("turn", [90, 180])
def test_a_page_scanned_sideways_or_upside_down_is_read_the_right_way_up(tmp_path, turn):
    """Fresh Linen's invoice, scanned a quarter or a half turn round. It used to read as nonsense."""
    picture = ocr.page_images(INVOICES / "scan0013.pdf")[0].rotate(turn, expand=True)
    path = tmp_path / "turned.png"
    picture.save(path)

    how, pages, problem, invoice = _read(path, tmp_path)
    assert how.startswith("ocr:") and problem == ""
    assert (pages[0].turned + turn) % 360 == 0
    assert (invoice.number, str(invoice.date), invoice.total, invoice.problems) == ("FLS-03561", "2026-09-16", D("122.04"), [])
    # The AI reader is shown the page the same way round as OCR read it.
    shown = ocr.page_images(path, [page.turned for page in pages])[0]
    assert shown.size == (pages[0].width, pages[0].height)


@needs_ocr
def test_an_upright_page_is_read_once(monkeypatch):
    calls = []
    original = ocr._engine_words
    monkeypatch.setattr(ocr, "_engine_words", lambda image, engine: calls.append(1) or original(image, engine))
    words, turned, _ = ocr.read_upright(ocr.page_images(INVOICES / "scan0017.pdf")[0], ocr.default_engine())
    assert turned == 0 and len(calls) == 1 and words


def test_a_blank_page_is_not_turned_round(monkeypatch):
    from PIL import Image

    calls = []
    monkeypatch.setattr(ocr, "_engine_words", lambda image, engine: calls.append(1) or [])
    assert ocr.read_upright(Image.new("RGB", (800, 1000), "white"), "rapidocr")[:2] == ([], 0)
    assert len(calls) == 1


@pytest.mark.parametrize("tilt", [-5.0, -2.0, 3.0, 7.0])
def test_how_far_a_photographed_page_slopes_is_measured(tilt):
    """Tesseract misreads a page that slopes a few degrees, as phone photos do. The slope is measured, and levelled first.

    September's photo slopes about 2.6 degrees as taken (its top rule falls 44 dots in 957), so
    each tilt is measured on top of that.
    """
    photo = ocr.open_image(INVOICES / "IMG_4081.jpg")
    own = ocr._tilt_degrees(photo)
    assert 2.2 <= own <= 3.0                     # the turn that levels it, anticlockwise
    assert abs(ocr._tilt_degrees(photo.rotate(tilt, fillcolor=(235, 235, 230))) - (own - tilt)) <= 0.3


def test_a_page_read_a_quarter_turn_round_is_fitted_to_the_page_across():
    """A sideways scanned page inside a typed PDF: the picture, read upright, is as wide as the page is tall."""
    read = Page(number=2, width=2376, height=1836, turned=90,
                words=[Word(text="410.00", x0=2000, x1=2300, top=1700, bottom=1800)])
    fitted = fit_to_page(read, 612, 792)
    assert (fitted.width, fitted.height, fitted.turned) == (792, 612, 90)
    assert fitted.words[0].x1 <= 792 and fitted.words[0].bottom <= 612


# --------------------------------------------------------------------------- a scanner's own hidden OCR


def _searchable_scan(folder: Path, hidden_number: str, invisible: bool = True) -> Path:
    """A scan as an office scanner saves a "searchable PDF": the picture, and its own OCR laid over it unseen.

    Its OCR misread the invoice number, as a scanner's quick OCR can.
    """
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    picture = folder / "scan.png"
    ocr.page_images(INVOICES / "scan0017.pdf")[0].save(picture)
    path = folder / "searchable.pdf"
    pdf = canvas.Canvas(str(path), pagesize=letter)
    if not invisible:   # some scanners put the text underneath the picture instead
        _hidden_words(pdf, hidden_number, mode=0)
    pdf.drawImage(str(picture), 0, 0, width=letter[0], height=letter[1])
    if invisible:
        _hidden_words(pdf, hidden_number, mode=3)
    pdf.save()
    picture.unlink()
    return path


def _hidden_words(pdf, number: str, mode: int) -> None:
    lines = ["Clearwater Diagnostics Lab", "INVOICE", f"Invoice number: {number}", "Invoice date: September 17, 2026",
             "Due date: October 17, 2026", "Bill to Harbourline Veterinary Group Inc.", "Subtotal 1,889.50",
             "HST 13% 245.64", "Total due $2,135.14"]
    for row, line in enumerate(lines):
        text = pdf.beginText(50, 740 - 16 * row)
        text.setTextRenderMode(mode)
        text.setFont("Helvetica", 10)
        text.textLine(line)
        pdf.drawText(text)


@needs_ocr
@pytest.mark.parametrize("invisible", [True, False], ids=["invisible text", "text under the picture"])
def test_a_searchable_scan_is_read_as_a_scan_not_as_typed_text(tmp_path, invisible):
    """Taken as typed text, the scanner's misread number was trusted as exact and never read a second time."""
    path = _searchable_scan(tmp_path, "CDL-06199", invisible)
    how, pages, problem, invoice = _read(path, tmp_path)
    assert how.startswith("ocr:") and how != "ocr:scanner" and problem == ""
    assert invoice.number == "CDL-06129" and invoice.total == D("2135.14") and invoice.problems == []


def test_without_ocr_a_searchable_scan_uses_its_scanners_reading_and_says_so(tmp_path, monkeypatch):
    path = _searchable_scan(tmp_path, "CDL-06199")
    monkeypatch.setattr(ocr, "default_engine", lambda: None)
    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    # Not "text": the ladder then treats it as a scan, and asks the AI reader for a second reading.
    assert how == "ocr:scanner" and "scanner" in problem and "Invoice number: CDL-06199" in pages[0].text()


def test_a_typed_pdf_on_a_letterhead_picture_is_still_typed(tmp_path):
    """Typed text drawn over a full-page background picture is real text, and stays the exact reading."""
    from PIL import Image
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    background = tmp_path / "letterhead.png"
    Image.new("RGB", (612, 792), (250, 248, 240)).save(background)
    path = tmp_path / "typed.pdf"
    pdf = canvas.Canvas(str(path), pagesize=letter)
    pdf.drawImage(str(background), 0, 0, width=letter[0], height=letter[1])
    _hidden_words(pdf, "CDL-06129", mode=0)
    pdf.save()
    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"))
    assert (how, problem) == ("text", "") and not pages[0].hidden


# --------------------------------------------------------------------------- picture files


def test_every_page_of_a_multi_page_tiff_is_read(tmp_path):
    """Scanners save several pages as one TIFF. Only the first used to be read; the rest were lost without a word."""
    first, second = (ocr.page_images(INVOICES / name)[0] for name in ("scan0017.pdf", "scan0013.pdf"))
    path = tmp_path / "two_pages.tif"
    first.save(path, save_all=True, append_images=[second])
    pictures = ocr.page_images(path)
    assert [picture.size for picture in pictures] == [first.size, second.size]
    assert len(ai._picture_blocks(path)) == 2


def test_a_transparent_picture_is_read_on_white(tmp_path):
    """Dark print on a transparent background used to turn black on black, and nothing could be read."""
    from PIL import Image, ImageDraw

    picture = Image.new("RGBA", (400, 120), (0, 0, 0, 0))
    ImageDraw.Draw(picture).rectangle((20, 40, 380, 80), fill=(0, 0, 0, 255))
    path = tmp_path / "transparent.png"
    picture.save(path)
    plain = ocr.open_image(path)
    assert plain.mode == "RGB" and plain.getpixel((5, 5)) == (255, 255, 255) and plain.getpixel((200, 60)) == (0, 0, 0)


def test_a_sixteen_bit_greyscale_scan_keeps_its_print(tmp_path):
    from PIL import Image

    picture = Image.new("I;16", (100, 100), 65535)
    picture.paste(0, (10, 10, 90, 20))
    path = tmp_path / "grey16.png"
    picture.save(path)
    plain = ocr.open_image(path)
    assert plain.getpixel((50, 50)) == (255, 255, 255) and plain.getpixel((50, 15)) == (0, 0, 0)


# --------------------------------------------------------------------------- amounts


def test_an_amount_with_a_true_minus_sign_is_an_amount():
    assert is_printed_amount("−1,234.56") and parse_money("−1,234.56") == D("-1234.56")


def test_a_vendor_name_that_lost_a_space_in_ocr_is_still_the_same_vendor():
    """A scan read once, with no AI reading, must still find its contract and its earlier invoices."""
    assert same_vendor("MedWasteSolutions Canada", "MedWaste Solutions Canada")
    assert same_vendor("FreshLinen Service", "Fresh Linen Service")
    assert same_vendor("ClearwaterDiagnostics", "Clearwater Diagnostics Lab")
    assert not same_vendor("Atlas", "Atlas Animal Health")              # one word is still not enough
    assert not same_vendor("Fresh Linen Service", "Fresh Lane Service")
