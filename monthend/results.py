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
from .reconcile.contracts import ContractRow
from .reconcile.payables import Payables
from .reconcile.report import ReportData


class InventoryRow(BaseModel):
    name: str
    kind: str
    read_by: str = ""
    note: str = ""
    path: str = ""                       # where the file is, so the app can show it beside a number


class FileChange(BaseModel):
    """A file added to a month after it was first processed, or put in place of one: who, when, and what it replaced."""
    at: str                              # "2026-12-01 14:05"
    by: str = ""
    added: list[str] = Field(default_factory=list)       # as the month reads them: "Added later/QF-2291.pdf"
    replaced: str = ""                   # the file left out of the month in favour of the one added
    based_on: str = ""                   # the files this run was copied from, to go back to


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
    profile: Profile = Field(default_factory=Profile)
    documents: list[InvoiceDoc] = Field(default_factory=list)     # every invoice-like document as read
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

    def findings_for(self, family: str) -> list[Finding]:
        return [f for f in self.findings if f.family == family]

    @property
    def action_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "action"]
