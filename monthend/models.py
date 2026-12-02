"""The data shapes the engine passes between its stages.

Nothing in here knows about a particular clinic, month, bank or vendor. Every figure that
reaches a report keeps a ``SourceRef`` back to the file and page, ledger entry or bank line
it came from.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .currency import DEFAULT as DEFAULT_CURRENCY
from .dates import tidy
from .money import ZERO


# --------------------------------------------------------------------------- sources


class SourceRef(BaseModel):
    """Where a number came from."""

    kind: Literal["file", "ledger", "bank", "memory", "computed"]
    file: str | None = None      # path relative to the month's folder
    page: int | None = None
    locator: str | None = None   # ledger entry number, bank line, cell, ...

    def label(self) -> str:
        if self.kind == "ledger":
            if not self.locator:
                return "Ledger"
            # "Ledger entry JE-4136": a reader who does not keep the books may not know what JE means.
            return f"Ledger {self.locator}" if self.locator.lower().startswith("account") else f"Ledger entry {self.locator}"
        if self.kind == "bank":
            where = f", page {self.page}" if self.page else ""
            return f"Bank statement {self.file or ''}{where}: {self.locator or ''}".strip(": ").strip()
        if self.kind == "file":
            where = f", page {self.page}" if self.page else ""
            extra = f" ({self.locator})" if self.locator else ""
            return f"{self.file}{where}{extra}"
        if self.kind == "memory":
            return f"Carried from {self.locator}" if self.locator else "Carried forward"
        return self.locator or "Calculated"


# --------------------------------------------------------------------------- ledger


class LedgerLine(BaseModel):
    """One line of a journal entry in the ledger export."""

    row: int                     # row in the export, for pointing back at it
    date: dt.date
    entry: str                   # e.g. JE-4128
    source: str = ""             # the export's source code; informative only
    account: str
    account_name: str = ""
    payee: str = ""
    memo: str = ""
    debit: Decimal = ZERO
    credit: Decimal = ZERO

    @property
    def id(self) -> str:
        return f"{self.entry}/{self.row}"

    @property
    def amount(self) -> Decimal:
        """Signed: a debit is positive, a credit negative."""
        return self.debit - self.credit

    def ref(self) -> SourceRef:
        return SourceRef(kind="ledger", locator=self.entry)


class Ledger(BaseModel):
    """A month's ledger export for one clinic."""

    file: str
    system: str | None = None            # the accounting system named in the export
    entity: str = ""                     # legal entity
    clinic: str = ""                     # the clinic this export is for
    period_start: dt.date
    period_end: dt.date
    opening_balances: dict[str, Decimal] = Field(default_factory=dict)   # by account number
    account_names: dict[str, str] = Field(default_factory=dict)
    lines: list[LedgerLine] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    def by_entry(self) -> dict[str, list[LedgerLine]]:
        grouped: dict[str, list[LedgerLine]] = {}
        for line in self.lines:
            grouped.setdefault(line.entry, []).append(line)
        return grouped

    def on_account(self, account: str) -> list[LedgerLine]:
        return [line for line in self.lines if line.account == account]

    def closing_balance(self, account: str) -> Decimal:
        opening = self.opening_balances.get(account, ZERO)
        return opening + sum((line.amount for line in self.on_account(account)), ZERO)


# --------------------------------------------------------------------------- bank


class BankLine(BaseModel):
    """One line on a bank statement."""

    account: str                 # the bank's account number
    seq: int                     # position on the statement as we have it, from 1
    date: dt.date
    description: str
    withdrawal: Decimal = ZERO
    deposit: Decimal = ZERO
    balance: Decimal | None = None
    page: int | None = None      # page number printed on the statement
    carried_from: str | None = None   # month this line was carried in from, e.g. "2026-09"

    @property
    def id(self) -> str:
        prefix = f"{self.carried_from}:" if self.carried_from else ""
        return f"{prefix}{self.account}/{self.seq}"

    @property
    def amount(self) -> Decimal:
        """Signed from the account holder's side: a deposit is positive."""
        return self.deposit - self.withdrawal


class BalanceGap(BaseModel):
    """A place where the running balance does not follow from the line before."""

    before_seq: int | None       # last line before the gap (None: gap after the opening balance)
    after_seq: int | None        # first line after the gap (None: gap before the closing balance)
    net: Decimal                 # deposits less withdrawals that must sit in the gap
    from_date: dt.date | None = None
    to_date: dt.date | None = None
    missing_pages: list[int] = Field(default_factory=list)


class BankStatement(BaseModel):
    file: str
    reader: str                  # "text", "ocr:tesseract", "ai", ...
    bank: str | None = None
    holder: str | None = None
    account: str = ""            # account number as printed
    label: str = ""              # e.g. "Operating account"
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    opening: Decimal | None = None
    closing: Decimal | None = None
    stated_withdrawals: Decimal | None = None
    stated_deposits: Decimal | None = None
    stated_count: int | None = None
    pages_expected: int | None = None
    pages_seen: list[int] = Field(default_factory=list)
    lines: list[BankLine] = Field(default_factory=list)
    gaps: list[BalanceGap] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    @property
    def withdrawals(self) -> Decimal:
        return sum((line.withdrawal for line in self.lines), ZERO)

    @property
    def deposits(self) -> Decimal:
        return sum((line.deposit for line in self.lines), ZERO)

    @property
    def missing_pages(self) -> list[int]:
        if not self.pages_expected:
            return []
        return [p for p in range(1, self.pages_expected + 1) if p not in self.pages_seen]


# --------------------------------------------------------------------------- invoices


def short_id(sha: str) -> str:
    """A document's hash, shortened for an exception's identity. Each invoice in a file of several keeps its own:
    their hashes differ only after the file's ("<file hash>#p<page>")."""
    head, mark, page = sha.partition("#")
    return head[:16] + mark + page


class InvoiceLine(BaseModel):
    description: str = ""
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class TaxLine(BaseModel):
    label: str = ""                      # as printed: "HST 13%", "Ontario RST 8%"
    kind: Literal["HST", "GST", "PST", "RST", "QST", "other"] = "other"
    rate: Decimal | None = None          # percent
    amount: Decimal | None = None

    @property
    def recoverable(self) -> bool:
        """HST and GST come back as input tax credits. Retail sales tax (as on insurance) is a cost."""
        return self.kind in {"HST", "GST"}


DocKind = Literal["invoice", "credit_note", "expense_claim", "statement_of_account", "reminder", "quote", "receipt", "other"]


class InvoiceDoc(BaseModel):
    """A vendor document as read. Amounts are signed: a credit note is negative throughout."""

    file: str
    sha: str = ""
    reader: str = ""                     # "text", "ocr:tesseract", "ai", "ocr:tesseract+ai", ...
    kind: DocKind = "invoice"
    vendor: str = ""
    vendor_tax_number: str = ""
    number: str = ""
    date: dt.date | None = None
    due_date: dt.date | None = None
    bill_to: str = ""                    # the bill-to block as printed
    currency: str = DEFAULT_CURRENCY    # the code of the currency it is billed in (the Default currency when it names none)
    currency_note: str = ""              # why that currency is in doubt, when something on the page suggests another
    lines: list[InvoiceLine] = Field(default_factory=list)
    subtotal: Decimal | None = None
    taxes: list[TaxLine] = Field(default_factory=list)
    total: Decimal | None = None
    previous_balance: Decimal | None = None
    service_month: dt.date | None = None      # first day of the month the lines say they cover
    annotations: list[str] = Field(default_factory=list)   # handwriting, stamps, sticky notes
    computed: list[str] = Field(default_factory=list)      # fields worked out, not read
    problems: list[str] = Field(default_factory=list)      # failed self-checks, in plain words
    reading_note: str = ""               # how far to trust the reading: two readings agree, single reading, ...
    pages: int = 1
    missing_receipts: list[str] = Field(default_factory=list)   # an expense claim's items with no receipt

    @property
    def lines_total(self) -> Decimal | None:
        amounts = [line.amount for line in self.lines if line.amount is not None]
        return sum(amounts, ZERO) if amounts and len(amounts) == len(self.lines) else None

    @property
    def tax_total(self) -> Decimal:
        return sum((tax.amount for tax in self.taxes if tax.amount is not None), ZERO)

    @property
    def recoverable_tax(self) -> Decimal:
        return sum((tax.amount for tax in self.taxes if tax.amount is not None and tax.recoverable), ZERO)

    @property
    def other_tax(self) -> Decimal:
        return self.tax_total - self.recoverable_tax

    @property
    def spend(self) -> Decimal | None:
        """What the invoice costs the clinic: the total less tax that comes back. Ties to the ledger's expense posting."""
        if self.total is None:
            return None
        return self.total - self.recoverable_tax

    @property
    def short_id(self) -> str:
        """Its hash, shortened for an exception's identity (see ``short_id``)."""
        return short_id(self.sha)

    def ref(self, locator: str | None = None) -> SourceRef:
        # A file holding several invoices names the later ones 'file#p<page>': point at that page of the file.
        file, _, page = self.file.partition("#p")
        return SourceRef(kind="file", file=file, page=int(page) if page.isdigit() else 1, locator=locator or self.number or None)


# --------------------------------------------------------------------------- contracts


ORIGINAL_AGREEMENT = "Original agreement"


class ContractTerm(BaseModel):
    """A price in force from a date: the original agreement or a signed amendment to it."""

    amount: Decimal                      # per month, before tax
    effective: dt.date
    label: str = ORIGINAL_AGREEMENT      # or "Amendment No. 1"
    signed_on: dt.date | None = None
    page: int | None = None
    file: str | None = None              # set when the term came from a file of its own (an amendment sent separately)
    note: str = ""                       # for a term held back: what the reader said about its signing

    @property
    def price(self) -> tuple:
        """What makes two terms the same price change: the amount and the day it takes effect."""
        return (self.amount, self.effective)

    @property
    def is_original(self) -> bool:
        return self.label == ORIGINAL_AGREEMENT


class Contract(BaseModel):
    file: str
    sha: str = ""
    reader: str = ""
    vendor: str = ""
    customer: str = ""
    covers: str = ""                     # what the contract is for, in a line
    terms: list[ContractTerm] = Field(default_factory=list)
    # Price changes that are on paper but not shown to be signed by both parties: a draft, or an
    # amendment one side has signed. Never applied; raised every month until a signed copy arrives.
    unsigned: list[ContractTerm] = Field(default_factory=list)
    change_rule: str = ""                # how the price may change, as the contract puts it
    needs_written_amendment: bool = False
    included_items: list[str] = Field(default_factory=list)   # things included at no extra charge
    invoice_timing: str = ""
    initial_term_months: int | None = None
    renewal_months: int | None = None
    notice_days: int | None = None
    problems: list[str] = Field(default_factory=list)
    reading_note: str = ""

    def rate_for(self, when: dt.date) -> ContractTerm | None:
        """The term in force on a date: the latest one effective on or before it."""
        in_force = [term for term in self.terms if term.effective <= when]
        return max(in_force, key=lambda term: term.effective) if in_force else None

    def ref(self, term: ContractTerm | None = None) -> SourceRef:
        return SourceRef(kind="file", file=(term.file if term and term.file else self.file),
                         page=term.page if term else 1, locator=term.label if term else None)


# --------------------------------------------------------------------------- matching


MatchKind = Literal[
    "exact",          # same amount, payee and date window
    "amount_date",    # same amount and date window; names did not confirm
    "wide_window",    # same amount and payee, dates further apart
    "group",          # one line on one side equals several on the other
    "carry_in",       # settles an item carried in from an earlier month
    "gap_total",      # ledger entry inside a missing statement page, proven in total only
    "reversal",       # two items that undo each other, both bank lines or both ledger entries: nothing to book
]


class Match(BaseModel):
    kind: MatchKind
    bank_ids: list[str] = Field(default_factory=list)
    ledger_ids: list[str] = Field(default_factory=list)
    days_apart: int = 0
    note: str = ""


# --------------------------------------------------------------------------- where an exception stands

# Every exception is in one of three places, and each says what happens to it:
# - To look at: nothing done about it yet (new, or its figures changed after a decision).
# - Waiting: the controller has looked, and the fix is not in yet (an invoice to follow, the vendor
#   checking). It stays on the list and comes back next month with her explanation.
# - Accepted: it stands as it is, and no file will ever clear it. It moves down her list, and her
#   explanation prints with it. A price above contract stays at the top of the operating partner's
#   page all the same: only a paper signed by both parties clears a price rise.
# A file clears an exception by itself (the fix in monthend.fixes): no word is needed for that.
TO_LOOK_AT, WAITING, ACCEPTED = "To look at", "Waiting", "Accepted"
STATUSES = [TO_LOOK_AT, WAITING, ACCEPTED]
# How each is said to the controller, wherever she reads it (the page, the workbook, the report): the
# same words as the choice she made. The short words above are what is stored and typed.
STATUS_LABELS = {TO_LOOK_AT: "To look at", WAITING: "Waiting on someone", ACCEPTED: "Accepted as is"}
# The words earlier versions saved, read as today's. A saved decision is never rewritten.
EARLIER_WORDS = {"New": TO_LOOK_AT, "Changed": TO_LOOK_AT, "Review due": TO_LOOK_AT,
                 "Open": WAITING, "Disputed": WAITING, "Resolved": ACCEPTED}


def status_now(word: str) -> str:
    """A status as this version says it: "Open" (saved by an earlier version) is "Waiting"."""
    return EARLIER_WORDS.get(word, word)


def status_label(word: str) -> str:
    """A status as the controller reads it: "Waiting" is "Waiting on someone"."""
    return STATUS_LABELS.get(status_now(word), word)


class SuggestedEntry(BaseModel):
    """A journal entry the tool proposes. Dana books it herself; the tool never posts."""

    date: dt.date
    memo: str
    lines: list[tuple[str, Decimal, Decimal]]   # (account description, debit, credit)
    reason: str = ""


class Finding(BaseModel):
    """One exception or note for the controller.

    ``identity`` says what the finding is about (rule plus business facts, never a file name)
    and stays the same from month to month. ``facts_hash`` covers the amounts and terms the
    finding rested on: when it changes, an item Dana had already dealt with comes back as
    changed.
    """

    rule: str
    family: Literal["inputs", "bank", "invoices", "ledger", "payments", "contracts", "payroll", "review"]
    scope: Literal["standing", "document", "month"] = "document"
    identity: str
    facts: dict[str, str] = Field(default_factory=dict)
    severity: Literal["action", "info"] = "action"
    title: str
    detail: str = ""
    amount: Decimal | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    suggestion: str = ""
    entry: SuggestedEntry | None = None
    for_marcus: bool = False     # belongs on the operating partner's report
    # Filled in from the clinic's memory, after the rules have run:
    status: str = TO_LOOK_AT     # To look at, Waiting or Accepted (see STATUSES)
    note: str = ""               # the controller's explanation
    back_because: str = ""       # why an item she had dealt with is to look at again: "Accepted in September 2026; ..."
    first_seen: str = ""         # month this was first raised, e.g. "2026-09"
    carried_hash: str = ""       # for an item carried from an earlier month: the facts hash it had then

    @field_validator("title", "detail", "suggestion")
    @classmethod
    def _tidy_wording(cls, value: str) -> str:
        return tidy(value)

    @field_validator("status")
    @classmethod
    def _status_now(cls, value: str) -> str:
        return status_now(value)        # a month saved by an earlier version reads in today's words

    @property
    def facts_hash(self) -> str:
        if self.carried_hash:
            return self.carried_hash
        payload = json.dumps(self.facts, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]

    def source_text(self) -> str:
        return "; ".join(ref.label() for ref in self.sources)
