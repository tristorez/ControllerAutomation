"""Invoices and contracts sent as Word or Excel files, read as typed documents.

A Word file (.docx) or a spreadsheet laid out as an invoice holds its words exactly, as a
typed PDF does, but not where they sit on a printed page. Here they are laid out on a page
the size a PDF's would be: paragraphs one under another, a table's cells side by side in
its columns, a spreadsheet's cells in their columns, numbers to the right of their cells as
they are shown. The readers that read a PDF's words then read these the same way.

What is shown, not what is stored: a deleted tracked change, hidden text and a field's
code are left out; a spreadsheet's numbers are written the way their cells show them,
currency sign included ("US$1,248.00" for a cell formatted as US dollars).

A scan or photo pasted into a Word file is a picture, not words: such a file is read by
OCR from its pictures, like a scan.

Nothing is installed for this: a .docx is a zip of XML files, read with the standard
library, and spreadsheets are opened with openpyxl, which the tool already uses. A file
that is not what its name says, or that unpacks to something absurdly large, is refused
with a reason rather than read.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from ..text import printable
from .words import TYPED_PAGE_WORDS, Page, Word

WORD = {".docx", ".docm"}
EXCEL = {".xlsx", ".xlsm"}
SUFFIXES = WORD | EXCEL
# Formats that hold an invoice but are not read here: each can be saved as one that is.
SAVE_AS = {
    ".doc": "an older Word file (.doc)", ".rtf": "a rich-text file (.rtf)", ".odt": "an OpenDocument text file (.odt)",
    ".pages": "a Pages file", ".wpd": "a WordPerfect file", ".xls": "an older Excel file (.xls)",
    ".ods": "an OpenDocument spreadsheet (.ods)", ".numbers": "a Numbers file",
}

PAGE_WIDTH, PAGE_HEIGHT, MARGIN = 612.0, 792.0, 54.0      # a letter-size page, as a PDF's points
LINE = 14.0                                                 # one line of 10-point text
FONT = 10.0
CHAR = 5.0                                                  # the width of a character of 10-point text, near enough
SPACE = 3.0
CELL_PAD = 5.0
MOST_BYTES = 40_000_000                                     # an XML part bigger than this unpacked is not read
MOST_CELLS = 20_000                                         # nor a sheet with more cells than an invoice could have
MOST_SHEET_BYTES = 15_000_000                               # nor a spreadsheet file this big: a report, not an invoice
SMALLEST_PICTURE = 300                                      # pixels a side: smaller is a logo, not a page

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
V = "{urn:schemas-microsoft-com:vml}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


@dataclass
class Cell:
    """Text to set in a box across the page: one table cell, one spreadsheet cell, one stretch between tab stops."""
    x0: float
    x1: float
    text: str
    align: str = "left"           # left, right or centre


@dataclass
class Layout:
    """A Word or Excel file as pages of words, as text for the AI reader, and the pictures inside it."""
    pages: list[Page] = field(default_factory=list)
    text: str = ""                # line by line; a table's or a sheet's cells separated by " | "
    pictures: list[bytes] = field(default_factory=list)       # a scan or photo pasted in, in the order it appears
    note: str = ""                # something about the file the reader should know

    @property
    def words(self) -> int:
        return sum(len(page.words) for page in self.pages)


class NotReadable(Exception):
    """The file cannot be read as what its name says it is; the message says why, in plain words."""


def read(path: Path) -> Layout:
    """Lay out a Word or Excel file's words. Raises ``NotReadable`` with the reason when it cannot be."""
    suffix = Path(path).suffix.lower()
    if suffix in WORD:
        return read_word(path)
    if suffix in EXCEL:
        return read_sheets(path)
    raise NotReadable(f"{suffix} files are not read as Word or Excel files.")


# --------------------------------------------------------------------------- setting text on pages


class _Typesetter:
    """Sets lines of cells down pages, each cell's text inside its box, and keeps the plain text too."""

    def __init__(self):
        self.pages: list[Page] = []
        self.text_lines: list[str] = []
        self.y = MARGIN
        self._new_page()

    def _new_page(self) -> None:
        self.pages.append(Page(number=len(self.pages) + 1, width=PAGE_WIDTH, height=PAGE_HEIGHT))
        self.y = MARGIN

    def page_break(self) -> None:
        if self.pages[-1].words:
            self._new_page()

    def gap(self, lines: float = 1.0) -> None:
        if self.pages[-1].words:
            self.y += LINE * lines

    def keep_together(self, depth: int) -> None:
        """Start a new page when ``depth`` lines would run off this one but fit on a fresh one."""
        if self.y + depth * LINE > PAGE_HEIGHT - MARGIN and depth * LINE < PAGE_HEIGHT - 2 * MARGIN:
            self._new_page()

    def room_for_line(self) -> None:
        if self.y + LINE > PAGE_HEIGHT - MARGIN:
            self._new_page()

    def row(self, cells: list[Cell], text: str | None = None) -> None:
        """One line of cells; a cell with line breaks in it carries on underneath."""
        cells = [cell for cell in cells if cell.text.strip()]
        if not cells:
            return
        pieces = [self._lines(cell) for cell in cells]
        depth = max(len(lines) for lines in pieces)
        self.keep_together(depth)
        for index in range(depth):
            self.room_for_line()
            for cell, lines in zip(cells, pieces):
                if index < len(lines):
                    self._set(cell, lines[index])
            self.y += LINE
        self.text_lines.append(text if text is not None else " | ".join(_flat(cell.text) for cell in cells))

    def _lines(self, cell: Cell) -> list[str]:
        """A cell's lines: one for each line break in it. A line that is too long for its box is not wrapped but
        set narrower (see ``_set``), so a table row stays one row, as the readers of a printed page expect."""
        return [" ".join(line.split()) for line in cell.text.split("\n") if line.strip()]

    def _set(self, cell: Cell, line: str) -> None:
        parts = line.split()
        natural = sum(len(part) * CHAR for part in parts) + SPACE * (len(parts) - 1)
        narrower = min(1.0, max(cell.x1 - cell.x0, CHAR) / natural) if natural else 1.0
        width = natural * narrower
        if cell.align == "right":
            x = max(cell.x1 - width, cell.x0)
        elif cell.align == "centre":
            x = max(cell.x0 + (cell.x1 - cell.x0 - width) / 2, cell.x0)
        else:
            x = cell.x0
        page = self.pages[-1]
        for part in parts:
            right = x + len(part) * CHAR * narrower
            page.words.append(Word(text=part, x0=round(x, 3), x1=round(right, 3), top=round(self.y, 2),
                                   bottom=round(self.y + FONT, 2)))
            x = right + SPACE * narrower

    def finish(self) -> tuple[list[Page], str]:
        pages = [page for page in self.pages if page.words] or self.pages[:1]
        for number, page in enumerate(pages, 1):
            page.number = number
        return pages, "\n".join(self.text_lines)


def _flat(text: str) -> str:
    return " ".join(text.split())


# --------------------------------------------------------------------------- Word


def _part(bundle: zipfile.ZipFile, name: str) -> bytes | None:
    try:
        info = bundle.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MOST_BYTES:
        raise NotReadable("Part of this file unpacks to far more than an invoice could hold, so it was not opened.")
    return bundle.read(info)


def _xml(data: bytes) -> ElementTree.Element:
    # A Word file never declares entities; one that does could make the reader expand them without end.
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise NotReadable("This file holds a kind of XML a Word file never does, so it was not opened.")
    return ElementTree.fromstring(data)


def _relations(bundle: zipfile.ZipFile, part: str) -> dict[str, str]:
    """A part's relationships: id -> the path of the part it points to, inside the zip."""
    folder, name = part.rsplit("/", 1) if "/" in part else ("", part)
    data = _part(bundle, f"{folder}/_rels/{name}.rels" if folder else f"_rels/{name}.rels")
    if not data:
        return {}
    found = {}
    for rel in _xml(data).iter(f"{REL}Relationship"):
        target = rel.get("Target", "")
        if rel.get("TargetMode") == "External" or not target:
            continue
        path = PurePosixPath(target.lstrip("/")) if target.startswith("/") else PurePosixPath(folder) / target
        parts: list[str] = []
        for piece in path.parts:
            if piece == "..":
                if parts:
                    parts.pop()
            elif piece != ".":
                parts.append(piece)
        found[rel.get("Id", "")] = "/".join(parts)
    return found


def _on(element: ElementTree.Element | None, tag: str) -> bool:
    """A Word on/off property (w:vanish, w:titlePg): present and not switched off."""
    if element is None:
        return False
    found = element.find(tag)
    return found is not None and found.get(f"{W}val", "true").lower() not in {"0", "false", "off"}


def _twips(value: str | None, default: float = 0.0) -> float:
    try:
        return float(value) / 20.0 if value not in (None, "") else default
    except ValueError:
        return default


class _Paragraph:
    """A paragraph's text as shown, with its tabs and line breaks, and what it holds besides: text boxes and pictures."""

    def __init__(self, element: ElementTree.Element):
        self.parts: list[str] = []
        self.boxes: list[ElementTree.Element] = []
        self.pictures: list[str] = []
        self.page_break_before = False
        properties = element.find(f"{W}pPr")
        self.align = "left"
        self.indent = 0.0
        self.stops: list[tuple[float, str]] = []
        if properties is not None:
            jc = properties.find(f"{W}jc")
            value = jc.get(f"{W}val", "") if jc is not None else ""
            self.align = "right" if value in {"right", "end"} else "centre" if value == "center" else "left"
            indent = properties.find(f"{W}ind")
            if indent is not None:
                self.indent = max(_twips(indent.get(f"{W}left") or indent.get(f"{W}start")), 0.0)
            tabs = properties.find(f"{W}tabs")
            if tabs is not None:
                for tab in tabs.findall(f"{W}tab"):
                    kind = tab.get(f"{W}val", "left")
                    if kind != "clear":
                        self.stops.append((_twips(tab.get(f"{W}pos")), kind))
            self.page_break_before = _on(properties, f"{W}pageBreakBefore")
        self.stops.sort()
        self._walk(element, hidden=False)

    def _walk(self, element: ElementTree.Element, hidden: bool) -> None:
        for child in element:
            tag = child.tag
            if tag in (f"{W}pPr", f"{W}rPr", f"{MC}Fallback", f"{W}del", f"{W}moveFrom", f"{W}instrText"):
                continue          # properties; the old copy a newer Word also writes; deleted text; a field's code
            if tag == f"{W}r":
                self._walk(child, hidden=_on(child.find(f"{W}rPr"), f"{W}vanish"))
            elif tag == f"{W}t":
                if not hidden:
                    # Control characters in the text itself are cleaned here, so the only form feed left in
                    # ``text`` is a page break's own.
                    self.parts.append(printable(child.text or ""))
            elif tag in (f"{W}tab", f"{W}ptab"):
                self.parts.append("\t")
            elif tag in (f"{W}br", f"{W}cr"):
                self.parts.append("\f" if child.get(f"{W}type") == "page" else "\n")
            elif tag == f"{W}noBreakHyphen":
                self.parts.append("-")
            elif tag == f"{W}txbxContent":
                self.boxes.append(child)
            elif tag == f"{A}blip":
                if embed := child.get(f"{R}embed"):
                    self.pictures.append(embed)
            elif tag == f"{V}imagedata":
                if embed := child.get(f"{R}id"):
                    self.pictures.append(embed)
            else:
                self._walk(child, hidden)

    @property
    def text(self) -> str:
        """The paragraph's text, with "\\n" at each line break and "\\f" at each page break."""
        return "".join(self.parts)


class _WordFile:
    def __init__(self, bundle: zipfile.ZipFile, relations: dict[str, str], in_cell: bool = False):
        self.bundle = bundle
        self.relations = relations
        self.page = _Typesetter()
        self.pictures: list[str] = []
        self.in_cell = in_cell     # a table cell's text: a page break in it is set as a line break

    # ---- blocks

    def blocks(self, container: ElementTree.Element, x0: float, x1: float) -> None:
        for child in container:
            tag = child.tag
            if tag == f"{W}p":
                self.paragraph(child, x0, x1)
            elif tag == f"{W}tbl":
                self.table(child, x0, x1)
            elif tag in (f"{W}sdt", f"{W}customXml", f"{W}sdtContent", f"{W}ins", f"{W}moveTo", f"{MC}AlternateContent",
                         f"{MC}Choice", f"{W}smartTag"):
                self.blocks(child, x0, x1)

    def paragraph(self, element: ElementTree.Element, x0: float, x1: float) -> None:
        paragraph = _Paragraph(element)
        if paragraph.page_break_before:
            self.page.page_break()
        self.pictures += [self.relations[rid] for rid in paragraph.pictures if rid in self.relations]
        text = paragraph.text.replace("\f", "\n") if self.in_cell else paragraph.text
        for number, chunk in enumerate(text.split("\f")):
            if number:
                self.page.page_break()
            for line in chunk.split("\n"):
                self._line(line, paragraph, x0, x1)
        for box in paragraph.boxes:
            self.blocks(box, x0, x1)

    def _line(self, line: str, paragraph: _Paragraph, x0: float, x1: float) -> None:
        if not line.strip():
            if line == "" and not paragraph.boxes and not paragraph.pictures:
                self.page.gap(0.5)
            return
        left = min(x0 + paragraph.indent, x1 - 4 * CHAR)
        stretches = line.split("\t")
        if len(stretches) == 1:
            self.page.row([Cell(left, x1, line, paragraph.align)])
            return
        # Tabs: each stretch starts at the next tab stop, set or default (every half inch), as Word lays them out.
        cells: list[Cell] = []
        x = left
        for number, stretch in enumerate(stretches):
            width = len(stretch.strip()) * CHAR
            if number == 0:
                cells.append(Cell(x, x1, stretch))
                x += width
                continue
            stop = next(((x0 + pos, kind) for pos, kind in paragraph.stops if x0 + pos > x + 1), None)
            if stop is None:
                position = x0 + (int((x - x0) / 36.0) + 1) * 36.0
                stop = (position, "left")
            position, kind = stop
            position = min(position, x1)
            if kind in {"right", "decimal", "end"}:
                cells.append(Cell(x + SPACE, position, stretch, "right"))
                x = position
            elif kind == "center":
                cells.append(Cell(position - width / 2, position + width / 2, stretch, "centre"))
                x = position + width / 2
            else:
                cells.append(Cell(position, x1, stretch))
                x = position + width
        # Cells after the first end where the next begins, so the line's text is not set twice over.
        for here, after in zip(cells, cells[1:]):
            here.x1 = max(min(here.x1, after.x0 - SPACE), here.x0 + CHAR)
        self.page.row(cells, text=" | ".join(_flat(cell.text) for cell in cells if cell.text.strip()))

    def table(self, element: ElementTree.Element, x0: float, x1: float) -> None:
        grid = [_twips(column.get(f"{W}w")) for column in element.findall(f"{W}tblGrid/{W}gridCol")]
        rows = list(self._rows(element))
        if not rows:
            return
        columns = max(len(grid), max(sum(span for span, _ in row) + skip for skip, row in rows))
        grid = (grid + [0.0] * columns)[:columns]
        known = [width for width in grid if width > 0]
        fill = (sum(known) / len(known)) if known else (x1 - x0) / max(columns, 1)
        grid = [width if width > 0 else fill for width in grid]
        scale = min(1.0, (x1 - x0) / sum(grid)) if sum(grid) else 1.0
        edges = [x0]
        for width in grid:
            edges.append(edges[-1] + width * scale)
        for skip, cells in rows:
            column = skip
            boxes: list[tuple[list[list[Word]], list[str]]] = []
            for span, cell in cells:
                left, right = edges[min(column, columns)], edges[min(column + span, columns)]
                column += span
                # Each cell is set on its own, then the lines of the row's cells are put side by side.
                inner = _WordFile(self.bundle, self.relations, in_cell=True)
                inner.blocks(cell, left + CELL_PAD, max(right - CELL_PAD, left + CELL_PAD + 4 * CHAR))
                self.pictures += inner.pictures
                words = [word for page in inner.page.pages for word in page.words]
                boxes.append((_by_line(words), inner.page.text_lines))
            self._side_by_side(boxes)

    def _rows(self, table: ElementTree.Element):
        """Each row of a table as (grid columns skipped before it, [(columns spanned, cell)]); a merged-on cell is empty."""
        for child in table:
            if child.tag == f"{W}tr":
                yield self._row(child)
            elif child.tag in (f"{W}sdt", f"{W}customXml", f"{W}sdtContent"):
                yield from self._rows(child.find(f"{W}sdtContent") if child.tag == f"{W}sdt" else child)

    def _row(self, row: ElementTree.Element):
        before = row.find(f"{W}trPr/{W}gridBefore")
        skip = int(before.get(f"{W}val", "0")) if before is not None and before.get(f"{W}val", "").isdigit() else 0
        cells = []

        def gather(parent):
            for child in parent:
                if child.tag == f"{W}tc":
                    span = child.find(f"{W}tcPr/{W}gridSpan")
                    count = int(span.get(f"{W}val", "1")) if span is not None and span.get(f"{W}val", "").isdigit() else 1
                    merge = child.find(f"{W}tcPr/{W}vMerge")
                    continued = merge is not None and merge.get(f"{W}val", "continue") == "continue"
                    cells.append((max(count, 1), ElementTree.Element("empty") if continued else child))
                elif child.tag in (f"{W}sdt", f"{W}customXml", f"{W}sdtContent"):
                    gather(child)

        gather(row)
        return skip, cells

    def _side_by_side(self, boxes) -> None:
        """Set a table row: line n of every cell on one line of the page."""
        depth = max((len(lines) for lines, _ in boxes), default=0)
        if not depth:
            return
        self.page.keep_together(depth)
        for index in range(depth):
            self.page.room_for_line()
            page = self.page.pages[-1]
            for lines, _ in boxes:
                if index < len(lines):
                    for word in lines[index]:
                        page.words.append(Word(text=word.text, x0=word.x0, x1=word.x1, top=round(self.page.y, 2),
                                               bottom=round(self.page.y + FONT, 2)))
            self.page.y += LINE
        texts = [" / ".join(line for line in text if line.strip()) for _, text in boxes]
        if any(texts):
            self.page.text_lines.append(" | ".join(texts))

    # ---- the whole file


def _headers(body: ElementTree.Element | None, relations: dict[str, str], kind: str) -> list[str]:
    """The header (or footer) part the document's first section uses: the first page's own if it has one."""
    section = next(body.iter(f"{W}sectPr"), None) if body is not None else None
    if section is None:
        return []
    references = {ref.get(f"{W}type", "default"): ref.get(f"{R}id") for ref in section.findall(f"{W}{kind}Reference")}
    wanted = references.get("first") if _on(section, f"{W}titlePg") and references.get("first") else references.get("default")
    return [relations[wanted]] if wanted in relations else []


def _by_line(words: list[Word]) -> list[list[Word]]:
    lines: dict[float, list[Word]] = {}
    for word in words:
        lines.setdefault(word.top, []).append(word)
    return [lines[top] for top in sorted(lines)]


def _main_part(bundle: zipfile.ZipFile) -> str:
    """The document's main part, as its package says ("word/document.xml" nearly always)."""
    data = _part(bundle, "_rels/.rels")
    if data:
        for rel in _xml(data).iter(f"{REL}Relationship"):
            if rel.get("Type", "").endswith("/officeDocument"):
                return rel.get("Target", "").lstrip("/")
    return "word/document.xml"


def _open_zip(path: Path, what: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise NotReadable(f"This is not a {what} file inside, though its name says so: it may be damaged, "
                          f"password-protected or an older format. Open it in {what} and save it again, or save it as a PDF.")


def read_word(path: Path) -> Layout:
    with _open_zip(path, "Word") as bundle:
        main = _main_part(bundle)
        data = _part(bundle, main)
        if data is None:
            raise NotReadable("This Word file has no document inside it: it may be damaged. Save it again, or as a PDF.")
        body = _xml(data).find(f"{W}body")
        relations = _relations(bundle, main)
        reader = _WordFile(bundle, relations)
        left, right = MARGIN, PAGE_WIDTH - MARGIN
        # A letterhead is often in the page header: it goes at the top of the first page, as it is printed.
        # A picture there is a logo, never the document.
        for part in _headers(body, relations, "header"):
            if header := _part(bundle, part):
                reader.relations = _relations(bundle, part)
                reader.blocks(_xml(header), left, right)
                reader.page.gap()
        reader.relations, reader.pictures = relations, []
        if body is not None:
            reader.blocks(body, left, right)
        pictures_in_body = reader.pictures
        for part in _headers(body, relations, "footer"):
            if footer := _part(bundle, part):
                reader.relations = _relations(bundle, part)
                reader.page.gap()
                reader.blocks(_xml(footer), left, right)
        reader.pictures = pictures_in_body
        pages, text = reader.page.finish()
        pictures = []
        for name in dict.fromkeys(reader.pictures):
            if (picture := _part(bundle, name)) and _big_enough(picture):
                pictures.append(picture)
    return Layout(pages=pages, text=text, pictures=pictures)


def _big_enough(data: bytes) -> bool:
    """A picture big enough to be a page (a scan or photo), not a logo or a signature."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            return min(image.size) >= SMALLEST_PICTURE
    except Exception:
        return False


# --------------------------------------------------------------------------- Excel


def read_sheets(path: Path) -> Layout:
    """A spreadsheet laid out as an invoice: each visible sheet with anything on it as a page, its cells as shown."""
    import openpyxl

    # A spreadsheet far bigger than an invoice is not loaded whole (twice) to find that out.
    if Path(path).stat().st_size > MOST_SHEET_BYTES:
        raise NotReadable("This spreadsheet is far bigger than an invoice, so it was not read as one.")
    try:
        quick = openpyxl.load_workbook(str(path), read_only=True)
        try:
            cells = sum((sheet.max_row or 0) * (sheet.max_column or 0) for sheet in quick.worksheets)
        finally:
            quick.close()
    except Exception:
        cells = 0
    if cells > 4 * MOST_CELLS:
        raise NotReadable("This spreadsheet is far bigger than an invoice, so it was not read as one.")
    try:
        shown = openpyxl.load_workbook(str(path), data_only=True)
    except Exception as error:
        raise NotReadable(f"This spreadsheet could not be opened ({type(error).__name__}): it may be damaged or "
                          "password-protected. Open it in Excel and save it again, or save it as a PDF.")
    uncalculated = 0
    try:
        formulas = openpyxl.load_workbook(str(path), data_only=False)
    except Exception:
        formulas = None
    page = _Typesetter()
    try:
        for sheet in shown.worksheets:
            if sheet.sheet_state != "visible":
                continue
            raw = formulas[sheet.title] if formulas is not None and sheet.title in formulas.sheetnames else None
            laid, missing = _lay_out_sheet(sheet, raw, page)
            uncalculated += missing
            if laid:
                page.page_break()
        pictures = _sheet_pictures(path)
    finally:
        shown.close()
        if formulas is not None:
            formulas.close()
    pages, text = page.finish()
    note = ""
    if uncalculated:
        note = (f"{uncalculated} of its cells are formulas that were never worked out (the file was made by a program, "
                "not saved from Excel), so their amounts are blank. Open it in Excel, save it, and add it again.")
    return Layout(pages=pages, text=text, pictures=pictures, note=note)


def _sheet_pictures(path: Path) -> list[bytes]:
    with zipfile.ZipFile(path) as bundle:
        names = sorted(name for name in bundle.namelist() if name.startswith("xl/media/"))
        return [picture for name in names if (picture := _part(bundle, name)) and _big_enough(picture)]


def _print_area(sheet) -> tuple[int, int, int, int] | None:
    """(first column, first row, last column, last row) of the sheet's print area, if it has one."""
    from openpyxl.utils.cell import range_boundaries

    try:
        area = sheet.print_area
        if not area:
            return None
        first = (area[0] if isinstance(area, (list, tuple)) else str(area).split(",")[0]).split("!")[-1].replace("$", "")
        return range_boundaries(first)
    except Exception:
        return None


def _lay_out_sheet(sheet, raw, page: _Typesetter) -> tuple[bool, int]:
    """Set one sheet's cells on the page. Returns (anything set, how many formulas have no worked-out value)."""
    from openpyxl.utils.cell import column_index_from_string

    if sheet.max_row * sheet.max_column > 4 * MOST_CELLS:
        raise NotReadable("This spreadsheet is far bigger than an invoice, so it was not read as one.")
    area = _print_area(sheet)
    first_col, first_row, last_col, last_row = area or (sheet.min_column, sheet.min_row, sheet.max_column, sheet.max_row)
    last_col, last_row = min(last_col, sheet.max_column), min(last_row, sheet.max_row)
    hidden_cols = set()
    widths: dict[int, float] = {}
    default = getattr(sheet.sheet_format, "defaultColWidth", None) or 8.43
    for key, dimension in sheet.column_dimensions.items():
        try:
            low = dimension.min or column_index_from_string(key)
        except ValueError:
            continue
        high = dimension.max or low
        for column in range(low, min(high, last_col) + 1):
            if dimension.hidden:
                hidden_cols.add(column)
            if dimension.width:
                widths[column] = float(dimension.width)
    columns = [column for column in range(first_col, last_col + 1) if column not in hidden_cols]
    if not columns:
        return False, 0
    points = {column: widths.get(column, default) * 5.25 + 3.75 for column in columns}
    scale = min(1.0, (PAGE_WIDTH - 2 * MARGIN) / sum(points.values()))
    edges: dict[int, tuple[float, float]] = {}
    x = MARGIN
    for column in columns:
        edges[column] = (x, x + points[column] * scale)
        x += points[column] * scale

    merged: dict[tuple[int, int], tuple[int, int]] = {}      # top-left (row, column) -> (last row, last column)
    covered: set[tuple[int, int]] = set()
    for block in sheet.merged_cells.ranges:
        merged[(block.min_row, block.min_col)] = (block.max_row, block.max_col)
        covered |= {(r, c) for r in range(block.min_row, block.max_row + 1)
                    for c in range(block.min_col, block.max_col + 1)} - {(block.min_row, block.min_col)}

    missing = 0
    anything = False
    blank_run = 0
    headings: dict[int, str] = {}         # the heading over each column of the table being read
    for row in range(first_row, last_row + 1):
        dimension = sheet.row_dimensions.get(row)
        if dimension is not None and dimension.hidden:
            continue
        present: list[tuple[int, object]] = []
        for column in columns:
            if (row, column) in covered:
                continue
            cell = sheet.cell(row=row, column=column)
            if cell.value is None and raw is not None:
                formula = raw.cell(row=row, column=column).value
                if isinstance(formula, str) and formula.startswith("="):
                    missing += 1
            if cell.value is not None and str(cell.value).strip():
                present.append((column, cell))
        words = [str(cell.value) for _, cell in present if isinstance(cell.value, str)]
        if len(words) >= 2 and len(words) == len(present):
            headings = {column: str(cell.value) for column, cell in present}      # a table's heading row
        totals_row = any(_TOTAL_LABEL.match(word.strip()) for word in words)
        filled: list[tuple[int, object, str]] = []
        for column, cell in present:
            # A number in General format under a money heading, or on a total line, is money: shown with its cents,
            # as the bill would print it ("360.00", not "360").
            money = totals_row or bool(_MONEY_HEADING.search(headings.get(column, "")))
            text = _shown(cell.value, cell.number_format, money=money)
            if text.strip():
                filled.append((column, cell, text))
        if not filled:
            blank_run += 1
            continue
        if blank_run and anything:
            page.gap(min(blank_run, 2) * 0.5)
        blank_run = 0
        cells: list[Cell] = []
        texts: list[str] = []
        for index, (column, cell, text) in enumerate(filled):
            last_column = merged.get((row, column), (row, column))[1]
            span = [c for c in columns if column <= c <= last_column] or [column]
            left, right = edges[span[0]][0], edges[span[-1]][1]
            number = isinstance(cell.value, (int, float, Decimal, dt.date, dt.datetime)) and not isinstance(cell.value, bool)
            horizontal = (cell.alignment.horizontal or "general") if cell.alignment is not None else "general"
            align = ("right" if horizontal == "right" or (horizontal == "general" and number) else
                     "centre" if horizontal in {"center", "centerContinuous"} else "left")
            wrap = bool(cell.alignment is not None and cell.alignment.wrap_text)
            if not wrap and not number:
                # Text that does not fit runs on over empty cells beside it, as Excel shows it.
                if align == "left":
                    following = [c for c, _, _ in filled[index + 1:]]
                    stop = following[0] if following else None
                    right = edges[stop][0] - SPACE if stop is not None else PAGE_WIDTH - MARGIN
                elif align == "right":
                    before = [c for c, _, _ in filled[:index]]
                    left = edges[before[-1]][1] + SPACE if before else MARGIN
            cells.append(Cell(left + 2, max(right - 2, left + 2 + CHAR), text, align))
            texts.append(_flat(text))
        page.row(cells, text=" | ".join(texts))
        anything = True
    return anything, missing


# --------------------------------------------------------------------------- a cell as it is shown

# The currency a format's "[$$-409]" names by its locale: the sign alone would not say which dollar.
_LOCALE_DOLLARS = {"409": "US$", "1009": "CA$", "c0c": "CA$", "c09": "A$", "1409": "NZ$", "80a": "MX$",
                   "c04": "HK$", "3c09": "HK$", "1004": "S$", "4809": "S$"}
_SECTION_SPLIT = re.compile(r';(?=(?:[^"]*"[^"]*")*[^"]*$)')


_MONEY_HEADING = re.compile(r"\b(amount|total|price|rate|cost|fee|charge|subtotal|balance|montant|prix|tax|hst|gst|due|"
                            r"paid|value|extension|line total)\b", re.IGNORECASE)
_TOTAL_LABEL = re.compile(r"^(sub\s*-?\s*total|total|tax|hst|gst|pst|qst|tps|tvq|vat|amount due|balance due|grand total|"
                          r"sous-total|montant)\b", re.IGNORECASE)


def _shown(value, number_format: str | None, money: bool = False) -> str:
    """A cell's value as Excel shows it, near enough: amounts with their decimals and sign, dates as YYYY-MM-DD."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, dt.datetime):
        if value.date() == dt.date(1899, 12, 30) or value.date() == dt.date(1899, 12, 31):
            return value.strftime("%H:%M")
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, dt.time):
        return value.strftime("%H:%M")
    if isinstance(value, (int, float, Decimal)):
        # To Excel's own 15 digits: a total worked out by a formula is saved as 65.300000000000011, shown as 65.3.
        number = Decimal(f"{value:.15g}") if isinstance(value, float) else Decimal(value)
        if money and (number_format or "General").strip().lower() in {"general", ""} and number.as_tuple().exponent >= -2:
            return f"{number:.2f}"
        return _number(number, number_format or "General")
    # A line break typed in a cell (Alt+Enter) is a line break; Excel's escaped carriage return is not shown.
    return printable(str(value).replace("_x000D_", "").replace("\r\n", "\n").replace("\r", "\n"))


def _number(value: Decimal, number_format: str) -> str:
    sections = _SECTION_SPLIT.split(number_format)
    negative = value < 0
    signed_by_format = negative and len(sections) > 1 and bool(sections[1].strip())
    section = sections[1] if signed_by_format else sections[0]
    plain = re.sub(r'"[^"]*"|_.|\*.', "", section)                # literal text, spacing and fill characters
    plain = re.sub(r"\\(.)", r"\1", plain)                          # an escaped character is shown as itself
    plain = re.sub(r"\[(?!\$)[^\]]*\]", "", plain)                 # colours and conditions, not a currency
    if section.strip().lower() in {"general", ""} or not re.search(r"[0#?]", plain):
        if value == value.to_integral_value():
            text = f"{abs(value):.0f}"
        elif abs(value).as_tuple().exponent >= -2:
            text = f"{abs(value):.2f}"
        else:
            text = f"{abs(value).normalize():f}"
        return f"-{text}" if negative else text
    percent = "%" in plain
    if percent:
        value = value * 100
    decimals = len(m.group(1)) if (m := re.search(r"\.([0#?]+)", plain)) else 0
    grouped = bool(re.search(r"[0#?],[0#?]", plain))
    text = f"{abs(value):,.{decimals}f}" if grouped else f"{abs(value):.{decimals}f}"
    if percent:
        text += "%"
    sign = _format_sign(section)
    if sign:
        digits_at = re.search(r"[0#?]", re.sub(r'"[^"]*"|\[[^\]]*\]', lambda m: " " * len(m.group(0)), section))
        sign_at = section.find(sign[1])
        before = sign_at != -1 and digits_at is not None and sign_at < digits_at.start()
        symbol = sign[0]
        text = f"{symbol}{text}" if before and not symbol[-1:].isalpha() else (
            f"{symbol} {text}" if before else f"{text} {symbol}")
    if negative:
        bare = re.sub(r"\[[^\]]*\]", "", plain)          # the currency's own brackets say nothing of the sign
        if not signed_by_format or "-" in bare:
            text = f"-{text}"
        elif "(" in bare:
            text = f"({text})"
        # A format for negatives with neither shows the amount without a sign, and so is it here.
    return text


def _format_sign(section: str) -> tuple[str, str] | None:
    """The currency sign a number format prints, as (the sign to show, the text to find it by) or None."""
    if m := re.search(r"\[\$([^\]\-]*)(?:-([0-9A-Fa-f]+))?\]", section):
        sign, locale = m.group(1), (m.group(2) or "").lower().lstrip("0")
        if sign == "$" and locale in _LOCALE_DOLLARS:
            sign = _LOCALE_DOLLARS[locale]
        return (sign, m.group(0)) if sign else None
    if m := re.search(r'"([^"]*[$€£¥₹][^"]*)"', section):
        return m.group(1).strip(), m.group(0)
    if m := re.search(r"[$€£¥₹]", re.sub(r'"[^"]*"', "", section)):
        return m.group(0), m.group(0)
    return None


# --------------------------------------------------------------------------- is it one invoice?

# A Word or Excel file in a month's folder is more often a working paper (an aged payables list,
# a payroll register, a price list, a purchase order, a cost plan) than a bill. So it counts as a
# bill only when its own content says so: a heading such as "Invoice" or "Credit note", or an
# invoice number with its label, and an invoice number or a total due. Never from its folder.
_TITLE = re.compile(      # "Invoice", "Tax invoice", "Credit note", or "<company>: employee expense claim"
    r"^(?:.*?[:\-\u2013\u2014]\s+)?(?:(?:tax|commercial|sales|final|interim|pro[\s-]?forma)\s+)?(?:invoice|credit\s+(?:note|memo)|debit\s+note|"
    r"facture|note\s+de\s+cr[ée]dit|bill|your\s+bill|statement\s+of\s+account|(?:employee\s+)?expense\s+(?:claim|report)"
    r"(?:\s+form)?)$", re.IGNORECASE)
_NUMBER_LABEL = re.compile(r"^(?:invoice|bill|credit\s+(?:note|memo)|facture)\s*(?:number|no\.?|num\.?|#|n[o°º]\.?)\s*[:#]?$",
                           re.IGNORECASE)
_LABELLED_NUMBER = re.compile(r"^(?:invoice|bill|credit\s+(?:note|memo)|facture)\s*(?:number|no\.?|num\.?|#|n[o°º]\.?)\s*[:#]?\s*"
                              r"[A-Za-z0-9][\w\-/]*\d[\w\-/]*$", re.IGNORECASE)
_COLUMN_OF_NUMBERS = re.compile(r"^(?:invoice|inv\.?|bill|document|reference|ref\.?)\s*(?:number|no\.?|num\.?|#)$", re.IGNORECASE)
_TOTAL_DUE = re.compile(r"^(?:total(?:\s+(?:due|amount\s+due|payable|claimed|to\s+pay))?|amount\s+due|balance\s+due|grand\s+total|"
                        r"invoice\s+total|montant\s+d[uû]|total\s+[àa]\s+payer|solde\s+d[uû])\b", re.IGNORECASE)
_AN_AMOUNT = re.compile(r"\d[.,']?\d*[.,]\d{2}(?!\d)")
_A_NUMBER = re.compile(r"^[A-Za-z0-9][\w\-/]*\d[\w\-/]*$")     # one invoice number in its column: 'INV-1042', '10234'


def why_not_one_invoice(layout: Layout) -> str:
    """"" when a typed Word or Excel file is one invoice (or credit note, statement of account or expense claim) by its
    own content; otherwise, in a sentence, why it is not counted as one."""
    lines = [[cell.strip() for cell in line.split(" | ")] for line in layout.text.splitlines() if line.strip()]
    pieces = [[piece.strip(" :") for cell in line for piece in cell.split(" / ")] for line in lines]
    titled = any(_TITLE.match(piece) for line in pieces[:15] for piece in line)
    statement = any(re.match(r"statement\s+of\s+account$", piece, re.IGNORECASE) for line in pieces[:15] for piece in line)
    numbered = any(_LABELLED_NUMBER.match(piece) for line in pieces for piece in line) or any(
        _NUMBER_LABEL.match(here) and re.search(r"\d", after) for line in pieces for here, after in zip(line, line[1:]))
    totalled = any(_TOTAL_DUE.match(piece) and _AN_AMOUNT.search(" ".join(line)) for line in pieces for piece in line)
    # A table with a column of invoice numbers, row after row, lists invoices: it is not one. One invoice's own
    # row of headings ('Invoice # | Date | Customer ID | Terms') has a single number under it, then its item table.
    listing = False
    for index, line in enumerate(lines):
        column = next((at for at, cell in enumerate(line) if _COLUMN_OF_NUMBERS.match(cell.strip(" :"))), None)
        if len(line) < 3 or column is None:
            continue
        numbers = set()
        for after in lines[index + 1:index + 8]:
            if len(after) >= 2 and not any(re.search(r"\d", cell) for cell in after):
                break            # the headings of another table: the one under these has ended
            if len(after) >= 3 and column < len(after) and _A_NUMBER.match(after[column]):
                numbers.add(after[column].upper())
        if len(numbers) >= 2:
            listing = True
            break
    if listing and not statement:
        return ("It lists several invoices in a table (a column of invoice numbers), so it is taken for a working paper or "
                "a report, not a bill, and is not counted.")
    if (titled or numbered) and (numbered or totalled):
        return ""
    advice = (" If it is a bill, save it as a PDF into the month's invoices folder and process the month again.")
    if titled:
        return "It is headed as an invoice but shows neither an invoice number nor a total due, so it is not counted." + advice
    return ("Nothing in it says it is a bill (a heading such as Invoice or Credit note, or an invoice number), so it is "
            "taken for a working paper and not counted." + advice)


# --------------------------------------------------------------------------- pictures of the pages


def page_pictures(path: Path) -> list:
    """The file as pictures: its pasted-in scans or photos if that is what it is, otherwise its words drawn on pages.

    For the screen that shows a document beside its numbers, and for OCR of a file that is pictures.
    """
    from PIL import Image

    from .ocr import _plain_rgb

    layout = read(path)
    if is_pictures(layout):
        images = []
        for data in layout.pictures:
            with Image.open(io.BytesIO(data)) as image:
                images.append(_plain_rgb(image))
        return images
    return [draw(page) for page in layout.pages]


def is_pictures(layout: Layout) -> bool:
    """A file whose content is pictures (a scan pasted into Word), with next to no typed words of its own."""
    return bool(layout.pictures) and layout.words < TYPED_PAGE_WORDS


def draw(page: Page, scale: float = 2.0):
    """A page of words drawn as a picture: plain, but each line's words where the readers found them.

    The words of one stretch (a cell, a paragraph) are drawn as one string, from where the
    stretch starts; an amount is drawn to end where the stretch ends, as it is aligned.
    """
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (round(page.width * scale), round(page.height * scale)), "white")
    pen = ImageDraw.Draw(image)
    for row in page.rows():
        stretch: list[Word] = []
        for word in row + [None]:
            if word is not None and stretch and word.x0 - stretch[-1].x1 <= SPACE * 1.6:
                stretch.append(word)
                continue
            if stretch:
                _draw_stretch(pen, stretch, scale)
            stretch = [word] if word is not None else []
    return image


def _draw_stretch(pen, words: list[Word], scale: float) -> None:
    text = " ".join(word.text for word in words)
    room = (words[-1].x1 - words[0].x0) * scale
    natural = (len(text) * CHAR) * scale
    size = FONT * scale * min(1.0, max(room / natural, 0.35) if natural else 1.0)
    font = _font(round(size, 1))
    width = pen.textlength(text, font=font)
    left = words[0].x0 * scale
    if all(_NUMBERISH.fullmatch(word.text) for word in words):
        left = max(words[-1].x1 * scale - width, 0)          # an amount or a quantity, aligned on its right
    pen.text((left, words[0].top * scale), text, fill="black", font=font)


_FONTS: dict[float, object] = {}
_NUMBERISH = re.compile(r"[(\-]?(?:[A-Z]{0,3}[$€£¥])?[\d.,' ]*\d[\d.,']*%?[€£¥$)]?-?|[A-Z]{3}|[$€£¥]")


def _font(size: float):
    """A font with the euro, pound and yen signs in it: the computer's Arial if it has one, else Pillow's own."""
    from PIL import ImageFont

    if size not in _FONTS:
        found = None
        for name in ("Arial.ttf", "arial.ttf", "Arial Unicode.ttf", "DejaVuSans.ttf", "Helvetica.ttc"):
            try:
                found = ImageFont.truetype(name, size)
                break
            except OSError:
                continue
        if found is None:
            try:
                found = ImageFont.load_default(size=size)
            except TypeError:
                found = ImageFont.load_default()
        _FONTS[size] = found
    return _FONTS[size]
