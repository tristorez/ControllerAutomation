"""The engine: one function that runs a month for a clinic.

Every front door (command line, local web app, a hosted service later) calls ``run_month``.
Nothing in here prints, opens a window or knows about a web framework.

The run keeps going whatever it meets. The only thing that stops it is having no ledger
export to anchor the clinic and month on.
"""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path
from typing import Callable

from .cache import ReadingCache
from .dates import month_key, month_label
from .intake import Inventory, Item, take_inventory
from .models import BankStatement, Finding, Ledger, SourceRef
from .readers.ledger import read_ledger
from .readers.statement import read_statement
from .reconcile.bank import AccountRec, pair_accounts, reconcile_account
from .results import InventoryRow, MonthResult
from .settings import Settings

Progress = Callable[[str, int, int, str], None]


class NoLedgerError(RuntimeError):
    """Raised when the month's files contain no ledger export that can be read."""


def _quiet(stage: str, done: int, total: int, detail: str) -> None:
    return None


def run_month(source: Path | str, settings: Settings, progress: Progress | None = None,
              refresh: bool = False, staging: Path | None = None) -> MonthResult:
    progress = progress or _quiet
    started = time.time()
    cache = ReadingCache(settings.workspace / "readings", refresh=refresh)

    inventory = take_inventory(Path(source), cache, staging=staging, progress=progress)
    result = MonthResult(run_at=dt.datetime.now().replace(microsecond=0), source=str(source))
    result.inventory = [InventoryRow(name=i.name, kind=i.kind, read_by=i.read_by, note=i.note) for i in inventory.items]
    result.skipped_files = inventory.skipped

    ledger = _read_the_ledger(inventory, result)
    result.entity, result.clinic = ledger.entity, ledger.clinic
    result.period_start, result.period_end = ledger.period_start, ledger.period_end
    result.month, result.month_label = month_key(ledger.period_end), month_label(ledger.period_end)
    result.ledger_file = ledger.file

    progress("Reconciling the bank accounts", 0, 1, "")
    statements = _read_statements(inventory, ledger, result)
    result.accounts = _reconcile(statements, ledger, result)
    for account in result.accounts:
        result.findings.extend(account.findings)

    result.seconds = round(time.time() - started, 1)
    progress("Done", 1, 1, "")
    return result


# --------------------------------------------------------------------------- steps


def _read_the_ledger(inventory: Inventory, result: MonthResult) -> Ledger:
    ledgers: list[tuple[Item, Ledger]] = []
    errors: list[str] = []
    for item in inventory.of("ledger"):
        try:
            ledgers.append((item, read_ledger(item.path, item.name)))
        except Exception as error:
            errors.append(f"{item.name}: {error}")
    if not ledgers:
        raise NoLedgerError(
            "No ledger export could be read from these files, so there is nothing to anchor the month on. "
            + (" ".join(errors) if errors else "I look for a spreadsheet with Date, Account, Debit and Credit columns.")
        )
    # More than one export: use the one with the most entries and say so.
    ledgers.sort(key=lambda pair: len(pair[1].lines), reverse=True)
    item, ledger = ledgers[0]
    for other_item, _ in ledgers[1:]:
        result.findings.append(Finding(
            rule="extra_ledger_export", family="inputs", scope="month",
            identity=f"extra_ledger_export:{other_item.name}",
            title=f"A second ledger export was found and not used: {other_item.name}",
            detail=f"The month was run from {item.name}, which has more entries.",
            sources=[SourceRef(kind="file", file=other_item.name)],
        ))
    for problem in ledger.problems:
        result.findings.append(Finding(
            rule="ledger_check", family="inputs", scope="month",
            identity=f"ledger_check:{problem[:80]}",
            title=f"Ledger export: {problem}",
            sources=[SourceRef(kind="file", file=ledger.file)],
        ))
    return ledger


def _read_statements(inventory: Inventory, ledger: Ledger, result: MonthResult) -> list[BankStatement]:
    statements: list[BankStatement] = []
    for item in inventory.of("statement"):
        try:
            statement = read_statement(item.pages, item.name, item.read_by, default_year=ledger.period_end.year)
        except Exception as error:
            result.findings.append(Finding(
                rule="statement_unreadable", family="inputs", scope="month",
                identity=f"statement_unreadable:{item.name}",
                title=f"A bank statement could not be read: {item.name}",
                detail=str(error), sources=[SourceRef(kind="file", file=item.name)],
            ))
            continue
        # A statement for another month is set aside, not reconciled against this month's ledger.
        if statement.period_end and month_key(statement.period_end) != month_key(ledger.period_end):
            result.findings.append(Finding(
                rule="statement_wrong_month", family="inputs", scope="month",
                identity=f"statement_wrong_month:{statement.account}:{statement.period_end}",
                title=(f"{statement.label} {statement.account}: the statement is for "
                       f"{month_label(statement.period_end)}, not {month_label(ledger.period_end)}"),
                detail="It was set aside and that account was not reconciled.",
                suggestion=f"Add the {month_label(ledger.period_end)} statement and run the month again.",
                sources=[SourceRef(kind="file", file=item.name)],
            ))
            continue
        statements.append(statement)
    return statements


def _reconcile(statements: list[BankStatement], ledger: Ledger, result: MonthResult) -> list[AccountRec]:
    accounts: list[AccountRec] = []
    paired_ledger_accounts: set[str] = set()
    for statement, ledger_account in pair_accounts(statements, ledger):
        if ledger_account is None:
            result.findings.append(Finding(
                rule="statement_without_ledger_account", family="inputs", scope="month",
                identity=f"statement_without_ledger_account:{statement.account}",
                title=f"{statement.label} {statement.account}: no bank account in the ledger matches this statement",
                detail="It was not reconciled.",
                sources=[SourceRef(kind="file", file=statement.file)],
            ))
            continue
        paired_ledger_accounts.add(ledger_account)
        accounts.append(reconcile_account(statement, ledger, ledger_account))

    for account in ledger.opening_balances:
        if account not in paired_ledger_accounts:
            name = ledger.account_names.get(account, "")
            result.findings.append(Finding(
                rule="ledger_account_without_statement", family="inputs", scope="month",
                identity=f"ledger_account_without_statement:{account}:{result.month}",
                title=f"No bank statement was found for ledger account {account} {name}".strip(),
                detail="That account was not reconciled this month.",
                suggestion="Add the statement to the month's folder and run again.",
                sources=[SourceRef(kind="ledger", locator=f"account {account}")],
            ))
    return accounts
