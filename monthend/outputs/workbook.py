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
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..dates import tidy
from ..models import TO_LOOK_AT, status_label
from ..money import ZERO, fmt
from ..names import same_vendor
from ..readers.workbook import heading_column, opening_list, role_of
from ..results import MonthResult
from ..text import printable
from . import output_names, save_book
from .entries import suggested_entries
from .report_sheet import BOLD, FLAG_FONT, HEADER_FILL, HEADER_FONT, MONEY, as_text, fill_report_sheet

DATE = "yyyy-mm-dd"
_NOTE_FONT = Font(color="666666")
_WRAP = Alignment(wrap_text=True, vertical="top")


def write_workbook(result: MonthResult, template: Path | None, out_dir: Path) -> Path:
    """Write the completed workbook and return its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    book = load_workbook(str(template)) if template and Path(template).exists() else _blank_book()
    found: dict[str, tuple[Worksheet, int]] = {}      # role -> Dana's tab and the row of its headings
    headed: list[tuple[Worksheet, int]] = []          # every tab the tool knows, in Dana's order
    lists: list[Worksheet] = []
    for sheet in list(book.worksheets):
        role, header_row, _ = role_of(sheet)
        if role:
            headed.append((sheet, header_row))
        if role == "open_payables":
            if sheet.title != _list_title(result):  # this month's own list, from an earlier run: made afresh below
                lists.append(sheet)
        elif role and role not in found:
            found[role] = (sheet, header_row)
    # A workbook completed by the tool holds two lists, and Dana may keep several, in any order. Only the one this
    # month opens from stays: the latest dated before the month. The others stay in the earlier months' workbooks.
    if (opening := opening_list(lists, result.period_start)) is not None:
        found["open_payables"] = (opening, 0)
    for sheet in lists:
        if sheet is not opening:
            book.remove(sheet)
    style = _HeaderStyle(*next(((sheet, row) for sheet, row in headed if sheet in book.worksheets), (None, 1)))

    def tab(role: str, title: str) -> tuple[Worksheet, int]:
        """Dana's tab for ``role`` and its heading row; a new tab, headed in row 1, when her workbook has none."""
        return found.get(role) or (book.create_sheet(title), 1)

    _contract_tab(*tab("contract_vendors", "Contract vendors"), result, style)
    _invoice_log(*tab("invoice_log", "Invoice log"), result, style)
    _open_payables(book, found.get("open_payables", (None, 0))[0], result, style)
    _bank_rec(*tab("bank_rec", "Bank rec"), result, style)
    # The report tab is the operating partner's report itself, so what Dana checks is what he gets.
    fill_report_sheet(tab("report", "Vendor spend report")[0], result)
    _exceptions_tab(_fresh(book, "Exceptions"), result, style)
    _entries_tab(_fresh(book, "Entries to book"), result, style)
    _bridge_tab(_fresh(book, "Bridge"), result, style)
    _run_notes_tab(_fresh(book, "Run notes"), result, style)

    return save_book(book, out_dir / output_names(result)["workbook"])


# --------------------------------------------------------------------------- helpers


class _HeaderStyle:
    """The look of Dana's own heading rows, copied from her workbook so new tabs match."""

    def __init__(self, sheet: Worksheet | None, header_row: int = 1):
        cell = sheet.cell(row=header_row, column=1) if sheet is not None else None
        usable = cell is not None and cell.fill is not None and cell.fill.fill_type
        self.font = copy.copy(cell.font) if usable else HEADER_FONT
        self.fill = copy.copy(cell.fill) if usable else HEADER_FILL

    def apply(self, sheet: Worksheet, row: int, labels: list[str], first_column: int = 1) -> None:
        for column, label in enumerate(labels, first_column):
            cell = as_text(sheet.cell(row=row, column=column, value=label))
            cell.font, cell.fill, cell.alignment = self.font, self.fill, _WRAP     # stored by value: no copy needed


def _blank_book() -> Workbook:
    book = Workbook()
    book.remove(book.active)
    return book


def _fresh(book: Workbook, title: str) -> Worksheet:
    if title in book.sheetnames:
        book.remove(book[title])
    return book.create_sheet(title)


def _clear(sheet: Worksheet, header_row: int) -> None:
    """Make room for the tool's table, from Dana's heading row down; the rows above it (a title) stay as she has them.

    Cells merged there are split first: a merged cell cannot be written, and openpyxl leaves a merge
    in place when the rows under it are deleted, so it would cover whichever row is written there next.
    """
    for merged in list(sheet.merged_cells.ranges):
        if merged.max_row >= header_row:
            sheet.unmerge_cells(str(merged))
    if sheet.max_row > header_row:
        sheet.delete_rows(header_row + 1, sheet.max_row - header_row)


def _list_title(result: MonthResult) -> str:
    """The name of this month's tab of unpaid invoices: "Open payables Sep 30"."""
    title = f"Open payables {result.period_end:%b} {result.period_end.day}" if result.period_end else "Open payables"
    return title[:31]


def _put(sheet: Worksheet, row: int, column: int, value, number_format: str | None = None, wrap: bool = False, font=None):
    if isinstance(value, Decimal):
        value = float(value)
    elif isinstance(value, str):
        value = printable(tidy(value))      # one stray control character would lose the whole workbook
    cell = as_text(sheet.cell(row=row, column=column, value=value))
    if number_format:
        cell.number_format = number_format
    if wrap:
        cell.alignment = _WRAP
    if font is not None:
        cell.font = font
    return cell


def _widths(sheet: Worksheet, widths: list[float], first_column: int = 1) -> None:
    for index, width in enumerate(widths, first_column):
        sheet.column_dimensions[get_column_letter(index)].width = width


# --------------------------------------------------------------------------- Dana's tabs


def _contract_tab(sheet: Worksheet, header: int, result: MonthResult, style: _HeaderStyle) -> None:
    labels = ["Vendor", "What it covers", "Contract start", "Monthly amount per contract (before HST)",
              "Amendment on file?", "Amended amount", "Effective", "GL account", "Source", "Note"]
    _clear(sheet, header)
    style.apply(sheet, header, labels)
    row_number = header + 1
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


def _invoice_log(sheet: Worksheet, header: int, result: MonthResult, style: _HeaderStyle) -> None:
    labels = ["Invoice date", "Vendor", "Invoice no.", "GL account", "Subtotal", "HST", "Other tax", "Total",
              "Contract vendor?", "Amount per contract", "Above / (below) contract", "Paid on (bank date)", "Amount paid",
              "Source file", "Notes"]
    _clear(sheet, header)
    style.apply(sheet, header, labels)
    row_number = header + 1
    documents = {}
    for document in result.documents:
        documents.setdefault(document.file, document)      # the first, if a file was read twice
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
                     font=FLAG_FONT if record.contract_variance else None)
        notes = list(record.notes)
        document = documents.get(record.doc_file) if record.doc_file else None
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
        _put(sheet, row_number, 1, "Documents in the folder that are not counted in this month", font=BOLD)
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
    sheet.freeze_panes = f"A{header + 1}"


def _open_payables(book: Workbook, earlier: Worksheet | None, result: MonthResult, style: _HeaderStyle) -> None:
    payables = result.payables
    # Last month's list: show what happened to each item.
    if earlier is not None:
        _, header_row, columns = role_of(earlier)
        at = heading_column(columns, "invoice no")      # where Dana keeps the invoice number; the second column if unsure
        number_column = 2 if at is None else at + 1
        last_column = earlier.max_column
        marked = str(earlier.cell(row=header_row, column=last_column).value or "").strip().lower() == "payment entry"
        # Marked already by an earlier run of this month (its completed workbook is the template): marked again
        # from this run, in the same columns.
        base = last_column - 2 if marked else last_column + 1
        if not marked:
            style.apply(earlier, header_row, ["Paid on (bank date)", "Amount paid", "Payment entry"], first_column=base)
            _widths(earlier, [16, 16, 16], first_column=base)
        for row in range(header_row + 1, earlier.max_row + 1):
            if marked:
                for column in range(base, base + 3):
                    earlier.cell(row=row, column=column).value = None
            number = str(earlier.cell(row=row, column=number_column).value or "").strip()
            paid = payables.opening_paid.get(number)
            if not paid:
                continue
            last = max(paid, key=lambda a: a.bank_date or a.ledger_date)
            _put(earlier, row, base, last.bank_date or last.ledger_date, DATE)
            _put(earlier, row, base + 1, sum((a.amount for a in paid), ZERO), MONEY)
            _put(earlier, row, base + 2, ", ".join(a.payment_entry for a in paid))

    sheet = _fresh(book, _list_title(result))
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
    _put(sheet, row_number, 1, "Unpaid invoices at month-end", font=BOLD)
    _put(sheet, row_number, 4, payables.documents_closing, MONEY, font=BOLD)
    row_number += 2
    _put(sheet, row_number, 1, "How this ties to the ledger's accounts payable", font=BOLD)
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
    _put(sheet, row_number, 1, "Unpaid invoices at month-end (as listed above)", font=BOLD)
    _put(sheet, row_number, 4, payables.ledger_closing - sum((c.amount for c in payables.corrections), ZERO) - payables.unexplained,
         MONEY, font=BOLD)
    if payables.unexplained != ZERO:
        row_number += 1
        _put(sheet, row_number, 1, "Unexplained difference", font=FLAG_FONT)
        _put(sheet, row_number, 4, payables.unexplained, MONEY, font=FLAG_FONT)
    row_number += 2
    _put(sheet, row_number, 1, f"Produced by the month-end tool: invoices entered in {result.month_label} and still unpaid at month-end.",
         font=_NOTE_FONT)
    _widths(sheet, [60, 14, 13, 20, 13, 50])


def _bank_rec(sheet: Worksheet, header: int, result: MonthResult, style: _HeaderStyle) -> None:
    _clear(sheet, header)
    style.apply(sheet, header, ["Account", "Bank date", "Bank description", "Withdrawal", "Deposit", "GL entry",
                                "GL amount", "Status (Matched / Exception)", "Reason"])
    row_number = header + 1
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
            _put(sheet, row_number, 8, row.status, font=FLAG_FONT if row.status == "Exception" else None)
            _put(sheet, row_number, 9, row.reason, wrap=True)
            row_number += 1
    row_number += 1
    _put(sheet, row_number, 1, "One row per bank line. Anything that is not matched is an exception and has a reason. "
                               "Rows marked '(ledger only)' are ledger entries with no bank line.", font=_NOTE_FONT)
    for account in result.accounts:
        row_number += 2
        _put(sheet, row_number, 1, f"Proof: {account.title} against ledger account {account.ledger_account} "
                                   f"{account.ledger_account_name}", font=BOLD)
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
             font=BOLD if account.reconciled else FLAG_FONT)
    for name in result.unreconciled_accounts:
        row_number += 2
        _put(sheet, row_number, 1, f"Ledger account {name}", font=BOLD)
        _put(sheet, row_number, 8, "NOT RECONCILED", font=FLAG_FONT)
        _put(sheet, row_number, 9, "Not reconciled this month: the Exceptions tab says why.", wrap=True)
    _widths(sheet, [30, 12, 52, 13, 13, 18, 13, 22, 80])
    sheet.freeze_panes = f"A{header + 1}"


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
            _put(sheet, row_number, 9, status_label(finding.status), font=FLAG_FONT if finding.status == TO_LOOK_AT else None)
        _put(sheet, row_number, 10, _explanation(finding), wrap=True)
        _put(sheet, row_number, 11, finding.first_seen)
        row_number += 1
    if result.resolved:
        row_number += 1
        _put(sheet, row_number, 1, f"Raised in {result.previous_month} and no longer found this month", font=BOLD)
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
        bold = BOLD if line.kind in {"start", "end"} else None
        _put(sheet, row_number, 1, line.label, wrap=True, font=bold)
        _put(sheet, row_number, 2, line.amount, MONEY, font=bold)
        _put(sheet, row_number, 3, line.note, wrap=True)
        row_number += 1
    others = [line for line in result.report.bridge if line.kind == "info"]
    if others:
        row_number += 1
        _put(sheet, row_number, 1, "For information: expense booked by journal, not through a vendor invoice (not on the report)",
             font=BOLD)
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
        _put(sheet, row_number, 1, label, font=BOLD)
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
        _put(sheet, row_number, 1, f"Cover note for reference only (it does not change any figure): {file}", font=BOLD)
        for line in text.splitlines():
            row_number += 1
            _put(sheet, row_number, 1, line)
    _widths(sheet, [62, 22, 22, 90])
