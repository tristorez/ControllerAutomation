"""Reads Dana's tracking workbook: her contract list, her invoice log, last month's unpaid
invoices and the layout of the report.

Tabs are recognised by the headings they carry, not by their names or order, so a renamed
tab ("Open payables Sep 30") or the tool's own output from last month reads the same way.
The workbook is treated as Dana's view, not as the truth: contract amounts are checked
against the contracts themselves, and her log against the invoices.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, Field

from ..dates import parse_date
from ..money import money


class ContractVendorRow(BaseModel):
    row: int
    vendor: str
    covers: str = ""
    start: dt.date | None = None
    monthly_amount: Decimal | None = None
    amendment_on_file: str = ""
    amended_amount: Decimal | None = None
    amended_effective: dt.date | None = None
    gl_account: str = ""             # e.g. "6410 Software"


class LoggedInvoice(BaseModel):
    row: int
    invoice_date: dt.date | None = None
    vendor: str = ""
    number: str = ""
    gl_account: str = ""
    subtotal: Decimal | None = None
    hst: Decimal | None = None
    other_tax: Decimal | None = None
    total: Decimal | None = None
    contract_vendor: str = ""


class OpenPayable(BaseModel):
    vendor: str
    number: str
    invoice_date: dt.date | None = None
    total: Decimal
    due: dt.date | None = None
    notes: str = ""


class Category(BaseModel):
    code: str                        # "5010"
    name: str                        # "Medical supplies"

    @property
    def label(self) -> str:
        return f"{self.code} {self.name}".strip()


class ReportLayout(BaseModel):
    sheet: str = ""
    title: str = ""                                               # the heading Dana uses for the report
    subtitle: str = ""
    contract_vendors: list[str] = Field(default_factory=list)     # in Dana's order
    categories: list[Category] = Field(default_factory=list)      # her standard rows, always printed


class TrackingWorkbook(BaseModel):
    file: str
    sheets: dict[str, str] = Field(default_factory=dict)          # role -> sheet name
    contract_vendors: list[ContractVendorRow] = Field(default_factory=list)
    invoice_log: list[LoggedInvoice] = Field(default_factory=list)
    open_payables: list[OpenPayable] = Field(default_factory=list)
    open_payables_as_of: dt.date | None = None
    layout: ReportLayout = Field(default_factory=ReportLayout)
    problems: list[str] = Field(default_factory=list)


def read_workbook(path: Path, relative_name: str | None = None, month_start: dt.date | None = None) -> TrackingWorkbook:
    import openpyxl

    book = openpyxl.load_workbook(str(path), data_only=True)
    result = TrackingWorkbook(file=relative_name or path.name)
    for sheet in book.worksheets:
        role, header_row, columns = _role_of(sheet)
        if role is None:
            continue
        # The last sheet of a kind wins for payables (the most recent list); the first for the rest.
        if role in result.sheets and role != "open_payables":
            continue
        result.sheets[role] = sheet.title
        try:
            if role == "contract_vendors":
                result.contract_vendors = _contract_vendors(sheet, header_row, columns)
            elif role == "invoice_log":
                result.invoice_log = _invoice_log(sheet, header_row, columns)
            elif role == "open_payables":
                result.open_payables = _open_payables(sheet, header_row, columns)
                result.open_payables_as_of = _as_of(sheet, month_start)
            elif role == "report":
                result.layout = _layout(sheet)
        except Exception as error:
            result.problems.append(f"Tab '{sheet.title}' could not be read fully: {error}")
    return result


# --------------------------------------------------------------------------- recognising tabs


def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _role_of(sheet):
    """Work out what a tab is from its headings. Returns (role, header row, {heading: column index})."""
    for row_number, row in enumerate(sheet.iter_rows(min_row=1, max_row=15, values_only=True), 1):
        labels = [_norm(v) for v in row]
        joined = " | ".join(label for label in labels if label)
        columns = {label: index for index, label in enumerate(labels) if label}
        if "vendor spend report" in joined or "other spend by category" in joined:
            return "report", row_number, columns
        if "invoice no." in joined or "invoice no" in joined:
            if "subtotal" in joined:
                return "invoice_log", row_number, columns
            if "vendor" in joined and ("due" in joined or "total" in joined):
                return "open_payables", row_number, columns
        if "vendor" in joined and "per contract" in joined:
            return "contract_vendors", row_number, columns
        if "bank date" in joined and "status" in joined:
            return "bank_rec", row_number, columns
    # The report tab may start with its title rather than a heading row.
    for row in sheet.iter_rows(min_row=1, max_row=30, max_col=2, values_only=True):
        if any("other spend by category" in _norm(v) or "vendor spend report" in _norm(v) for v in row):
            return "report", 1, {}
    return None, 0, {}


def _column(columns: dict[str, int], *fragments: str) -> int | None:
    """The first column whose heading contains every fragment."""
    for label, index in columns.items():
        if all(fragment in label for fragment in fragments):
            return index
    return None


def _cell(row, index):
    return row[index] if index is not None and index < len(row) else None


def _amount(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return money(value)
    except (ValueError, TypeError):
        return None


# --------------------------------------------------------------------------- reading tabs


def _contract_vendors(sheet, header_row: int, columns: dict[str, int]) -> list[ContractVendorRow]:
    c_vendor = _column(columns, "vendor")
    c_covers = _column(columns, "covers")
    c_start = _column(columns, "start")
    c_amount = _column(columns, "per contract")
    c_amend = _column(columns, "amendment")
    c_amended = _column(columns, "amended amount")
    c_effective = _column(columns, "effective")
    c_account = _column(columns, "gl account") or _column(columns, "account")
    rows = []
    for row_number, row in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), header_row + 1):
        vendor = str(_cell(row, c_vendor) or "").strip()
        if not vendor:
            continue
        rows.append(ContractVendorRow(
            row=row_number, vendor=vendor, covers=str(_cell(row, c_covers) or "").strip(),
            start=parse_date(_cell(row, c_start)), monthly_amount=_amount(_cell(row, c_amount)),
            amendment_on_file=str(_cell(row, c_amend) or "").strip(),
            amended_amount=_amount(_cell(row, c_amended)), amended_effective=parse_date(_cell(row, c_effective)),
            gl_account=str(_cell(row, c_account) or "").strip(),
        ))
    return rows


def _invoice_log(sheet, header_row: int, columns: dict[str, int]) -> list[LoggedInvoice]:
    c_date = _column(columns, "invoice date") or _column(columns, "date")
    c_vendor = _column(columns, "vendor")
    c_number = _column(columns, "invoice no")
    c_account = _column(columns, "gl account")
    c_subtotal = _column(columns, "subtotal")
    c_hst = _column(columns, "hst")
    c_other = _column(columns, "other tax")
    c_total = columns.get("total")
    c_contract = _column(columns, "contract vendor")
    rows = []
    for row_number, row in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), header_row + 1):
        number = str(_cell(row, c_number) or "").strip()
        vendor = str(_cell(row, c_vendor) or "").strip()
        if not number and not vendor:
            continue
        rows.append(LoggedInvoice(
            row=row_number, invoice_date=parse_date(_cell(row, c_date)), vendor=vendor, number=number,
            gl_account=str(_cell(row, c_account) or "").strip(), subtotal=_amount(_cell(row, c_subtotal)),
            hst=_amount(_cell(row, c_hst)), other_tax=_amount(_cell(row, c_other)), total=_amount(_cell(row, c_total)),
            contract_vendor=str(_cell(row, c_contract) or "").strip(),
        ))
    return rows


def _open_payables(sheet, header_row: int, columns: dict[str, int]) -> list[OpenPayable]:
    c_vendor = _column(columns, "vendor")
    c_number = _column(columns, "invoice no")
    c_date = _column(columns, "invoice date")
    c_total = _column(columns, "total")
    c_due = _column(columns, "due")
    c_notes = _column(columns, "notes") or _column(columns, "note")
    rows = []
    for row in sheet.iter_rows(min_row=header_row + 1, values_only=True):
        number = str(_cell(row, c_number) or "").strip()
        total = _amount(_cell(row, c_total))
        if not number or total is None:
            continue   # a note line under the table, or a blank row
        rows.append(OpenPayable(
            vendor=str(_cell(row, c_vendor) or "").strip(), number=number, invoice_date=parse_date(_cell(row, c_date)),
            total=total, due=parse_date(_cell(row, c_due)), notes=str(_cell(row, c_notes) or "").strip(),
        ))
    return rows


def _as_of(sheet, month_start: dt.date | None) -> dt.date | None:
    """The date an open-payables list is as of, from the tab's name ('Open payables Aug 31') or a note in it."""
    year = (month_start - dt.timedelta(days=1)).year if month_start else None
    candidates = [sheet.title]
    for row in sheet.iter_rows(min_row=1, max_row=40, max_col=3, values_only=True):
        candidates.extend(str(v) for v in row if isinstance(v, str))
    later = None
    for text in candidates:
        date = parse_date(text, default_year=year)
        if date and (month_start is None or date < month_start):
            return date
        if date and later is None and text == sheet.title:
            later = date       # the tab is named for a date inside or after this month
    if later is not None:
        return later
    return (month_start - dt.timedelta(days=1)) if month_start else None


def _layout(sheet) -> ReportLayout:
    layout = ReportLayout(sheet=sheet.title)
    mode = None
    heading_done = False
    for row in sheet.iter_rows(min_row=1, max_row=80, max_col=1, values_only=True):
        text = str(row[0] or "").strip()
        lowered = text.lower()
        if lowered == "contract vendor":
            heading_done = True
        if text and not heading_done:
            if not layout.title:
                layout.title = text
            elif not layout.subtitle:
                layout.subtitle = text
            continue
        if lowered == "contract vendor":
            mode = "vendors"
        elif lowered.startswith("other spend by category"):
            mode = "categories"
        elif lowered.startswith("exceptions"):
            mode = None
        elif not text:
            mode = None if mode else mode
        elif mode == "vendors":
            layout.contract_vendors.append(text)
        elif mode == "categories":
            m = re.match(r"^(\d{3,6})\s+(.*)$", text)
            layout.categories.append(Category(code=m.group(1), name=m.group(2).strip()) if m else Category(code="", name=text))
    return layout
