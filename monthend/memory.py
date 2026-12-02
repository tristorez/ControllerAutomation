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
import re
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from . import files
from .dates import key_label
from .models import (
    ACCEPTED,
    STATUSES,
    TO_LOOK_AT,
    BankLine,
    Contract,
    Finding,
    LedgerLine,
    status_now,
)
from .names import slug
from .profile import Profile
from .reconcile.payables import OpenCorrection, OpenItem
from .text import first_line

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
        # A line cut short (the computer stopped mid-write) has no line break after it: the new line must not join it.
        cut_short = False
        try:
            with open(path, "rb") as handle:
                if handle.seek(0, 2):
                    handle.seek(-1, 2)
                    cut_short = handle.read(1) != b"\n"
        except FileNotFoundError:
            pass
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(("\n" if cut_short else "") + line.rstrip("\n") + "\n")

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


_MONTH_FOLDER = re.compile(r"\d{4}-\d{2}")
_STEP_FAILED_BEFORE = re.compile(r"step_failed:[^:]+")        # as earlier versions filed it: no month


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
    # decision: Waiting or Accepted, with the controller's explanation, on an exception. (Earlier versions
    # saved Open, Disputed and Resolved: they read as today's words, see models.status_now.)
    # exclusion: a document left out of the month.
    # correction: an invoice's figures entered by the controller in place of the tool's reading.
    # contract_price: the price the controller believes a contract carries, from a date. It is shown beside the
    # price read and changes no figure.
    # Each but "decision" is taken back by the same kind ending in "_removed".
    kind: Literal["decision", "exclusion", "exclusion_removed", "correction", "correction_removed",
                  "contract_price", "contract_price_removed"] = "decision"
    identity: str                        # an exception's identity; a document's hash; a contract vendor's key
    status: str = ""
    note: str = ""
    facts_hash: str = ""
    title: str = ""                      # what it was about, so the log reads on its own
    by: str = ""
    at: dt.datetime
    month: str = ""                      # the month being worked on when this was recorded
    review_by: dt.date | None = None     # saved by earlier versions, no longer read
    figures: dict[str, str] = Field(default_factory=dict)   # a correction's or a contract price's figures, as text


# --------------------------------------------------------------------------- one clinic's memory


class ClinicMemory:
    def __init__(self, store: Store, clinic: str):
        self.store = store
        self.clinic = clinic
        self.base = slug(clinic) or "clinic"
        # Files of this memory that could not be read, in words. One damaged file must never stop the
        # tool: the month is made without it, and says so. It is never saved over (``unreadable``):
        # a file that cannot be read now (a sync client holding it, say) may read again next time,
        # and one that is damaged stays for whoever supports the tool, with a copy beside it.
        self.problems: list[str] = []
        self.unreadable: set[str] = set()         # keys of files there that could not be read or understood
        self.unread_base = ""                     # the earlier month a month should have been built on, unread

    def _key(self, *parts: str) -> str:
        return "/".join((self.base,) + parts)

    def _text(self, key: str, lenient: bool = False) -> str | None:
        """A file's text, or None when there is none or it cannot be read (said in ``problems``).

        A file whose bytes are not text (damaged) is kept as ``<name>.damaged`` like one that cannot
        be understood. ``lenient``: for the decisions log, which is only ever added to, a damaged
        character is read as a mark, so one bad line does not hide the others.
        """
        try:
            try:
                return self.store.read_text(key)
            except UnicodeDecodeError:
                data = self.store.read_bytes(key)
                if data is None:
                    return None
                if lenient:
                    return data.decode("utf-8", errors="replace")
                self.unreadable.add(key)
                self._keep_damaged(key, data)
                self._unreadable(key, ValueError("part of it is not text"), kept=True)
                return None
        except OSError as error:      # there, but not readable now: never the same as missing
            self.unreadable.add(key)
            self._unreadable(key, error, now=True)
            return None

    def _load(self, key: str, parse):
        """A file read and understood by ``parse``; None when it is missing or cannot be understood.

        A file that cannot be understood (damaged, or written by a version of the tool that saved
        it differently) is kept as ``<name>.damaged`` before anything can write over it.
        """
        text = self._text(key)
        if text is None:
            return None
        try:
            if not text.strip():
                raise ValueError("the file is empty")
            return parse(text)
        except (ValueError, TypeError) as error:
            self.unreadable.add(key)
            self._keep_damaged(key, text.encode("utf-8"))
            self._unreadable(key, error, kept=True)
            return None

    def _keep_damaged(self, key: str, data: bytes) -> None:
        """Keep a damaged file's bytes as ``<name>.damaged``, for whoever supports the tool, before anything can write
        over it. The copy is only looked at, never reported on: a copy that cannot be opened is not a new problem."""
        try:
            if self.store.read_bytes(key + ".damaged") != data:
                self.store.write_bytes(key + ".damaged", data)
        except OSError:
            pass

    def could_not_read(self, *parts: str) -> bool:
        """True when this file of the memory is there but could not be read this time: it must not be saved over."""
        return self._key(*parts) in self.unreadable

    def _unreadable(self, key: str, error: Exception, kept: bool = False, now: bool = False) -> None:
        first = first_line(error, 160) or type(error).__name__
        problem = (f"{key.split('/', 1)[-1]} could not be {'opened just now' if now else 'read'} ({first})."
                   + (f" A copy is kept as {key.rsplit('/', 1)[-1]}.damaged." if kept else ""))
        if problem not in self.problems:
            self.problems.append(problem)

    # ---- profile, contracts, template

    def load_profile(self) -> Profile | None:
        return self._load(self._key("profile.json"), Profile.model_validate_json)

    def save_profile(self, profile: Profile) -> None:
        self.store.write_text(self._key("profile.json"), profile.model_dump_json(indent=1))

    def load_contracts(self) -> list[Contract]:
        return self._load(self._key("contracts.json"),
                          lambda text: [Contract.model_validate(item) for item in json.loads(text)]) or []

    def save_contracts(self, contracts: list[Contract]) -> None:
        self.store.write_text(self._key("contracts.json"),
                              json.dumps([c.model_dump(mode="json") for c in contracts], indent=1))

    def save_output(self, month: str, name: str, path: Path) -> None:
        """Keep a month's finished output (``workbook.xlsx``, ``report.xlsx``) with the month, for download later."""
        self.store.write_bytes(self._key("months", month, name), Path(path).read_bytes())

    def output_status(self, month: str) -> dict[str, dict[str, str]]:
        """For each output: when the copy kept was made, and why the last attempt to remake it failed, if it did."""
        return self._load(self._key("months", month, "outputs.json"), json.loads) or {}

    def save_output_status(self, month: str, status: dict[str, dict[str, str]]) -> None:
        self.store.write_text(self._key("months", month, "outputs.json"), json.dumps(status, indent=1))

    def output(self, month: str, name: str) -> bytes | None:
        try:
            return self.store.read_bytes(self._key("months", month, name))
        except OSError:
            return None

    def template_path(self, before: str) -> Path | None:
        """The latest completed workbook from a month before ``before``. Never the month's own: a re-run must not build on itself."""
        if not isinstance(self.store, LocalStore):
            return None
        for month in sorted((name for name in self._month_folders() if name < before), reverse=True):
            path = self.store.local_path(self._key("months", month, "workbook.xlsx"))
            if path.exists():
                return path
        return None

    # ---- snapshots

    def months(self) -> list[str]:
        return [name for name in self._month_folders()
                if "snapshot.json" in self.store.list(self._key("months", name))]

    def _month_folders(self) -> list[str]:
        """The folders under ``months`` named as a month is ("2026-09"). A copy made beside one ("2026-09 copy", as
        Finder names a duplicate) is not a month: it would sort after the real one and be built on in its place."""
        return [name for name in self.store.list(self._key("months")) if _MONTH_FOLDER.fullmatch(name)]

    def snapshot(self, month: str) -> Snapshot | None:
        return self._load(self._key("months", month, "snapshot.json"), Snapshot.model_validate_json)

    def previous_snapshot(self, month: str) -> Snapshot | None:
        """The latest snapshot from before ``month``: what this month starts from."""
        earlier = [name for name in self.months() if name < month]
        if not earlier:
            return None
        latest = max(earlier)
        found = self.snapshot(latest)
        if found is None:
            self.unread_base = latest           # never an older month in its place: that would carry the wrong items
        return found

    def save_month(self, snapshot: Snapshot, result_json: str) -> None:
        self.store.write_text(self._key("months", snapshot.month, "snapshot.json"), snapshot.model_dump_json(indent=1))
        self.store.write_text(self._key("months", snapshot.month, "result.json"), result_json)

    def result_json(self, month: str) -> str | None:
        return self._text(self._key("months", month, "result.json"))

    def stale_months(self) -> list[str]:
        """Months built on an earlier month that has since been re-run with a different result, or built before the
        latest month before them was processed (October run first, September after it)."""
        stale = []
        months = self.months()
        for month in months:
            snapshot = self.snapshot(month)
            if snapshot is None:
                continue
            latest = max((earlier for earlier in months if earlier < month), default=None)
            if latest is not None and (not snapshot.based_on or snapshot.based_on < latest):
                stale.append(month)
                continue
            if not snapshot.based_on:
                continue
            base = self.snapshot(snapshot.based_on)
            if base is None or base.fingerprint() != snapshot.based_on_hash:
                stale.append(month)
        return stale

    # ---- decisions

    def record(self, decision: Decision) -> None:
        self.store.append_line(self._key("decisions.jsonl"), decision.model_dump_json())

    def log(self) -> list[Decision]:
        # Read leniently: a character damaged in one line must not hide the rest of the log.
        text = self._text(self._key("decisions.jsonl"), lenient=True) or ""
        entries = []
        for line in text.splitlines():
            if line.strip():
                try:
                    entries.append(Decision.model_validate_json(line))
                except ValueError:
                    continue      # a damaged line must not hide the rest of the log
        return entries

    def decisions(self) -> dict[str, Decision]:
        """The latest decision for each exception.

        Earlier versions filed a step that failed under the step alone ("step_failed:checking-payroll"); it is now
        that step in that month. A decision saved then is about the month it was recorded in, so it is read as that
        month's too (and still under the old form, for the exceptions earlier months' snapshots hold). The log itself
        is never rewritten.
        """
        latest: dict[str, Decision] = {}
        for entry in self.log():
            if entry.kind == "decision":
                latest[entry.identity] = entry
                if entry.month and _STEP_FAILED_BEFORE.fullmatch(entry.identity):
                    latest[f"{entry.identity}:{entry.month}"] = entry
        return latest

    def _standing(self, kind: str) -> dict[str, Decision]:
        """The latest of one kind of decision for each thing it is about, less those since taken back."""
        current: dict[str, Decision] = {}
        for entry in self.log():
            if entry.kind == kind:
                current[entry.identity] = entry
            elif entry.kind == f"{kind}_removed":
                current.pop(entry.identity, None)
        return current

    def exclusions(self) -> dict[str, Decision]:
        """Documents Dana has excluded, by document hash, with her reason."""
        return self._standing("exclusion")

    def corrections(self) -> dict[str, Decision]:
        """Invoices whose figures Dana has entered in place of the tool's reading, by document hash."""
        return self._standing("correction")

    def contract_prices(self) -> dict[str, Decision]:
        """Contract prices Dana has recorded beside the price read, by vendor key. They change no figure."""
        return self._standing("contract_price")


def clinics_in(store: Store) -> list[str]:
    """Every clinic that has memory in this store (their folder names)."""
    def has_profile(name: str) -> bool:
        try:
            return bool(store.read_text(f"{name}/profile.json"))
        except (OSError, ValueError):
            return True       # there, but not readable now (or damaged): still a clinic the tool knows
    return [name for name in store.list("") if has_profile(name)]


# --------------------------------------------------------------------------- applying decisions to this month's findings


def apply_decisions(findings: list[Finding], decisions: dict[str, Decision], previous: Snapshot | None,
                    month: str) -> list[FindingMemo]:
    """Set each finding's status, explanation and first-seen month. Returns the items that have gone away since last month.

    An item nobody has dealt with is To look at, however many months it has been on the list: being
    seen before is not being dealt with. A decision holds while the figures it was made on hold; when
    they change, the item is to look at again, with her explanation kept and the reason it is back.
    """
    before = {memo.identity: memo for memo in (previous.findings if previous else [])}
    for finding in findings:
        memo = before.get(finding.identity)
        finding.first_seen = memo.first_seen if memo else month
        decision = decisions.get(finding.identity)
        status = status_now(decision.status) if decision is not None else ""
        if status not in STATUSES or status == TO_LOOK_AT:
            finding.status = TO_LOOK_AT
            continue
        finding.note = decision.note
        if decision.facts_hash and decision.facts_hash != finding.facts_hash:
            finding.status = TO_LOOK_AT
            when = _month_words(decision.month)
            finding.back_because = (f"{'Accepted as is' if status == ACCEPTED else 'Marked waiting on someone'}{when}; "
                                    "its figures have changed since.")
        else:
            finding.status = status
    now = {finding.identity for finding in findings}
    return [memo for identity, memo in before.items() if identity not in now and memo.severity == "action"]


def _month_words(month: str) -> str:
    """" in September 2026" for "2026-09"; nothing when the month is not known."""
    try:
        return f" in {key_label(month)}"
    except (TypeError, ValueError):
        return ""


def memos_for(findings: list[Finding], month: str) -> list[FindingMemo]:
    return [
        FindingMemo(identity=f.identity, rule=f.rule, title=f.title, facts_hash=f.facts_hash, severity=f.severity,
                    first_seen=f.first_seen or month, last_seen=month)
        for f in findings
    ]
