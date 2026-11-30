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
from .names import vendor_key
from .profile import Profile, VendorInfo, build_profile
from .readers.ladder import read_documents
from .readers.ledger import read_ledger
from .readers.statement import read_statement
from .readers.workbook import TrackingWorkbook, read_workbook
from .reconcile.bank import AccountRec, pair_accounts, reconcile_account
from .reconcile.contracts import check_contracts, key_date_findings
from .reconcile.payables import OpenItem, build_payables
from .reconcile.report import build_report
from .results import InventoryRow, MonthResult
from .rules.invoices import invoice_findings, split_duplicates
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

    profile = build_profile(ledger)
    result.profile = profile
    for problem in profile.problems:
        result.findings.append(Finding(
            rule="ledger_accounts", family="inputs", scope="month", identity=f"ledger_accounts:{problem[:60]}",
            title=problem, sources=[SourceRef(kind="file", file=ledger.file)],
        ))

    progress("Reconciling the bank accounts", 0, 1, "")
    statements = _read_statements(inventory, ledger, result)
    result.accounts = _reconcile(statements, ledger, profile, result)
    for account in result.accounts:
        result.findings.extend(account.findings)

    progress("Reading invoices and contracts", 0, 1, "")
    workbook = _read_workbook(inventory, ledger, result)
    readings = read_documents(inventory, settings, cache, customer=ledger.entity, progress=progress)
    result.findings.extend(readings.findings)
    result.ai_calls, result.ai_from_saved, result.ai_cost = readings.ai_calls, readings.ai_from_cache, readings.ai_cost
    result.ai_notes = readings.ai_failures
    result.documents, duplicate_findings = split_duplicates(readings.documents)
    result.findings.extend(duplicate_findings)
    result.contracts = readings.contracts
    # Cover emails are shown beside the results for reference. Nothing in them changes a figure.
    result.cover_notes = [(item.name, item.text) for item in inventory.of("cover_note")]

    progress("Tying invoices to the ledger and to payments", 0, 1, "")
    opening = [
        OpenItem(vendor=p.vendor, number=p.number, invoice_date=p.invoice_date, total=p.total, due=p.due,
                 origin="workbook", notes=p.notes)
        for p in (workbook.open_payables if workbook else [])
    ]
    result.payables = build_payables(ledger, profile, result.documents, result.accounts, opening)
    result.findings.extend(result.payables.findings)

    progress("Checking contracts and building the report", 0, 1, "")
    contract_rows, contract_findings, result.contract_history = check_contracts(
        result.contracts, result.payables.records, workbook, ledger.period_start, ledger.period_end)
    result.findings.extend(contract_findings)
    result.findings.extend(key_date_findings(result.contracts, ledger.period_end))
    texts = {item.name: item.text for item in inventory.of("invoice")}
    result.findings.extend(invoice_findings(result.documents, result.payables, profile, ledger, texts,
                                            readings.single_readings, workbook))
    _learn_vendors(profile, result)
    result.report = build_report(ledger.entity, ledger.clinic, result.month_label, workbook.layout if workbook else None,
                                 contract_rows, result.payables, ledger, profile, result.findings)
    result.findings.extend(result.report.findings)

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


def _reconcile(statements: list[BankStatement], ledger: Ledger, profile: Profile, result: MonthResult) -> list[AccountRec]:
    accounts: list[AccountRec] = []
    paired_ledger_accounts: set[str] = set()
    pairs = pair_accounts(statements, ledger, known=profile.statement_accounts, bank_accounts=list(profile.bank_accounts))
    for statement, ledger_account in pairs:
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
        if statement.account:
            profile.statement_accounts[statement.account] = ledger_account
        try:
            rec = reconcile_account(statement, ledger, ledger_account, aliases=profile.aliases)
        except Exception as error:   # one account failing must not stop the month
            result.findings.append(Finding(
                rule="account_not_reconciled", family="bank", scope="month",
                identity=f"account_not_reconciled:{statement.account}:{result.month}",
                title=f"{statement.label} {statement.account}: the reconciliation stopped with an error, "
                      "so this account was not reconciled",
                detail=f"{type(error).__name__}: {error}",
                suggestion="Everything else in the month ran. Reconcile this account by hand and report the error.",
                sources=[SourceRef(kind="file", file=statement.file)],
            ))
            continue
        profile.aliases.update(rec.aliases)
        accounts.append(rec)

    for account, name in profile.bank_accounts.items():
        if account not in paired_ledger_accounts and ledger.on_account(account):
            result.findings.append(Finding(
                rule="ledger_account_without_statement", family="inputs", scope="month",
                identity=f"ledger_account_without_statement:{account}:{result.month}",
                title=f"No bank statement was found for ledger account {account} {name}".strip(),
                detail="That account was not reconciled this month.",
                suggestion="Add the statement to the month's folder and run again.",
                sources=[SourceRef(kind="ledger", locator=f"account {account}")],
            ))
    return accounts


def _read_workbook(inventory: Inventory, ledger: Ledger, result: MonthResult) -> TrackingWorkbook | None:
    for item in inventory.of("workbook"):
        try:
            workbook = read_workbook(item.path, item.name, month_start=ledger.period_start)
        except Exception as error:
            result.findings.append(Finding(
                rule="workbook_unreadable", family="inputs", scope="month", identity=f"workbook_unreadable:{item.name}",
                title=f"The tracking workbook could not be read: {item.name}", detail=str(error),
                sources=[SourceRef(kind="file", file=item.name)],
            ))
            continue
        for problem in workbook.problems:
            result.findings.append(Finding(
                rule="workbook_reading", family="inputs", scope="month", severity="info",
                identity=f"workbook_reading:{problem[:60]}", title=f"Tracking workbook: {problem}",
                sources=[SourceRef(kind="file", file=item.name)],
            ))
        result.template_path = str(item.path)
        return workbook
    return None


def _learn_vendors(profile: Profile, result: MonthResult) -> None:
    """Remember each vendor's usual ledger account and tax number, for next month's checks and suggestions."""
    by_file = {doc.file: doc for doc in result.documents}
    for record in result.payables.records:
        if not record.vendor:
            continue
        info = profile.vendors.setdefault(vendor_key(record.vendor), VendorInfo(name=record.vendor, first_seen=result.month))
        if record.posting_entry:
            for label in record.gl_accounts:
                info.accounts[label] = info.accounts.get(label, 0) + 1
        doc = by_file.get(record.doc_file or "")
        if doc and doc.vendor_tax_number and not info.tax_number:
            info.tax_number = doc.vendor_tax_number
