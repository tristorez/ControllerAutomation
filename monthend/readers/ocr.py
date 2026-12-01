"""Local text recognition for scans and photos. Free, offline, and never trusted on its own.

Two engines sit behind one function:

* Tesseract, when it is installed on the machine (it is a separate program).
* RapidOCR, a pip-installed engine with its models bundled, so it works on a PC with
  nothing else installed.

Either returns words with positions, the same shape a text PDF gives, so the statement and
invoice readers do not care where the words came from. What OCR reads is always checked by
arithmetic afterwards, and by a second AI reading when a key is present.
"""

from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from .words import Page, Word, split_glued_amounts

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".heic", ".heif"}

# PDFium is not safe to call from several threads at once.
_PDF_LOCK = threading.Lock()
_RAPID_LOCK = threading.Lock()
_rapid_engine = None

# Scans are rendered at 3x (about 216 dots per inch): enough for small print, quick to read.
SCAN_SCALE = 3.0


# --------------------------------------------------------------------------- engines available


def tesseract_path() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        "/opt/homebrew/bin/tesseract",
        "/usr/local/bin/tesseract",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def rapidocr_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import rapidocr  # noqa: F401
    except Exception:
        return False
    return True


def available_engines() -> list[str]:
    """Engines installed here, best first.

    RapidOCR leads: on September's tilted phone photos it read vendor names, quantities and
    dates that Tesseract got wrong, and it is the same engine on every computer because it
    installs with the tool. Tesseract is the stand-in when RapidOCR cannot load.
    """
    engines = []
    if rapidocr_available():
        engines.append("rapidocr")
    if tesseract_path():
        engines.append("tesseract")
    return engines


def default_engine() -> str | None:
    """The engine to use: MONTHEND_OCR if set and installed, otherwise the best one installed."""
    wanted = os.environ.get("MONTHEND_OCR", "").strip().lower()
    engines = available_engines()
    if wanted in engines:
        return wanted
    return engines[0] if engines else None


# --------------------------------------------------------------------------- images


def open_image(path: Path):
    """Open any supported picture, including iPhone HEIC photos, as an RGB image."""
    from PIL import Image, ImageOps

    if path.suffix.lower() in {".heic", ".heif"}:
        import pillow_heif

        pillow_heif.register_heif_opener()
    image = Image.open(str(path))
    image = ImageOps.exif_transpose(image)   # honour the phone's rotation flag
    return image.convert("RGB")


def render_pdf(path: Path, scale: float = SCAN_SCALE, only: list[int] | None = None) -> list:
    """Each page of a PDF as an image. ``only`` picks pages by number (from 1), in the order given."""
    import pypdfium2 as pdfium

    with _PDF_LOCK:
        document = pdfium.PdfDocument(str(path))
        try:
            wanted = [n - 1 for n in only if 1 <= n <= len(document)] if only is not None else range(len(document))
            return [document[i].render(scale=scale).to_pil().convert("RGB") for i in wanted]
        finally:
            document.close()


def page_images(path: Path) -> list:
    """The pictures to read for a file: one per PDF page, or the image itself."""
    if path.suffix.lower() == ".pdf":
        return render_pdf(path)
    return [open_image(path)]


# --------------------------------------------------------------------------- reading


def ocr_file(path: Path, engine: str | None = None) -> tuple[list[Page], str]:
    """Read every page of a scan or photo. Returns the pages and the engine name used.

    Raises RuntimeError when no OCR engine is installed.
    """
    engine = engine or default_engine()
    if engine is None:
        raise RuntimeError("No local OCR engine is installed (neither Tesseract nor RapidOCR).")
    pages: list[Page] = []
    for number, image in enumerate(page_images(path), 1):
        words = _tesseract_words(image) if engine == "tesseract" else _rapidocr_words(image)
        pages.append(Page(number=number, width=float(image.width), height=float(image.height),
                          words=split_glued_amounts(words)))
    return pages, engine


def ocr_pdf_pages(path: Path, numbers: list[int], engine: str | None = None) -> tuple[list[Page], str]:
    """Read only the named pages of a PDF (from 1): the scanned pages of a file whose other pages are typed.

    Positions are in the picture's own dots, as from ``ocr_file``; the caller fits them to the page.
    """
    engine = engine or default_engine()
    if engine is None:
        raise RuntimeError("No local OCR engine is installed (neither Tesseract nor RapidOCR).")
    numbers = sorted(set(numbers))
    pages: list[Page] = []
    for number, image in zip(numbers, render_pdf(path, only=numbers)):
        words = _tesseract_words(image) if engine == "tesseract" else _rapidocr_words(image)
        pages.append(Page(number=number, width=float(image.width), height=float(image.height),
                          words=split_glued_amounts(words)))
    return pages, engine


def _tesseract_words(image) -> list[Word]:
    binary = tesseract_path()
    if not binary:
        raise RuntimeError("Tesseract is not installed.")
    with tempfile.TemporaryDirectory() as folder:
        picture = Path(folder) / "page.png"
        image.save(picture)
        # --psm 6: treat the page as one block of text, which keeps table rows together.
        done = subprocess.run(
            [binary, str(picture), "stdout", "--psm", "6", "tsv"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
    if done.returncode != 0:
        raise RuntimeError(f"Tesseract failed: {done.stderr.strip()[:200]}")
    words: list[Word] = []
    line_numbers: dict[tuple, int] = {}
    reader = csv.DictReader(io.StringIO(done.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        text = (row.get("text") or "").strip()
        if row.get("level") != "5" or not text:
            continue
        try:
            left, top = float(row["left"]), float(row["top"])
            width, height = float(row["width"]), float(row["height"])
            conf = float(row.get("conf") or 0)
        except (TypeError, ValueError):
            continue
        # Tesseract follows each text line along its slope; keep its line number so rows survive a tilted photo.
        key = (row.get("block_num"), row.get("par_num"), row.get("line_num"))
        line = line_numbers.setdefault(key, len(line_numbers))
        words.append(Word(text=text, x0=left, x1=left + width, top=top, bottom=top + height, conf=conf, line=line))
    return words


def _rapid():
    global _rapid_engine
    if _rapid_engine is None:
        from rapidocr import RapidOCR

        # Two threads: plenty for a page, and it leaves the machine responsive during a screen share.
        _rapid_engine = RapidOCR(params={
            "Global.log_level": "error",
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        })
    return _rapid_engine


def _rapidocr_words(image) -> list[Word]:
    import numpy

    with _RAPID_LOCK:
        result = _rapid()(numpy.asarray(image), return_word_box=True)
    words: list[Word] = []

    def is_word(item) -> bool:
        return isinstance(item, (tuple, list)) and len(item) >= 3 and isinstance(item[0], str)

    # Preferred: word-level boxes.
    word_results = getattr(result, "word_results", None)
    if word_results:
        for line_number, line in enumerate(word_results):
            # A page with nothing on it (the blank back of a scanned invoice) comes back as one
            # empty word with no box, not as lines of words. It has no words; it is not an error.
            for item in ([line] if is_word(line) else line):
                if not is_word(item) or item[2] is None or not str(item[0]).strip():
                    continue
                text, score, box = item[0], item[1], item[2]
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
                words.append(Word(text=str(text).strip(), x0=min(xs), x1=max(xs), top=min(ys), bottom=max(ys),
                                  conf=float(score) * 100, line=line_number))
        if words:
            return words

    # Fallback: line-level boxes, split into words in proportion to their length.
    boxes = getattr(result, "boxes", None)
    texts = getattr(result, "txts", None) or ()
    scores = getattr(result, "scores", None) or ()
    if boxes is None:
        return words
    for line_number, (box, text, score) in enumerate(zip(boxes, texts, scores)):
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        x0, x1, top, bottom = min(xs), max(xs), min(ys), max(ys)
        pieces = str(text).split()
        if not pieces:
            continue
        per_char = (x1 - x0) / max(len(str(text)), 1)
        cursor = x0
        for piece in pieces:
            width = per_char * len(piece)
            words.append(Word(text=piece, x0=cursor, x1=cursor + width, top=top, bottom=bottom,
                              conf=float(score) * 100, line=line_number))
            cursor += width + per_char
    return words
