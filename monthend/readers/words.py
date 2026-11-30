"""Words with positions, from a PDF's text layer or from OCR.

Both sources produce the same shape, so one statement reader and one invoice reader serve
text PDFs, scans and photos alike.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    conf: float = 100.0          # OCR confidence 0-100; text-layer words are 100

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 1.0)

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class Page:
    number: int                  # 1-based position in the file
    width: float
    height: float
    words: list[Word] = field(default_factory=list)

    def rows(self) -> list[list[Word]]:
        return rows_of(self.words)

    def lines(self) -> list[str]:
        return [" ".join(w.text for w in row) for row in self.rows()]

    def text(self) -> str:
        return "\n".join(self.lines())


def rows_of(words: list[Word]) -> list[list[Word]]:
    """Group words into rows by vertical position, each row left to right.

    Two words share a row when their vertical centres are within about half a text height.
    That tolerance copes with the slight slope of a scan and with photographed pages where a
    row drifts by a few pixels across the width.
    """
    if not words:
        return []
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


def pdf_pages(path: Path) -> list[Page]:
    """Words from a PDF's text layer. A scanned page comes back with no words."""
    import pdfplumber

    pages: list[Page] = []
    with pdfplumber.open(str(path)) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            words = [
                Word(text=w["text"], x0=float(w["x0"]), x1=float(w["x1"]),
                     top=float(w["top"]), bottom=float(w["bottom"]))
                for w in page.extract_words(keep_blank_chars=False, use_text_flow=False)
            ]
            pages.append(Page(number=number, width=float(page.width), height=float(page.height), words=words))
    return pages


def has_text_layer(pages: list[Page], minimum_words: int = 15) -> bool:
    """True when the file carries real text rather than a picture of a page."""
    return sum(len(p.words) for p in pages) >= minimum_words
