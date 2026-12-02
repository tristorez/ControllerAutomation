"""Turn the tool's Markdown documents into PDFs for the handover folder, or refuse to.

Only what the documents use is understood: headings, paragraphs, bold, italic, inline code,
links, bullet and numbered lists (nested by indentation, with paragraphs inside an item), pipe
tables and fenced code blocks. Anything else stops the build with the file and the line: a
client's PDF must never quietly lose a table or a list because someone wrote it another way.
So does a character the PDF's fonts cannot show.

After a PDF is written, its text is read back, and every heading, paragraph, list item, table
cell and line of code is looked for in it. Anything missing stops the build too.

reportlab and pdfplumber are the tool's own packages. They are imported only here, when a PDF is
made, so ``tools/package.py --system`` still runs on a plain Python.
"""

from __future__ import annotations

import html
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ENCODING = "cp1252"          # what the PDF's standard fonts (Helvetica, Courier) can show
CODE_LINE = 100              # longer lines of code are wrapped at a space, or cut, to fit the page
FOOTER_HEIGHT = 45           # points at the foot of each page holding the footer, below the bottom margin
MARGIN = 2 * 72 / 2.54       # the left and right margins: 2 cm, in points


class CannotRender(ValueError):
    """A construct the renderer does not understand, with the file and line it is on."""


@dataclass
class Block:
    kind: str                                   # heading, paragraph, list, table, code
    line: int
    level: int = 0                              # a heading's level
    text: str = ""                              # a heading's or paragraph's Markdown text
    items: list = field(default_factory=list)   # a list's items: each a list of Blocks
    ordered: bool = False
    start: int = 1
    rows: list = field(default_factory=list)    # a table's rows of cell texts, the header first
    align: list = field(default_factory=list)   # a table's column alignments: LEFT or RIGHT
    code: list = field(default_factory=list)    # a code block's lines


LIST_ITEM = re.compile(r"^( *)([-*+]|\d{1,3}[.)])( +)(\S.*)$")
HEADING = re.compile(r"^(#{1,4}) +(\S.*?)\s*#*\s*$")
TABLE_RULE = re.compile(r"^\|? *:?-{3,}:? *(\| *:?-{3,}:? *)*\|? *$")
RULE = re.compile(r"^ *([-*_])( *\1){2,} *$")
BARE_TABLE_RULE = re.compile(r"^ *:?-{3,}:? *(\| *:?-{3,}:? *)+\|? *$")   # a table's |---| row without its outer pipes


def parse(text: str, source: str) -> list[Block]:
    """The document's blocks, or CannotRender naming the first thing that is not understood."""
    lines = [(number, line.rstrip()) for number, line in enumerate(text.splitlines(), start=1)]
    for number, line in lines:
        if "\t" in line:
            raise CannotRender(f"{source} line {number}: a tab. Use spaces.")
        bad = [c for c in line if not c.encode(ENCODING, "ignore")]
        if bad:
            raise CannotRender(f"{source} line {number}: {''.join(sorted(set(bad)))!r} cannot be shown in the PDF's "
                               "fonts. Use a plain character instead.")
    return _blocks(lines, source)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _next_filled(lines, k: int) -> int:
    """The first line from ``k`` on that is not blank (``len(lines)`` when there is none)."""
    while k < len(lines) and not lines[k][1].strip():
        k += 1
    return k


def _starts_block(line: str) -> bool:
    """A line that ends the paragraph before it. As on GitHub, only a numbered item 1 interrupts a paragraph:
    a wrapped line that happens to begin "13. " stays in its paragraph."""
    stripped = line.strip()
    item = LIST_ITEM.match(line)
    interrupts = bool(item) and (not item.group(2)[0].isdigit() or item.group(2)[:-1] == "1")
    return bool(HEADING.match(stripped) or stripped.startswith(("```", "~~~", "|", ">")) or interrupts)


def _refuse_bare_table(lines, i: int, source: str) -> None:
    """A table written without the pipes at the ends of its rows, which GitHub shows as a table."""
    number, line = lines[i]
    if "|" in line and i + 1 < len(lines) and BARE_TABLE_RULE.match(lines[i + 1][1]):
        raise CannotRender(f"{source} line {number}: a table must start and end each row with |, as in "
                           "| Status | Use it when |.")


def _refuse_construct(number: int, line: str, source: str) -> None:
    stripped = line.strip()
    if stripped.startswith("~~~"):
        raise CannotRender(f"{source} line {number}: a code block fenced with ~~~ is not understood. Use ```.")
    if stripped.startswith(">"):
        raise CannotRender(f"{source} line {number}: a quotation ('>') is not understood.")
    if re.match(r"<[A-Za-z!/]", stripped):
        raise CannotRender(f"{source} line {number}: HTML is not understood.")
    if RULE.match(line):
        raise CannotRender(f"{source} line {number}: a horizontal rule is not understood.")
    if re.match(r"^\[[^\]]+\]: ", stripped):
        raise CannotRender(f"{source} line {number}: a link defined by reference is not understood.")
    if stripped.startswith("#") and not HEADING.match(stripped):
        raise CannotRender(f"{source} line {number}: a heading needs one to four '#' and a space before its text.")


def _blocks(lines: list[tuple[int, str]], source: str) -> list[Block]:
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        number, line = lines[i]
        if not line.strip():
            i += 1
            continue
        _refuse_construct(number, line, source)
        stripped = line.strip()
        if stripped.startswith("```"):
            i = _code(lines, i, source, blocks)
            continue
        if _indent(line) >= 4 and not LIST_ITEM.match(line):
            raise CannotRender(f"{source} line {number}: text indented four spaces is not understood here. Use a "
                               "fenced code block (```) for code, or indent it under a list item.")
        _refuse_bare_table(lines, i, source)
        heading = HEADING.match(stripped)
        if heading:
            blocks.append(Block("heading", number, level=len(heading.group(1)), text=heading.group(2)))
            i += 1
            continue
        if stripped.startswith("|"):
            i = _table(lines, i, source, blocks)
            continue
        if LIST_ITEM.match(line):
            i = _list(lines, i, source, blocks)
            continue
        i = _paragraph(lines, i, source, blocks)
    return blocks


def _code(lines, i, source, blocks) -> int:
    number, opening = lines[i]
    indent = _indent(opening)
    code = []
    j = i + 1
    while j < len(lines):
        if lines[j][1].strip() == "```":
            blocks.append(Block("code", number, code=code))
            return j + 1
        text = lines[j][1]
        code.append(text[min(indent, _indent(text)):])
        j += 1
    raise CannotRender(f"{source} line {number}: a code block that is never closed with ```.")


def _cells(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    cells, current, escaped = [], "", False
    for char in inner:
        if char == "|" and not escaped:
            cells.append(current.strip())
            current = ""
        else:
            current += char
        escaped = char == "\\" and not escaped
    cells.append(current.strip())
    return [cell.replace("\\|", "|") for cell in cells]


def _table(lines, i, source, blocks) -> int:
    number = lines[i][0]
    rows_text = []
    j = i
    while j < len(lines) and lines[j][1].strip().startswith("|"):
        rows_text.append(lines[j])
        j += 1
    if len(rows_text) < 2 or not TABLE_RULE.match(rows_text[1][1].strip()):
        raise CannotRender(f"{source} line {number}: a table needs a header row and a |---| row under it.")
    header = _cells(rows_text[0][1])
    rule = _cells(rows_text[1][1])
    if len(rule) != len(header):
        raise CannotRender(f"{source} line {rows_text[1][0]}: the |---| row has {len(rule)} columns, the header "
                           f"{len(header)}.")
    rows = [header]
    for row_number, row in rows_text[2:]:
        cells = _cells(row)
        if len(cells) != len(header):
            raise CannotRender(f"{source} line {row_number}: a table row with {len(cells)} cells under a header of "
                               f"{len(header)}.")
        rows.append(cells)
    align = ["RIGHT" if cell.endswith(":") and not cell.startswith(":") else "LEFT" for cell in rule]
    blocks.append(Block("table", number, rows=rows, align=align))
    return j


def _paragraph(lines, i, source, blocks) -> int:
    number = lines[i][0]
    parts = []
    j = i
    while j < len(lines) and lines[j][1].strip():
        line_number, line = lines[j]
        if j > i:
            if re.match(r"^ *(=+|-+) *$", line):
                raise CannotRender(f"{source} line {line_number}: an underlined heading is not understood. Use '#'.")
            if _starts_block(line):
                break
            _refuse_construct(line_number, line, source)
        _refuse_bare_table(lines, j, source)
        parts.append(line.strip())
        j += 1
    blocks.append(Block("paragraph", number, text=" ".join(parts)))
    return j


def _list(lines, i, source, blocks) -> int:
    """A list and everything indented under its items: paragraphs, code and lists inside them."""
    first = LIST_ITEM.match(lines[i][1])
    base = len(first.group(1))
    ordered = first.group(2)[0].isdigit()
    block = Block("list", lines[i][0], ordered=ordered, start=int(first.group(2)[:-1]) if ordered else 1)
    j = i
    while j < len(lines):
        number, line = lines[j]
        if not line.strip():
            k = _next_filled(lines, j)
            same = k < len(lines) and LIST_ITEM.match(lines[k][1])
            if same and len(same.group(1)) == base and same.group(2)[0].isdigit() == ordered:
                j = k
                continue
            break
        item = LIST_ITEM.match(line)
        if not item or len(item.group(1)) != base or item.group(2)[0].isdigit() != ordered:
            break
        if re.match(r"\[[ xX]\] ", item.group(4)):
            raise CannotRender(f"{source} line {number}: a check-box list item ('- [ ]') is not understood.")
        content = len(item.group(1)) + len(item.group(2)) + len(item.group(3))
        inside = [(number, item.group(4))]
        k = j + 1
        while k < len(lines):
            line_number, text = lines[k]
            if not text.strip():
                m = _next_filled(lines, k)
                if m < len(lines) and _indent(lines[m][1]) > base and not (
                        LIST_ITEM.match(lines[m][1]) and _indent(lines[m][1]) == base):
                    inside.extend((n, "") for n, _ in lines[k:m])
                    k = m
                    continue
                break
            if _indent(text) <= base:
                if LIST_ITEM.match(text) or _starts_block(text):
                    break
                raise CannotRender(f"{source} line {line_number}: a line under a list item that is not indented "
                                   "under it. Indent it to the item's text, or leave a blank line before it.")
            inside.append((line_number, text[min(content, _indent(text)):]))
            k += 1
        block.items.append(_blocks(inside, source))
        j = k
    blocks.append(block)
    return j


# --------------------------------------------------------------------------- inline text


def inline(text: str, source: str, number: int) -> str:
    """Markdown text as reportlab's paragraph markup."""
    out = []
    for part in re.split(r"(`[^`]+`)", text):
        if len(part) > 1 and part.startswith("`") and part.endswith("`"):
            out.append(f'<font face="Courier">{html.escape(part[1:-1], quote=False)}</font>')
            continue
        if "`" in part:
            raise CannotRender(f"{source} line {number}: a ` with no closing `.")
        if "![" in part:
            raise CannotRender(f"{source} line {number}: an image is not understood.")
        if re.search(r"\[\^|\]\[", part):
            raise CannotRender(f"{source} line {number}: a footnote or a link by reference is not understood.")
        part = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|])", lambda m: f"\x00{ord(m.group(1))}\x00", part)
        if re.search(r"\*{3,}|_{3,}", part):
            raise CannotRender(f"{source} line {number}: three or more * or _ in a row are not understood. Use ** for "
                               "bold and * for italic, one at a time.")
        if "__" in part:
            raise CannotRender(f"{source} line {number}: two underscores (as in __word__) are not understood. Use ** "
                               "for bold, and put a name such as __init__ in backticks.")
        part = html.escape(part, quote=False)
        part = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
                      lambda m: f'<link href="{html.escape(m.group(2))}" color="#1F4E79">{m.group(1)}</link>', part)
        part = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", part)
        part = re.sub(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", part)
        part = re.sub(r"(?<![\w])_(?=\S)(.+?)(?<=\S)_(?![\w])", r"<i>\1</i>", part)
        if "**" in part or re.search(r"(?<![\w\s])\*|\*(?![\s\w])", part.replace("<b>", "").replace("</b>", "")):
            raise CannotRender(f"{source} line {number}: a * or ** that does not open and close: {text[:60]!r}")
        part = re.sub("\x00(\\d+)\x00", lambda m: html.escape(chr(int(m.group(1))), quote=False), part)
        out.append(part)
    return "".join(out)


def plain(markup: str) -> str:
    """What a reader sees of some markup: the text without the tags."""
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


# --------------------------------------------------------------------------- the PDF


def render(text: str, source: str, target: Path) -> list[tuple[int, str, str]]:
    """Write ``text`` (Markdown from ``source``) as a PDF at ``target``. Returns what must be found in it."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import (ListFlowable, ListItem, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    blocks = parse(text, source)
    ink = colors.HexColor("#1F2933")
    accent = colors.HexColor("#1F4E79")
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=10, leading=14, textColor=ink, spaceAfter=6)
    headings = {
        1: ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=accent,
                          spaceBefore=4, spaceAfter=10, keepWithNext=1),
        2: ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=13.5, leading=17, textColor=accent,
                          spaceBefore=12, spaceAfter=6, keepWithNext=1),
        3: ParagraphStyle("h3", parent=body, fontName="Helvetica-Bold", fontSize=11.5, leading=15, spaceBefore=10,
                          spaceAfter=4, keepWithNext=1),
        4: ParagraphStyle("h4", parent=body, fontName="Helvetica-Bold", fontSize=10.5, leading=14, spaceBefore=8,
                          spaceAfter=3, keepWithNext=1),
    }
    cell = ParagraphStyle("cell", parent=body, fontSize=8.8, leading=11.5, spaceAfter=0)
    cell_right = ParagraphStyle("cell_right", parent=cell, alignment=TA_RIGHT)
    head = ParagraphStyle("head", parent=cell, fontName="Helvetica-Bold")
    code = ParagraphStyle("code", parent=body, fontName="Courier", fontSize=7.6, leading=9.8, spaceBefore=2,
                          spaceAfter=8, leftIndent=8, alignment=TA_LEFT)
    width = letter[0] - 4 * cm
    expected: list[tuple[int, str, str]] = []

    def paragraph(markup: str, style, line: int):
        """A paragraph of the PDF, or CannotRender naming the line if reportlab cannot read its markup."""
        try:
            return Paragraph(markup, style)
        except ValueError as error:
            raise CannotRender(f"{source} line {line}: its bold, italic or link marks do not open and close in "
                               "order. Close the one opened last first.") from error

    def table(block: Block, width: float):
        rows, shown = [], []
        for r, row in enumerate(block.rows):
            paragraphs, seen = [], []
            for c, text in enumerate(row):
                line = block.line + (r + 1 if r else 0)
                markup = inline(text, source, line)
                style = head if r == 0 else (cell_right if block.align[c] == "RIGHT" else cell)
                paragraphs.append(paragraph(markup, style, line))
                seen.append(plain(markup))
                if seen[-1].strip():
                    expected.append((block.line, f"cell {block.line} {r}", seen[-1]))
            rows.append(paragraphs)
            shown.append(seen)
        # Each column is at least as wide as its longest word (a word cannot wrap, and one wider than its
        # column is cut off), and shares out what is left by how much text it holds.
        columns = len(block.rows[0])
        narrowest, weights = [], []
        for c in range(columns):
            texts = [row[c] for row in shown]
            longest_word = max((stringWidth(word, "Helvetica-Bold", 8.8) for text in texts for word in text.split()),
                               default=0)
            narrowest.append(longest_word + 10)
            weights.append(min(max(max(len(text) for text in texts), 6), 70))
        spare = width - sum(narrowest)
        if spare < 0:
            raise CannotRender(f"{source} line {block.line}: this table's words are too long to fit across the page.")
        widths = [narrowest[c] + spare * weights[c] / sum(weights) for c in range(columns)]
        flowable = Table(rows, colWidths=widths, repeatRows=1)
        flowable.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF4")),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#C5CED8")),
            ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#C5CED8")),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        return flowable

    def flow(block_list: list[Block], depth: int) -> list:
        made = []
        for block in block_list:
            if block.kind in {"heading", "paragraph"}:
                markup = inline(block.text, source, block.line)
                made.append(paragraph(markup, headings[block.level] if block.kind == "heading" else body, block.line))
                expected.append((block.line, "text", plain(markup)))
            elif block.kind == "code":
                shown = "\n".join(_wrap(line) for line in block.code)
                made.append(Preformatted(shown, code))
                expected.extend((block.line, "text", line) for line in block.code if line.strip())
            elif block.kind == "table":
                made.append(table(block, width - 18 * depth))
                made.append(Spacer(1, 6))
            elif block.kind == "list":
                items = [ListItem(flow(item, depth + 1) or [Spacer(1, 1)]) for item in block.items]
                options = {"bulletType": "1", "start": block.start, "bulletFormat": "%s."} if block.ordered else {
                    "bulletType": "bullet", "start": "•" if depth == 0 else "-"}
                made.append(ListFlowable(items, leftIndent=16, bulletFontName="Helvetica", bulletFontSize=9.5,
                                         bulletColor=ink, **options))
                made.append(Spacer(1, 3))
        return made

    story = flow(blocks, 0)
    title = next((plain(inline(b.text, source, b.line)) for b in blocks if b.kind == "heading"), target.stem)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#6B7785"))
        canvas.drawString(2 * cm, 1.2 * cm, title)
        canvas.drawRightString(letter[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
        canvas.restoreState()

    target.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(str(target), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                                 topMargin=1.8 * cm, bottomMargin=2 * cm, title=title, author="Month-end tool")
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return expected


def _wrap(line: str) -> str:
    """A long line of code, broken at spaces (or cut) so it fits the page."""
    pieces = []
    while len(line) > CODE_LINE:
        cut = line.rfind(" ", 0, CODE_LINE)
        cut = cut if cut > CODE_LINE // 2 else CODE_LINE
        pieces.append(line[:cut])
        line = "    " + line[cut:].lstrip()
    pieces.append(line)
    return "\n".join(pieces)


# --------------------------------------------------------------------------- reading it back


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+|[^\w\s]", text)


def check(target: Path, expected: list[tuple[int, str, str]], source: str) -> None:
    """Read the PDF back: every heading, paragraph, list item, table cell and line of code must be in it."""
    import pdfplumber

    with pdfplumber.open(str(target)) as pdf:
        # Nothing may run off the page: a long line of code, or a table wider than the page.
        for number, page in enumerate(pdf.pages, start=1):
            outside = [c for c in page.chars if c["x0"] < MARGIN - 1 or c["x1"] > page.width - MARGIN + 1]
            if outside:
                sample = "".join(c["text"] for c in outside[:30])
                raise CannotRender(f"{source}: text runs past the margin on page {number} of the PDF: {sample!r}")
        # Leave out each page's footer (the title and page number), which would otherwise fall in the
        # middle of a paragraph that runs over a page.
        text = "\n".join(page.crop((0, 0, page.width, page.height - FOOTER_HEIGHT)).extract_text() or ""
                         for page in pdf.pages)
    squashed = _squash(text)
    tokens = _tokens(text)
    # A table's cells wrap side by side, so their words interleave line by line. Each cell's words
    # still keep their order, and all of a row's words come before the next row's: so each cell is
    # looked for from where its row can start at the earliest, which the row before it sets.
    table, row, row_start, row_ends = None, None, 0, []
    for line, kind, wanted in expected:
        if not kind.startswith("cell"):
            if _squash(wanted) not in squashed:
                raise CannotRender(f"{source} line {line}: this text is missing from the PDF: {wanted[:80]!r}")
            continue
        _, this_table, this_row = kind.split()
        if this_table != table:
            table, row, row_start, row_ends = this_table, this_row, 0, []
        elif this_row != row:
            row, row_start, row_ends = this_row, max(row_ends, default=row_start), []
        found = _subsequence(_tokens(wanted), tokens, row_start)
        if found is None:
            raise CannotRender(f"{source} line {line}: a table cell is missing from the PDF: {wanted[:80]!r}")
        row_ends.append(found)


def _subsequence(wanted: list[str], tokens: list[str], start: int) -> int | None:
    i = start
    for token in wanted:
        while i < len(tokens) and tokens[i] != token:
            i += 1
        if i == len(tokens):
            return None
        i += 1
    return i


def make_pdf(text: str, source: str, target: Path) -> None:
    """Render, then check. Either the PDF holds every piece of the document, or the build stops."""
    expected = render(text, source, target)
    check(target, expected, source)


def main(argv: list[str] | None = None) -> int:
    """``python tools/mdpdf.py docs/ASSUMPTIONS.md Assumptions.pdf``: one document to one PDF, checked as a build checks it.

    This is how ``Assumptions.pdf`` at the top of the repository is remade after ``docs/ASSUMPTIONS.md``
    changes (``tests/test_handover.py`` says so when they differ). Run it from the top of the repository.
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("Usage: python tools/mdpdf.py <document.md> <file.pdf>", file=sys.stderr)
        return 2
    source, target = Path(args[0]), Path(args[1])
    partial = target.with_name(f".{target.name}.partial")       # the PDF is replaced only once it is made and checked
    try:
        make_pdf(source.read_text(encoding="utf-8"), source.as_posix(), partial)
        partial.replace(target)
    except (CannotRender, OSError) as error:
        partial.unlink(missing_ok=True)
        said = str(error) if isinstance(error, CannotRender) else f"{error.strerror or error} ({error.filename or source})."
        print(f"{said} {target} was not changed.", file=sys.stderr)
        return 1
    print(f"Made {target} from {source}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
