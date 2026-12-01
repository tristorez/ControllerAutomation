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

from . import office
from .words import Page, Word, split_glued_amounts

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".heic", ".heif"}

# PDFium is not safe to call from several threads at once.
_PDF_LOCK = threading.Lock()
_RAPID_LOCK = threading.Lock()
_rapid_engine = None

# Scans are rendered at 3x (216 dots per inch), whatever resolution they were scanned at, and
# RapidOCR is left to shrink any picture over 2,000 dots on its longer side, as it does by default.
# Both were measured (December 2026) on September's typed invoices and statement printed to scans
# at 100 to 300 dpi: rendering at the scan's own resolution instead was no better for RapidOCR
# and much worse for Tesseract (83% of fields against 96% at 120 dpi), and letting RapidOCR read
# larger pictures made it worse (88% against 98% at 200 dpi). Its models are trained on pictures
# about this size.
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


def rapidocr_problem() -> str:
    """Why RapidOCR cannot load on this computer, or "" when it can.

    Not installed (it could not be downloaded, or the Mac is older than macOS 14), or installed
    but missing a part of the system it needs: on Windows, Microsoft's Visual C++ runtime.
    """
    try:
        import onnxruntime  # noqa: F401
        import rapidocr  # noqa: F401
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return ""


def rapidocr_available() -> bool:
    return not rapidocr_problem()


def rapidocr_missing(problem: str) -> str:
    """What the Set up page says when RapidOCR cannot load: what is missing, in plain words."""
    if "dll load failed" in problem.lower():
        return ("cannot load: it needs a free Microsoft component, the Visual C++ Redistributable, which IT can "
                "install. Until then scans and photos are read by the AI reader")
    if problem.startswith("ModuleNotFoundError"):
        return "not installed"
    return f"cannot load ({problem})"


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
    """Open any supported picture, including iPhone HEIC photos, as an RGB image (its first page, for a TIFF)."""
    return open_images(path)[0]


def open_images(path: Path) -> list:
    """Every page of a picture file as an RGB image: a scanner's multi-page TIFF has one per page; anything else, one."""
    from PIL import Image, ImageSequence

    if path.suffix.lower() in {".heic", ".heif"}:
        import pillow_heif

        pillow_heif.register_heif_opener()
    with Image.open(str(path)) as image:
        frames = ImageSequence.Iterator(image) if path.suffix.lower() in {".tif", ".tiff"} else [image]
        return [_plain_rgb(frame) for frame in frames]


def _plain_rgb(image):
    """A picture as plain RGB, the right way up as its file says, on white where it is transparent.

    A transparent background would otherwise turn black, and dark print on it would vanish. A
    16-bit greyscale scan would otherwise turn almost white.
    """
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image)   # honour the phone's rotation flag
    if image.mode in {"I;16", "I;16B", "I;16L", "I"}:
        image = image.point(lambda value: value * (1 / 256)).convert("L")
    if image.mode in {"RGBA", "LA", "PA"} or (image.mode == "P" and "transparency" in image.info):
        image = image.convert("RGBA")
        backing = Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(backing, image)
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


def pages_with_hidden_text(path: Path) -> set[int]:
    """The pages of a PDF (from 1) whose text is a scanner's own OCR, hidden behind a picture of the page.

    Many office scanners save a "searchable PDF": the scan, with the words their own OCR
    found laid over it as invisible text. That text is not typed text. Read as if it were,
    the scanner's guesses would be taken as exact and no second reading asked for. Such a
    page has a picture covering most of it and text that is invisible (drawn in PDF text
    render mode 3) or drawn underneath that picture.
    """
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    hidden: set[int] = set()
    with _PDF_LOCK:
        document = pdfium.PdfDocument(str(path))
        try:
            for index in range(len(document)):
                page = document[index]
                width, height = page.get_size()
                area = max(width * height, 1.0)
                # One flag per piece of text, in drawing order: True once it is known to be hidden.
                texts: list[bool] = []
                covered = False
                for obj in page.get_objects(max_depth=4):
                    if obj.type == raw.FPDF_PAGEOBJ_TEXT:
                        texts.append(raw.FPDFTextObj_GetTextRenderMode(obj.raw) == raw.FPDF_TEXTRENDERMODE_INVISIBLE)
                    elif obj.type == raw.FPDF_PAGEOBJ_IMAGE:
                        left, bottom, right, top = obj.get_bounds()
                        if (right - left) * (top - bottom) >= 0.5 * area:
                            covered = True
                            texts = [True] * len(texts)      # everything drawn so far is underneath it
                if covered and texts and sum(texts) >= 0.8 * len(texts):
                    hidden.add(index + 1)
        finally:
            document.close()
    return hidden


def page_images(path: Path, turns: list[int] | None = None) -> list:
    """The pictures to read for a file: one per PDF or TIFF page, the image itself, or the pictures in a Word file.

    ``turns`` gives, page by page, the degrees each picture was turned to be read the right
    way up (see ``read_upright``), so a second reader is shown the page as the first one read it.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        images = render_pdf(path)
    elif suffix in office.SUFFIXES:
        images = office.page_pictures(path)    # a scan pasted into a Word file; a typed one drawn as pages
    else:
        images = open_images(path)
    if turns:
        images = [image.rotate(turn, expand=True) if turn else image
                  for image, turn in zip(images, list(turns) + [0] * len(images))]
    return images


# --------------------------------------------------------------------------- reading


def ocr_file(path: Path, engine: str | None = None) -> tuple[list[Page], str]:
    """Read every page of a scan or photo. Returns the pages and the engine name used.

    Raises RuntimeError when no OCR engine is installed.
    """
    engine = _engine_to_use(engine)
    return [_read_page(number, image, engine) for number, image in enumerate(page_images(path), 1)], engine


def ocr_pdf_pages(path: Path, numbers: list[int], engine: str | None = None) -> tuple[list[Page], str]:
    """Read only the named pages of a PDF (from 1): the scanned pages of a file whose other pages are typed.

    Positions are in the picture's own dots, as from ``ocr_file``; the caller fits them to the page.
    """
    engine = _engine_to_use(engine)
    numbers = sorted(set(numbers))
    return [_read_page(number, image, engine) for number, image in zip(numbers, render_pdf(path, only=numbers))], engine


def _engine_to_use(engine: str | None) -> str:
    engine = engine or default_engine()
    if engine is None:
        raise RuntimeError("No local OCR engine is installed (neither Tesseract nor RapidOCR).")
    return engine


def _read_page(number: int, image, engine: str) -> Page:
    words, turned, image = read_upright(image, engine)
    return Page(number=number, width=float(image.width), height=float(image.height),
                words=split_glued_amounts(words), turned=turned)


def _engine_words(image, engine: str) -> list[Word]:
    return _tesseract_words(image) if engine == "tesseract" else _rapidocr_words(image)


# --------------------------------------------------------------------------- the right way up

# How sure each engine is, on average, of the words it reads from a page the right way up.
# Measured on September's scans and photos turned all four ways: RapidOCR read upright pages
# at 0.99 and upside-down ones at 0.84 at most; Tesseract 0.86 and 0.38 at most. A reading
# below its engine's line is not wrong for that, only worth checking the other ways round.
_UPRIGHT_CONFIDENCE = {"rapidocr": 0.93, "tesseract": 0.70}
_UPRIGHT_SHARE = 0.75        # of the words, how many must lie flat (wider than tall)
_ENOUGH_WORDS = 5            # fewer than this, and there is nothing to judge a page's turn by


def read_upright(image, engine: str) -> tuple[list[Word], int, object]:
    """The words of one page picture, read the right way up, whichever way the page was scanned or photographed.

    A page fed into the scanner sideways or upside down, or a photo whose rotation flag was
    lost on the way, reads as nonsense the way it is. Most pages are upright and are read
    once. A page whose reading does not look upright is read turned a quarter, a half and
    three quarters as well, and the turn that reads best is kept.

    Returns the words, the degrees the picture was turned (anticlockwise) and the turned picture.
    """
    words = _engine_words(image, engine)
    score, share, confidence, count = _upright_signal(words)
    if share >= _UPRIGHT_SHARE and confidence >= _UPRIGHT_CONFIDENCE.get(engine, 0.9) and count >= _ENOUGH_WORDS:
        return words, 0, image
    if count < _ENOUGH_WORDS and _is_blank(image):
        return words, 0, image       # nothing on it to turn: the blank back of a scanned sheet
    # (Few words read is not the same as a blank page: Tesseract finds next to no words on a sideways page.)
    best = (score, words, 0, image)
    for turn in (90, 180, 270):
        turned = image.rotate(turn, expand=True)
        candidate = _engine_words(turned, engine)
        candidate_score = _upright_signal(candidate)[0]
        if candidate_score > best[0]:
            best = (candidate_score, candidate, turn, turned)
    return best[1], best[2], best[3]


def _is_blank(image) -> bool:
    """A page with next to no ink: under one dot in a thousand clearly darker than the paper around it."""
    from PIL import ImageOps

    small = ImageOps.grayscale(image)
    small.thumbnail((600, 600))
    histogram = small.histogram()
    paper = max(range(256), key=lambda level: histogram[level])          # the commonest shade is the paper
    ink = sum(histogram[: max(paper - 80, 0)])
    return ink < 0.001 * small.width * small.height


def _upright_signal(words: list[Word]) -> tuple[float, float, float, int]:
    """How upright a reading looks: (score, share of words lying flat, their mean confidence 0-1, words judged).

    The score counts the characters of words that lie flat, weighted by confidence. Read the
    wrong way up, words either stand on end (a quarter turn) or come back garbled and
    unsure (a half turn); either way the score drops to a fraction of the upright one.
    """
    judged = [w for w in words if sum(ch.isalnum() for ch in w.text) >= 3]
    flat = [w for w in judged if (w.x1 - w.x0) >= (w.bottom - w.top)]
    score = sum(w.conf / 100 * len(w.text) for w in flat)
    share = len(flat) / len(judged) if judged else 0.0
    confidence = sum(w.conf for w in flat) / len(flat) / 100 if flat else 0.0
    return score, share, confidence, len(judged)


# --------------------------------------------------------------------------- the engines


_TESSERACT_LETTER_HEIGHT = 30     # dots: Tesseract reads best with capitals about this tall (about 10 pt at 300 dpi)
_SMALL_LETTERS = 20               # below this, a page is enlarged and read again


def _tesseract_words(image) -> list[Word]:
    """Tesseract's reading of one picture, straightened and, where the print is small, enlarged first.

    Tesseract reads a level page with letters 20 to 30 dots tall best, and a phone photo is
    often neither. RapidOCR needs neither step.
    """
    from PIL import Image

    tilt = _tilt_degrees(image)
    if abs(tilt) >= 0.5:
        image = image.rotate(tilt, resample=Image.BICUBIC, fillcolor=_paper_colour(image))
    words = _tesseract_once(image)
    heights = sorted(w.bottom - w.top for w in words if sum(ch.isalnum() for ch in w.text) >= 3)
    middle = heights[len(heights) // 2] if heights else None
    if middle is None or middle >= _SMALL_LETTERS:
        return words
    scale = min(_TESSERACT_LETTER_HEIGHT / max(middle, 1), 4.0)
    larger = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
    return [Word(text=w.text, x0=w.x0 / scale, x1=w.x1 / scale, top=w.top / scale, bottom=w.bottom / scale,
                 conf=w.conf, line=w.line) for w in _tesseract_once(larger)]


def _tilt_degrees(image) -> float:
    """How far a page's lines of print slope, in degrees, by the standard projection test.

    Turned by the right angle, the rows of print line up and the dark-dot count of each row of
    the picture swings hardest between line and gap. Tried from -8 to 8 degrees, a degree at a
    time, then to a tenth around the best. Returns the turn (anticlockwise) that levels the page.
    """
    import numpy
    from PIL import Image, ImageOps

    small = ImageOps.grayscale(image)
    small.thumbnail((1000, 1000))
    pixels = numpy.asarray(small, dtype=numpy.float32)
    ink = Image.fromarray(((pixels < min(pixels.mean() - 40, 160)) * 255).astype(numpy.uint8))

    def sharpness(angle: float) -> float:
        rows = numpy.asarray(ink.rotate(angle, resample=Image.NEAREST), dtype=numpy.float32).sum(axis=1)
        return float(numpy.var(numpy.diff(rows)))

    best = max(range(-8, 9), key=sharpness)
    return max((best + step / 10 for step in range(-9, 10)), key=sharpness)


def _paper_colour(image) -> tuple:
    corner = image.convert("RGB").resize((1, 1), box=(0, 0, max(image.width // 20, 1), max(image.height // 20, 1)))
    return corner.getpixel((0, 0))


def _tesseract_once(image) -> list[Word]:
    binary = tesseract_path()
    if not binary:
        raise RuntimeError("Tesseract is not installed.")
    with tempfile.TemporaryDirectory() as folder:
        picture = Path(folder) / "page.png"
        image.save(picture)
        # --psm 4: one column of text in lines of varying size. It keeps table rows together as
        # --psm 6 does. Measured on September's scans and photos, levelled and enlarged as in
        # _tesseract_words: 99% of fields either way as they are, but 85% against 73% on photos
        # tilted 5 degrees. (Before these changes Tesseract read 88% of them, and none turned round.)
        done = subprocess.run(
            [binary, str(picture), "stdout", "--psm", "4", "tsv"],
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
        # The line-by-line turn check is off: a page is turned whole, before reading (read_upright).
        # Left on, it reads each line of an upside-down page correctly in place, so the page
        # looks upright to the check while its rows run bottom to top.
        _rapid_engine = RapidOCR(params={
            "Global.log_level": "error",
            "Global.use_cls": False,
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
                x0, x1, top, bottom = _bounds(box)
                words.append(Word(text=str(text).strip(), x0=x0, x1=x1, top=top, bottom=bottom,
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
        x0, x1, top, bottom = _bounds(box)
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


def _bounds(box) -> tuple[float, float, float, float]:
    """(left, right, top, bottom) of a box given as its corner points."""
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    return min(xs), max(xs), min(ys), max(ys)
