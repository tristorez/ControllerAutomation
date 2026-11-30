"""The result of running one month for one clinic: everything the outputs and the web app need."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from . import __version__
from .models import Finding
from .reconcile.bank import AccountRec


class InventoryRow(BaseModel):
    name: str
    kind: str
    read_by: str = ""
    note: str = ""


class MonthResult(BaseModel):
    tool_version: str = __version__
    run_at: dt.datetime
    source: str                          # the folder or zip the month was read from
    entity: str = ""
    clinic: str = ""
    month: str = ""                      # "2026-09"
    month_label: str = ""                # "September 2026"
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    ledger_file: str = ""
    inventory: list[InventoryRow] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)
    accounts: list[AccountRec] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    seconds: float = 0.0

    def findings_for(self, family: str) -> list[Finding]:
        return [f for f in self.findings if f.family == family]

    @property
    def action_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "action"]
