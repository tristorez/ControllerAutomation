"""The one-page vendor spend report, as a PDF for the operating partner.

Same content and column order as the "Vendor spend report" tab in Dana's workbook. It is
always exactly one page: the type shrinks a little first, then the exception list is
shortened with a pointer to the workbook, until everything fits.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle

from ..dates import tidy
from decimal import Decimal

from ..money import ZERO, fmt
from ..results import MonthResult

_DARK = colors.HexColor("#1F2937")       # text and the strong rules
_ACCENT = colors.HexColor("#1D3A5F")     # title and the rule under it
_RULE = colors.HexColor("#E4E7EC")       # light lines between rows
_SHADE = colors.HexColor("#F2F4F7")      # header rows, total row, figures band
_RED = colors.HexColor("#B42318")
_GREEN = colors.HexColor("#067647")
_GREY = colors.HexColor("#667085")

_WIDTH = 10.1   # inches across the page between the margins; every table spans exactly this

# (body font size, most exceptions shown): tried in order until the report fits on one page.
_FITS = [(8.0, 99), (7.5, 99), (7.25, 99), (7.0, 99), (7.0, 12), (6.75, 12), (6.5, 12), (6.5, 9), (6.0, 9), (6.0, 6),
         (5.5, 6), (5.5, 4)]


def write_report_pdf(result: MonthResult, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    clinic = "".join(ch for ch in (result.clinic.split()[0] if result.clinic else "Clinic") if ch.isalnum())
    path = out_dir / f"Vendor_Spend_Report_{clinic}_{result.month}.pdf"
    data = b""
    for size, most in _FITS:
        data, pages = _build(result, size, most)
        if pages == 1:
            break
    try:
        path.write_bytes(data)
    except PermissionError:
        path = out_dir / f"Vendor_Spend_Report_{clinic}_{result.month}_{dt.datetime.now():%H%M%S}.pdf"
        path.write_bytes(data)
    return path


def _clean(text) -> str:
    """Text safe for the PDF's built-in fonts and for reportlab's markup."""
    text = "" if text is None else tidy(str(text))
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.encode("cp1252", "replace").decode("cp1252")


def _build(result: MonthResult, size: float, most_exceptions: int) -> tuple[bytes, int]:
    report = result.report
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=size, leading=size * 1.25, textColor=_DARK)
    right = ParagraphStyle("right", parent=body, alignment=TA_RIGHT)
    head = ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", textColor=_DARK)
    head_right = ParagraphStyle("head_right", parent=head, alignment=TA_RIGHT)
    small = ParagraphStyle("small", parent=body, fontSize=size - 0.8, leading=(size - 0.8) * 1.22, textColor=_GREY)
    section = ParagraphStyle("section", parent=head, fontSize=size + 1, leading=(size + 1) * 1.2, textColor=_ACCENT)

    def money(amount, flag: bool = False, bold: bool = False) -> Paragraph:
        text = _clean(fmt(amount, "")) if amount is not None else ""
        if flag and amount:
            text = f'<font color="#B42318"><b>{text}</b></font>'
        elif bold:
            text = f"<b>{text}</b>"
        return Paragraph(text, right)

    story = [
        Paragraph(_clean(report.title), ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=size + 5,
                                                       leading=size + 7, textColor=_ACCENT)),
        Paragraph(_clean(report.subtitle), small),
        _rule(_ACCENT, 1.2, space_before=2, space_after=4),
        _figures(result, size),
        Spacer(1, 5),
    ]

    # ---- contract vendors
    rows = [[Paragraph("Contract vendor", head), Paragraph("Monthly amount per contract", head_right),
             Paragraph("Invoiced this month", head_right), Paragraph("Above / (below) contract", head_right),
             Paragraph("Paid this month (incl. HST)", head_right), Paragraph("Source (file and page, or GL entry)", head),
             Paragraph("Note", head)]]
    for row in report.contract_rows:
        rows.append([
            Paragraph(_clean(row.vendor), body), money(row.contract_amount), money(row.invoiced),
            money(row.variance if row.variance is not None else None, flag=True) if row.variance else money(row.variance),
            money(row.paid), Paragraph(_clean(_short_source(row.source_text())), small), Paragraph(_clean(row.note), body),
        ])
    story.append(_table(rows, [1.6, 0.9, 0.85, 0.9, 0.95, 2.55, 2.35], size))
    story.append(Spacer(1, 5))

    # ---- other spend by category
    rows = [[Paragraph("Other spend by category", head), Paragraph("Invoiced", head_right),
             Paragraph("Invoices", head_right), Paragraph("Largest vendor", head),
             Paragraph("Source", head), Paragraph("Note", head)]]
    for row in report.category_rows:
        count = str(row.count) if not row.without_document else f"{row.count} (+{row.without_document} with no invoice)"
        rows.append([
            Paragraph(_clean(row.label), body), money(row.invoiced), Paragraph(count, right),
            Paragraph(_clean(row.largest_vendor), body), Paragraph(_clean(_short_source(row.source_text())), small),
            Paragraph(_clean(row.note), body),
        ])
    other = sum((row.invoiced for row in report.category_rows), ZERO)
    rows.append([Paragraph("<b>Other spend</b>", body), money(other, bold=True), "", "", "", ""])
    rows.append([Paragraph("<b>Total vendor spend, with contract vendors</b>", body), money(report.report_spend, bold=True),
                 "", "", Paragraph("Ties to the ledger: see the Bridge tab of the workbook", small), ""])
    story.append(_table(rows, [1.6, 0.9, 0.85, 1.7, 2.65, 2.4], size, total_rows=2))
    story.append(Spacer(1, 5))

    # ---- exceptions
    shown = report.exceptions[:most_exceptions]
    story.append(Paragraph("Exceptions the controller needs to look at"
                           + (f" ({len(report.exceptions)})" if report.exceptions else ""), section))
    if not shown:
        story.append(Paragraph("None this month.", body))
    lines = []
    for number, finding in enumerate(shown, 1):
        source = _short_source(finding.source_text(), 70)
        standing = ""
        if finding.status != "New":
            note = f': "{finding.note}"' if finding.note else ""
            if len(note) > 150:
                note = note[:147].rstrip() + '..."'
            standing = f' <font color="#175CD3">{_clean(finding.status)}{_clean(note)}</font>'
        lines.append([Paragraph(f'<font color="#667085"><b>{number}</b></font>', right),
                      Paragraph(_clean(finding.title) + standing
                                + (f' <font color="#667085">[{_clean(source)}]</font>' if source else ""), body)])
    if lines:
        table = Table(lines, colWidths=[0.22 * inch, (_WIDTH - 0.22) * inch])
        table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 0.7), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.7),
            ("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (0, 0), (0, -1), 5),
            ("LEFTPADDING", (1, 0), (1, -1), 2), ("RIGHTPADDING", (1, 0), (1, -1), 0),
            ("LINEBELOW", (0, 0), (-1, -2), 0.4, _RULE),
        ]))
        story.append(table)
    if len(report.exceptions) > len(shown):
        story.append(Paragraph(f"...and {len(report.exceptions) - len(shown)} more on the Exceptions tab of the workbook.", small))
    story.append(_rule(_RULE, 0.6, space_before=3, space_after=1.5))
    story.append(Paragraph(
        _clean(f"Produced {result.run_at:%b %d, %Y} by the month-end tool from {result.ledger_file} and the month's statements, "
               "invoices and contracts. Every figure traces to a file and page or a ledger entry in the completed workbook."),
        small))

    buffer = io.BytesIO()
    page = landscape(letter)
    left, right_margin, top, bottom = 0.45 * inch, 0.45 * inch, 0.4 * inch, 0.35 * inch
    # A frame with no inner padding, so text and tables share one left edge.
    frame = Frame(left, bottom, page[0] - left - right_margin, page[1] - top - bottom,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="page")
    document = BaseDocTemplate(buffer, pagesize=page, leftMargin=left, rightMargin=right_margin, topMargin=top,
                               bottomMargin=bottom, title=report.title, author="Month-end tool",
                               subject=re.sub(r"<[^>]+>", "", _headline(result)),
                               pageTemplates=[PageTemplate(id="report", frames=[frame])])
    document.build(story)
    return buffer.getvalue(), document.page


def _rule(color, weight: float, space_before: float = 0, space_after: float = 0) -> Table:
    """A horizontal line across the page."""
    line = Table([[""]], colWidths=[_WIDTH * inch], rowHeights=[0.1])
    line.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), weight, color),
                              ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    line.spaceBefore, line.spaceAfter = space_before, space_after
    return line


def _figures(result: MonthResult, size: float) -> Table:
    """The four things to take away, in a band across the top: each figure with what lies behind it."""
    report = result.report
    label = ParagraphStyle("figure_label", fontName="Helvetica", fontSize=size - 0.5, leading=(size - 0.5) * 1.2,
                           textColor=_GREY)
    figure = ParagraphStyle("figure", fontName="Helvetica-Bold", fontSize=size + 5, leading=size + 6.5, textColor=_DARK)

    def tile(value: str, caption: str, color=None) -> list:
        shade = f' color="#{color.hexval()[2:]}"' if color is not None else ""
        return [Paragraph(f"<font{shade}>{_clean(value)}</font>", figure), Paragraph(caption, label)]

    tiles: list[tuple[float, list]] = []
    invoices, held, waiting_for = _spend_split(result)
    spend = "Vendor spend, before HST"
    if held:
        spend += (f": {fmt(report.report_spend - held)} from {invoices} invoices on file; {fmt(held)} booked with no "
                  f"invoice yet ({_clean(', '.join(waiting_for))})")
    tiles.append((3.1, tile(fmt(report.report_spend), spend + ".")))
    if report.contract_rows:
        off = _off_contract(report)
        caption = ("Contract vendors billed off contract: " + "; ".join(off)) if off else "Contract vendors, all billed at their contract price"
        tiles.append((2.95, tile(f"{len(off)} of {len(report.contract_rows)}", caption + ".", _RED if off else _GREEN)))
    if result.accounts:
        reconciled = sum(1 for account in result.accounts if account.reconciled)
        caveat = _statement_caveat(result)
        tiles.append((2.3, tile(f"{reconciled} of {len(result.accounts)}",
                                 "Bank accounts reconciled" + (f"; {caveat}" if caveat else "") + ".",
                                 _GREEN if reconciled == len(result.accounts) else _RED)))
    tiles.append((1.4, tile(str(len(report.exceptions)), "Exceptions for the controller, listed below." if report.exceptions
                            else "Exceptions for the controller.", _RED if report.exceptions else _GREEN)))

    gap = 0.1
    scale = (_WIDTH - gap * (len(tiles) - 1)) / sum(width for width, _ in tiles)
    cells, widths = [], []
    for index, (width, content) in enumerate(tiles):
        if index:
            cells.append("")
            widths.append(gap * inch)
        cells.append(content)
        widths.append(width * scale * inch)
    band = Table([cells], colWidths=widths)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
             ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7)]
    for column in range(0, len(cells), 2):
        style.append(("BACKGROUND", (column, 0), (column, 0), _SHADE))
        style.append(("LINEBEFORE", (column, 0), (column, 0), 2.2, _ACCENT))
    band.setStyle(TableStyle(style))
    return band


def _table(rows: list[list], widths_in_inches: list[float], size: float, total_rows: int = 0) -> Table:
    """Rules between rows and none between columns; a shaded header, and the total row set apart."""
    table = Table(rows, colWidths=[w * inch for w in widths_in_inches], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), _SHADE),
        ("LINEBELOW", (0, 0), (-1, 0), 0.9, _DARK),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, _RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    if total_rows:
        style.append(("LINEABOVE", (0, -total_rows), (-1, -total_rows), 0.9, _DARK))
        style.append(("BACKGROUND", (0, -1), (-1, -1), _SHADE))
        style.append(("LINEBELOW", (0, -1), (-1, -1), 0.9, _DARK))
    table.setStyle(TableStyle(style))
    return table


def _short_source(text: str, limit: int = 150) -> str:
    """Sources without their folder names, fitted to a cell.

    A reference is never cut in the middle. If they do not all fit, a bank line's wording is
    dropped first (the file and page remain), then whole references, with a count of the rest.
    """
    pieces = []
    for piece in text.split("; "):
        if "/" in piece:
            head, _, tail = piece.rpartition("/")
            piece = (head.rsplit(" ", 1)[0] + " " if " " in head else "") + tail
        pieces.append(piece.strip())
    joined = "; ".join(pieces)
    if len(joined) <= limit:
        return joined
    # A bank reference reads "Bank statement <file>, page N: <the line>". The line is already in the title.
    pieces = [re.sub(r"^Bank statement (.+?, page \d+): .*$", r"\1", piece) for piece in pieces]
    kept: list[str] = []
    for index, piece in enumerate(pieces):
        rest = len(pieces) - index - 1
        tail = f"; +{rest} more" if rest else ""
        if kept and len("; ".join(kept + [piece])) + len(tail) > limit:
            return "; ".join(kept) + f"; +{len(pieces) - index} more"
        kept.append(piece)
    return "; ".join(kept)


def _spend_split(result: MonthResult) -> tuple[int, Decimal, list[str]]:
    """(invoices on file counted this month, spend booked with no invoice yet, the vendors of that spend)."""
    counted = [record for record in result.payables.records if record.counts_this_month]
    no_document = [record for record in counted if not record.doc_file]
    held = sum((record.spend or ZERO for record in no_document), ZERO)
    return sum(1 for record in counted if record.doc_file), held, [record.vendor for record in no_document]


def _off_contract(report) -> list[str]:
    """Each contract vendor billed off contract, as 'Vendor 170.00 below' (markup-safe)."""
    return [f"{_clean(row.vendor)} {fmt(abs(row.variance))} {'above' if row.variance > 0 else 'below'}"
            for row in report.contract_rows if row.variance]


def _statement_caveat(result: MonthResult) -> str:
    incomplete = sum(1 for finding in result.findings if finding.rule == "statement_incomplete")
    if incomplete == 1:
        return "1 statement is missing a page; its entries are confirmed in total only"
    return f"{incomplete} statements are incomplete" if incomplete else ""


def _headline(result: MonthResult) -> str:
    """One sentence a non-accountant can read: what was spent, and what is off contract."""
    report = result.report
    invoices, held, waiting_for = _spend_split(result)
    if held:
        # Say what part of the figure has no paperwork behind it yet, rather than "from N invoices".
        source = (f": {fmt(report.report_spend - held)} from {invoices} invoices on file, and {fmt(held)} booked in the "
                  f"ledger with no invoice yet ({_clean(', '.join(waiting_for))})")
    else:
        source = f", from {invoices} invoices"
    parts = [f"<b>Vendor spend for {_clean(result.month_label)}: {fmt(report.report_spend)} before HST</b>{source}."]
    if report.contract_rows:
        off = _off_contract(report)
        if off:
            parts.append(f'<font color="#B42318"><b>{len(off)} of {len(report.contract_rows)} contract vendors are off contract:</b></font> {"; ".join(off)}.')
        else:
            parts.append(f"All {len(report.contract_rows)} contract vendors were billed at their contract price.")
    reconciled = [account for account in result.accounts if account.reconciled]
    if result.accounts:
        caveat = _statement_caveat(result)
        parts.append(f"Bank accounts reconciled: {len(reconciled)} of {len(result.accounts)}{f' ({caveat})' if caveat else ''}.")
    return " ".join(parts)
