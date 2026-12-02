"""Reads a general ledger export (Excel or CSV) into a ``Ledger``.

Nothing is assumed about where things sit in the file. The header row is found by its
column names, columns are mapped by name, and the clinic, period and opening balances are
read from the lines above the header.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from ..dates import month_bounds, parse_date, parse_period
from ..models import Ledger, LedgerLine
from ..money import ZERO, money, parse_money
from .workbook import _cell, _norm

# Column names we recognise, most specific first. Compared after lower-casing and trimming.
_COLUMNS: dict[str, tuple[str, ...]] = {
    "date": ("date", "entry date", "posting date", "transaction date"),
    "entry": ("entry", "entry no", "entry no.", "entry number", "journal", "journal no", "je", "reference", "ref"),
    "source": ("source", "source code", "type", "journal type"),
    "account": ("account", "account no", "account no.", "account number", "gl account", "account code"),
    "account_name": ("account name", "account description", "gl account name"),
    "payee": ("payee / payer", "payee/payer", "payee", "payer", "name", "vendor", "vendor / customer"),
    "memo": ("memo", "description", "details", "narration", "comment"),
    "debit": ("debit", "debits", "dr"),
    "credit": ("credit", "credits", "cr"),
}
_REQUIRED = ("date", "account", "debit", "credit")


def looks_like_ledger(path: Path) -> bool:
    """Cheap test used when classifying files: does any sheet have a ledger header row?"""
    try:
        return _find_header(_open(path)) is not None
    except Exception:
        return False


def read_ledger(path: Path, relative_name: str | None = None) -> Ledger:
    workbook = _open(path)
    found = _find_header(workbook)
    if found is None:
        raise ValueError(
            f"{path.name}: no ledger table found. I look for a header row with Date, Account, Debit and Credit columns."
        )
    sheet, header_row, columns = found
    preamble = _preamble(sheet, header_row)
    info = _read_preamble(preamble)

    lines: list[LedgerLine] = []
    problems: list[str] = []
    order, mixed = _date_order([_cell(row, columns["date"]) for row in sheet.iter_rows(min_row=header_row + 1, values_only=True)],
                               info.get("period"))
    if mixed:
        problems.append(mixed)
    for row_number, row in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), header_row + 1):
        cell = {name: _cell(row, index) for name, index in columns.items()}.get
        if cell("date") is None and cell("account") is None:
            continue
        date = _date(cell("date"), order)
        account = _account(cell("account"))
        if date is None or not account:
            problems.append(f"Row {row_number}: could not read the date or account, so the row was skipped.")
            continue
        try:
            debit, credit = _amount(cell("debit")), _amount(cell("credit"))
        except ValueError as error:
            # Never read an amount we cannot understand as zero: say so, and the entry's
            # balance check will point at it too.
            problems.append(f"Row {row_number}: {error}, so the row was skipped.")
            continue
        lines.append(
            LedgerLine(
                row=row_number,
                date=date,
                entry=str(cell("entry") or f"row-{row_number}").strip(),
                source=str(cell("source") or "").strip(),
                account=account,
                account_name=str(cell("account_name") or "").strip(),
                payee=str(cell("payee") or "").strip(),
                memo=str(cell("memo") or "").strip(),
                debit=debit,
                credit=credit,
            )
        )
    if not lines:
        raise ValueError(f"{path.name}: the ledger table has a header row but no entries under it.")

    period = info.get("period")
    if period is None:
        # No period sentence: take the calendar month most of the entries fall in, so one
        # entry back-dated into last month does not move the whole month.
        counts = Counter((line.date.year, line.date.month) for line in lines)
        year, month = max(counts, key=lambda year_month: (counts[year_month], year_month))
        period = month_bounds(dt.date(year, month, 1))
        problems.append("The export does not state its period, so I used the month most of its entries fall in.")

    account_names = {line.account: line.account_name for line in lines if line.account_name}
    for account, name in info.get("opening_names", {}).items():
        account_names.setdefault(account, name)

    ledger = Ledger(
        file=relative_name or path.name,
        system=info.get("system"),
        entity=info.get("entity", ""),
        clinic=info.get("clinic", ""),
        period_start=period[0],
        period_end=period[1],
        opening_balances=info.get("opening_balances", {}),
        account_names=account_names,
        lines=lines,
        problems=problems,
    )
    ledger.problems.extend(_self_checks(ledger))
    return ledger


# --------------------------------------------------------------------------- internals


def _open(path: Path):
    if path.suffix.lower() == ".csv":
        return _CsvBook(_csv_rows(path))
    import openpyxl

    return openpyxl.load_workbook(str(path), data_only=True)


class _CsvSheet:
    """Just enough of an openpyxl worksheet for the reader: rows of values, numbered from 1."""

    title = "CSV"

    def __init__(self, rows: list[list]):
        self.rows = rows

    def iter_rows(self, min_row: int = 1, max_row: int | None = None, values_only: bool = True):
        end = len(self.rows) if max_row is None else min(max_row, len(self.rows))
        for row in self.rows[max(min_row, 1) - 1:end]:
            yield tuple(row)


class _CsvBook:
    def __init__(self, rows: list[list]):
        self.worksheets = [_CsvSheet(rows)]


def _csv_rows(path: Path) -> list[list]:
    """A CSV export as rows of text (blank cells as None). Handles Excel's UTF-8 and Windows encodings
    and comma, semicolon or tab separators."""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [[(cell.strip() or None) for cell in row] for row in csv.reader(io.StringIO(text), dialect)]


def _find_header(workbook):
    """Return (sheet, header row number, {field: column index}) for the first sheet with a ledger header."""
    for sheet in workbook.worksheets:
        for row_number, row in enumerate(sheet.iter_rows(min_row=1, max_row=60, values_only=True), 1):
            labels = [_norm(v) for v in row]
            columns: dict[str, int] = {}
            for field_name, aliases in _COLUMNS.items():
                for alias in aliases:
                    if alias in labels:
                        index = labels.index(alias)
                        if index not in columns.values():
                            columns[field_name] = index
                            break
            if all(name in columns for name in _REQUIRED):
                return sheet, row_number, columns
    return None


def _preamble(sheet, header_row: int) -> list[str]:
    lines = []
    for row in sheet.iter_rows(min_row=1, max_row=header_row - 1, values_only=True):
        text = " ".join(str(v).strip() for v in row if v not in (None, ""))
        if text:
            lines.append(text)
    return lines


_LEGAL_TAIL = re.compile(r"^(inc|ltd|limited|corp|llc|llp|co)\.?$", re.IGNORECASE)


def _read_preamble(lines: list[str]) -> dict:
    """Pull the system name, entity, clinic, period and opening balances out of the lines above the table."""
    info: dict = {}
    joined = " ".join(lines)

    period = parse_period(joined)
    if period:
        info["period"] = period

    opening_balances: dict[str, Decimal] = {}
    opening_names: dict[str, str] = {}
    opening_text = re.search(r"opening balances?[^:]*:(.*)", joined, re.IGNORECASE)
    if opening_text:
        for account, name, amount in re.findall(
            r"account\s+(\d+)\s+(.+?)\s+(-?\(?\$?[\d,]+\.\d{2}\)?)(?=[;.,]|\s|$)", opening_text.group(1), re.IGNORECASE
        ):
            value = parse_money(amount)
            if value is not None:
                opening_balances[account] = value
                opening_names[account] = name.strip()
    info["opening_balances"] = opening_balances
    info["opening_names"] = opening_names

    # The identity lines are the ones that are neither the period sentence nor the balances.
    identity = [
        line for line in lines
        if not re.search(r"opening balance|activity for|exported|period", line, re.IGNORECASE)
    ]
    for line in identity:
        if ":" in line and "system" not in info and len(identity) > 1:
            info["system"] = line.split(":")[0].strip()
            continue
        parts = [p.strip() for p in line.split(",") if p.strip()]
        merged: list[str] = []
        for part in parts:
            if merged and _LEGAL_TAIL.match(part):
                merged[-1] = f"{merged[-1]}, {part}"
            else:
                merged.append(part)
        if merged and "entity" not in info:
            info["entity"] = merged[0]
            info["clinic"] = merged[-1]
    return info


def _date(value, order: str | None = None) -> dt.date | None:
    """An entry's date as written, or as Excel keeps a date in a cell left in General format: a day count
    (46268 is 2026-09-03). Only counts that fall between 1954 and 2119 are taken for dates. ``order`` is how
    the export writes its all-number dates (see ``_date_order``)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 20000 <= value < 80000:
        from openpyxl.utils.datetime import from_excel

        return from_excel(value).date()
    return parse_date(value, order=order)


_NUMBER_DATE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\b")     # 03/09/2026, written as text


def _date_order(values: list, period: tuple[dt.date, dt.date] | None) -> tuple[str | None, str]:
    """How an export writes its all-number dates, decided once for the whole file: "dmy", "mdy" or None
    (each read as it stands), and a problem line when the file writes them both ways.

    A date whose first part is over 12 (15/09/2026) can only be day first, and one whose second part is over
    12 (09/15/2026) only month first: one of either settles the file. When every date could be either, the
    order that puts them in the export's own period is taken; with no period stated, the order that puts
    the most entries in one month. Cells Excel holds as dates are not written either way and do not count.
    """
    written = [(int(m.group(1)), int(m.group(2)), value) for value in values
               if isinstance(value, str) and (m := _NUMBER_DATE.search(value))]
    if not written:
        return None, ""
    day_first = [value for first, _, value in written if first > 12]
    month_first = [value for _, second, value in written if second > 12]
    if day_first and month_first:
        return None, (f"The export writes some dates day first ({day_first[0].strip()}) and some month first "
                      f"({month_first[0].strip()}), so each date was read as it stands: check the dates that could be "
                      "either way.")
    if day_first or month_first:
        return ("dmy" if day_first else "mdy"), ""

    def fit(order: str) -> int:
        dates = [date for _, _, value in written if (date := parse_date(value, order=order))]
        if period:
            return sum(period[0] <= date <= period[1] for date in dates)
        return max(Counter((date.year, date.month) for date in dates).values(), default=0)

    by_day, by_month = fit("dmy"), fit("mdy")
    if by_day == by_month:
        return None, ""
    return ("dmy" if by_day > by_month else "mdy"), ""


def _account(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _amount(value) -> Decimal:
    """A debit or credit cell as an amount. Blank (or a lone dash) is zero; anything else that is
    not an amount raises ValueError, so it is reported rather than read as zero."""
    if value in (None, "") or str(value).strip() in {"-", "–", "—"}:
        return ZERO
    try:
        return money(value)
    except (ValueError, TypeError):
        raise ValueError(f"the amount '{value}' could not be read") from None


def _self_checks(ledger: Ledger) -> list[str]:
    problems: list[str] = []
    entries = ledger.by_entry()
    for entry, lines in entries.items():
        difference = sum((line.amount for line in lines), ZERO)
        if difference != ZERO:
            problems.append(f"Entry {entry} does not balance: debits and credits differ by {abs(difference):,.2f}.")
    outside = [l for l in ledger.lines if not (ledger.period_start <= l.date <= ledger.period_end)]
    if outside:
        entries = sorted({l.entry for l in outside})
        problems.append(
            f"{len(entries)} entr{'y is' if len(entries) == 1 else 'ies are'} dated outside the export's period: "
            + ", ".join(entries[:6]) + ("..." if len(entries) > 6 else "")
        )
    numbered = sorted({int(m.group(2)) for e in entries if (m := re.fullmatch(r"(\D*)(\d+)", e))})
    if len(numbered) >= 3:
        missing = sorted(set(range(numbered[0], numbered[-1] + 1)) - set(numbered))
        if missing:
            problems.append(
                f"Entry numbers skip {len(missing)} value(s) between {numbered[0]} and {numbered[-1]} "
                f"(first missing: {missing[0]}). An entry may have been deleted or left out of the export."
            )
    return problems
