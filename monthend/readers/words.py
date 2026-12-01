"""Words with positions, from a PDF's text layer or from OCR.

Both sources produce the same shape, so one statement reader and one invoice reader serve
text PDFs, scans and photos alike.
"""

from __future__ import annotations

import re
import statistics
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

_AMOUNT_INSIDE = re.compile(r"\$?\d{1,3}(?:,\d{3})*\.\d{2}(?!\d)|(?<![\d,.])\d+,\d{2}(?![\d,.])")   # 1,234.56 or 420,00
_GROUP = re.compile(r"^\d{3}$")
_FRENCH_TAIL = re.compile(r"^\d{3},\d{2}$")


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    conf: float = 100.0          # OCR confidence 0-100; text-layer words are 100
    line: int = -1               # the OCR engine's own text-line number, when it gives one

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 1.0)

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def centre(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Page:
    number: int                  # 1-based position in the file
    width: float
    height: float
    words: list[Word] = field(default_factory=list)
    picture: bool = False        # a PDF page that carries an image (a scan is one image filling the page)
    hidden: bool = False         # its words are a scanner's own OCR hidden behind the scan, not typed text
    turned: int = 0              # degrees the picture was turned (anticlockwise) to read it the right way up
    _rows: list[list[Word]] | None = field(default=None, repr=False, compare=False)

    def rows(self) -> list[list[Word]]:
        if self._rows is None:
            self._rows = rows_of(self.words)
        return self._rows

    def lines(self) -> list[str]:
        return [row_text(row) for row in self.rows()]

    def text(self) -> str:
        return "\n".join(self.lines())


def row_text(row: list[Word]) -> str:
    """A row's words as one line of text."""
    return " ".join(word.text for word in row)


def left_block(row: list[Word]) -> list[Word]:
    """The left-hand block of a row: its words up to the first wide gap (a letterhead's name, not the columns beside it)."""
    block = [row[0]]
    for word in row[1:]:
        if word.x0 - block[-1].x1 > 4 * word.height:
            break
        block.append(word)
    return block


def rows_of(words: list[Word]) -> list[list[Word]]:
    """Group words into rows, each row left to right.

    A text PDF is straight, so words share a row when their vertical centres are within
    about half a text height. A photographed page slopes, and the slope changes down the
    page, so there the OCR engine's own text lines are used: each is followed along its
    slope, and lines that sit on the same sloping baseline are joined into one row.
    """
    if not words:
        return []
    if any(word.line >= 0 for word in words):
        return _rows_from_text_lines(words)
    typical = statistics.median(w.height for w in words)
    tolerance = max(typical * 0.55, 2.0)
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.mid, w.x0)):
        if rows:
            last = rows[-1]
            anchor = statistics.fmean(w.mid for w in last[-3:])
            if abs(word.mid - anchor) <= tolerance:
                last.append(word)
                continue
        rows.append([word])
    for row in rows:
        row.sort(key=lambda w: w.x0)
    return rows


def _slope(words: list[Word]) -> float | None:
    """Slope of a text line (rise per unit across), by least squares through its word centres."""
    if len(words) < 3:
        return None
    xs = [w.centre for w in words]
    ys = [w.mid for w in words]
    width = max(xs) - min(xs)
    if width < 6 * statistics.median(w.height for w in words):
        return None
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    spread = sum((x - mean_x) ** 2 for x in xs)
    if spread == 0:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / spread


def _rows_from_text_lines(words: list[Word]) -> list[list[Word]]:
    segments: dict[int, list[Word]] = {}
    loose = -2
    for word in words:
        if word.line >= 0:
            segments.setdefault(word.line, []).append(word)
        else:
            segments[loose] = [word]
            loose -= 1

    described = []
    for segment in segments.values():
        segment.sort(key=lambda w: w.x0)
        described.append({
            "words": segment,
            "x": statistics.fmean(w.centre for w in segment),
            "y": statistics.fmean(w.mid for w in segment),
            "slope": _slope(segment),
        })
    long_lines = [s for s in described if s["slope"] is not None]
    overall = statistics.median(s["slope"] for s in long_lines) if long_lines else 0.0
    for item in described:
        if item["slope"] is None:
            # A short piece (an amount on its own) takes the slope of the nearest full line.
            nearest = min(long_lines, key=lambda s: abs(s["y"] - item["y"]), default=None)
            item["slope"] = nearest["slope"] if nearest else overall
        # Where this line's baseline would cross the left edge of the page.
        item["y0"] = item["y"] - item["slope"] * item["x"]

    typical = statistics.median(w.height for w in words)
    tolerance = max(typical * 0.55, 2.0)
    rows: list[list[Word]] = []
    anchors: list[float] = []
    for item in sorted(described, key=lambda s: s["y0"]):
        if rows and abs(item["y0"] - anchors[-1]) <= tolerance:
            rows[-1].extend(item["words"])
        else:
            rows.append(list(item["words"]))
            anchors.append(item["y0"])
    for row in rows:
        row.sort(key=lambda w: w.x0)
    return rows


def join_spaced_thousands(words: list[Word]) -> list[Word]:
    """Put back together an amount printed with spaces between its thousands: '1 234,56'.

    PDF text and OCR both split it into '1' and '234,56', and the reader would then take
    234,56 as the amount. Joined only when the first piece is one to three digits, each next
    piece is a group of three, the last ends in a comma and two decimals, and the gaps are
    narrow (a space inside a number, not a gap between columns).
    """
    result: list[Word] = []
    index = 0
    while index < len(words):
        word = words[index]
        if re.fullmatch(r"\d{1,3}", word.text):
            run, end = [word], index + 1
            while end < len(words) and _GROUP.match(words[end].text) and _narrow(run[-1], words[end]):
                run.append(words[end])
                end += 1
            if end < len(words) and _FRENCH_TAIL.match(words[end].text) and _narrow(run[-1], words[end]):
                run.append(words[end])
                result.append(Word(text=" ".join(w.text for w in run), x0=run[0].x0, x1=run[-1].x1, top=word.top,
                                   bottom=word.bottom, conf=min(w.conf for w in run), line=word.line))
                index = end + 1
                continue
        result.append(word)
        index += 1
    return result


def _narrow(left: Word, right: Word) -> bool:
    height = max(left.bottom - left.top, right.bottom - right.top, 1.0)
    return abs(left.top - right.top) < height * 0.5 and 0 <= right.x0 - left.x1 < height * 0.6


def split_glued_amounts(words: list[Word]) -> list[Word]:
    """Split a word that runs text and an amount together, so the amount stands alone.

    OCR decides for itself where one word ends. The same scan gave 'deposits: $77,350.00' on
    one computer and 'deposits:$77,350.00' on another, and the second form hid the amount.
    Signs and brackets stay attached to their amount ('(1,234.56)', '1,234.56-', '1,234.56CR').
    """
    result: list[Word] = []
    pending = deque(join_spaced_thousands(words))
    while pending:
        word = pending.popleft()
        text = word.text
        match = _AMOUNT_INSIDE.search(text)
        if match is None or (match.start() == 0 and match.end() == len(text)):
            result.append(word)
            continue
        before, after = text[: match.start()], text[match.end():]
        if before and before[-1] in "0123456789.,":
            result.append(word)                 # part of a longer number, not an amount stuck to a label
            continue
        if not re.search(r"[A-Za-z:]", before + after) or (before + after).upper() in {"CR", "DR"}:
            result.append(word)                 # only a sign, brackets or CR: leave it whole
            continue
        width = word.x1 - word.x0
        pieces = []
        for start, end in ((0, match.start()), (match.start(), match.end()), (match.end(), len(text))):
            if end > start:
                pieces.append(Word(text=text[start:end], x0=word.x0 + width * start / len(text),
                                   x1=word.x0 + width * end / len(text), top=word.top, bottom=word.bottom,
                                   conf=word.conf, line=word.line))
        # The tail may hold another amount ('...$74,874.54Total'): look at it again.
        result.extend(pieces[:-1] if match.end() < len(text) else pieces)
        if match.end() < len(text):
            pending.appendleft(pieces[-1])
    return result


def pdf_pages(path: Path) -> list[Page]:
    """Words from a PDF's text layer. A scanned page comes back with no words."""
    import pdfplumber

    pages: list[Page] = []
    with pdfplumber.open(str(path)) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            words = join_spaced_thousands([
                Word(text=w["text"], x0=float(w["x0"]), x1=float(w["x1"]),
                     top=float(w["top"]), bottom=float(w["bottom"]))
                for w in page.extract_words(keep_blank_chars=False, use_text_flow=False)
            ])
            try:
                picture = bool(page.images)
            except Exception:
                picture = False
            pages.append(Page(number=number, width=float(page.width), height=float(page.height), words=words,
                              picture=picture))
    return pages


TYPED_PAGE_WORDS = 15   # a page whose text layer has fewer words than this may be a picture of a page


def has_text_layer(pages: list[Page], minimum_words: int = TYPED_PAGE_WORDS) -> bool:
    """True when the file carries real typed text rather than a picture of a page."""
    return sum(len(p.words) for p in pages if not p.hidden) >= minimum_words


def pages_without_text(pages: list[Page], minimum_words: int = TYPED_PAGE_WORDS) -> list[int]:
    """The numbers of the pages with next to no typed text: scanned pages, or ones that are simply almost empty.

    Judged page by page, not for the file as a whole. A signed amendment scanned onto the end
    of a typed contract, or a missing statement page scanned in, has plenty of text on the
    pages around it and none of its own. A scan that carries its scanner's hidden OCR has
    words, but no typed text: it counts as a scanned page.
    """
    return [page.number for page in pages if page.hidden or len(page.words) < minimum_words]


def fit_to_page(read: Page, width: float, height: float) -> Page:
    """An OCR reading of one page, moved from the picture's dots to the page's own measure.

    A typed page is measured in points and its picture in dots (three to a point), so a file
    with both kinds of page would otherwise carry two scales. A picture that had to be turned
    a quarter to be read lies across the page: its width is the page's height.
    """
    if read.turned in (90, 270):
        width, height = height, width
    across = width / read.width if read.width else 1.0
    down = height / read.height if read.height else 1.0
    return Page(number=read.number, width=width, height=height, turned=read.turned, words=[
        Word(text=w.text, x0=w.x0 * across, x1=w.x1 * across, top=w.top * down, bottom=w.bottom * down,
             conf=w.conf, line=w.line)
        for w in read.words
    ])
