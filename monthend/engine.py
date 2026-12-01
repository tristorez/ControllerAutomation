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
from .memory import Awaiting, ClinicMemory, LocalStore, Snapshot, apply_decisions, clinics_in, memos_for
from .models import BankStatement, Contract, Finding, Ledger, SourceRef
from .names import same_vendor, vendor_key
from .profile import Profile, VendorInfo, build_profile
from .readers.ladder import read_documents
from .readers.ledger import read_ledger
from .readers.statement import read_statement
from .readers.workbook import TrackingWorkbook, read_workbook
from .reconcile.bank import AccountRec, pair_accounts, reconcile_account
from .reconcile.contracts import check_contracts, key_date_findings
from .reconcile.payables import OpenItem, build_payables, norm_number
from .reconcile.report import build_report
from .results import InventoryRow, MonthResult
from .rules.invoices import documents_for_other_clinics, invoice_findings, split_duplicates
from .rules.payroll import payroll_findings
from .settings import Settings

Progress = Callable[[str, int, int, str], None]


class NoLedgerError(RuntimeError):
    """Raised when the month's files contain no ledger export that can be read."""


def _quiet(stage: str, done: int, total: int, detail: str) -> None:
    return None


def clinic_memory(settings: Settings, clinic: str) -> ClinicMemory:
    """The memory for one clinic: last month's close and the controller's decisions."""
    return ClinicMemory(LocalStore(settings.workspace / "clinics"), clinic)


def find_clinic_memory(settings: Settings, ledger: Ledger, inventory: Inventory, result: MonthResult) -> ClinicMemory:
    """The clinic's memory, found by the clinic the ledger export names.

    If that name has no memory yet, the bank account numbers on this month's statements are
    tried: they do not change when an export words the clinic differently ("Lakeshore" for
    "Lakeshore Clinic"), and losing last month's memory would quietly drop every carried item
    and every decision Dana made. Either way the run says what it is built on.
    """
    named = clinic_memory(settings, ledger.clinic or ledger.entity or "clinic")
    if named.load_profile() is not None:
        return named
    store = LocalStore(settings.workspace / "clinics")
    texts = [item.text for item in inventory.of("statement")]
    matches = []
    for key in clinics_in(store):
        remembered = ClinicMemory(store, key)
        profile = remembered.load_profile()
        numbers = [number for number in (profile.statement_accounts if profile else {}) if len(number) >= 6]
        if any(number in text for number in numbers for text in texts):
            matches.append(remembered)
    if len(matches) == 1:
        found = matches[0]
        result.findings.append(Finding(
            rule="clinic_matched_by_bank_account", family="inputs", scope="month", severity="info",
            identity=f"clinic_matched_by_bank_account:{found.base}",
            title=(f"The ledger export names the clinic '{ledger.clinic or ledger.entity}'; this was matched to the "
                   f"memory of '{found.base}' by its bank account numbers"),
            detail="Last month's close and Dana's decisions were carried forward from that memory.",
            sources=[SourceRef(kind="file", file=ledger.file)],
        ))
        return found
    if clinics_in(store):
        result.findings.append(Finding(
            rule="no_earlier_month", family="inputs", scope="month", severity="info",
            identity=f"no_earlier_month:{named.base}",
            title=(f"No earlier month is remembered for '{ledger.clinic or ledger.entity}', so this month starts fresh: "
                   "nothing is carried forward from an earlier close"),
            detail=("Memory exists for: " + ", ".join(clinics_in(store))
                    + ". If this is one of those clinics, its export names it differently and no bank account number matched."),
            sources=[SourceRef(kind="file", file=ledger.file)],
        ))
    return named


def run_month(source: Path | str, settings: Settings, progress: Progress | None = None,
              refresh: bool = False, staging: Path | None = None, remember: bool = True) -> MonthResult:
    """Run one month for one clinic and return everything found.

    The month starts from the clinic's latest earlier snapshot (unpaid invoices, open bank
    items, the controller's decisions) and, unless ``remember`` is False, ends by writing its
    own snapshot for next month.
    """
    progress = progress or _quiet
    started = time.time()
    cache = ReadingCache(settings.workspace / "readings", refresh=refresh)

    inventory = take_inventory(Path(source), cache, staging=staging, progress=progress)
    result = MonthResult(run_at=dt.datetime.now().replace(microsecond=0), source=str(source))
    result.inventory = [InventoryRow(name=i.name, kind=i.kind, read_by=i.read_by, note=i.note, path=str(i.path))
                        for i in inventory.items]
    result.skipped_files = inventory.skipped

    ledger = _read_the_ledger(inventory, result)
    result.entity, result.clinic = ledger.entity, ledger.clinic
    result.period_start, result.period_end = ledger.period_start, ledger.period_end
    result.month, result.month_label = month_key(ledger.period_end), month_label(ledger.period_end)
    result.ledger_file = ledger.file

    memory = find_clinic_memory(settings, ledger, inventory, result)
    result.clinic_key = memory.base
    previous = memory.previous_snapshot(result.month)
    result.previous_month = previous.month if previous else ""
    if previous is None and not any(f.rule == "no_earlier_month" for f in result.findings):
        # Said every time, because the cure is cheap when it is known and invisible when it is not:
        # a later month run on a computer that never saw the earlier one starts from nothing.
        result.findings.append(Finding(
            rule="no_earlier_month", family="inputs", scope="month", severity="info",
            identity=f"no_earlier_month:{memory.base}",
            title="No earlier month is in the tool's memory for this clinic, so nothing is carried forward from an earlier close",
            detail=("Unpaid invoices at the start of the month come from the tracking workbook, if one was sent. If an "
                    "earlier month was closed with this tool, run that month on this computer first (or copy its "
                    "workspace folder here), then run this month again."),
            sources=[SourceRef(kind="file", file=ledger.file)],
        ))

    profile = build_profile(ledger, remembered=memory.load_profile())
    result.profile = profile
    for problem in profile.problems:
        result.findings.append(Finding(
            rule="ledger_accounts", family="inputs", scope="month", identity=f"ledger_accounts:{problem[:60]}",
            title=problem, sources=[SourceRef(kind="file", file=ledger.file)],
        ))

    progress("Reconciling the bank accounts", 0, 1, "")
    statements = _read_statements(inventory, ledger, result)
    result.accounts = _reconcile(statements, ledger, profile, result, previous)
    for account in result.accounts:
        result.findings.extend(account.findings)

    progress("Reading invoices and contracts", 0, 1, "")
    workbook = _read_workbook(inventory, ledger, result)
    if workbook is not None:
        if workbook.layout.categories or workbook.layout.contract_vendors:
            profile.layout = workbook.layout
        if workbook.contract_vendors:
            profile.contract_tab = workbook.contract_vendors
    else:
        workbook = _workbook_from_memory(memory, profile, ledger, result)
    readings = read_documents(inventory, settings, cache, customer=ledger.entity, progress=progress)
    result.findings.extend(readings.findings)
    result.ai_calls, result.ai_from_saved, result.ai_cost = readings.ai_calls, readings.ai_from_cache, readings.ai_cost
    result.ai_notes = readings.ai_failures
    result.documents, duplicate_findings = split_duplicates(readings.documents)
    result.findings.extend(duplicate_findings)
    result.contracts = _merge_contracts(readings.contracts, memory.load_contracts(), result)
    # Cover emails are shown beside the results for reference. Nothing in them changes a figure.
    result.cover_notes = [(item.name, item.text) for item in inventory.of("cover_note")]

    progress("Tying invoices to the ledger and to payments", 0, 1, "")
    exclusions = memory.exclusions()
    result.payables = build_payables(
        ledger, profile, result.documents, result.accounts, _opening_payables(previous, workbook, ledger, result),
        known_numbers=previous.logged_invoices if previous else None,
        carried_corrections=previous.corrections if previous else None,
        excluded={sha: decision.note for sha, decision in exclusions.items()},
        awaiting=[(a.vendor, a.entry, a.total, a.month) for a in previous.awaiting] if previous else None,
        not_ours=documents_for_other_clinics(result.documents, profile),
    )
    result.findings.extend(result.payables.findings)

    progress("Checking contracts and building the report", 0, 1, "")
    contract_rows, contract_findings, result.contract_history = check_contracts(
        result.contracts, result.payables.records, workbook, ledger.period_start, ledger.period_end,
        history=previous.contract_history if previous else None)
    result.findings.extend(contract_findings)
    result.findings.extend(key_date_findings(result.contracts, ledger.period_end))
    payroll, result.payroll_deductions = payroll_findings(
        ledger, profile, previous.payroll_deductions if previous else None,
        month_label(dt.date.fromisoformat(previous.month + "-01")) if previous else "")
    result.findings.extend(payroll)
    texts = {item.name: item.text for item in inventory.of("invoice")}
    result.findings.extend(invoice_findings(result.documents, result.payables, profile, ledger, texts,
                                            readings.single_readings, workbook))
    _learn_vendors(profile, result)

    # The controller's decisions: which of these are new, which she has already dealt with.
    decisions = memory.decisions()
    apply_decisions(result.findings, decisions, previous, result.month, ledger.period_end)
    reminders, result.resolved = _earlier_open_items(memory, result, decisions, previous)
    result.findings.extend(reminders)
    result.report = build_report(ledger.entity, ledger.clinic, result.month_label, workbook.layout if workbook else None,
                                 contract_rows, result.payables, ledger, profile, result.findings)
    apply_decisions(result.report.findings, decisions, previous, result.month, ledger.period_end)
    result.findings.extend(result.report.findings)

    snapshot = _snapshot(result, previous, inventory)
    result.snapshot_hash = snapshot.fingerprint()
    result.seconds = round(time.time() - started, 1)
    if remember:
        memory.save_profile(profile)
        memory.save_contracts(result.contracts)
        memory.save_month(snapshot, result.model_dump_json())
        result.stale_months = memory.stale_months()
    progress("Done", 1, 1, "")
    return result


def memory_of(settings: Settings, result: MonthResult) -> ClinicMemory:
    """The memory a month's result was built on (which may be filed under a differently worded clinic name)."""
    return clinic_memory(settings, result.clinic_key or result.clinic or result.entity or "clinic")


def remember_outputs(settings: Settings, result: MonthResult, written: dict[str, Path] | Path | None) -> None:
    """Keep the month's completed workbook and report with the month.

    The workbook is also the template for a later month that arrives without one.
    """
    if not written or not result.month:
        return
    files = {"workbook": written} if isinstance(written, (str, Path)) else written
    memory = memory_of(settings, result)
    for name, stored in (("workbook", "workbook.xlsx"), ("report", "report.pdf")):
        path = files.get(name)
        if path is not None and Path(path).exists():
            memory.save_output(result.month, stored, Path(path))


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
            identity=f"extra_ledger_export:{other_item.sha[:16] or other_item.name}",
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
    read: list[BankStatement] = []
    other_month: list[tuple[BankStatement, str]] = []
    for item in inventory.of("statement"):
        try:
            statement = read_statement(item.pages, item.name, item.read_by, default_year=ledger.period_end.year)
        except Exception as error:
            result.findings.append(Finding(
                rule="statement_unreadable", family="inputs", scope="month",
                identity=f"statement_unreadable:{item.sha[:16] or item.name}",
                title=f"A bank statement could not be read: {item.name}",
                detail=str(error), sources=[SourceRef(kind="file", file=item.name)],
            ))
            continue
        # A statement for another month is set aside, not reconciled against this month's ledger.
        if statement.period_end and month_key(statement.period_end) != month_key(ledger.period_end):
            other_month.append((statement, item.name))
            continue
        read.append(statement)

    statements = _one_statement_per_account(read, result)
    have = {statement.account for statement in statements}
    for statement, name in other_month:
        theirs = month_label(statement.period_end)
        result.findings.append(Finding(
            rule="statement_wrong_month", family="inputs", scope="month",
            identity=f"statement_wrong_month:{statement.account}:{statement.period_end}",
            title=(f"{statement.label} {statement.account}: a statement for {theirs} is in the folder, "
                   f"not {month_label(ledger.period_end)}"),
            detail="It was set aside." + ("" if statement.account in have else
                                          f" No {month_label(ledger.period_end)} statement was found for that account, "
                                          "so it was not reconciled."),
            suggestion=(f"If it belongs to the {theirs} close (a full statement to replace an incomplete one, say), "
                        f"add it to {theirs}'s files and run {theirs} again."
                        if statement.account in have else
                        f"Add the {month_label(ledger.period_end)} statement and run the month again."),
            sources=[SourceRef(kind="file", file=name)],
        ))
    return statements


def _completeness(statement: BankStatement) -> tuple:
    """How good a copy of a statement is: no breaks in the running balance, every page present, then the most lines."""
    all_pages = not statement.pages_expected or len(set(statement.pages_seen)) >= statement.pages_expected
    return (not statement.gaps, all_pages, len(statement.lines))


def _one_statement_per_account(statements: list[BankStatement], result: MonthResult) -> list[BankStatement]:
    """The same account's statement may be in the folder twice: saved twice, or once with a page missing and once whole.

    Reconciling both would raise every open item twice. The most complete copy is used and the
    others are named, so nothing is left out without a word.
    """
    by_account: dict[str, list[BankStatement]] = {}
    for statement in statements:
        by_account.setdefault(statement.account or statement.file, []).append(statement)
    kept: list[BankStatement] = []
    for copies in by_account.values():
        best = max(copies, key=_completeness)       # the first of equals, so the choice does not depend on chance
        kept.append(best)
        unused = [copy for copy in copies if copy is not best]
        if unused:
            fuller = any(_completeness(copy) != _completeness(best) for copy in unused)
            result.findings.append(Finding(
                rule="statement_supplied_twice", family="inputs", scope="month", severity="info",
                identity=f"statement_supplied_twice:{best.account}:{best.period_end}",
                title=(f"{best.label} {best.account}: {len(copies)} statements for this month were in the folder; "
                       f"{best.file} was used"),
                detail=("Not used: " + ", ".join(copy.file for copy in unused) + ". "
                        + ("The one used is the more complete." if fuller else "They read the same.")),
                sources=[SourceRef(kind="file", file=best.file)],
            ))
    return [statement for statement in statements if statement in kept]


def _reconcile(statements: list[BankStatement], ledger: Ledger, profile: Profile, result: MonthResult,
               previous: Snapshot | None = None) -> list[AccountRec]:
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
        carry_bank = [line for line in previous.open_bank if line.account == statement.account] if previous else []
        carry_ledger = [(month, line) for account, month, line in previous.open_ledger
                        if account == ledger_account] if previous else []
        try:
            rec = reconcile_account(statement, ledger, ledger_account, carry_bank=carry_bank,
                                    carry_ledger=carry_ledger, aliases=profile.aliases, chart=profile.chart)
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
                rule="workbook_unreadable", family="inputs", scope="month", identity=f"workbook_unreadable:{item.sha[:16] or item.name}",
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


# Exceptions that are raised again each month for as long as they are true, under the same identity.
# If one of these from an earlier month is not raised now, it has been dealt with.
_SELF_CLEARING = {
    "bank_only", "bank_item_still_unbooked", "in_transit", "ledger_not_on_bank", "ledger_item_still_outstanding",
    "bank_amount_differs", "above_contract", "below_contract", "contract_caught_up", "contract_not_on_file",
    "invoice_overdue", "contract_tab_out_of_date",
}


def _earlier_open_items(memory: ClinicMemory, result: MonthResult, decisions: dict,
                        previous: Snapshot | None) -> tuple[list[Finding], list]:
    """Exceptions from earlier months that nobody has closed. Nothing drops off the list by itself.

    An earlier exception is left off only when it has been raised again this month in its own
    right, when this month's files show it is dealt with (the bank item was booked, the missing
    invoice arrived, the correcting entry was made), or when the controller has marked it
    Accepted or Resolved. Returns (reminders, the ones this month's files cleared).
    """
    current = {finding.identity for finding in result.findings}
    still_awaiting = ({a.entry for a in previous.awaiting} if previous else set()) - set(result.payables.awaited_arrived)
    open_corrections = {c.key for c in result.payables.corrections if c.amount}
    reminders: list[Finding] = []
    cleared: list = []
    seen: set[str] = set()
    for month in sorted(m for m in memory.months() if m < result.month):
        snapshot = memory.snapshot(month)
        if snapshot is None:
            continue
        for memo in snapshot.findings:
            if memo.severity != "action" or memo.rule == "still_open_from_earlier" or memo.identity in seen:
                continue
            seen.add(memo.identity)
            if memo.identity in current:
                continue
            decision = decisions.get(memo.identity)
            if decision is not None and decision.status in {"Accepted", "Resolved"}:
                continue
            if memo.rule in _SELF_CLEARING:
                cleared.append(memo)
                continue
            if memo.rule == "no_invoice_on_file" and memo.identity.rsplit(":", 1)[-1] not in still_awaiting:
                cleared.append(memo)
                continue
            if memo.rule == "ledger_amount_differs" and "keying:" + memo.identity.split(":", 1)[1] not in open_corrections:
                cleared.append(memo)
                continue
            raised = month_label(dt.date.fromisoformat(memo.first_seen + "-01")) if memo.first_seen else month
            reminder = Finding(
                rule="still_open_from_earlier", family="review", scope="document",
                identity=memo.identity, carried_hash=memo.facts_hash,
                title=f"Still open from {raised}: {memo.title}",
                suggestion="Deal with it, or set its status to Resolved or Accepted with a note.",
                sources=[SourceRef(kind="memory", locator=raised)],
            )
            reminder.first_seen = memo.first_seen
            reminder.status = decision.status if decision is not None and decision.status else "Open"
            reminder.note = decision.note if decision is not None else ""
            reminders.append(reminder)
    return reminders, cleared


def _learn_vendors(profile: Profile, result: MonthResult) -> None:
    """Remember each vendor's usual ledger account and tax number, for next month's checks and suggestions.

    What a month teaches is filed under that month, and comparisons use earlier months only,
    so running a month a second time finds exactly what the first run found.
    """
    by_file = {doc.file: doc for doc in result.documents}
    for info in profile.vendors.values():
        info.usage.pop(result.month, None)
    announced: set[str] = set()
    for record in result.payables.records:
        if not record.vendor:
            continue
        key = vendor_key(record.vendor)
        known = profile.vendors.get(key)
        first_time = known is None or not known.first_seen or known.first_seen >= result.month
        before = known.accounts(before=result.month) if known else {}
        if first_time:
            if result.previous_month and key not in announced:
                announced.add(key)
                result.findings.append(Finding(
                    rule="new_vendor", family="invoices", scope="standing", severity="info",
                    identity=f"new_vendor:{key}",
                    title=f"{record.vendor}: first invoice from this vendor"
                          + (f" (entered under {record.gl_accounts[0]})" if record.gl_accounts else ""),
                    sources=record.sources(),
                ))
        elif record.posting_entry and record.gl_accounts and sum(before.values()) >= 2 \
                and before.get(record.gl_accounts[0], 0) == 0:
            result.findings.append(Finding(
                rule="unusual_account", family="ledger", scope="document",
                identity=f"unusual_account:{record.key}",
                facts={"account": record.gl_accounts[0]},
                title=(f"{record.vendor} {record.number}: entered under {record.gl_accounts[0]}; this vendor's invoices "
                       f"usually go to {known.usual_account(before=result.month)}"),
                suggestion="Check the account on the ledger entry.",
                sources=record.sources(),
            ))
        info = profile.vendors.setdefault(key, VendorInfo(name=record.vendor, first_seen=result.month))
        info.first_seen = min(info.first_seen or result.month, result.month)
        if record.posting_entry:
            used = info.usage.setdefault(result.month, {})
            for label in record.gl_accounts:
                used[label] = used.get(label, 0) + 1
        doc = by_file.get(record.doc_file or "")
        if doc and doc.vendor_tax_number and not info.tax_number:
            info.tax_number = doc.vendor_tax_number


def _workbook_from_memory(memory: ClinicMemory, profile: Profile, ledger: Ledger, result: MonthResult) -> TrackingWorkbook | None:
    """No workbook came with this month's files: use last month's completed one, or failing that the layout remembered from it."""
    workbook = None
    path = memory.template_path(before=result.month)
    if path is not None:
        try:
            workbook = read_workbook(path, "last month's completed workbook", month_start=ledger.period_start)
            # A template gives the layout only. Its log and its unpaid list are an earlier month's,
            # and for those the clinic's own memory is the authority.
            workbook.invoice_log = []
            workbook.open_payables = []
            result.template_path = str(path)
        except Exception:
            workbook = None
    if workbook is None and (profile.layout.categories or profile.layout.contract_vendors or profile.contract_tab):
        workbook = TrackingWorkbook(file="the layout remembered from the last workbook", layout=profile.layout,
                                    contract_vendors=profile.contract_tab)
    if workbook is not None:
        result.findings.append(Finding(
            rule="workbook_from_memory", family="inputs", scope="month", severity="info",
            identity=f"workbook_from_memory:{result.month}",
            title="No tracking workbook came with this month's files, so the layout from last month's workbook was used",
        ))
    return workbook


def _merge_contracts(read_now: list[Contract], remembered: list[Contract], result: MonthResult) -> list[Contract]:
    """This month's contract files replace what was remembered; a vendor with no file this month keeps its contract."""
    merged: list[Contract] = []
    for old in remembered:
        new = next((c for c in read_now if same_vendor(c.vendor, old.vendor)), None)
        if new is None or (not new.terms and old.terms):
            carried = old.model_copy(deep=True)
            carried.reading_note = "Carried from an earlier month; the contract file was not in this month's folder."
            merged.append(carried)
            continue
        before = sorted((t.amount, t.effective) for t in old.terms)
        after = sorted((t.amount, t.effective) for t in new.terms)
        if before != after:
            latest = max(new.terms, key=lambda t: t.effective) if new.terms else None
            result.findings.append(Finding(
                rule="contract_changed", family="contracts", scope="document", severity="info",
                identity=f"contract_changed:{vendor_key(new.vendor)}:{result.month}",
                title=f"{new.vendor}: the contract on file has changed since last month"
                      + (f" ({latest.label}: {latest.amount:,.2f} from {latest.effective:%b %d, %Y})" if latest else ""),
                sources=[SourceRef(kind="file", file=new.file)],
            ))
        merged.append(new)
    for new in read_now:
        if not any(same_vendor(new.vendor, existing.vendor) for existing in merged):
            if remembered:
                result.findings.append(Finding(
                    rule="contract_added", family="contracts", scope="document", severity="info",
                    identity=f"contract_added:{vendor_key(new.vendor)}",
                    title=f"{new.vendor}: a contract for this vendor is on file for the first time",
                    sources=[SourceRef(kind="file", file=new.file)],
                ))
            merged.append(new)
    return merged


def _opening_payables(previous: Snapshot | None, workbook: TrackingWorkbook | None, ledger: Ledger,
                      result: MonthResult) -> list[OpenItem]:
    """Last month's unpaid invoices: the tool's own closing list when it has one, otherwise the workbook's tab."""
    from_workbook = [
        OpenItem(vendor=p.vendor, number=p.number, invoice_date=p.invoice_date, total=p.total, due=p.due,
                 origin="workbook", notes=p.notes)
        for p in (workbook.open_payables if workbook else [])
    ]
    as_of = workbook.open_payables_as_of if workbook else None
    if from_workbook and as_of is not None and as_of >= ledger.period_start:
        # A list dated inside or after this month cannot be what was unpaid when the month began.
        result.findings.append(Finding(
            rule="open_payables_list_dated_later", family="inputs", scope="month",
            identity=f"open_payables_list_dated_later:{result.month}",
            title=f"The workbook's list of unpaid invoices is dated {as_of:%b %d, %Y}, which is not before this month, so it was not used",
            suggestion="Send the list as at the end of last month, or leave it out: the tool keeps its own from month to month.",
            sources=[SourceRef(kind="file", file=workbook.file)],
        ))
        from_workbook = []
    if previous is None:
        return from_workbook
    ours = list(previous.open_payables)
    month_before = ledger.period_start - dt.timedelta(days=1)
    if from_workbook and workbook is not None and workbook.open_payables_as_of == month_before:
        mine = {norm_number(item.number): item.total for item in ours}
        theirs = {norm_number(item.number): item.total for item in from_workbook}
        differences = []
        for number, total in theirs.items():
            if number not in mine:
                differences.append(f"{number} ({total:,.2f}) is on the workbook's list but was not unpaid at last month's close")
            elif mine[number] != total:
                differences.append(f"{number}: {total:,.2f} on the workbook's list, {mine[number]:,.2f} at last month's close")
        differences += [f"{number} ({total:,.2f}) was unpaid at last month's close but is not on the workbook's list"
                        for number, total in mine.items() if number not in theirs]
        if differences:
            result.findings.append(Finding(
                rule="open_payables_list_differs", family="ledger", scope="month",
                identity=f"open_payables_list_differs:{result.month}",
                facts={"differences": "; ".join(differences)},
                title="The workbook's list of unpaid invoices differs from last month's close",
                detail="; ".join(differences) + ". The list from last month's close was used.",
                suggestion="Check which is right before relying on either.",
                sources=[SourceRef(kind="file", file=workbook.file)],
            ))
    return ours


def _snapshot(result: MonthResult, previous: Snapshot | None, inventory: Inventory) -> Snapshot:
    """What next month needs to know about this one."""
    snapshot = Snapshot(
        clinic=result.clinic, month=result.month, made_at=result.run_at, tool_version=result.tool_version,
        based_on=previous.month if previous else None,
        based_on_hash=previous.fingerprint() if previous else None,
        input_hashes={item.name: item.sha for item in inventory.items if item.sha},
        open_payables=list(result.payables.closing),
        corrections=[c for c in result.payables.corrections if c.amount],
        contract_history=result.contract_history,
        payroll_deductions=result.payroll_deductions,
        findings=memos_for(result.findings, result.month),
    )
    reconciled_bank, reconciled_ledger = set(), set()
    for account in result.accounts:
        reconciled_bank.add(account.bank_account)
        reconciled_ledger.add(account.ledger_account)
        if account.ledger_closing is not None:
            snapshot.ledger_closing[account.ledger_account] = account.ledger_closing
        if account.bank_closing is not None:
            snapshot.bank_closing[account.bank_account] = account.bank_closing
        for line in account.open_bank:
            snapshot.open_bank.append(line.model_copy(update={"carried_from": line.carried_from or result.month}))
        for line in account.open_ledger:
            snapshot.open_ledger.append((account.ledger_account, account.open_ledger_from.get(line.id, result.month), line))
    if previous:
        # An account with no statement this month keeps whatever was open on it.
        snapshot.open_bank += [line for line in previous.open_bank if line.account not in reconciled_bank]
        snapshot.open_ledger += [item for item in previous.open_ledger if item[0] not in reconciled_ledger]
        snapshot.logged_invoices = dict(previous.logged_invoices)
        arrived = set(result.payables.awaited_arrived)
        snapshot.awaiting = [a for a in previous.awaiting if a.entry not in arrived]
    for record in result.payables.records:
        if record.counts_this_month:
            snapshot.logged_invoices.setdefault(record.key, result.month)
        if record.doc_file is None and record.posting_entry:
            snapshot.awaiting.append(Awaiting(vendor=record.vendor, entry=record.posting_entry,
                                              total=record.total or 0, month=result.month))
    return snapshot
