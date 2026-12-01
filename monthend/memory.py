"""What the tool remembers about a clinic from one month to the next, and what Dana has decided.

Two kinds of memory, kept apart on purpose:

* **Snapshots.** At the end of each month the tool writes down what the next month needs:
  unpaid invoices, bank and ledger items still open, differences awaiting a correcting
  entry, what each contract vendor was invoiced, and so on. A month is always built from the
  latest earlier snapshot plus its own files. Re-running a month rewrites only that month's
  snapshot; a later month built on the old version is reported as stale, never overwritten.

* **Decisions.** Dana's statuses, notes and exclusions go in an append-only log, outside the
  snapshots, so re-running a month can never erase them. A decision is tied to what an
  exception is about (its identity) and to the facts it rested on. When the facts change,
  the item comes back as changed, with her old note beside it.

All file access goes through a ``Store``, so a hosted version can swap the local folder for
cloud storage and a database without touching the engine.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from . import files
from .models import BankLine, Contract, Finding, LedgerLine
from .names import slug
from .profile import Profile
from .reconcile.payables import OpenCorrection, OpenItem

STATUSES = ["New", "Open", "Accepted", "Disputed", "Resolved"]


# --------------------------------------------------------------------------- storage


class Store(Protocol):
    def read_text(self, key: str) -> str | None: ...
    def write_text(self, key: str, text: str) -> None: ...
    def append_line(self, key: str, line: str) -> None: ...
    def read_bytes(self, key: str) -> bytes | None: ...
    def write_bytes(self, key: str, data: bytes) -> None: ...
    def list(self, prefix: str) -> list[str]: ...


class LocalStore:
    """Files under one folder. Keys are forward-slash paths relative to it."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*key.split("/"))

    def read_text(self, key: str) -> str | None:
        return files.read_text(self._path(key))

    def write_text(self, key: str, text: str) -> None:
        files.write_text(self._path(key), text)

    def append_line(self, key: str, line: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line.rstrip("\n") + "\n")

    def read_bytes(self, key: str) -> bytes | None:
        return files.read_bytes(self._path(key))

    def write_bytes(self, key: str, data: bytes) -> None:
        files.write_bytes(self._path(key), data)

    def list(self, prefix: str) -> list[str]:
        folder = self._path(prefix)
        if not folder.is_dir():
            return []
        return sorted(child.name for child in folder.iterdir())

    def local_path(self, key: str) -> Path:
        return self._path(key)


# --------------------------------------------------------------------------- shapes


class FindingMemo(BaseModel):
    """What is remembered about an exception: enough to say next month whether it is new, known or gone."""

    identity: str
    rule: str
    title: str
    facts_hash: str
    severity: str = "action"
    first_seen: str = ""                 # month key
    last_seen: str = ""


class Awaiting(BaseModel):
    """A ledger entry booked with no invoice on file, still waiting for its paperwork."""

    vendor: str
    entry: str
    total: Decimal
    month: str


class Snapshot(BaseModel):
    clinic: str
    month: str
    made_at: dt.datetime
    tool_version: str = ""
    based_on: str | None = None              # the earlier month this one was built from
    based_on_hash: str | None = None
    input_hashes: dict[str, str] = Field(default_factory=dict)
    ledger_closing: dict[str, Decimal] = Field(default_factory=dict)     # by ledger bank account
    bank_closing: dict[str, Decimal] = Field(default_factory=dict)       # by bank account number
    open_bank: list[BankLine] = Field(default_factory=list)              # on the bank, not in the ledger
    open_ledger: list[tuple[str, str, LedgerLine]] = Field(default_factory=list)   # (ledger account, month first open, line)
    open_payables: list[OpenItem] = Field(default_factory=list)
    corrections: list[OpenCorrection] = Field(default_factory=list)
    awaiting: list[Awaiting] = Field(default_factory=list)
    logged_invoices: dict[str, str] = Field(default_factory=dict)        # record key -> month it was logged
    contract_history: dict[str, dict[str, str]] = Field(default_factory=dict)
    payroll_deductions: Decimal | None = None                            # accrued this month, remitted next
    findings: list[FindingMemo] = Field(default_factory=list)

    def fingerprint(self) -> str:
        """A hash of everything the next month depends on.

        The time it was made and the list of input files are left out. So re-running a month
        gives the same fingerprint however the same files arrive: from a folder, from a zip, or
        uploaded under another folder name. A later month is stale only when what it carried
        forward has changed.
        """
        payload = self.model_dump(mode="json", exclude={"made_at", "input_hashes"})
        # An exception's wording is not what the next month depends on: its identity, facts and
        # status are. Titles quote file paths ('October close/bills/...'), which differ by how the
        # files arrived, and wording changes between versions of the tool.
        for memo in payload.get("findings", []):
            memo.pop("title", None)
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


class Decision(BaseModel):
    kind: Literal["decision", "exclusion", "exclusion_removed"] = "decision"
    identity: str                        # an exception's identity, or a document's hash for an exclusion
    status: str = ""
    note: str = ""
    facts_hash: str = ""
    title: str = ""                      # what it was about, so the log reads on its own
    by: str = ""
    at: dt.datetime
    month: str = ""                      # the month being worked on when this was recorded
    review_by: dt.date | None = None


# --------------------------------------------------------------------------- one clinic's memory


class ClinicMemory:
    def __init__(self, store: Store, clinic: str):
        self.store = store
        self.clinic = clinic
        self.base = slug(clinic) or "clinic"

    def _key(self, *parts: str) -> str:
        return "/".join((self.base,) + parts)

    # ---- profile, contracts, template

    def load_profile(self) -> Profile | None:
        text = self.store.read_text(self._key("profile.json"))
        return Profile.model_validate_json(text) if text else None

    def save_profile(self, profile: Profile) -> None:
        self.store.write_text(self._key("profile.json"), profile.model_dump_json(indent=1))

    def load_contracts(self) -> list[Contract]:
        text = self.store.read_text(self._key("contracts.json"))
        return [Contract.model_validate(item) for item in json.loads(text)] if text else []

    def save_contracts(self, contracts: list[Contract]) -> None:
        self.store.write_text(self._key("contracts.json"),
                              json.dumps([c.model_dump(mode="json") for c in contracts], indent=1))

    def save_template(self, month: str, workbook: Path) -> None:
        """Keep a copy of a month's completed workbook: the template for a later month if Dana sends none."""
        self.store.write_bytes(self._key("months", month, "workbook.xlsx"), Path(workbook).read_bytes())

    def save_output(self, month: str, name: str, path: Path) -> None:
        """Keep a month's finished output (``workbook.xlsx``, ``report.pdf``) with the month, for download later."""
        self.store.write_bytes(self._key("months", month, name), Path(path).read_bytes())

    def output(self, month: str, name: str) -> bytes | None:
        return self.store.read_bytes(self._key("months", month, name))

    def template_path(self, before: str) -> Path | None:
        """The latest completed workbook from a month before ``before``. Never the month's own: a re-run must not build on itself."""
        if not isinstance(self.store, LocalStore):
            return None
        for month in sorted((name for name in self.store.list(self._key("months")) if name < before), reverse=True):
            path = self.store.local_path(self._key("months", month, "workbook.xlsx"))
            if path.exists():
                return path
        return None

    # ---- snapshots

    def months(self) -> list[str]:
        return [name for name in self.store.list(self._key("months"))
                if self.store.read_text(self._key("months", name, "snapshot.json"))]

    def snapshot(self, month: str) -> Snapshot | None:
        text = self.store.read_text(self._key("months", month, "snapshot.json"))
        return Snapshot.model_validate_json(text) if text else None

    def previous_snapshot(self, month: str) -> Snapshot | None:
        """The latest snapshot from before ``month``: what this month starts from."""
        earlier = [name for name in self.months() if name < month]
        return self.snapshot(max(earlier)) if earlier else None

    def save_month(self, snapshot: Snapshot, result_json: str) -> None:
        self.store.write_text(self._key("months", snapshot.month, "snapshot.json"), snapshot.model_dump_json(indent=1))
        self.store.write_text(self._key("months", snapshot.month, "result.json"), result_json)

    def result_json(self, month: str) -> str | None:
        return self.store.read_text(self._key("months", month, "result.json"))

    def stale_months(self) -> list[str]:
        """Months built on an earlier month that has since been re-run with a different result."""
        stale = []
        for month in self.months():
            snapshot = self.snapshot(month)
            if snapshot is None or not snapshot.based_on:
                continue
            base = self.snapshot(snapshot.based_on)
            if base is None or base.fingerprint() != snapshot.based_on_hash:
                stale.append(month)
        return stale

    # ---- decisions

    def record(self, decision: Decision) -> None:
        self.store.append_line(self._key("decisions.jsonl"), decision.model_dump_json())

    def log(self) -> list[Decision]:
        text = self.store.read_text(self._key("decisions.jsonl")) or ""
        entries = []
        for line in text.splitlines():
            if line.strip():
                try:
                    entries.append(Decision.model_validate_json(line))
                except ValueError:
                    continue      # a damaged line must not hide the rest of the log
        return entries

    def decisions(self) -> dict[str, Decision]:
        """The latest decision for each exception."""
        latest: dict[str, Decision] = {}
        for entry in self.log():
            if entry.kind == "decision":
                latest[entry.identity] = entry
        return latest

    def exclusions(self) -> dict[str, Decision]:
        """Documents Dana has excluded, by document hash, with her reason."""
        current: dict[str, Decision] = {}
        for entry in self.log():
            if entry.kind == "exclusion":
                current[entry.identity] = entry
            elif entry.kind == "exclusion_removed":
                current.pop(entry.identity, None)
        return current


def clinics_in(store: Store) -> list[str]:
    """Every clinic that has memory in this store (their folder names)."""
    return [name for name in store.list("") if store.read_text(f"{name}/profile.json")]


# --------------------------------------------------------------------------- applying decisions to this month's findings


def apply_decisions(findings: list[Finding], decisions: dict[str, Decision], previous: Snapshot | None,
                    month: str, period_end: dt.date) -> list[FindingMemo]:
    """Set each finding's status, note and first-seen month. Returns the items that have gone away since last month."""
    before = {memo.identity: memo for memo in (previous.findings if previous else [])}
    for finding in findings:
        memo = before.get(finding.identity)
        finding.first_seen = memo.first_seen if memo else month
        decision = decisions.get(finding.identity)
        if decision is None:
            finding.status = "Open" if memo else "New"
            continue
        finding.note = decision.note
        if decision.facts_hash and decision.facts_hash != finding.facts_hash:
            finding.status = "Changed"
            finding.note = f"Was {decision.status.lower()}; the figures have changed since. Earlier note: {decision.note}".strip()
        elif decision.review_by and period_end > decision.review_by and decision.status == "Accepted":
            finding.status = "Review due"
        else:
            finding.status = decision.status or "Open"
    now = {finding.identity for finding in findings}
    return [memo for identity, memo in before.items() if identity not in now and memo.severity == "action"]


def memos_for(findings: list[Finding], month: str) -> list[FindingMemo]:
    return [
        FindingMemo(identity=f.identity, rule=f.rule, title=f.title, facts_hash=f.facts_hash, severity=f.severity,
                    first_seen=f.first_seen or month, last_seen=month)
        for f in findings
    ]
