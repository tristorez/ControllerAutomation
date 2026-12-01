"""The result of running one month for one clinic: everything the outputs and the web app need."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from . import __version__
from decimal import Decimal

from .memory import FindingMemo
from .models import Contract, Finding, InvoiceDoc
from .profile import Profile
from .reconcile.bank import AccountRec
from .reconcile.contracts import CONTRACT_STEP, LETTERS_STEP, MERGE_STEP, NOTICE_DATES_STEP, ContractRow
from .reconcile.payables import Payables
from .reconcile.report import ReportData


class InventoryRow(BaseModel):
    name: str
    kind: str
    read_by: str = ""
    note: str = ""
    path: str = ""                       # where the file is, so the app can show it beside a number
    sha: str = ""                        # its content hash: what a correction or a file left out is filed under


class FileChange(BaseModel):
    """A file added to a month after it was first processed, or put in place of one: who, when, and what it replaced."""
    at: str                              # "2026-12-01 14:05"
    by: str = ""
    added: list[str] = Field(default_factory=list)       # as the month reads them: "Added later/QF-2291.pdf"
    replaced: str = ""                   # the file left out of the month in favour of the one added
    based_on: str = ""                   # the files this run was copied from, to go back to
    note: str = ""                       # the controller's explanation, when it was added to fix an exception


class MonthResult(BaseModel):
    tool_version: str = __version__
    run_at: dt.datetime
    source: str                          # the folder or zip the month was read from
    entity: str = ""
    clinic: str = ""
    clinic_key: str = ""                 # the folder name of the clinic's memory this month was built on
    month: str = ""                      # "2026-09"
    month_label: str = ""                # "September 2026"
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    ledger_file: str = ""
    template_path: str = ""              # Dana's workbook on disk, used as the template for the output
    inventory: list[InventoryRow] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)
    accounts: list[AccountRec] = Field(default_factory=list)
    # The clinic's bank accounts with activity this month that were not reconciled at all (no statement, one that
    # could not be read, or a reconciliation that stopped), as "1000 Operating bank account".
    unreconciled_accounts: list[str] = Field(default_factory=list)
    profile: Profile = Field(default_factory=Profile)
    documents: list[InvoiceDoc] = Field(default_factory=list)     # every invoice-like document as read
    failed_documents: list[InvoiceDoc] = Field(default_factory=list)   # documents the tool failed on, left out of the figures
    payables: Payables = Field(default_factory=Payables)
    contracts: list[Contract] = Field(default_factory=list)
    contract_history: dict[str, dict[str, str]] = Field(default_factory=dict)   # vendor -> {service month -> invoiced}
    report: ReportData = Field(default_factory=ReportData)
    cover_notes: list[tuple[str, str]] = Field(default_factory=list)            # (file, text) shown for reference only
    changes: list[FileChange] = Field(default_factory=list)    # files added or replaced since first processed
    ai_calls: int = 0
    ai_from_saved: int = 0
    ai_cost: float | None = None
    ai_notes: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    # From the clinic's memory:
    previous_month: str = ""                 # the month this one was built from ("" on a clinic's first run)
    resolved: list[FindingMemo] = Field(default_factory=list)     # last month's exceptions that have gone away
    stale_months: list[str] = Field(default_factory=list)         # later months that need running again
    payroll_deductions: Decimal | None = None                     # held back this month, to be remitted next
    snapshot_hash: str = ""
    seconds: float = 0.0

    @property
    def bank_accounts_count(self) -> int:
        """Every bank account of the clinic with activity this month, reconciled or not."""
        return len(self.accounts) + len(self.unreconciled_accounts)

    @property
    def reconciled_count(self) -> int:
        return sum(1 for account in self.accounts if account.reconciled)

    @property
    def all_reconciled(self) -> bool:
        return bool(self.bank_accounts_count) and self.reconciled_count == self.bank_accounts_count

    # What a summary of the month may state as checked. A step of the run that failed was skipped (see
    # monthend.engine._step), so its answer is not known: a summary says "not checked", never the empty answer
    # ("none above contract", "no notice date"). Any report of the month reads these, whatever its format.

    @property
    def steps_not_done(self) -> set[str]:
        """The steps of this month's run that failed and were skipped, by name."""
        return {finding.facts.get("step", "") for finding in self.findings if finding.rule == "step_failed"}

    @property
    def contracts_checked(self) -> bool:
        """The contract vendors were checked against their contracts (bar any in ``contracts_not_checked``)."""
        return not ({CONTRACT_STEP, MERGE_STEP} & self.steps_not_done)

    @property
    def contracts_not_checked(self) -> int:
        """Contracts set aside because the tool failed on them: every other contract was checked."""
        return sum(1 for finding in self.findings if finding.rule == "contract_failed")

    @property
    def notice_dates_checked(self) -> bool:
        """Contract notice dates, and the deadlines in vendors' price letters, were looked for."""
        return not ({NOTICE_DATES_STEP, MERGE_STEP, LETTERS_STEP} & self.steps_not_done)

    def findings_for(self, family: str) -> list[Finding]:
        return [f for f in self.findings if f.family == family]

    @property
    def action_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "action"]
