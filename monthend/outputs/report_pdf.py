"""The one-page vendor spend report, as a PDF for the operating partner.

Same content and column order as the "Vendor spend report" tab in Dana's workbook. Across the
top, four figures say what the page holds for him: the month's vendor spend, the contract
vendors billed above their contract, the next contract notice date, and the bank
reconciliation. It is always exactly one page: the type shrinks a little first, then the
exception list is shortened with a pointer to the workbook, until everything fits.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.platypus.doctemplate import LayoutError

from ..dates import tidy
from ..models import Finding, SourceRef
from ..money import ZERO, fmt
from ..names import same_vendor
from ..reconcile.contracts import ABOVE_FLAGS, ContractRow
from ..results import MonthResult
from ..text import printable

_DARK = colors.HexColor("#1F2937")       # text and the strong rules
_ACCENT = colors.HexColor("#1D3A5F")     # title and the rule under it
_RULE = colors.HexColor("#E4E7EC")       # light lines between rows
_SHADE = colors.HexColor("#F2F4F7")      # header rows, total row, figures band
_RED = colors.HexColor("#B42318")        # above contract, or not reconciled
_AMBER = colors.HexColor("#B54708")      # to watch: below contract, a notice date coming, a caveat
_GREEN = colors.HexColor("#067647")
_GREY = colors.HexColor("#667085")

_WIDTH = 10.1   # inches across the page between the margins; every table spans exactly this

# (body font size, most exceptions shown): tried in order until the report fits on one page.
_FITS = [(8.0, 99), (7.5, 99), (7.25, 99), (7.0, 99), (7.0, 12), (6.75, 12), (6.5, 12), (6.5, 9), (6.0, 9), (6.0, 6),
         (5.5, 6), (5.5, 4)]

# Items for the operating partner that the page already shows elsewhere: notice dates in the
# figures across the top, a catch-up beside its vendor in the contract table.
_SHOWN_ELSEWHERE = {"contract_notice_date", "contract_caught_up"}


def write_report_pdf(result: MonthResult, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    clinic = "".join(ch for ch in (result.clinic.split()[0] if result.clinic else "Clinic") if ch.isalnum())
    path = out_dir / f"Vendor_Spend_Report_{clinic}_{result.month}.pdf"
    data, pages = b"", 0
    # The operating partner's own items are never cut to make the page fit; the controller's are.
    # Only if even the smallest type cannot hold all of his are they cut too, as a last resort.
    for keep_marcus in (True, False):
        for size, most in _FITS:
            try:
                data, pages = _build(result, size, most, keep_marcus)
            except LayoutError:
                continue
            if pages == 1:
                break
        if pages == 1:
            break
    if not data:       # not one size could be laid out: say so, rather than write an empty file
        raise LayoutError("the report could not be laid out on a page at any type size")
    try:
        path.write_bytes(data)
    except PermissionError:
        path = out_dir / f"Vendor_Spend_Report_{clinic}_{result.month}_{dt.datetime.now():%H%M%S}.pdf"
        path.write_bytes(data)
    return path


def _clean(text) -> str:
    """Text safe for the PDF's built-in fonts and for reportlab's markup."""
    text = "" if text is None else printable(tidy(str(text)))
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.encode("cp1252", "replace").decode("cp1252")


def _hex(color) -> str:
    return "#" + color.hexval()[2:]


def _shown(report, most: int, keep_marcus: bool = True) -> list[Finding]:
    """The exceptions that fit on the page: the first ``most``, but never fewer than all of the operating
    partner's open items, which the list puts first."""
    if keep_marcus:
        most = max(most, sum(1 for finding in report.exceptions if finding.for_marcus and finding.status != "Resolved"))
    return report.exceptions[:most]


def _build(result: MonthResult, size: float, most_exceptions: int, keep_marcus: bool = True) -> tuple[bytes, int]:
    report = result.report
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=size, leading=size * 1.25, textColor=_DARK)
    right = ParagraphStyle("right", parent=body, alignment=TA_RIGHT)
    head = ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", textColor=_DARK)
    head_right = ParagraphStyle("head_right", parent=head, alignment=TA_RIGHT)
    small = ParagraphStyle("small", parent=body, fontSize=size - 0.8, leading=(size - 0.8) * 1.22, textColor=_GREY)
    section = ParagraphStyle("section", parent=head, fontSize=size + 1, leading=(size + 1) * 1.2, textColor=_ACCENT)

    def money(amount, bold: bool = False) -> Paragraph:
        text = _clean(fmt(amount, "")) if amount is not None else ""
        return Paragraph(f"<b>{text}</b>" if bold and text else text, right)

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
            Paragraph(_variance(row), right), money(row.paid),
            Paragraph(_clean(_refs(row.sources, contract_file=row.contract_file)), small),
            Paragraph(_clean(_contract_note(row, report)), body),
        ])
    if report.contract_rows:
        rows.append([Paragraph("<b>Contract vendors</b>", body), "",
                     money(sum((row.invoiced for row in report.contract_rows), ZERO), bold=True), "", "", "", ""])
    story.append(_table(rows, [1.6, 0.9, 0.85, 0.9, 0.95, 2.2, 2.7], size, total_rows=1 if report.contract_rows else 0,
                        shade_last=False))
    story.append(Spacer(1, 5))

    # ---- other spend by category
    rows = [[Paragraph("Other spend by category", head), Paragraph("Invoiced", head_right),
             Paragraph("Invoices", head_right), Paragraph("Largest vendor", head),
             Paragraph("Source", head), Paragraph("Note", head)]]
    for row in report.category_rows:
        count = str(row.count) if not row.without_document else f"{row.count} (+{row.without_document} with no invoice)"
        rows.append([
            Paragraph(_clean(row.label), body), money(row.invoiced), Paragraph(count, right),
            Paragraph(_clean(row.largest_vendor), body), Paragraph(_clean(_category_source(row)), small),
            Paragraph(_clean(row.note), body),
        ])
    other = sum((row.invoiced for row in report.category_rows), ZERO)
    rows.append([Paragraph("<b>Other spend</b>", body), money(other, bold=True), "", "", "", ""])
    rows.append([Paragraph("<b>Total vendor spend</b>", body), money(report.report_spend, bold=True),
                 "", "", "", Paragraph("Ties to the ledger: see the Bridge tab of the workbook.", small)])
    story.append(_table(rows, [1.6, 0.9, 0.85, 1.7, 1.75, 3.3], size, total_rows=2))
    story.append(Spacer(1, 5))

    # ---- exceptions, and the operating partner's items the page does not already show
    shown = _shown(report, most_exceptions, keep_marcus)
    story.append(Paragraph("Exceptions the controller needs to look at"
                           + (f" ({len(report.exceptions)})" if report.exceptions else ""), section))
    if not shown:
        story.append(Paragraph("None this month.", body))
    lines = []
    for number, finding in enumerate(shown, 1):
        lines.append([Paragraph(f'<font color="#667085"><b>{number}</b></font>', right), _exception_line(finding, body)])
    for finding in _for_information(report):
        lines.append([Paragraph('<font color="#667085"><b>i</b></font>', right),
                      _exception_line(finding, body, lead="<b>For information:</b> ")])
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


def _variance(row: ContractRow) -> str:
    """The above / (below) figure: red above the contract, amber below it, a dash at it.

    A catch-up that nets an earlier month to nil is shown plainly: it is not a price above contract.
    """
    if row.variance is None:
        return ""
    if row.variance == ZERO:
        return "–"
    text = _clean(fmt(row.variance))
    if row.flag in ABOVE_FLAGS:
        return f'<font color="{_hex(_RED)}"><b>{text}</b></font>'
    if row.flag == "below":
        return f'<font color="{_hex(_AMBER)}"><b>{text}</b></font>'
    return text


def _contract_note(row: ContractRow, report) -> str:
    """The row's note, and any paper about this vendor's contract in the folder that could not be applied.

    A price change counts only once it is signed by both parties. When a paper about the contract
    is in the folder but no such price could be read from it (an amendment only the vendor has
    signed, say), the operating partner sees that it is there, beside the figure it would change.
    """
    note = row.note
    for finding in report.notes:
        if finding.rule != "contract_document_without_terms" or not same_vendor(finding.title.split(": ", 1)[0], row.vendor):
            continue
        paper = next((ref.file.rsplit("/", 1)[-1] for ref in finding.sources if ref.file), "A document about this contract")
        note += f" {paper} is in the folder, but no price signed by both parties could be read from it."
    return note.strip()


def _exception_line(finding: Finding, style: ParagraphStyle, lead: str = "") -> Paragraph:
    """One line of the list: what was found, how the controller has it, and where it came from."""
    standing = ""
    if finding.status != "New":
        note = f': "{finding.note}"' if finding.note else ""
        if len(note) > 150:
            note = note[:147].rstrip() + '..."'
        standing = f' <font color="#175CD3">{_clean(finding.status)}{_clean(note)}</font>'
    source = _refs(finding.sources, limit=90)
    title = finding.title if len(finding.title) <= 400 else finding.title[:397].rstrip() + "..."
    return Paragraph(lead + _clean(title) + standing
                     + (f' <font color="#667085">[{_clean(source)}]</font>' if source else ""), style)


def _for_information(report) -> list[Finding]:
    """The operating partner's own items that are not exceptions and are not shown elsewhere on the page.

    A document the controller left out is one: it changes a figure, so its reason must be on the page.
    """
    return [finding for finding in report.notes if finding.for_marcus and finding.rule not in _SHOWN_ELSEWHERE]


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
        shade = f' color="{_hex(color)}"' if color is not None else ""
        return [Paragraph(f"<font{shade}>{_clean(value)}</font>", figure), Paragraph(caption, label)]

    tiles: list[tuple[float, list]] = []
    invoices, held, waiting_for = _spend_split(result)
    spend = "Vendor spend, before HST"
    if held:
        spend += (f": {fmt(report.report_spend - held)} from {invoices} invoices on file; {fmt(held)} booked with no "
                  f"invoice yet ({_clean(', '.join(waiting_for))})")
    tiles.append((2.35, tile(fmt(report.report_spend), spend + ".")))
    if report.contract_rows:
        above = _above_contract(report)
        tiles.append((3.2, tile(f"{len(above)} of {len(report.contract_rows)}", _contract_caption(report),
                                 _AMBER if not above and result.contracts_not_checked else
                                 _RED if above else _GREEN)))
    elif not result.contracts_checked:
        tiles.append((3.2, tile("Not checked", "The contract vendors could not be checked against their contracts this "
                                               "month: see the exceptions.", _AMBER)))
    if not result.notice_dates_checked:
        tiles.append((2.3, tile("Not checked", "Contract notice dates could not be checked this month: see the "
                                               "exceptions.", _AMBER)))
    else:
        tiles.append((2.3, _notice_tile(report, tile, result.period_end)))
    if result.bank_accounts_count:
        reconciled = result.reconciled_count
        caveat = "; ".join(part for part in (_statement_caveat(result, short=True), _not_reconciled(result)) if part)
        everything = result.all_reconciled
        caption = "Bank accounts reconciled" + (f"; {caveat}" if caveat else "") + "."
        caption += (f" {len(report.exceptions)} exception{'s' if len(report.exceptions) != 1 else ''} for the controller "
                    "below." if report.exceptions else " No exceptions for the controller.")
        tiles.append((2.25, tile(f"{reconciled} of {result.bank_accounts_count}", caption,
                                _RED if not everything else (_AMBER if caveat else _GREEN))))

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


def _above_contract(report) -> list[ContractRow]:
    """Contract vendors billed above their contract this month. A catch-up for an earlier month is not one."""
    return [row for row in report.contract_rows if row.flag in ABOVE_FLAGS]


def _why_above(row: ContractRow) -> str:
    """A contract vendor above its contract, in a few words (markup-safe)."""
    vendor = _clean(row.vendor)
    if row.flag == "price_rise":
        return (f"{vendor}, a price rise with no signed amendment: {fmt(row.variance)} a month, "
                f"{fmt(row.variance * 12)} a year")
    if row.flag == "extra_charges":
        return f"{vendor}, {fmt(row.variance)} of extra charges"
    return f"{vendor}, {fmt(row.variance)}, billed twice for one month"


def _contract_caption(report) -> str:
    """What the contract figure counts, and the contract vendors to watch that it does not count (markup-safe)."""
    above = _above_contract(report)
    parts = [("Above contract: " + "; ".join(_why_above(row) for row in above) + ".") if above
             else "No contract vendor billed above its contract price."]
    below = [row for row in report.contract_rows if row.flag == "below"]
    if below:
        parts.append("Below: " + "; ".join(f"{_clean(row.vendor)} {fmt(-row.variance)}" for row in below)
                     + (", a catch-up is expected." if any("catch-up" in row.note for row in below) else "."))
    for row in report.contract_rows:
        if row.flag == "caught_up":
            parts.append(f"{_clean(row.vendor)}'s {fmt(abs(row.variance))} catches up an earlier month.")
    unchecked = sum(1 for finding in getattr(report, "exceptions", []) if finding.rule == "contract_failed")
    if unchecked:
        parts.append(f"{unchecked} contract{'s' if unchecked != 1 else ''} could not be checked: see the exceptions.")
    return " ".join(parts)


_NOTICE = re.compile(r"^(?P<vendor>.+?): the current term ends (?P<end>.+?) and (?P<what>renews for \d+ months|ends) "
                     r"unless notice is given by (?P<deadline>.+)$")


def _when(text: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(text) if text else None
    except ValueError:
        return None


def _day(date: dt.date) -> str:
    return f"{date:%b} {date.day}, {date.year}"


def _new_price(letter: Finding, now: Decimal | None = None) -> str:
    """What a vendor's letter says the price becomes, as "up to 1,780.00 a month from Jan 1, 2027"; blank if it cannot say.

    A letter is raised for any price other than the one in force, lower as well as higher, so it
    reads "up to" or "down to" against the price in force, and "at" when that is not known.
    """
    try:
        amount = Decimal(letter.facts.get("new", ""))
    except ArithmeticError:
        return ""
    starts = _when(letter.facts.get("from"))
    way = "at" if now is None or amount == now else ("up to" if amount > now else "down to")
    return f"{way} {fmt(amount)} a month" + (f" from {_day(starts)}" if starts else "")


def _notice_tile(report, tile, period_end: dt.date | None = None) -> list:
    """The next date by which notice must be given on a contract, or none in the next 90 days.

    A vendor's letter announcing a new price is a price change with no signed amendment behind it.
    Its new price is given beside the notice date it goes with, and a deadline the letter sets
    itself counts as a notice date, unless it has already passed (it is on the list either way).
    """
    letters = [finding for finding in report.exceptions + report.notes if finding.rule == "price_change_notice"]
    rows = getattr(report, "contract_rows", [])

    def in_force(vendor: str) -> Decimal | None:
        return next((row.contract_amount for row in rows if same_vendor(row.vendor, vendor)), None)
    dated: list[tuple[dt.date | None, str, str]] = []          # (last day for notice, vendor, caption)
    for notice in (finding for finding in report.notes if finding.rule == "contract_notice_date"):
        found = _NOTICE.match(notice.title)
        vendor = found["vendor"] if found else notice.title.split(": ", 1)[0]
        if found and found["what"].startswith("renews"):
            caption = f"Last day to give notice: {_clean(vendor)}'s term ends {_clean(found['end'])} and {found['what']}"
        elif found:
            caption = f"Last day to give notice: {_clean(vendor)}'s term ends {_clean(found['end'])}"
        else:
            caption = _clean(notice.title)
        caption += f" at {fmt(notice.amount)} a month." if notice.amount else "."
        letter = next((letter for letter in letters if same_vendor(letter.title.split(": ", 1)[0], vendor)), None)
        price = _new_price(letter, notice.amount or in_force(vendor)) if letter is not None else ""
        if price:
            caption += f" Their letter puts it {price}."
        dated.append((_when(notice.facts.get("deadline")), vendor, caption))
    for letter in letters:
        vendor = letter.title.split(": ", 1)[0]
        deadline = _when(letter.facts.get("deadline"))
        if (deadline is None or (period_end is not None and deadline < period_end)
                or any(same_vendor(vendor, other) for _, other, _ in dated)):
            continue
        dated.append((deadline, vendor, f"Last day to give notice: {_clean(vendor)}'s letter puts the price "
                                        f"{_new_price(letter, in_force(vendor)) or 'at a new amount'} unless notice is given."))
    if not dated:
        return tile("None", "No contract renewal or notice date in the next 90 days.")
    dated.sort(key=lambda item: (item[0] is None, item[0] or dt.date.max))
    first, _, caption = dated[0]
    if len(dated) > 1:
        caption += " Also: " + "; ".join(f"{_clean(vendor)} by {_day(date)}" if date else _clean(vendor)
                                         for date, vendor, _ in dated[1:]) + "."
    return tile(_day(first) if first else "Due", caption, _AMBER)


def _table(rows: list[list], widths_in_inches: list[float], size: float, total_rows: int = 0,
           shade_last: bool = True) -> Table:
    """Rules between rows and none between columns; a shaded header, and the total rows set apart."""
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
        if shade_last:
            style.append(("BACKGROUND", (0, -1), (-1, -1), _SHADE))
            style.append(("LINEBELOW", (0, -1), (-1, -1), 0.9, _DARK))
    table.setStyle(TableStyle(style))
    return table


def _ref(ref: SourceRef, contract_file: str | None = None) -> str:
    """One source, as short as it can be and still be found: the file's own name and its page.

    In the contract table the vendor's own contract is simply "Contract". A bank line's wording
    is left out: the line itself is already in the text it supports.
    """
    if ref.kind not in {"file", "bank"}:
        return ref.label()
    name = (ref.file or "").rsplit("/", 1)[-1] or "Bank statement"
    if contract_file and ref.file == contract_file:
        name = "Contract"
    where = f" p. {ref.page}" if ref.page else ""      # a non-breaking space keeps "p. 1" on one line
    extra = ""
    if ref.kind == "file" and ref.locator and ref.locator != "Original agreement" and ref.locator not in name:
        extra = f" ({ref.locator})"
    return f"{name}{where}{extra}"


def _refs(sources: list[SourceRef], contract_file: str | None = None, limit: int | None = None) -> str:
    """Sources for one cell or line. With a limit, whole references are kept and the rest counted, never cut."""
    pieces = list(dict.fromkeys(_ref(ref, contract_file) for ref in sources))
    joined = "; ".join(pieces)
    if limit is None or len(joined) <= limit:
        return joined
    kept: list[str] = []
    for index, piece in enumerate(pieces):
        rest = len(pieces) - index
        if kept and len("; ".join(kept + [piece])) + len(f"; +{rest - 1} more") > limit:
            return "; ".join(kept) + f"; +{rest} more"
        kept.append(piece)
    return "; ".join(kept)


def _category_source(row) -> str:
    """Where a category's figure comes from: its rows of the invoice log, and any ledger entry with no invoice."""
    parts = []
    if row.count:
        parts.append(f"Invoice log, account {row.code}" if row.code else "Invoice log")
    if row.entries:
        parts.append(("Ledger entry " if len(row.entries) == 1 else "Ledger entries ") + ", ".join(row.entries))
    return "; ".join(parts)


def _spend_split(result: MonthResult) -> tuple[int, Decimal, list[str]]:
    """(invoices on file counted this month, spend booked with no invoice yet, the vendors of that spend)."""
    counted = [record for record in result.payables.records if record.counts_this_month]
    no_document = [record for record in counted if not record.doc_file]
    held = sum((record.spend or ZERO for record in no_document), ZERO)
    return sum(1 for record in counted if record.doc_file), held, [record.vendor for record in no_document]


def _statement_caveat(result: MonthResult, short: bool = False) -> str:
    incomplete = sum(1 for finding in result.findings if finding.rule == "statement_incomplete")
    if incomplete == 1:
        return ("1 statement is missing a page (its entries agree in total)" if short else
                "1 statement is missing a page; its entries are confirmed in total only")
    return f"{incomplete} statements are incomplete" if incomplete else ""


def _not_reconciled(result: MonthResult) -> str:
    """The bank accounts not reconciled at all this month (no statement, say), in a few words."""
    names = result.unreconciled_accounts
    if not names:
        return ""
    return f"{_clean(', '.join(names))} not reconciled this month (see the exceptions)"


def _headline(result: MonthResult) -> str:
    """One sentence a non-accountant can read: what was spent, and what is above contract."""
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
        above = _above_contract(report)
        unchecked = result.contracts_not_checked
        if above:
            parts.append(f'<font color="#B42318"><b>{len(above)} of {len(report.contract_rows)} contract vendors billed above '
                         f'contract:</b></font> {"; ".join(_why_above(row) for row in above)}.')
        else:
            parts.append("No contract vendor that could be checked was billed above its contract price." if unchecked
                         else "No contract vendor billed above its contract price.")
        if unchecked:
            parts.append(f"{unchecked} contract{'s' if unchecked != 1 else ''} could not be checked.")
    elif not result.contracts_checked:
        parts.append("The contract vendors could not be checked against their contracts this month.")
    if result.bank_accounts_count:
        caveat = "; ".join(part for part in (_statement_caveat(result), _not_reconciled(result)) if part)
        parts.append(f"Bank accounts reconciled: {result.reconciled_count} of {result.bank_accounts_count}"
                     f"{f' ({caveat})' if caveat else ''}.")
    return " ".join(parts)
