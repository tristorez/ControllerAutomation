"""The engine: one function that runs a month for a clinic.

Every front door (command line, local web app, a hosted service later) calls ``run_month``.
Nothing in here prints, opens a window or knows about a web framework.

The run keeps going whatever it meets. The only thing that stops it is having no ledger
export to anchor the clinic and month on.

A fault in the tool itself is kept as small as it can be made. A check that only raises
exceptions is skipped if it fails, and the month says which check did not run. The steps that
make figures are kept whole item by item: a document or contract the tool fails on is set
aside, with an exception, and the month is made without it. Only when no single item is to
blame does the run stop, with the step named, because a report built without that step would
show wrong figures.
"""

from __future__ import annotations

import copy
import datetime as dt
import time
import traceback
from decimal import Decimal
from pathlib import Path
from typing import Callable

from .cache import ReadingCache
from .dates import key_label, month_key, month_label, next_month_key
from .intake import SPREADSHEET_UNOPENED, Inventory, Item, take_inventory
from .memory import Awaiting, ClinicMemory, LocalStore, Snapshot, apply_decisions, clinics_in, memos_for
from .models import (ACCEPTED, TO_LOOK_AT, BankStatement, Contract, Finding, InvoiceDoc, InvoiceLine, Ledger, SourceRef,
                     TaxLine, short_id, status_now)
from .money import ZERO, fmt
from .names import same_vendor, slug, vendor_key
from .profile import Profile, VendorInfo, account_label, build_profile
from .readers.ai import PROMPT_VERSION, AIReader
from .readers.ladder import Readings, read_documents
from .readers.ledger import read_ledger
from .readers.statement import read_statement
from .readers.workbook import TrackingWorkbook, read_workbook
from .reconcile.bank import AccountRec, confirm_after_month, link_across_accounts, pair_accounts, read_later_activity, reconcile_account
from .reconcile.contracts import (CONTRACT_STEP, LETTERS_STEP, MERGE_STEP, NOTICE_DATES_STEP, check_contracts,
                                  key_date_findings, price_notices)
from .reconcile.payables import OpenItem, Payables, build_payables, norm_number
from .reconcile.report import build_report
from .results import InventoryRow, MonthResult
from .rules.invoices import documents_for_other_clinics, invoice_findings, split_duplicates
from .rules.payroll import payroll_findings
from .settings import Settings
from .text import file_name, first_line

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
    and every decision Dana made. Only the number each statement is for counts, never one it
    merely mentions (a transfer to another clinic's account). Either way the run says what it is
    built on.
    """
    named = clinic_memory(settings, ledger.clinic or ledger.entity or "clinic")
    if named.load_profile() is not None or named.could_not_read("profile.json"):
        return named                    # (a profile there but unreadable is still this clinic's: it is said later)
    store = named.store
    known = clinics_in(store)
    own = _statement_accounts(inventory)
    matches = []
    for key in known:
        remembered = ClinicMemory(store, key)
        profile = remembered.load_profile()
        numbers = {number for number in (profile.statement_accounts if profile else {}) if len(number) >= 6}
        if numbers & own:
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
    if known:
        result.findings.append(Finding(
            rule="no_earlier_month", family="inputs", scope="month", severity="info",
            identity=f"no_earlier_month:{named.base}",
            title=(f"No earlier month is remembered for '{ledger.clinic or ledger.entity}', so this month starts fresh: "
                   "nothing is carried forward from an earlier close"),
            detail=("Memory exists for: " + ", ".join(known)
                    + ". If this is one of those clinics, its export names it differently and no bank account number matched."),
            sources=[SourceRef(kind="file", file=ledger.file)],
        ))
    return named


def _months_not_processed(previous: str, result: MonthResult, clinic: str) -> list[Finding]:
    """The months between the close this month starts from and this month: none, unless one was skipped.

    Its open items are still carried from that older close, as they always were; now it is said, on the
    controller's list and on Marcus's report, with the months that would put it right.
    """
    missing, month = [], next_month_key(previous)
    while month < result.month:
        missing.append(month)
        month = next_month_key(month)
    if not missing:
        return []
    labels = [key_label(month) for month in missing]
    named = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    this, base = result.month_label.split()[0], key_label(previous).split()[0]
    return [Finding(
        rule="months_not_processed", family="inputs", scope="month", for_marcus=True,
        identity=f"months_not_processed:{clinic}:{'+'.join(missing)}",
        title=(f"{named} {'has' if len(missing) == 1 else 'have'} not been processed, so {this} starts from {base}'s "
               "close: unpaid invoices and open bank items are as they stood then"),
        suggestion=f"Process {named}, then {this} again.",
        sources=[SourceRef(kind="memory", locator=key_label(previous))],
    )]


def _statement_accounts(inventory: Inventory) -> set[str]:
    """The account number each of this month's statements is for, as printed in its heading."""
    numbers = set()
    for item in inventory.of("statement"):
        try:
            numbers.add(read_statement(item.pages, item.name, item.read_by).account)
        except Exception:           # a statement that cannot be read names no account: it is said when it is read
            continue
    return numbers - {""}


def run_month(source: Path | str, settings: Settings, progress: Progress | None = None,
              refresh: bool = False, staging: Path | None = None, remember: bool = True,
              changes: list | None = None) -> MonthResult:
    """Run one month for one clinic and return everything found.

    The month starts from the clinic's latest earlier snapshot (unpaid invoices, open bank
    items, the controller's decisions) and, unless ``remember`` is False, ends by writing its
    own snapshot for next month. ``changes``: files added to the month, or put in place of
    others, since it was first processed (see ``service.add_files``), kept with the month.
    """
    progress = progress or _quiet
    started = time.time()
    cache = ReadingCache(settings.workspace / "readings", refresh=refresh)

    inventory = take_inventory(Path(source), cache, staging=staging, progress=progress, use_ocr=settings.ocr_enabled)
    result = MonthResult(run_at=dt.datetime.now().replace(microsecond=0), source=str(source), changes=changes or [])
    result.inventory = [InventoryRow(name=i.name, kind=i.kind, read_by=i.read_by, note=i.note, path=str(i.path), sha=i.sha)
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
    if previous is not None:
        result.findings.extend(_months_not_processed(previous.month, result, memory.base))
    if previous is None and not memory.unread_base and not any(f.rule == "no_earlier_month" for f in result.findings):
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
    profile.currency = settings.currency      # the Default currency setting: the ledger's currency
    result.profile = profile
    for problem in profile.problems:
        result.findings.append(Finding(
            rule="ledger_accounts", family="inputs", scope="month", identity=f"ledger_accounts:{problem[:60]}",
            title=problem, sources=[SourceRef(kind="file", file=ledger.file)],
        ))

    progress("Reconciling the bank accounts", 0, 1, "")
    second = _SecondReader(settings, cache)
    statements = _step(result, "reading the bank statements", [], _read_statements, inventory, ledger, result,
                       second, progress, for_marcus=True, affects=_NONE_RECONCILED)
    result.accounts = _step(result, "reconciling the bank accounts", [], _reconcile, statements, ledger, profile,
                            result, previous, for_marcus=True, affects=_NONE_RECONCILED)
    result.unreconciled_accounts = _not_reconciled(profile, ledger, result.accounts)
    # A download of the days after month-end, if Dana added one, shows whether the items in transit went through.
    _step(result, "checking the bank's download of the days after month-end", None, _confirm_later, inventory, ledger,
          result.accounts, affects="Items in transit at month-end are not checked against the days after it.")
    for account in result.accounts:
        result.findings.extend(account.findings)

    progress("Reading invoices and contracts", 0, 1, "")
    workbook = _step(result, "reading the tracking workbook", None, _the_workbook, inventory, ledger, result, memory,
                     profile, affects=("The report uses the standard layout. In a clinic's first month the invoices unpaid "
                                       "at the start of the month come from the workbook, so the unpaid list is not "
                                       "complete."))
    readings = read_documents(inventory, settings, cache, customer=ledger.entity, progress=progress,
                              month=(ledger.period_start, ledger.period_end))
    exclusions = memory.exclusions()
    _apply_corrections(readings, inventory, memory.corrections(), result)
    result.findings.extend(readings.findings)
    result.ai_calls = readings.ai_calls + second.ai.calls
    result.ai_from_saved = readings.ai_from_cache + second.from_saved
    result.ai_cost = (None if readings.ai_cost is None or second.ai.cost is None
                      else round(readings.ai_cost + second.ai.cost, 4))
    result.ai_notes = second.ai.failures + readings.ai_failures
    # A document the controller has left out takes no part in finding duplicates: it is only listed as left out. Its
    # twin (a corrected copy added in its place) is then the one counted, and no difference in amount is raised.
    kept, duplicate_findings = split_duplicates([document for document in readings.documents
                                                 if document.sha not in exclusions])
    counted = {id(document) for document in kept}
    result.documents = [document for document in readings.documents
                        if document.sha in exclusions or id(document) in counted]
    result.findings.extend(duplicate_findings)
    remembered = memory.load_contracts()
    as_read = _step(result, MERGE_STEP, None, _merge_contracts,
                    _not_left_out(readings.contracts, exclusions, result), remembered, result, for_marcus=True,
                    affects=("No contract vendor is checked against its contract this month, and the contract notice "
                             "dates are not checked: Marcus's report says so where it would show them."))
    contracts_known = as_read is not None
    as_read = as_read if contracts_known else []
    result.contracts = _not_left_out(as_read, exclusions, result)
    _step(result, "checking for amendments that are not signed", None, _unsigned_amendment_findings, result.contracts,
          result, for_marcus=True, affects="An amendment on file that is not signed by both parties is not raised.")
    # A vendor's letter about a new price is raised, never applied: only a signed amendment changes a price.
    result.findings.extend(_step(result, LETTERS_STEP, [], price_notices,
                                 [(item.name, item.text) for item in inventory.of("other")], result.contracts,
                                 ledger.period_end, for_marcus=True,
                                 affects="A vendor's letter announcing a new price or new bank details is not raised."))
    # Cover emails are shown beside the results for reference. Nothing in them changes a figure.
    result.cover_notes = [(item.name, item.text) for item in inventory.of("cover_note")]

    progress("Tying invoices to the ledger and to payments", 0, 1, "")
    opening = _opening_payables(previous, workbook, ledger, result)

    def payables_from(documents: list[InvoiceDoc], fresh: bool = False) -> Payables:
        if fresh:      # a second try: from copies, so nothing a failed try changed is carried into it
            documents = [document.model_copy(deep=True) for document in documents]
        return build_payables(
            ledger, profile, documents, result.accounts, copy.deepcopy(opening) if fresh else opening,
            known_numbers=previous.logged_invoices if previous else None,
            carried_corrections=previous.corrections if previous else None,
            excluded={sha: decision.note for sha, decision in exclusions.items()},
            awaiting=[(a.vendor, a.entry, a.total, a.month) for a in previous.awaiting] if previous else None,
            not_ours=documents_for_other_clinics(documents, profile),
            fixed_fee_vendors=[contract.vendor for contract in result.contracts if contract.vendor],
        )
    result.payables = _payables_without_failures(result, payables_from)
    result.findings.extend(result.payables.findings)

    progress("Checking contracts and building the report", 0, 1, "")
    paid_on_earlier = [
        (item.vendor, item.number, sum((a.amount for a in result.payables.opening_paid.get(item.number, [])
                                        if ledger.period_start <= a.ledger_date <= ledger.period_end), ZERO))
        for item in result.payables.opening
    ]

    def contract_check(contracts: list[Contract]):
        return check_contracts(
            contracts, result.payables.records, workbook, ledger.period_start, ledger.period_end,
            history=copy.deepcopy(previous.contract_history) if previous else None,
            paid_on_earlier=[paid for paid in paid_on_earlier if paid[2]])
    if contracts_known:
        contract_rows, contract_findings, result.contract_history = _contracts_without_failures(
            result, contract_check, previous.contract_history if previous else {})
    else:           # not against the workbook's tab instead: that would read as a check, with the wrong prices
        contract_rows, contract_findings = [], []
        result.contract_history = dict(previous.contract_history) if previous else {}
    # The price the controller records for a contract goes beside the price read: no figure, flag or count changes.
    result.findings.extend(_contract_price_records(result.contracts, contract_rows, contract_findings,
                                                   memory.contract_prices(), result))
    result.findings.extend(contract_findings)
    result.findings.extend(_step(result, NOTICE_DATES_STEP, [], key_date_findings, result.contracts,
                                 ledger.period_end, for_marcus=True,
                                 affects="Contract notice dates are not checked: the report shows them as not checked."))
    payroll, result.payroll_deductions = _step(
        result, "checking payroll", ([], None), payroll_findings,
        ledger, profile, previous.payroll_deductions if previous else None,
        key_label(previous.month) if previous else "",
        affects="Payroll is not checked against last month's deductions.")
    result.findings.extend(payroll)
    texts = {item.name: item.text for item in inventory.of("invoice")}
    # A document left out is checked no further: what was wrong with it is what the copy counted in its place answers.
    checked = [document for document in result.documents if document.sha not in exclusions]
    result.findings.extend(_step(result, "checking each invoice", [], invoice_findings, checked,
                                 result.payables, profile, ledger, texts, readings.single_readings, workbook,
                                 read_alone=readings.read_alone, for_marcus=True,
                                 affects=("The checks on each invoice did not run, and the reasons for documents left out "
                                          "are not printed beside them (they are still left out).")))
    _step(result, "learning each vendor's usual account", None, _learn_vendors, profile, result,
          affects="A new vendor, or an invoice entered under an unusual account, is not pointed out.")

    # The controller's decisions: which of these are new, which she has already dealt with.
    decisions = memory.decisions()
    apply_decisions(result.findings, decisions, previous, result.month)
    reminders, result.resolved = _step(result, "bringing forward last month's open exceptions", ([], []),
                                       _earlier_open_items, memory, result, decisions, previous, for_marcus=True,
                                       affects="Exceptions still open from earlier months are not listed this month.")
    result.findings.extend(reminders)
    lost = _memory_findings(memory, result)
    apply_decisions(lost, decisions, previous, result.month)
    result.findings.extend(lost)
    result.report = build_report(ledger.entity, ledger.clinic, result.month_label, workbook.layout if workbook else None,
                                 contract_rows, result.payables, ledger, profile, result.findings)
    apply_decisions(result.report.findings, decisions, previous, result.month)
    result.findings.extend(result.report.findings)

    snapshot = _snapshot(result, previous, inventory)
    if memory.unread_base and previous is None:
        # Made without the close it should have been built on: it is marked as needing an update, which it asks for
        # until that close can be read again (or that month is processed again) and it is processed afresh.
        snapshot.based_on, snapshot.based_on_hash = memory.unread_base, "unreadable"
    result.snapshot_hash = snapshot.fingerprint()
    result.seconds = round(time.time() - started, 1)
    if remember:
        # Never over a file that is there but could not be read this time: that would lose what it holds for good.
        if not memory.could_not_read("profile.json"):
            memory.save_profile(profile)
        if contracts_known and not memory.could_not_read("contracts.json"):
            memory.save_contracts(as_read)
        memory.save_month(snapshot, result.model_dump_json())
        result.stale_months = memory.stale_months()
    progress("Done", 1, 1, "")
    return result


def memory_of(settings: Settings, result: MonthResult) -> ClinicMemory:
    """The memory a month's result was built on (which may be filed under a differently worded clinic name)."""
    return clinic_memory(settings, result.clinic_key or result.clinic or result.entity or "clinic")


# What the month's outputs are kept as, in the month's memory.
STORED_OUTPUTS = {"workbook": "workbook.xlsx", "report": "report.xlsx"}


def remember_outputs(settings: Settings, result: MonthResult, written: dict[str, Path] | Path | None) -> None:
    """Keep the month's completed workbook and report with the month.

    The workbook is also the template for a later month that arrives without one.
    """
    if not written or not result.month:
        return
    files = {"workbook": written} if isinstance(written, (str, Path)) else written
    memory = memory_of(settings, result)
    errors = Path(files["errors"]).read_text(encoding="utf-8").splitlines() if files.get("errors") else []
    status = memory.output_status(result.month)
    for name, stored in STORED_OUTPUTS.items():
        path = files.get(name)
        if path is not None and Path(path).exists():
            memory.save_output(result.month, stored, Path(path))
            status[name] = {"made": result.run_at.isoformat(), "problem": ""}
            continue
        # Not remade this time. The copy from before is kept, and the screens say it is not up to date, and why.
        why = next((line.split(": ", 1)[1] for line in errors if line.startswith(f"The {name} could not be written: ")), "")
        if not why:
            continue                # not asked for this time (a workbook given on its own, say)
        kept = memory.output(result.month, stored) is not None
        status[name] = {"made": status.get(name, {}).get("made", "") if kept else "", "problem": why}
    memory.save_output_status(result.month, status)


# --------------------------------------------------------------------------- a fault in the tool, kept small


def _where(error: Exception) -> str:
    """An error in a line support can act on: what it was, and where in the tool it happened."""
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if "monthend" in frame.filename]
    place = f" (in {Path(frames[-1].filename).name}, line {frames[-1].lineno})" if frames else ""
    words = first_line(error, 200)
    return f"{type(error).__name__}: {words}{place}." if words else f"{type(error).__name__}{place}."


_NONE_RECONCILED = "Every bank account is shown as not reconciled this month."


def _step_failed(what: str, error: Exception, for_marcus: bool, month: str, affects: str = "") -> Finding:
    # The month is part of what it is about: accepting a step that failed one month (done by hand) says nothing
    # about the same step failing in a later month.
    return Finding(
        rule="step_failed", family="inputs", scope="month", for_marcus=for_marcus,
        identity=f"step_failed:{slug(what)}:{month}", facts={"step": what},
        title=f"The tool could not finish {what}, so the month was completed without it",
        detail=" ".join(part for part in (affects, "Everything else in the month was done as usual.", _where(error)) if part),
        suggestion=("This part needs doing by hand for this month. The fault is in the tool, not in the files: the "
                    "details above are what whoever supports the tool will need."),
    )


def _step(result: MonthResult, what: str, fallback, call, *args, for_marcus: bool = False, affects: str = "", **kwargs):
    """Run one step of the month. If it fails, the month goes on without it, and the list says so.

    Only for steps whose loss leaves every figure right: a check that raises exceptions, or the
    bank reconciliation (an account it could not reconcile is counted as not reconciled).
    ``for_marcus``: the step feeds Marcus's report, so he is told it did not run. ``affects``: what is
    missing from the month because it did not run, in a sentence, so nothing left out reads as complete.
    """
    try:
        return call(*args, **kwargs)
    except Exception as error:
        result.findings.append(_step_failed(what, error, for_marcus, result.month, affects))
        return fallback


def _failing_alone(items: list, attempt, before_each=None) -> list[tuple]:
    """Each item tried alone with ``attempt([item])``: the ones it fails on, each with its error."""
    failing = []
    for item in items:
        if before_each is not None:
            before_each()
        try:
            attempt([item])
        except Exception as error:
            failing.append((item, error))
    return failing


def _without(items: list, failing: list[tuple]) -> list:
    """``items`` less the ones in ``failing`` (the very objects, not equal ones)."""
    bad = {id(item) for item, _ in failing}
    return [item for item in items if id(item) not in bad]


def _payables_without_failures(result: MonthResult, payables_from) -> Payables:
    """The month's invoices tied to the ledger and to payments, leaving out any document the tool fails on.

    ``payables_from(documents, fresh)`` makes them. If it fails, each document is tried alone to
    find the ones it fails on; those are set aside, each with an exception for the controller
    (whose ledger entry, if it has one, then counts as an entry with no invoice), and the month is
    made from the rest. If no document is to blame, the error stands and the run stops: without
    this step there are no figures to report.
    """
    try:
        return payables_from(result.documents)
    except Exception as error:
        first = error
    failing = _failing_alone(result.documents, lambda documents: payables_from(documents, True))
    if not failing:
        raise first
    result.documents = _without(result.documents, failing)
    payables = payables_from(result.documents, True)
    for document, error in failing:
        result.failed_documents.append(document)
        name = file_name(document.file).split("#p")[0]
        result.findings.append(Finding(
            rule="document_failed", family="invoices", scope="document", for_marcus=True,
            identity=f"document_failed:{document.short_id or document.file}",
            title=(f"{name}: the tool could not process this document ({' '.join(p for p in (document.vendor, document.number) if p) or 'as read'}), "
                   "so it is left out of the month's figures"),
            detail=(f"{_where(error)} If it is in the ledger, the ledger's entry counts instead, as an entry with no "
                    "invoice on file."),
            suggestion=("Check its figures against the paper. Entering them with Correct the figures usually lets the "
                        "tool take it in; if not, the details above are for whoever supports the tool."),
            sources=[document.ref()],
        ))
    return payables


def _contracts_without_failures(result: MonthResult, contract_check, history: dict):
    """The contract table and its findings, leaving out any contract the tool fails on.

    A contract it fails on is set aside with an exception. Its vendor's invoices are still counted
    (against the workbook's contract tab if that lists the vendor, otherwise with the other spend),
    so the month's total stays right. If no contract is to blame, the month
    is reported with no contract table, and Marcus's report says the check was not done.
    """
    def clean_slate() -> None:          # what a failed try may have marked on the invoices
        for record in result.payables.records:
            record.is_contract, record.contract_amount, record.contract_variance = False, None, None

    try:
        return contract_check(result.contracts)
    except Exception as error:
        first = error
    failing = _failing_alone(result.contracts, contract_check, before_each=clean_slate)
    clean_slate()
    kept = _without(result.contracts, failing)
    if failing:
        try:
            checked = contract_check(kept)
        except Exception as error:
            first, failing, checked = error, [], None
        if checked is not None:
            for contract, error in failing:
                result.findings.append(Finding(
                    rule="contract_failed", family="contracts", scope="document", for_marcus=True,
                    identity=f"contract_failed:{vendor_key(contract.vendor) or contract.sha[:24] or contract.file}",
                    title=(f"{contract.vendor or contract.file}: the tool could not check invoices against this contract, so "
                           "the contract was left out of this month's contract check"),
                    detail=(f"{_where(error)} The vendor's invoices are still counted: against the workbook's contract tab "
                            "if it lists the vendor, otherwise with the other spend."),
                    suggestion=("Compare this vendor's invoices with the contract by hand, and send the contract file to "
                                "whoever supports the tool."),
                    sources=[contract.ref()],
                ))
            return checked
    clean_slate()
    result.findings.append(_step_failed(CONTRACT_STEP, first, True, result.month, affects=(
        "There is no contract table this month: the contract vendors' invoices are counted with the other spend, and "
        "none is compared with its contract.")))
    return [], [], dict(history)


def _memory_findings(memory: ClinicMemory, result: MonthResult) -> list[Finding]:
    """Files of the clinic's memory that could not be read: the month was made without them, and says so."""
    if not memory.problems:
        return []
    base = (f" {key_label(memory.unread_base)}'s close is one of them, so nothing was "
            "carried forward from it, and this month is marked as needing an update." if memory.unread_base else "")
    return [Finding(
        rule="memory_unreadable", family="inputs", scope="month", for_marcus=bool(memory.unread_base),
        identity=f"memory_unreadable:{result.month}",
        facts={"problems": " ".join(memory.problems)},
        title="Part of the tool's memory for this clinic could not be read, so this month was made without it",
        detail=(" ".join(memory.problems) + base + " Those files are left exactly as they are: nothing was saved over "
                "them, so nothing in them is lost."),
        suggestion=("A file that could not be opened just now (a sync client such as OneDrive holding it, say) usually "
                    "reads next time: process the month again then. One that could not be read is damaged: keep the "
                    "Month-end close folder as it is and send the .damaged copy to whoever supports the tool. If an "
                    "earlier month's close is the one, processing that month again rewrites it; then update this month."),
    )]


def _not_reconciled(profile: Profile, ledger: Ledger, accounts: list[AccountRec]) -> list[str]:
    """The clinic's bank accounts with activity this month that were not reconciled at all: no statement, one that
    could not be read, or a reconciliation that stopped. They count against "N of M reconciled" wherever it is shown."""
    done = {account.ledger_account for account in accounts}
    return [f"{account} {name}".strip() for account, name in profile.bank_accounts.items()
            if account not in done and ledger.on_account(account)]


def _confirm_later(inventory: Inventory, ledger: Ledger, accounts: list[AccountRec]) -> None:
    later = [(item.name, *row) for item in inventory.of("other") if item.name.lower().endswith(".csv")
             for row in read_later_activity(item.path) if row[1] > ledger.period_end]
    confirm_after_month(accounts, later)


def _the_workbook(inventory: Inventory, ledger: Ledger, result: MonthResult, memory: ClinicMemory,
                  profile: Profile) -> TrackingWorkbook | None:
    """Dana's tracking workbook from this month's files, or else last month's completed one."""
    workbook = _read_workbook(inventory, ledger, result)
    if workbook is not None:
        if workbook.layout.categories or workbook.layout.contract_vendors:
            profile.layout = workbook.layout
        if workbook.contract_vendors:
            profile.contract_tab = workbook.contract_vendors
        return workbook
    return _workbook_from_memory(memory, profile, ledger, result)


# --------------------------------------------------------------------------- the controller's corrections



def _figure(value: str) -> Decimal:
    return Decimal(value) if value not in (None, "") else ZERO


def _apply_corrections(readings: Readings, inventory: Inventory, corrections: dict, result: MonthResult) -> None:
    """Put the controller's figures in place of the tool's reading, for each invoice she has corrected.

    A document the tool could not read at all is made from her figures alone. Either way the
    reason prints on the report, and the reading the tool made is kept for her to go back to.
    The same file can be in the folder twice (saved twice): every copy takes her figures, so
    whichever copy is counted counts them.
    """
    if not corrections:
        return
    by_sha: dict[str, list[int]] = {}
    for index, document in enumerate(readings.documents):
        if document.sha:
            by_sha.setdefault(document.sha, []).append(index)
    items = {item.sha: item for item in inventory.of("invoice") if item.sha}
    for sha, decision in corrections.items():
        figures = decision.figures
        try:
            subtotal, total = _figure(figures.get("subtotal")), _figure(figures.get("total"))
            recoverable, other = _figure(figures.get("tax")), _figure(figures.get("other_tax"))
            date = dt.date.fromisoformat(figures["date"]) if figures.get("date") else None
        except (ArithmeticError, ValueError, KeyError):
            continue
        if sha in by_sha:
            copies = [(index, readings.documents[index]) for index in by_sha[sha]]
            read = copies[0][1].total
            was = f"the tool read a total of {fmt(read)}" if read is not None else "the tool read no total"
        elif sha in items:
            was = "the tool could not read the file"
            item = items[sha]
            copies = [(None, InvoiceDoc(file=item.name, sha=sha, reader=item.read_by, pages=max(len(item.pages), 1)))]
            readings.findings = [f for f in readings.findings if f.identity != f"document_unreadable:{sha[:16]}"]
        else:
            continue                 # not in this month's files
        taxes = ([TaxLine(label="HST / GST", kind="HST", amount=recoverable)] if recoverable else []) + \
                ([TaxLine(label="Other tax", kind="other", amount=other)] if other else [])
        made = []
        for index, base in copies:
            # Her figures are an invoice's (a paper the tool took for a quote or a reminder included); a claim stays a claim.
            kind = "expense_claim" if base.kind == "expense_claim" else ("credit_note" if total < 0 else "invoice")
            corrected = base.model_copy(update={
                "vendor": figures.get("vendor") or base.vendor, "number": figures.get("number", base.number),
                "date": date or base.date, "kind": kind, "subtotal": subtotal, "taxes": taxes, "total": total,
                "lines": [InvoiceLine(description="Figures entered by the controller", amount=subtotal)],
                "problems": [], "computed": [],
                "reader": f"{base.reader}+controller" if base.reader else "controller",
                "reading_note": f"Figures entered by the controller: {decision.note}",
            }, deep=True)
            if index is None:
                readings.documents.append(corrected)
            else:
                readings.documents[index] = corrected
            made.append(corrected)
            own = corrected.file.split("#p")[0]
            if not any(d.file.split("#p")[0] == own and d.sha != sha for d in readings.documents):
                # The file's only invoice now has her figures: it is no longer a reading taken once.
                readings.single_readings = [name for name in readings.single_readings if name != own]
                readings.read_alone = [name for name in readings.read_alone if name != own]
        corrected = made[0]
        readings.findings.append(Finding(
            rule="document_corrected", family="invoices", scope="document", severity="info", for_marcus=True,
            identity=f"document_corrected:{short_id(sha)}", amount=total,
            title=(f"{corrected.vendor} {corrected.number} ({fmt(total)}): the figures are the controller's, entered in "
                   f"place of the tool's reading ({was}). Reason: {decision.note}"),
            sources=[corrected.ref()],
        ))


def _not_left_out(contracts: list[Contract], exclusions: dict, result: MonthResult) -> list[Contract]:
    """The contracts, less any file the controller has left out; each one left out is said once, so it can be put back."""
    kept = []
    for contract in contracts:
        decision = exclusions.get(contract.sha) if contract.sha else None
        if decision is None:
            kept.append(contract)
            continue
        identity = f"contract_left_out:{contract.sha[:24]}"
        if all(f.identity != identity for f in result.findings):
            result.findings.append(Finding(
                rule="contract_left_out", family="contracts", scope="document", severity="info", for_marcus=True,
                identity=identity, facts={"sha": contract.sha},
                title=(f"{contract.file.rsplit('/', 1)[-1]} ({contract.vendor or 'no vendor read'}) is left out of the "
                       f"month: it is not used as a contract. Reason: {decision.note}"),
                sources=[SourceRef(kind="file", file=contract.file)],
            ))
    return kept


def _contract_price_records(contracts: list[Contract], rows: list, findings: list[Finding], records: dict,
                            result: MonthResult) -> list[Finding]:
    """The price the controller records for a contract, shown beside the price read from the paper on file.

    It changes no figure. The contract row, its difference and flag, the count above contract and
    the exceptions all keep measuring against the paper, because the tool cannot tell a contract
    it read wrong from a price agreed by phone. Her record goes in the vendor's row note, where
    Marcus reads both prices and her reason together, and in the detail of the exception about
    that row, so one price rise stays one item. The price in force changes only with a paper
    signed by both parties; once the paper on file carries her price, the record leaves the row
    and a note says it can be taken back. Returns notes for the controller's list (not Marcus's).
    """
    notes: list[Finding] = []
    for contract in contracts:
        if not contract.vendor:
            continue
        key = vendor_key(contract.vendor)
        decision = records.get(key)
        if decision is None:
            continue
        try:
            amount = Decimal(decision.figures["amount"])
            effective = dt.date.fromisoformat(decision.figures["effective"])
        except (ArithmeticError, ValueError, KeyError):
            continue
        read = contract.rate_for(max(effective, result.period_start or effective))
        recorded = f"{fmt(amount)} a month from {effective:%b %d, %Y}"
        if read is not None and read.amount == amount:
            notes.append(Finding(
                rule="contract_price_recorded", family="contracts", scope="standing", severity="info",
                identity=f"contract_price_recorded:{key}", facts={"amount": str(amount), "effective": str(effective)},
                title=(f"{contract.vendor}: the contract on file now carries {recorded}, the price you recorded, so your "
                       "record is no longer needed"),
                suggestion="Take the record back on Contracts and spend; it no longer shows on the report.",
                sources=[contract.ref(read)],
            ))
            continue
        said = (f"The controller records the contract price as {recorded}"
                + (f" (the price read from the contract on file is {fmt(read.amount)})" if read is not None else "")
                + f". Reason: {decision.note} This changes no figure: the price in force changes only with a paper "
                  "signed by both parties.")
        for row in rows:
            if same_vendor(row.vendor, contract.vendor):
                row.note = f"{row.note} {said}".strip()
        for finding in findings:
            if finding.rule in {"above_contract", "below_contract"} and finding.identity == f"contract_variance:{key}":
                finding.detail = f"{finding.detail} {said}".strip()
        notes.append(Finding(
            rule="contract_price_recorded", family="contracts", scope="standing", severity="info",
            identity=f"contract_price_recorded:{key}", facts={"amount": str(amount), "effective": str(effective)},
            title=(f"{contract.vendor}: you record the contract price as {recorded}"
                   + (f"; the contract on file reads {fmt(read.amount)}" if read is not None else "")
                   + f". Reason: {decision.note}"),
            detail=("It is shown beside the price read, on the report and in the workbook. It changes no figure: the "
                    "contract row and its exceptions still measure against the paper on file."),
            suggestion=("If a paper signed by both parties carries this price, adding it to the month's files changes the "
                        "price in force; then this record can be taken back."),
            sources=[contract.ref(read)],
        ))
    return notes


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
        unopened = [item.name.rsplit("/", 1)[-1] for item in inventory.items
                    if item.kind == "other" and item.note.startswith(SPREADSHEET_UNOPENED)]
        locked = [item for item in inventory.items if "protected with a password" in item.note]
        raise NoLedgerError(
            "No ledger export could be read from these files, so there is nothing to anchor the month on. "
            + (" ".join(errors) if errors else "I look for a spreadsheet with Date, Account, Debit and Credit columns.")
            + (f" {', '.join(unopened)} could not be opened at all: if that is the ledger export, export it again "
               "(without a password) and add the new copy." if unopened else "")
            + (f" {len(locked)} file{'s' if len(locked) != 1 else ''} in the zip {'are' if len(locked) != 1 else 'is'} "
               "protected with a password: unzip it yourself and give the folder." if locked else "")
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


class _SecondReader:
    """The AI reader for statements, with the place its answers are kept and a count of those reused."""

    def __init__(self, settings: Settings, cache: ReadingCache):
        self.ai = AIReader(settings)
        self.switched_on = settings.ai_enabled      # off: no AI reading at all, saved or new
        self.cache = cache
        self.kept_as = f"ai-statement-{settings.model}"
        self.from_saved = 0

    def read(self, item: Item, default_year: int) -> BankStatement | None:
        if not self.switched_on:
            return None
        saved = self.cache.get(item.sha, self.kept_as, PROMPT_VERSION) if item.sha else None
        try:
            kept = BankStatement.model_validate(saved).model_copy(update={"file": item.name}) if saved is not None else None
        except ValueError:          # a saved reading of another shape (damaged, or an older version's): read again
            kept = None
        if kept is not None:
            self.from_saved += 1
            return kept
        if not self.ai.enabled:
            return None
        try:
            reading = self.ai.read_statement(item.path, item.name, default_year=default_year,
                                             turns=[page.turned for page in item.pages])
        except Exception:
            reading = None
        if reading is not None and item.sha:
            self.cache.put(item.sha, self.kept_as, PROMPT_VERSION, reading.model_dump(mode="json"))
        return reading


def _explained_by_a_missing_page(statement: BankStatement, gap) -> bool:
    """Is this break in the running balance where a page is missing from the file?

    A page that is in the file but gave no lines (a scanned page that could not be read) is
    not a missing page: that break is a fault in the reading.
    """
    missing = statement.missing_pages
    if gap.missing_pages:
        return all(page in missing for page in gap.missing_pages)
    pages = [line.page for line in statement.lines if line.page]
    if not missing or not pages:
        return False
    if gap.after_seq is None:           # the break before the closing balance: the last pages are missing
        return any(page > max(pages) for page in missing)
    if gap.before_seq is None:          # the break after the opening balance: the first pages are missing
        return any(page < min(pages) for page in missing)
    return False


def _does_not_add_up(statement: BankStatement | None) -> str:
    """Why a statement's own figures do not prove the reading of it, in a few words; '' when they do.

    A page missing from the file is not a fault in the reading (no second reading can supply
    it), so a statement that is short only where its pages are missing counts as proven. A
    break anywhere else is a fault in the reading, missing page or not, and so is a balance
    not read from a page that is there: the opening balance on the first page, the closing
    balance on the last.
    """
    if statement is None or not statement.lines:
        return "no transaction lines could be read"
    elsewhere = [gap for gap in statement.gaps if not _explained_by_a_missing_page(statement, gap)]
    if elsewhere:
        return "the running balance does not follow from one line to the next"
    if statement.missing_pages:
        if statement.opening is None and 1 not in statement.missing_pages:
            return "the opening balance could not be read"
        if statement.closing is None and statement.pages_expected not in statement.missing_pages:
            return "the closing balance could not be read"
        return ""
    if statement.opening is None or statement.closing is None:
        return "the opening or the closing balance could not be read"
    if statement.stated_withdrawals is not None and statement.stated_deposits is not None and (
            statement.withdrawals != statement.stated_withdrawals or statement.deposits != statement.stated_deposits):
        return "the lines do not add up to the statement's own totals"
    return ""


def _second_reading(item: Item, local: BankStatement | None, why: str, second: _SecondReader, ledger: Ledger,
                    result: MonthResult, progress: Progress) -> BankStatement | None:
    """The local reading of a statement did not add up: ask the AI reader, and keep whichever reading is proven.

    The AI reading is held to the same proof (every line against the running balance, the
    lines against the statement's totals). It is used only if it passes; otherwise the local
    reading stands, with everything that is wrong with it reported as before.
    """
    progress("Reconciling the bank accounts", 0, 1, f"second reading of {item.name}")
    reading = second.read(item, ledger.period_end.year)
    if reading is None:
        return local
    still = _does_not_add_up(reading)
    name = f"{reading.label} {reading.account}".strip() or item.name
    if not still:
        result.findings.append(Finding(
            rule="statement_read_by_ai", family="inputs", scope="month", severity="info",
            identity=f"statement_read_by_ai:{reading.account or item.sha[:16]}:{reading.period_end}",
            title=(f"{name}: read by AI, because " + ("it could not be read on this computer" if local is None or not local.lines
                                                      else "the reading made on this computer did not add up")),
            detail=(f"On this computer ({item.read_by or 'no local reading'}): {why}. "
                    + ("The AI reading follows the running balance on every line it has, and was used. Pages are missing "
                       "from the file itself, which is reported as for any statement."
                       if reading.gaps or reading.missing_pages else
                       "The AI reading follows the running balance on every line and agrees with the statement's own "
                       "totals, so it was used.")),
            sources=[SourceRef(kind="file", file=item.name)],
        ))
        return reading
    if local is None or not local.lines:
        return reading          # the only reading there is; what is wrong with it is reported like any statement's
    result.findings.append(Finding(
        rule="statement_second_reading", family="inputs", scope="month", severity="info",
        identity=f"statement_second_reading:{local.account or item.sha[:16]}:{local.period_end}",
        title=f"{f'{local.label} {local.account}'.strip() or item.name}: a second reading by AI did not add up either",
        detail=f"On this computer: {why}. By AI: {still}. The reading made on this computer was used.",
        suggestion="Check the statement by eye, or add a clearer copy to the month's files.",
        sources=[SourceRef(kind="file", file=item.name)],
    ))
    return local


def _read_statements(inventory: Inventory, ledger: Ledger, result: MonthResult,
                     second: _SecondReader, progress: Progress = _quiet) -> list[BankStatement]:
    read: list[BankStatement] = []
    other_month: list[tuple[BankStatement, str]] = []
    for item in inventory.of("statement"):
        statement, trouble = None, ""
        try:
            statement = read_statement(item.pages, item.name, item.read_by, default_year=ledger.period_end.year)
        except Exception as error:
            trouble = str(error)
        why = _does_not_add_up(statement)
        if why:
            statement = _second_reading(item, statement, why, second, ledger, result, progress)
        if statement is None:
            result.findings.append(Finding(
                rule="statement_unreadable", family="inputs", scope="month",
                identity=f"statement_unreadable:{item.sha[:16] or item.name}",
                title=f"A bank statement could not be read: {file_name(item.name)}",
                detail=(trouble or item.note) + ("" if second.switched_on else " The AI reader is switched off in settings."),
                sources=[SourceRef(kind="file", file=item.name)],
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
        if ledger_account not in ledger.opening_balances:
            _opening_from_last_month(ledger, ledger_account, previous, result)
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
    link_across_accounts(accounts)
    return accounts


def _opening_from_last_month(ledger: Ledger, account: str, previous: Snapshot | None, result: MonthResult) -> None:
    """The export does not state this account's opening balance: take last month's closing balance, and say so.

    Without an opening balance the account cannot be reconciled at all. Last month's close is
    the same figure unless entries were since posted back into last month. An older close is
    never used in its place: the month skipped in between would be missing from it.
    """
    name = account_label(ledger, account)
    last_month = previous is not None and next_month_key(previous.month) == result.month   # not a month skipped
    closing = previous.ledger_closing.get(account) if last_month else None
    if closing is not None:
        ledger.opening_balances[account] = closing
        result.findings.append(Finding(
            rule="opening_balance_from_last_month", family="inputs", scope="month", severity="info",
            identity=f"opening_balance_from_last_month:{account}",
            title=(f"The ledger export does not give the opening balance of {name}, so last month's closing balance "
                   f"({fmt(closing)}) was used"),
            detail="If entries were posted back into last month after it was closed, the ledger's own opening balance differs.",
            sources=[SourceRef(kind="file", file=ledger.file)],
        ))
        return
    result.findings.append(Finding(
        rule="opening_balance_missing", family="inputs", scope="month",
        identity=f"opening_balance_missing:{account}",
        title=f"The ledger export does not give the opening balance of {name}, so that account cannot be reconciled",
        detail=(f"The tool's memory holds no closing balance for this account from "
                f"{month_label(ledger.period_start - dt.timedelta(days=1))} to use instead."),
        suggestion=(f"Export the ledger again with its opening balances, or add a line above the table such as "
                    f"\"Opening balances at {ledger.period_start:%B} 1: account {account} {ledger.account_names.get(account, 'Bank')} "
                    "12,345.67.\" and process the month again. From next month on, the tool takes it from this month's close."),
        sources=[SourceRef(kind="file", file=ledger.file)],
    ))


def _read_workbook(inventory: Inventory, ledger: Ledger, result: MonthResult) -> TrackingWorkbook | None:
    for item in inventory.of("workbook"):
        try:
            workbook = read_workbook(item.path, item.name, month_start=ledger.period_start)
        except Exception as error:
            result.findings.append(Finding(
                rule="workbook_unreadable", family="inputs", scope="month", identity=f"workbook_unreadable:{item.sha[:16] or item.name}",
                title=f"The tracking workbook could not be read: {file_name(item.name)}", detail=str(error),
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
    "invoice_overdue", "contract_tab_out_of_date", "amendment_not_signed",
    "step_failed", "document_failed", "contract_failed", "memory_unreadable", "opening_balance_missing",
}


def _earlier_open_items(memory: ClinicMemory, result: MonthResult, decisions: dict,
                        previous: Snapshot | None) -> tuple[list[Finding], list]:
    """Exceptions from earlier months that nobody has closed. Nothing drops off the list by itself.

    An earlier exception is left off only when it has been raised again this month in its own
    right, when this month's files show it is dealt with (the bank item was booked, the missing
    invoice arrived, the correcting entry was made), or when the controller has accepted it as
    it is. Returns (reminders, the ones this month's files cleared).
    """
    current = {finding.identity for finding in result.findings}
    still_awaiting = ({a.entry for a in previous.awaiting} if previous else set()) - set(result.payables.awaited_arrived)
    open_corrections = {c.key for c in result.payables.corrections if c.amount}
    # Cleared means cleared since the month this one is built on: one that went in an earlier month was said then.
    last_month = {memo.identity for memo in previous.findings} if previous else set()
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
            status = status_now(decision.status) if decision is not None and decision.status else TO_LOOK_AT
            if status == ACCEPTED:
                continue
            if (memo.rule in _SELF_CLEARING
                    or (memo.rule == "no_invoice_on_file" and memo.identity.rsplit(":", 1)[-1] not in still_awaiting)
                    or (memo.rule == "ledger_amount_differs"
                        and "keying:" + memo.identity.split(":", 1)[1] not in open_corrections)):
                if memo.identity in last_month:
                    cleared.append(memo)
                continue
            raised = key_label(memo.first_seen) if memo.first_seen else month
            reminder = Finding(
                rule="still_open_from_earlier", family="review", scope="document",
                identity=memo.identity, carried_hash=memo.facts_hash,
                title=f"Still open from {raised}: {memo.title}",
                suggestion="It comes back every month until the files clear it, or until it is accepted as it is, with "
                           "an explanation.",
                sources=[SourceRef(kind="memory", locator=raised)],
            )
            reminder.first_seen = memo.first_seen
            reminder.status = status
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


def _has_original(contract: Contract) -> bool:
    return any(term.is_original for term in contract.terms)


def _with_terms_of(base: Contract, extra: Contract) -> Contract:
    """``base`` with the price terms of ``extra`` added: an amendment that came as a file of its own joins its contract.

    Each added term keeps the name of the file it came from, so its source on the report points
    at the amendment, not at the agreement. Of two copies of the same change, the signed one is
    kept. An amendment read alone has no original agreement to read, so complaints about that
    are dropped; anything else wrong with it is kept.
    """
    joined = base.model_copy(deep=True)
    have = {term.price for term in joined.terms}
    for term in extra.terms:
        if term.price not in have:
            joined.terms.append(term.model_copy(update={"file": term.file or extra.file}))
            have.add(term.price)
            continue
        # Two copies of one change: the one signed and dated wins, whichever was read first. A copy signed by the
        # vendor only and the countersigned copy can both be in the folder (the second added beside the first).
        twin = next(index for index, held in enumerate(joined.terms) if held.price == term.price)
        if joined.terms[twin].signed_on is None and term.signed_on is not None:
            joined.terms[twin] = term.model_copy(update={"file": term.file or extra.file})
    # A price change now signed is no longer waiting for a signature; one still unsigned waits on.
    waiting = joined.unsigned + [term.model_copy(update={"file": term.file or extra.file}) for term in extra.unsigned]
    joined.unsigned = []
    for term in waiting:
        if term.price not in have and term.price not in {held.price for held in joined.unsigned}:
            joined.unsigned.append(term)
    expected = ("original monthly amount", "no monthly amount could be read", "original agreement")
    joined.problems = list(joined.problems) + [
        f"{extra.file}: {problem}" for problem in extra.problems if not any(words in problem.lower() for words in expected)
    ]
    joined.included_items = joined.included_items or extra.included_items
    joined.change_rule = joined.change_rule or extra.change_rule
    joined.needs_written_amendment = joined.needs_written_amendment or extra.needs_written_amendment
    return joined


def _one_contract_per_vendor(read_now: list[Contract]) -> list[Contract]:
    """Several files about one vendor's contract (the agreement, and an amendment sent separately) are one contract."""
    groups: list[list[Contract]] = []
    for contract in read_now:
        group = next((g for g in groups if contract.vendor and same_vendor(g[0].vendor, contract.vendor)), None)
        if group is None:
            groups.append([contract])
        else:
            group.append(contract)
    combined: list[Contract] = []
    for group in groups:
        whole = next((contract for contract in group if _has_original(contract)), group[0])
        for other in group:
            if other is not whole:
                whole = _with_terms_of(whole, other)
        combined.append(whole)
    return combined


def _hold_unsigned_amendments(contract: Contract) -> None:
    """A price change counts only once it is signed by both parties, whatever the contract's own wording.

    An amendment that shows no signing date is moved off the contract's prices to its list of
    unsigned changes, so a paper nobody (or only one side) has signed can never quietly clear an
    invoice that is above the contract. This holds whether or not the reader found a clause asking
    for a written amendment. All five of September's contracts carry that clause, and both
    amendments on file then carried their signing dates.
    """
    for term in [term for term in contract.terms if not term.is_original and term.signed_on is None]:
        contract.terms.remove(term)
        if term.price not in {held.price for held in contract.unsigned}:
            contract.unsigned.append(term.model_copy(update={"note": term.note or "No signing date could be read from it."}))


def _unsigned_amendment_findings(contracts: list[Contract], result: MonthResult) -> None:
    """Raised every month while it is true: a price change is on file that is not shown to be signed by both parties."""
    for contract in contracts:
        for term in contract.unsigned:
            in_force = contract.rate_for(max(term.effective, result.period_start or term.effective))
            result.findings.append(Finding(
                rule="amendment_not_signed", family="contracts", scope="standing", for_marcus=True,
                identity=f"amendment_not_signed:{vendor_key(contract.vendor)}:{term.effective}",
                facts={"amount": str(term.amount), "effective": str(term.effective)}, amount=term.amount,
                title=(f"{contract.vendor}: {term.label} ({term.amount:,.2f} a month from {term.effective:%b %d, %Y}) is on "
                       "file but is not shown to be signed by both parties, so it has not been applied"),
                detail=" ".join(part for part in (
                    term.note,
                    f"The contract says: \"{contract.change_rule}\"" if contract.change_rule else "",
                    f"The price in force stays {in_force.amount:,.2f}." if in_force else "",
                ) if part),
                suggestion=("If it is meant to stand, a copy signed and dated by both parties belongs in the contracts "
                            "folder. If this copy is signed, check that the signatures and the date are legible on it."),
                sources=[SourceRef(kind="file", file=term.file or contract.file, page=term.page, locator=term.label)],
            ))


def _merge_contracts(read_now: list[Contract], remembered: list[Contract], result: MonthResult) -> list[Contract]:
    """This month's contract files replace what was remembered; a vendor with no file this month keeps its contract.

    An amendment that arrives as a file of its own is added to the contract it amends, whether
    that contract is in this month's folder or remembered from an earlier one. One that is not
    shown to be signed is kept beside the contract, not applied.
    """
    read_now = _one_contract_per_vendor(read_now)
    merged: list[Contract] = []
    for old in remembered:
        new = next((c for c in read_now if same_vendor(c.vendor, old.vendor)), None)
        if new is None or (not new.terms and old.terms):
            carried = old.model_copy(deep=True)
            carried.reading_note = "Carried from an earlier month; the contract file was not in this month's folder."
            if new is not None and new.unsigned:
                # The paper in this month's folder is a price change nobody (or one side) has signed.
                carried = _with_terms_of(carried, new.model_copy(update={"problems": []}))
                carried.reading_note = "Carried from an earlier month; the amendment in this month's folder is not signed."
            elif new is not None:
                # Something about this vendor's contract is in the folder, and no price could be read from it.
                carried.reading_note = "Carried from an earlier month; nothing in this month's folder changes its price."
                result.findings.append(Finding(
                    rule="contract_document_without_terms", family="contracts", scope="document", severity="info",
                    identity=f"contract_document_without_terms:{vendor_key(old.vendor)}:{new.sha[:16] or new.file}",
                    title=(f"{old.vendor}: {new.file} is about this contract, but no signed price could be read from it, "
                           "so the contract on file is unchanged"),
                    detail=" ".join(new.problems),
                    sources=[SourceRef(kind="file", file=new.file)],
                ))
            merged.append(carried)
            continue
        if not _has_original(new) and _has_original(old):
            new = _with_terms_of(old, new)      # an amendment alone: it joins the contract already on file
            new.reading_note = "The contract carried from an earlier month, with the amendment in this month's folder."
        elif _has_original(new):
            # The agreement itself was sent again: amendments that came as files of their own still stand,
            # and one still waiting for a signature still waits.
            fresh = {term.price for term in new.terms}
            kept = [term for term in old.terms if term.file and term.file != new.file and term.price not in fresh]
            waiting = [term for term in old.unsigned if term.file and term.file != new.file
                       and term.price not in fresh | {held.price for held in new.unsigned}]
            if kept or waiting:
                new = new.model_copy(deep=True)
                new.terms.extend(kept)
                new.unsigned.extend(waiting)
        _hold_unsigned_amendments(new)
        before = sorted(term.price for term in old.terms)
        after = sorted(term.price for term in new.terms)
        if before != after:
            latest = max(new.terms, key=lambda t: t.effective) if new.terms else None
            result.findings.append(Finding(
                rule="contract_changed", family="contracts", scope="document", severity="info",
                identity=f"contract_changed:{vendor_key(new.vendor)}:{result.month}",
                title=f"{new.vendor}: the contract on file has changed since last month"
                      + (f" ({latest.label}: {latest.amount:,.2f} from {latest.effective:%b %d, %Y})" if latest else ""),
                sources=[SourceRef(kind="file", file=(latest.file if latest and latest.file else new.file))],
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
            _hold_unsigned_amendments(new)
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
