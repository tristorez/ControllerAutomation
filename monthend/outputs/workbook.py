"""Fills in Dana's tracking workbook.

Her workbook is the template: the same tabs, headings and column order she already uses,
saved as a new file so her original is never touched. Cells hold values, not formulas, so
the figures show in any viewer (a preview that does not recalculate would show a formula
cell blank). Tabs are found by their headings, so a renamed tab or last month's output
works as the template too.
"""

from __future__ import annotations

import copy
import datetime as dt
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..dates import tidy
from ..models import TO_LOOK_AT, status_label
from ..money import ZERO, fmt
from ..names import same_vendor
from ..readers.workbook import _role_of
from ..results import MonthResult
from ..text import printable
from .entries import suggested_entries

MONEY = '#,##0.00;(#,##0.00);"-"'
DATE = "yyyy-mm-dd"
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="1F2937")
_NOTE_FONT = Font(color="666666")
_FLAG_FONT = Font(bold=True, color="B42318")
_WRAP = Alignment(wrap_text=True, vertical="top")


def write_workbook(result: MonthResult, template: Path | None, out_dir: Path) -> Path:
    """Write the completed workbook and return its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    book = load_workbook(str(template)) if template and Path(template).exists() else _blank_book()
    roles: dict[str, Worksheet] = {}
    for sheet in list(book.worksheets):
        role, _, _ = _role_of(sheet)
        if role == "open_payables" and role in roles:
            # A workbook completed by the tool holds two lists. Only the later one opens this
            # month; the earlier one stays in the earlier month's workbook.
            book.remove(roles[role])
        if role and (role not in roles or role == "open_payables"):
            roles[role] = sheet
    style = _HeaderStyle(next(iter(roles.values()), None))

    _contract_tab(roles.get("contract_vendors") or book.create_sheet("Contract vendors"), result, style)
    _invoice_log(roles.get("invoice_log") or book.create_sheet("Invoice log"), result, style)
    _open_payables(book, roles.get("open_payables"), result, style)
    _bank_rec(roles.get("bank_rec") or book.create_sheet("Bank rec"), result, style)
    _report_tab(roles.get("report") or book.create_sheet("Vendor spend report"), result)
    _exceptions_tab(_fresh(book, "Exceptions"), result, style)
    _entries_tab(_fresh(book, "Entries to book"), result, style)
    _bridge_tab(_fresh(book, "Bridge"), result, style)
    _run_notes_tab(_fresh(book, "Run notes"), result, style)

    clinic = "".join(ch for ch in (result.clinic.split()[0] if result.clinic else "Clinic") if ch.isalnum())
    path = out_dir / f"Tracking_Workbook_{clinic}_{result.month}.xlsx"
    try:
        book.save(str(path))
    except PermissionError:
        # The file is open in Excel (Windows locks it). Save beside it rather than lose the run.
        path = out_dir / f"Tracking_Workbook_{clinic}_{result.month}_{dt.datetime.now():%H%M%S}.xlsx"
        book.save(str(path))
    return path


# --------------------------------------------------------------------------- helpers


class _HeaderStyle:
    """The look of Dana's own heading rows, copied from her workbook so new tabs match."""

    def __init__(self, sheet: Worksheet | None):
        cell = sheet["A1"] if sheet is not None else None
        usable = cell is not None and cell.fill is not None and cell.fill.fill_type
        self.font = copy.copy(cell.font) if usable else _HEADER_FONT
        self.fill = copy.copy(cell.fill) if usable else _HEADER_FILL

    def apply(self, sheet: Worksheet, row: int, labels: list[str]) -> None:
        for column, label in enumerate(labels, 1):
            cell = _as_text(sheet.cell(row=row, column=column, value=label))
            cell.font, cell.fill, cell.alignment = copy.copy(self.font), copy.copy(self.fill), _WRAP


def _as_text(cell):
    """Text stays text, whatever it starts with. openpyxl stores a string that begins with "=" as a formula: a
    vendor's name as a document prints it could put a live formula (a link, say) into the workbook, and a note
    that starts with "=" would show blank in a viewer that does not calculate. Excel keeps such a cell as text."""
    if isinstance(cell.value, str):
        cell.data_type = "s"
    return cell


def _blank_book() -> Workbook:
    book = Workbook()
    book.remove(book.active)
    return book


def _fresh(book: Workbook, title: str) -> Worksheet:
    if title in book.sheetnames:
        book.remove(book[title])
    return book.create_sheet(title)


def _clear(sheet: Worksheet, from_row: int) -> None:
    if sheet.max_row >= from_row:
        sheet.delete_rows(from_row, sheet.max_row - from_row + 1)


def _put(sheet: Worksheet, row: int, column: int, value, number_format: str | None = None, wrap: bool = False, font=None):
    if isinstance(value, Decimal):
        value = float(value)
    elif isinstance(value, str):
        value = printable(tidy(value))      # one stray control character would lose the whole workbook
    cell = _as_text(sheet.cell(row=row, column=column, value=value))
    if number_format:
        cell.number_format = number_format
    if wrap:
        cell.alignment = _WRAP
    if font is not None:
        cell.font = font
    return cell


def _widths(sheet: Worksheet, widths: list[float]) -> None:
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width


# --------------------------------------------------------------------------- Dana's tabs


def _contract_tab(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    labels = ["Vendor", "What it covers", "Contract start", "Monthly amount per contract (before HST)",
              "Amendment on file?", "Amended amount", "Effective", "GL account", "Source", "Note"]
    style.apply(sheet, 1, labels)
    _clear(sheet, 2)
    row_number = 2
    for row in result.report.contract_rows:
        contract = next((c for c in result.contracts if same_vendor(c.vendor, row.vendor)), None)
        terms = sorted(contract.terms, key=lambda t: t.effective) if contract else []
        original = terms[0] if terms else None
        latest = terms[-1] if len(terms) > 1 else None
        _put(sheet, row_number, 1, row.vendor)
        _put(sheet, row_number, 2, row.covers, wrap=True)
        _put(sheet, row_number, 3, original.effective if original else None, DATE)
        _put(sheet, row_number, 4, original.amount if original else row.workbook_amount, MONEY)
        _put(sheet, row_number, 5, "Y" if latest else "N")
        if latest:
            _put(sheet, row_number, 6, latest.amount, MONEY)
            _put(sheet, row_number, 7, latest.effective, DATE)
        _put(sheet, row_number, 8, row.gl_account)
        if contract:
            pieces = [f"{contract.file}, page {t.page or 1} ({t.label})" for t in terms]
            _put(sheet, row_number, 9, "; ".join(pieces), wrap=True)
            note = contract.reading_note
            if contract.needs_written_amendment:
                note = (note + " Price changes need a signed amendment.").strip()
            _put(sheet, row_number, 10, note, wrap=True)
        else:
            _put(sheet, row_number, 10, "No contract file was read; amount as in the earlier workbook.", wrap=True)
        row_number += 1
    _widths(sheet, [34, 52, 14, 20, 14, 14, 12, 26, 60, 50])


def _invoice_log(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    labels = ["Invoice date", "Vendor", "Invoice no.", "GL account", "Subtotal", "HST", "Other tax", "Total",
              "Contract vendor?", "Amount per contract", "Above / (below) contract", "Paid on (bank date)", "Amount paid",
              "Source file", "Notes"]
    style.apply(sheet, 1, labels)
    _clear(sheet, 2)
    row_number = 2
    for record in result.payables.records:
        _put(sheet, row_number, 1, record.date, DATE)
        _put(sheet, row_number, 2, record.vendor)
        _put(sheet, row_number, 3, record.number)
        _put(sheet, row_number, 4, ", ".join(record.gl_accounts))
        _put(sheet, row_number, 5, record.subtotal, MONEY)
        _put(sheet, row_number, 6, record.hst, MONEY)
        if record.other_tax:
            _put(sheet, row_number, 7, record.other_tax, MONEY)
        _put(sheet, row_number, 8, record.total, MONEY)
        _put(sheet, row_number, 9, "Y" if record.is_contract else "N")
        if record.is_contract and record.contract_amount is not None:
            _put(sheet, row_number, 10, record.contract_amount, MONEY)
            if record.contract_variance is not None:
                _put(sheet, row_number, 11, record.contract_variance, MONEY,
                     font=_FLAG_FONT if record.contract_variance else None)
        notes = list(record.notes)
        document = next((d for d in result.documents if d.file == record.doc_file), None) if record.doc_file else None
        if document is not None and "controller" in document.reader.split("+"):
            notes.insert(0, document.reading_note)          # "Figures entered by the controller: <reason>"
        if record.payments:
            last = max(record.payments, key=lambda a: a.bank_date or a.ledger_date)
            _put(sheet, row_number, 12, last.bank_date or last.ledger_date, DATE)
            _put(sheet, row_number, 13, record.paid, MONEY)
            if last.how == "total_only":
                notes.append(f"Paid per ledger entry {last.payment_entry}; the statement page for that date is missing, "
                             "so the bank date is not confirmed.")
            elif last.how == "not_cleared":
                notes.append(f"Payment {last.payment_entry} entered {last.ledger_date:%b %d}; not yet on the bank statement.")
            elif last.how == "not_from_bank":
                notes.append(f"Paid from {last.paid_from} ({last.payment_entry}), not from the bank accounts.")
            if last.with_others:
                notes.append(f"Paid together with {', '.join(last.with_others)} ({last.payment_entry}).")
            if record.outstanding != ZERO:
                notes.append(f"{fmt(record.outstanding)} still unpaid.")
        else:
            notes.append("Unpaid at month-end.")
        _put(sheet, row_number, 14, record.doc_file or f"Ledger entry {record.posting_entry} (no invoice on file)")
        _put(sheet, row_number, 15, " ".join(dict.fromkeys(notes)), wrap=True)
        row_number += 1

    if result.payables.set_aside:
        row_number += 1
        _put(sheet, row_number, 1, "Documents in the folder that are not counted in this month", font=Font(bold=True))
        row_number += 1
        for record in result.payables.set_aside:
            _put(sheet, row_number, 1, record.date, DATE)
            _put(sheet, row_number, 2, record.vendor)
            _put(sheet, row_number, 3, record.number)
            _put(sheet, row_number, 8, record.total, MONEY)
            _put(sheet, row_number, 14, record.doc_file)
            _put(sheet, row_number, 15, record.set_aside, wrap=True)
            row_number += 1
    _widths(sheet, [13, 34, 14, 26, 12, 11, 10, 12, 10, 12, 13, 13, 12, 34, 70])
    sheet.freeze_panes = "A2"


def _open_payables(book: Workbook, earlier: Worksheet | None, result: MonthResult, style: _HeaderStyle) -> None:
    payables = result.payables
    # Last month's list: show what happened to each item.
    if earlier is not None:
        _, header_row, _ = _role_of(earlier)
        base = earlier.max_column + 1
        if str(earlier.cell(row=header_row, column=earlier.max_column).value or "").strip().lower() != "payment entry":
            for offset, label in enumerate(["Paid on (bank date)", "Amount paid", "Payment entry"]):
                cell = _as_text(earlier.cell(row=header_row, column=base + offset, value=label))
                cell.font, cell.fill, cell.alignment = copy.copy(style.font), copy.copy(style.fill), _WRAP
                earlier.column_dimensions[get_column_letter(base + offset)].width = 16
            for row in range(header_row + 1, earlier.max_row + 1):
                number = str(earlier.cell(row=row, column=2).value or "").strip()
                paid = payables.opening_paid.get(number)
                if not paid:
                    continue
                last = max(paid, key=lambda a: a.bank_date or a.ledger_date)
                _put(earlier, row, base, last.bank_date or last.ledger_date, DATE)
                _put(earlier, row, base + 1, sum((a.amount for a in paid), ZERO), MONEY)
                _put(earlier, row, base + 2, ", ".join(a.payment_entry for a in paid))

    title = f"Open payables {result.period_end:%b} {result.period_end.day}" if result.period_end else "Open payables"
    sheet = _fresh(book, title[:31])
    if earlier is not None:
        book.move_sheet(sheet, offset=book.index(earlier) + 1 - book.index(sheet))
    style.apply(sheet, 1, ["Vendor", "Invoice no.", "Invoice date", "Total (including HST)", "Due", "Notes"])
    row_number = 2
    for item in sorted(payables.closing, key=lambda i: (i.due or dt.date.max, i.vendor)):
        _put(sheet, row_number, 1, item.vendor)
        _put(sheet, row_number, 2, item.number)
        _put(sheet, row_number, 3, item.invoice_date, DATE)
        _put(sheet, row_number, 4, item.total, MONEY)
        _put(sheet, row_number, 5, item.due, DATE)
        overdue = item.due is not None and result.period_end is not None and item.due < result.period_end
        _put(sheet, row_number, 6, ("Overdue at month-end. " if overdue else "") + (item.notes or ""))
        row_number += 1
    row_number += 1
    _put(sheet, row_number, 1, "Unpaid invoices at month-end", font=Font(bold=True))
    _put(sheet, row_number, 4, payables.documents_closing, MONEY, font=Font(bold=True))
    row_number += 2
    _put(sheet, row_number, 1, "How this ties to the ledger's accounts payable", font=Font(bold=True))
    for label, amount in (
        ("Unpaid invoices at the start of the month", payables.opening_total),
        ("Ledger differences still open at the start of the month", payables.opening_corrections),
        ("Invoices entered in the ledger this month", payables.booked_total),
        ("Payments entered in the ledger this month", -payables.paid_total),
        ("Accounts payable this month's ledger activity implies", payables.ledger_closing),
    ):
        row_number += 1
        _put(sheet, row_number, 1, label)
        _put(sheet, row_number, 4, amount, MONEY)
    for correction in payables.corrections:
        row_number += 1
        _put(sheet, row_number, 1, f"Less: {correction.description}. Not owed: needs a correcting entry.", wrap=True)
        _put(sheet, row_number, 4, -correction.amount, MONEY)
    row_number += 1
    _put(sheet, row_number, 1, "Unpaid invoices at month-end (as listed above)", font=Font(bold=True))
    _put(sheet, row_number, 4, payables.ledger_closing - sum((c.amount for c in payables.corrections), ZERO) - payables.unexplained,
         MONEY, font=Font(bold=True))
    if payables.unexplained != ZERO:
        row_number += 1
        _put(sheet, row_number, 1, "Unexplained difference", font=_FLAG_FONT)
        _put(sheet, row_number, 4, payables.unexplained, MONEY, font=_FLAG_FONT)
    row_number += 2
    _put(sheet, row_number, 1, f"Produced by the month-end tool: invoices entered in {result.month_label} and still unpaid at month-end.",
         font=_NOTE_FONT)
    _widths(sheet, [60, 14, 13, 20, 13, 50])


def _bank_rec(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    style.apply(sheet, 1, ["Account", "Bank date", "Bank description", "Withdrawal", "Deposit", "GL entry", "GL amount",
                           "Status (Matched / Exception)", "Reason"])
    _clear(sheet, 2)
    row_number = 2
    for account in result.accounts:
        for row in account.rows:
            _put(sheet, row_number, 1, account.title)
            _put(sheet, row_number, 2, row.date, DATE)
            description = row.description if row.side == "bank" else f"(ledger only) {row.description}"
            _put(sheet, row_number, 3, description)
            if row.withdrawal:
                _put(sheet, row_number, 4, row.withdrawal, MONEY)
            if row.deposit:
                _put(sheet, row_number, 5, row.deposit, MONEY)
            _put(sheet, row_number, 6, ", ".join(row.ledger_entries))
            if row.ledger_amount is not None:
                _put(sheet, row_number, 7, row.ledger_amount, MONEY)
            _put(sheet, row_number, 8, row.status, font=_FLAG_FONT if row.status == "Exception" else None)
            _put(sheet, row_number, 9, row.reason, wrap=True)
            row_number += 1
    row_number += 1
    _put(sheet, row_number, 1, "One row per bank line. Anything that is not matched is an exception and has a reason. "
                               "Rows marked '(ledger only)' are ledger entries with no bank line.", font=_NOTE_FONT)
    for account in result.accounts:
        row_number += 2
        _put(sheet, row_number, 1, f"Proof: {account.title} against ledger account {account.ledger_account} "
                                   f"{account.ledger_account_name}", font=Font(bold=True))
        lines = [("Balance per ledger at month-end", account.ledger_closing)]
        lines += [(f"On the bank, not yet in the ledger: {l.description} ({l.date:%b %d})", l.amount) for l in account.open_bank]
        lines += [("Adjusted ledger balance", account.adjusted_ledger), ("Balance per bank statement", account.bank_closing)]
        lines += [(f"In the ledger, not yet on the bank: {l.entry} {l.payee} ({l.date:%b %d})", l.amount) for l in account.open_ledger]
        lines += [("Adjusted bank balance", account.adjusted_bank), ("Difference", account.difference)]
        for label, amount in lines:
            row_number += 1
            _put(sheet, row_number, 3, label)
            _put(sheet, row_number, 7, amount, MONEY)
        _put(sheet, row_number, 8, "Reconciled" if account.reconciled else "NOT RECONCILED",
             font=Font(bold=True) if account.reconciled else _FLAG_FONT)
    for name in result.unreconciled_accounts:
        row_number += 2
        _put(sheet, row_number, 1, f"Ledger account {name}", font=Font(bold=True))
        _put(sheet, row_number, 8, "NOT RECONCILED", font=_FLAG_FONT)
        _put(sheet, row_number, 9, "Not reconciled this month: the Exceptions tab says why.", wrap=True)
    _widths(sheet, [30, 12, 52, 13, 13, 18, 13, 22, 80])
    sheet.freeze_panes = "A2"


def _report_tab(sheet: Worksheet, result: MonthResult) -> None:
    """The report tab is the operating partner's report itself, so what Dana checks is what he gets."""
    from .report_sheet import fill_report_sheet

    fill_report_sheet(sheet, result)


def _explanation(finding) -> str:
    """The controller's explanation, and, for an item to look at again, why it is back."""
    if finding.back_because:
        return finding.back_because + (f" Earlier explanation: {finding.note}" if finding.note else "")
    return finding.note


# --------------------------------------------------------------------------- added tabs


def _exceptions_tab(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    style.apply(sheet, 1, ["#", "Kind", "On Marcus's report?", "What was found", "Detail", "Suggested step", "Amount", "Source",
                           "Status", "Controller's explanation", "First raised"])
    row_number = 2
    for number, finding in enumerate(result.report.exceptions + result.report.notes, 1):
        _put(sheet, row_number, 1, number)
        _put(sheet, row_number, 2, "For information" if finding.severity == "info" else finding.family.capitalize())
        _put(sheet, row_number, 3, "Yes" if finding.for_marcus else "")
        _put(sheet, row_number, 4, finding.title, wrap=True)
        _put(sheet, row_number, 5, finding.detail, wrap=True)
        _put(sheet, row_number, 6, finding.suggestion, wrap=True)
        if finding.amount is not None:
            _put(sheet, row_number, 7, finding.amount, MONEY)
        _put(sheet, row_number, 8, finding.source_text(), wrap=True)
        if finding.severity == "action":        # a note for information has nothing to do, so no status
            _put(sheet, row_number, 9, status_label(finding.status), font=_FLAG_FONT if finding.status == TO_LOOK_AT else None)
        _put(sheet, row_number, 10, _explanation(finding), wrap=True)
        _put(sheet, row_number, 11, finding.first_seen)
        row_number += 1
    if result.resolved:
        row_number += 1
        _put(sheet, row_number, 1, f"Raised in {result.previous_month} and no longer found this month", font=Font(bold=True))
        for memo in result.resolved:
            row_number += 1
            _put(sheet, row_number, 4, memo.title, wrap=True)
            _put(sheet, row_number, 9, "Cleared")
            _put(sheet, row_number, 11, memo.first_seen)
    row_number += 2
    _put(sheet, row_number, 1, "To look at: nothing done yet. Waiting on someone: the fix is not in yet; it comes back next "
                               "month. Accepted as is: it stands as it is. These and the explanations are recorded in the "
                               "month-end tool "
                               "(the Exceptions page, or `monthend note`). An explanation never changes a figure; a file "
                               "does.", font=_NOTE_FONT)
    _widths(sheet, [5, 14, 12, 60, 70, 50, 12, 50, 14, 50, 12])
    sheet.freeze_panes = "A2"


def _entries_tab(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    style.apply(sheet, 1, ["Entry", "Date", "Memo", "Account", "Debit", "Credit", "Why", "Source"])
    row_number = 2
    for entry in suggested_entries(result.report.exceptions + result.report.notes):
        _put(sheet, row_number, 1, entry.number)
        _put(sheet, row_number, 2, entry.date, DATE)
        _put(sheet, row_number, 3, entry.memo)
        _put(sheet, row_number, 4, entry.account)
        if entry.debit:
            _put(sheet, row_number, 5, entry.debit, MONEY)
        if entry.credit:
            _put(sheet, row_number, 6, entry.credit, MONEY)
        _put(sheet, row_number, 7, entry.why, wrap=True)
        _put(sheet, row_number, 8, entry.source, wrap=True)
        row_number += 1
    row_number += 1
    _put(sheet, row_number, 1, "Suggested entries only. Nothing is posted to the ledger by the tool: check each one, choose the "
                               "account where it says so, and book it yourself.", font=_NOTE_FONT)
    _widths(sheet, [7, 12, 46, 40, 13, 13, 70, 50])


def _bridge_tab(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    style.apply(sheet, 1, ["From the ledger to the report", "Amount (before HST)", "Note"])
    row_number = 2
    for line in result.report.bridge:
        if line.kind == "info":
            continue
        bold = Font(bold=True) if line.kind in {"start", "end"} else None
        _put(sheet, row_number, 1, line.label, wrap=True, font=bold)
        _put(sheet, row_number, 2, line.amount, MONEY, font=bold)
        _put(sheet, row_number, 3, line.note, wrap=True)
        row_number += 1
    others = [line for line in result.report.bridge if line.kind == "info"]
    if others:
        row_number += 1
        _put(sheet, row_number, 1, "For information: expense booked by journal, not through a vendor invoice (not on the report)",
             font=Font(bold=True))
        for line in others:
            row_number += 1
            _put(sheet, row_number, 1, line.label, wrap=True)
            _put(sheet, row_number, 2, line.amount, MONEY)
    _widths(sheet, [90, 20, 60])


def _run_notes_tab(sheet: Worksheet, result: MonthResult, style: _HeaderStyle) -> None:
    rows = [
        ("Clinic", f"{result.entity}, {result.clinic}"),
        ("Month", result.month_label),
        ("Run at", f"{result.run_at:%Y-%m-%d %H:%M}"),
        ("Tool version", result.tool_version),
        ("Ledger export", result.ledger_file),
        ("AI readings", f"{result.ai_calls} new, {result.ai_from_saved} from saved readings"
                        + (f"; cost of new readings about ${result.ai_cost:.2f}" if result.ai_cost is not None else "")),
    ]
    for note in result.ai_notes:
        rows.append(("AI note", note))
    for change in result.changes:      # files added, or put in place of others, after the month was first processed
        added = ", ".join(change.added)
        why = f" Explanation: {change.note}" if change.note else ""
        rows.append(("File replaced", f"{change.replaced} was replaced by {added} on {change.at}, by {change.by}. "
                                      f"The earlier run keeps the old file.{why}") if change.replaced else
                    ("File added", f"{added}, added on {change.at} by {change.by}, after the month was first processed.{why}"))
    row_number = 1
    for label, value in rows:
        _put(sheet, row_number, 1, label, font=Font(bold=True))
        _put(sheet, row_number, 2, value, wrap=True)
        row_number += 1
    row_number += 1
    style.apply(sheet, row_number, ["File", "What it is", "How it was read", "Note"])
    readers = {doc.file: (doc.reader, doc.reading_note) for doc in result.documents}
    readers.update({contract.file: (contract.reader, contract.reading_note) for contract in result.contracts})
    from ..intake import KIND_LABELS

    for item in result.inventory:
        row_number += 1
        reader, note = readers.get(item.name, (item.read_by, ""))
        _put(sheet, row_number, 1, item.name)
        _put(sheet, row_number, 2, KIND_LABELS.get(item.kind, item.kind))
        _put(sheet, row_number, 3, reader)
        _put(sheet, row_number, 4, " ".join(part for part in (note, item.note) if part), wrap=True)
    for file, text in result.cover_notes:
        row_number += 2
        _put(sheet, row_number, 1, f"Cover note for reference only (it does not change any figure): {file}", font=Font(bold=True))
        for line in text.splitlines():
            row_number += 1
            _put(sheet, row_number, 1, line)
    _widths(sheet, [62, 22, 22, 90])
