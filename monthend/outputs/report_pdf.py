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
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..dates import tidy
from ..money import ZERO, fmt
from ..results import MonthResult

_DARK = colors.HexColor("#1F2937")
_GRID = colors.HexColor("#D0D5DD")
_RED = colors.HexColor("#B42318")
_GREY = colors.HexColor("#667085")

# (body font size, most exceptions shown): tried in order until the report fits on one page.
_FITS = [(8.0, 99), (7.5, 99), (7.0, 99), (7.0, 12), (6.5, 12), (6.5, 9), (6.0, 9), (6.0, 6), (5.5, 6), (5.5, 4)]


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
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=size, leading=size * 1.22)
    right = ParagraphStyle("right", parent=body, alignment=TA_RIGHT)
    head = ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", textColor=colors.white)
    head_right = ParagraphStyle("head_right", parent=head, alignment=TA_RIGHT)
    small = ParagraphStyle("small", parent=body, fontSize=size - 0.8, leading=(size - 0.8) * 1.2, textColor=_GREY)

    def money(amount, flag: bool = False, bold: bool = False) -> Paragraph:
        text = _clean(fmt(amount, "")) if amount is not None else ""
        if flag and amount:
            text = f'<font color="#B42318"><b>{text}</b></font>'
        elif bold:
            text = f"<b>{text}</b>"
        return Paragraph(text, right)

    story = [
        Paragraph(_clean(report.title), ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=size + 4.5, leading=size + 7)),
        Paragraph(_clean(report.subtitle), small),
        Spacer(1, 3),
        Paragraph(_headline(result), body),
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
    story.append(_table(rows, [2.0, 0.95, 0.9, 0.95, 1.0, 2.25, 2.05], size))
    story.append(Spacer(1, 6))

    # ---- other spend by category
    rows = [[Paragraph("Other spend by category", head), Paragraph("Invoiced this month", head_right),
             Paragraph("Number of invoices", head_right), Paragraph("Largest vendor", head),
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
    story.append(_table(rows, [2.0, 0.95, 0.9, 1.75, 2.25, 2.25], size, total_rows=2))
    story.append(Spacer(1, 6))

    # ---- exceptions
    story.append(Paragraph("<b>Exceptions the controller needs to look at</b>", body))
    shown = report.exceptions[:most_exceptions]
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
        lines.append([Paragraph(f"{number}.", body),
                      Paragraph(_clean(finding.title) + standing
                                + (f' <font color="#667085">[{_clean(source)}]</font>' if source else ""), body)])
    if lines:
        table = Table(lines, colWidths=[0.25 * inch, 9.85 * inch])
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 0.6),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 0.6), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(table)
    if len(report.exceptions) > len(shown):
        story.append(Paragraph(f"...and {len(report.exceptions) - len(shown)} more on the Exceptions tab of the workbook.", small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        _clean(f"Produced {result.run_at:%b %d, %Y} by the month-end tool from {result.ledger_file} and the month's statements, "
               "invoices and contracts. Every figure traces to a file and page or a ledger entry in the completed workbook."),
        small))

    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=landscape(letter), leftMargin=0.45 * inch, rightMargin=0.45 * inch,
                                 topMargin=0.4 * inch, bottomMargin=0.35 * inch,
                                 title=report.title, author="Month-end tool")
    document.build(story)
    return buffer.getvalue(), document.page


def _table(rows: list[list], widths_in_inches: list[float], size: float, total_rows: int = 0) -> Table:
    table = Table(rows, colWidths=[w * inch for w in widths_in_inches], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), _DARK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, _GRID),
        ("TOPPADDING", (0, 0), (-1, -1), 1.6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    if total_rows:
        style.append(("LINEABOVE", (0, -total_rows), (-1, -total_rows), 0.9, _DARK))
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


def _headline(result: MonthResult) -> str:
    """One sentence a non-accountant can read: what was spent, and what is off contract."""
    report = result.report
    off = [row for row in report.contract_rows if row.variance]
    counted = [record for record in result.payables.records if record.counts_this_month]
    invoices = sum(1 for record in counted if record.doc_file)
    no_document = [record for record in counted if not record.doc_file]
    if no_document:
        # Say what part of the figure has no paperwork behind it yet, rather than "from N invoices".
        held = sum((record.spend or ZERO for record in no_document), ZERO)
        source = (f": {fmt(report.report_spend - held)} from {invoices} invoices on file, and {fmt(held)} booked in the "
                  f"ledger with no invoice yet ({_clean(', '.join(record.vendor for record in no_document))})")
    else:
        source = f", from {invoices} invoices"
    parts = [f"<b>Vendor spend for {_clean(result.month_label)}: {fmt(report.report_spend)} before HST</b>{source}."]
    if report.contract_rows:
        if off:
            listed = "; ".join(
                f"{_clean(row.vendor)} {fmt(abs(row.variance))} {'above' if row.variance > 0 else 'below'}" for row in off)
            parts.append(f'<font color="#B42318"><b>{len(off)} of {len(report.contract_rows)} contract vendors are off contract:</b></font> {listed}.')
        else:
            parts.append(f"All {len(report.contract_rows)} contract vendors were billed at their contract price.")
    reconciled = [account for account in result.accounts if account.reconciled]
    if result.accounts:
        incomplete = sum(1 for finding in result.findings if finding.rule == "statement_incomplete")
        caveat = (f" ({incomplete} statement is missing a page; its entries are confirmed in total only)" if incomplete == 1 else
                  f" ({incomplete} statements are incomplete)" if incomplete else "")
        parts.append(f"Bank accounts reconciled: {len(reconciled)} of {len(result.accounts)}{caveat}.")
    return " ".join(parts)
