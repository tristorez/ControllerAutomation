"""The vendor spend report for the operating partner, as one Excel sheet.

Marcus's own layout, the "Vendor spend report" tab of Dana's workbook: the contract vendors
against their contracts, the rest of the spend by category, and the exceptions the controller
needs to look at, one line each with where it came from and a column for notes. Above it, the
contracts that renew unless notice is given, once the last day for notice is within 60 days.

The same sheet is written as a file of its own for Marcus and as the report tab of Dana's
workbook, so what she checks is what he gets.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..dates import tidy
from ..models import ACCEPTED, Finding, SourceRef, status_label
from ..money import fmt
from ..names import same_vendor
from ..reconcile.contracts import ABOVE_FLAGS, RENEWAL_DAYS, ContractRow, Renewal, renewals_due
from ..results import MonthResult
from ..text import printable

SHEET_TITLE = "Vendor spend report"
MONEY = '#,##0.00;(#,##0.00);"-"'
DAY = "mmm d, yyyy"
WIDTHS = [44, 16, 16, 16, 16, 46, 60]      # A to G, as in Dana's layout

_DARK, _ACCENT, _RED, _AMBER, _GREY = "1F2937", "1D3A5F", "B42318", "B54708", "667085"
_HEAD_FONT = Font(bold=True, color="FFFFFF")
_HEAD_FILL = PatternFill("solid", fgColor=_DARK)
_TOTAL_FILL = PatternFill("solid", fgColor="F2F4F7")
_NOTES_FILL = PatternFill("solid", fgColor="FFFBEB")       # pale: the notes column is there to be written in
_SOURCE_FONT = Font(color=_GREY, size=10)
_CAUTION_FONT = Font(bold=True, color=_AMBER)
_LINE = Border(bottom=Side(style="thin", color="D0D5DD"))
_TOTAL_LINE = Border(top=Side(style="medium", color=_DARK), bottom=Side(style="medium", color=_DARK))

# The operating partner's own items that the sheet shows in their place rather than as a line of
# their own: a notice date in the renewals at the top, a catch-up and an unapplied contract paper
# beside their vendor in the contract table.
_SHOWN_ELSEWHERE = {"contract_notice_date", "contract_caught_up", "contract_document_without_terms"}

RENEWALS_NOT_CHECKED = "Not checked: contract notice dates could not be checked this month. See the exceptions."
CONTRACTS_NOT_CHECKED = ("Not checked: the contract vendors could not be checked against their contracts this month. "
                         "See the exceptions.")



def write_report_xlsx(result: MonthResult, out_dir: Path) -> Path:
    """Marcus's report as a workbook of its own, one sheet. Returns its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    fill_report_sheet(book.active, result)
    clinic = "".join(ch for ch in (result.clinic.split()[0] if result.clinic else "Clinic") if ch.isalnum())
    path = out_dir / f"Vendor_Spend_Report_{clinic}_{result.month}.xlsx"
    try:
        book.save(str(path))
    except PermissionError:
        # Last run's report is open in Excel (Windows locks it). Save beside it rather than lose the run.
        path = out_dir / f"Vendor_Spend_Report_{clinic}_{result.month}_{dt.datetime.now():%H%M%S}.xlsx"
        book.save(str(path))
    return path


def fill_report_sheet(sheet: Worksheet, result: MonthResult) -> None:
    """Write the report into ``sheet``, replacing whatever it held (Dana's blank layout, or last month's report)."""
    report = result.report
    _reset(sheet)
    _put(sheet, 1, 1, report.title, font=Font(bold=True, size=14, color=_ACCENT), wrap=False)
    _put(sheet, 2, 1, report.subtitle, font=Font(color=_GREY), wrap=False)
    sheet.merge_cells("A2:G2")

    row = _renewals(sheet, 4, result) + 3
    row = _contract_table(sheet, row, result) + 3
    row = _category_table(sheet, row, result) + 2
    row = _total(sheet, row, result) + 3
    row = _exceptions(sheet, row, result)

    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_area = f"A1:G{row}"


# --------------------------------------------------------------------------- sections


def _renewals(sheet: Worksheet, row: int, result: MonthResult) -> int:
    """Contracts that renew unless notice is given, whose last day for notice is within 60 days. Returns the last row."""
    _header(sheet, row, [f"Upcoming renewals (notice due in the next {RENEWAL_DAYS} days)", "Decide by",
                         "Current term ends", "A year at the contract price", "What to decide", "", ""],
            numeric=(2, 3, 4), merges=[(5, 7)])
    due = renewals(result)
    if not due:
        row += 1
        _put(sheet, row, 1, RENEWALS_NOT_CHECKED if due is None else f"None in the next {RENEWAL_DAYS} days.",
             font=_CAUTION_FONT if due is None else None)
        _merge(sheet, row, 1, 7)
        return row
    for renewal, decide in due:
        row += 1
        _put(sheet, row, 1, renewal.vendor)
        _put(sheet, row, 2, renewal.deadline, DAY, font=Font(bold=True, color=_AMBER), right=True)
        _put(sheet, row, 3, renewal.term_end, DAY, right=True)
        _put(sheet, row, 4, renewal.monthly * 12 if renewal.monthly is not None else None, MONEY)
        _put(sheet, row, 5, decide)
        _merge(sheet, row, 5, 7)
        _height(sheet, row, [(renewal.vendor, 44), (decide, 122)])
    return row


def _contract_table(sheet: Worksheet, row: int, result: MonthResult) -> int:
    """The contract vendors against their contracts. Returns the last row.

    Next month the tool reads this tab back as Dana's layout, and takes whatever is in column A
    under "Contract vendor" for a contract vendor's name. So anything said about the table goes
    above its heading, or below it after a blank row, never in it.
    """
    report = result.report
    if not result.contracts_checked:
        _put(sheet, row - 1, 1, CONTRACTS_NOT_CHECKED, font=_CAUTION_FONT)
        _merge(sheet, row - 1, 1, 7)
    _header(sheet, row, ["Contract vendor", "Monthly amount per contract", "Invoiced this month", "Above / (below) contract",
                         "Paid this month (including HST)", "Source (file and page, or GL entry)", "Note"],
            numeric=(2, 3, 4, 5))
    for line in report.contract_rows if result.contracts_checked else []:
        row += 1
        source = sources(line.sources, contract_file=line.contract_file)
        note = contract_note(line, report)
        _put(sheet, row, 1, line.vendor)
        _put(sheet, row, 2, line.contract_amount, MONEY)
        _put(sheet, row, 3, line.invoiced, MONEY)
        _put(sheet, row, 4, line.variance, MONEY, font=_variance_font(line))
        _put(sheet, row, 5, line.paid, MONEY)
        _put(sheet, row, 6, source, font=_SOURCE_FONT)
        _put(sheet, row, 7, note)
        _height(sheet, row, [(line.vendor, 44), (source, 52), (note, 60)])
    if contracts_set_aside(result):
        row += 2
        _put(sheet, row, 1, contracts_set_aside(result), font=_CAUTION_FONT)
        _merge(sheet, row, 1, 7)
    return row


def _category_table(sheet: Worksheet, row: int, result: MonthResult) -> int:
    _header(sheet, row, ["Other spend by category", "Invoiced this month", "Number of invoices", "Largest vendor", "",
                         "Source", "Note"], numeric=(2, 3), merges=[(4, 5)])
    for line in result.report.category_rows:
        row += 1
        source = category_source(line)
        _put(sheet, row, 1, line.label)
        _put(sheet, row, 2, line.invoiced, MONEY)
        _put(sheet, row, 3, line.count, right=True)
        _put(sheet, row, 4, line.largest_vendor)
        _merge(sheet, row, 4, 5)
        _put(sheet, row, 6, source, font=_SOURCE_FONT)
        _put(sheet, row, 7, line.note)
        _height(sheet, row, [(line.label, 44), (line.largest_vendor, 32), (source, 52), (line.note, 60)])
    return row


def _total(sheet: Worksheet, row: int, result: MonthResult) -> int:
    note = "Contract vendors and the categories above. Ties to the ledger: see the Bridge tab of the tracking workbook."
    for column in range(1, 8):
        cell = sheet.cell(row=row, column=column)
        cell.border, cell.fill = _TOTAL_LINE, _TOTAL_FILL
    _put(sheet, row, 1, "Total vendor spend this month (before HST)", font=Font(bold=True), fill=_TOTAL_FILL, line=False)
    _put(sheet, row, 2, result.report.report_spend, MONEY, font=Font(bold=True), fill=_TOTAL_FILL, line=False)
    _put(sheet, row, 6, note, font=_SOURCE_FONT, fill=_TOTAL_FILL, line=False)
    sheet.merge_cells(start_row=row, start_column=6, end_row=row, end_column=7)
    _height(sheet, row, [(note, 106)])
    return row


def _exceptions(sheet: Worksheet, row: int, result: MonthResult) -> int:
    """One line each, with where it came from and the controller's note; then the operating partner's own notes."""
    report = result.report
    _header(sheet, row, ["Exceptions the controller needs to look at", "", "", "", "", "Source", "Notes"], merges=[(1, 5)])
    lines = [(f"{number}. {finding.title}", finding) for number, finding in enumerate(report.exceptions, 1)]
    lines += [(f"For information: {finding.title}", finding) for finding in for_information(result)]
    if not report.exceptions:
        lines.insert(0, ("None this month.", None))
    for text, finding in lines:
        row += 1
        source = sources(finding.sources) if finding is not None else ""
        notes = exception_notes(finding) if finding is not None else ""
        _put(sheet, row, 1, text)
        _merge(sheet, row, 1, 5)
        _put(sheet, row, 6, source, font=_SOURCE_FONT)
        _put(sheet, row, 7, notes, fill=_NOTES_FILL if finding is not None else None)
        _height(sheet, row, [(text, 108), (source, 52), (notes, 60)])
    return row


def renewals(result: MonthResult) -> list[tuple[Renewal, str]] | None:
    """The renewals to list, each with what to decide; None when the notice dates could not be checked this month."""
    if not result.notice_dates_checked:
        return None
    letters = [f for f in result.report.exceptions + result.report.notes if f.rule == "price_change_notice"]
    due = renewals_due(result.contracts, result.period_end) if result.period_end else []
    return [(renewal, what_to_decide(renewal, letters)) for renewal in due]


def contracts_set_aside(result: MonthResult) -> str:
    """A line under the contract table when some contracts could not be checked; blank when all were."""
    unchecked = result.contracts_not_checked if result.contracts_checked else 0
    return f"{unchecked} contract{'s' if unchecked != 1 else ''} could not be checked: see the exceptions." if unchecked else ""


def for_information(result: MonthResult) -> list[Finding]:
    """The operating partner's own items that are not exceptions and are not shown in their place elsewhere on the sheet.

    A document the controller left out is one: it changes a figure, so its reason is on the sheet.
    """
    return [finding for finding in result.report.notes if finding.for_marcus and finding.rule not in _SHOWN_ELSEWHERE]


# --------------------------------------------------------------------------- wording


def what_to_decide(renewal: Renewal, letters: list[Finding]) -> str:
    """The choice, what happens without notice, and a vendor's letter announcing the renewal price, if there is one."""
    price = f" at {fmt(renewal.monthly)} a month" if renewal.monthly is not None else ""
    text = (f"Renew, renegotiate or give notice. Without notice it renews for another {renewal.renewal_months} "
            f"months{price}.")
    letter = next((f for f in letters if same_vendor(f.title.split(": ", 1)[0], renewal.vendor)), None)
    said = _new_price(letter, renewal.monthly) if letter is not None else ""
    return text + (f" Their letter puts it {said}." if said else "")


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


def contract_note(row: ContractRow, report) -> str:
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


def exception_notes(finding: Finding) -> str:
    """The notes column: the controller's explanation, after what she decided when that changes what the line means.

    "Accepted as is" is said, because the line stands as it is. So is why an item is back to look at, when its
    figures changed after her decision. Waiting on someone is not: her explanation says who, and what for.
    """
    said = finding.back_because or (f"{status_label(ACCEPTED)}." if finding.status == ACCEPTED else "")
    return " ".join(part for part in (said, finding.note) if part)


def _variance_font(row: ContractRow) -> Font | None:
    """Red above the contract, amber below it. A catch-up that nets an earlier month to nil is shown plainly."""
    if not row.variance:
        return None
    if row.flag in ABOVE_FLAGS:
        return Font(bold=True, color=_RED)
    if row.flag == "below":
        return Font(bold=True, color=_AMBER)
    return None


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


def sources(refs: list[SourceRef], contract_file: str | None = None) -> str:
    """Every source of a line, shortest form, each once."""
    return "; ".join(dict.fromkeys(_ref(ref, contract_file) for ref in refs))


def category_source(row) -> str:
    """Where a category's figure comes from: its invoices by number, and any ledger entry with no invoice."""
    parts = []
    if row.numbers:
        shown = ", ".join(row.numbers[:4]) + (f" and {len(row.numbers) - 4} more" if len(row.numbers) > 4 else "")
        parts.append(("Invoices " if len(row.numbers) > 1 else "Invoice ") + shown)
    if row.entries:
        parts.append(("Ledger entry " if len(row.entries) == 1 else "Ledger entries ") + ", ".join(row.entries))
    return "; ".join(parts)


def _when(text: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(text) if text else None
    except ValueError:
        return None


def _day(date: dt.date) -> str:
    return f"{date:%b} {date.day}, {date.year}"


# --------------------------------------------------------------------------- cells


def _reset(sheet: Worksheet) -> None:
    """An empty sheet in the report's shape: nothing merged, no rows left over, Dana's column widths."""
    sheet.title = SHEET_TITLE if sheet.title in {"Sheet", SHEET_TITLE} else sheet.title
    for merged in list(sheet.merged_cells.ranges):
        sheet.unmerge_cells(str(merged))
    if sheet.max_row:
        sheet.delete_rows(1, sheet.max_row)
    for key in list(sheet.row_dimensions):
        del sheet.row_dimensions[key]
    for index, width in enumerate(WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.sheet_view.showGridLines = False


_MOST_CHARACTERS = 32767       # what one Excel cell holds
_TALLEST_ROW = 409             # points: Excel's limit for a row's height


def _text(value: str) -> str:
    """Text a cell can hold: tidied, without the control characters that would lose the whole file, and not too long."""
    text = printable(tidy(value))
    return text if len(text) <= _MOST_CHARACTERS else text[:_MOST_CHARACTERS - 3].rstrip() + "..."


def _put(sheet: Worksheet, row: int, column: int, value, number_format: str | None = None, font: Font | None = None,
         fill: PatternFill | None = None, wrap: bool = True, right: bool = False, line: bool = True):
    if isinstance(value, Decimal):
        value = float(value)
    elif isinstance(value, str):
        value = _text(value) or None
    cell = sheet.cell(row=row, column=column, value=value)
    if isinstance(value, str):
        cell.data_type = "s"            # as typed: text that starts with "=" is not made a formula (see workbook._as_text)
    cell.alignment = Alignment(wrap_text=wrap, vertical="top",
                               horizontal="right" if right or number_format == MONEY else None)
    if number_format:
        cell.number_format = number_format
    if font is not None:
        cell.font = font
    if fill is not None:
        cell.fill = fill
    if line:
        cell.border = _LINE
    return cell


def _merge(sheet: Worksheet, row: int, first: int, last: int) -> None:
    for column in range(first + 1, last + 1):
        sheet.cell(row=row, column=column).border = _LINE
    sheet.merge_cells(start_row=row, start_column=first, end_row=row, end_column=last)


def _header(sheet: Worksheet, row: int, labels: list[str], numeric: tuple = (), merges: list[tuple[int, int]] = ()) -> None:
    for column, label in enumerate(labels, 1):
        _put(sheet, row, column, label or None, font=_HEAD_FONT, fill=_HEAD_FILL, right=column in numeric, line=False)
    for first, last in merges:
        sheet.merge_cells(start_row=row, start_column=first, end_row=row, end_column=last)
    sheet.row_dimensions[row].height = 32


def _height(sheet: Worksheet, row: int, texts: list[tuple[str | None, int]]) -> None:
    """Enough height for the longest wrapped cell in the row. Excel does not size a merged cell's row by itself."""
    lines = max([sum(max(1, math.ceil(len(part) / width)) for part in re.split(r"\n", text))
                 for text, width in texts if text] or [1])
    sheet.row_dimensions[row].height = min(lines * 15 + 2, _TALLEST_ROW)
