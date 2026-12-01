"""Invoices, the ledger's payables entries and payments: does everything owed and paid agree?

Three things are tied together here:

* each invoice document to the ledger entry that booked it (by invoice number in the memo,
  falling back to vendor, amount and date);
* each payment entry to the invoices it pays, and through the bank reconciliation to the
  bank line it cleared on;
* last month's unpaid list to this month's: opening list plus invoices less payments is the
  closing list. That roll-forward is a proof in its own right.

Amounts always come from the document when there is one. The ledger may correct an
identifier (a misread invoice number), never an amount.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from ..models import Finding, InvoiceDoc, InvoiceLine, Ledger, LedgerLine, SourceRef, SuggestedEntry
from ..money import ZERO, fmt
from ..names import payee_score, same_vendor, vendor_key
from ..profile import Profile, account_label
from .bank import AccountRec, Cleared

# AAH-04963, LH-02516, and credit notes with a second letter group such as FLS-CN-0012.
_NUMBER_IN_MEMO = re.compile(r"\b([A-Z]{1,6}(?:-[A-Z]{1,6})*-?\d{2,}[A-Z0-9\-]*)\b")
_ADJUSTMENT_WORDS = re.compile(r"credit note|credit memo|correct|revers|adjust|void|write.?off", re.IGNORECASE)


def norm_number(number: str | None) -> str:
    """Invoice numbers compare without case, spaces or punctuation: 'ds-08729' is 'DS08729'."""
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


def numbers_in(memo: str) -> list[str]:
    """Invoice numbers named in a ledger memo: 'EFT, invoices AAH-04963 and AAH-04965'."""
    found = []
    for token in _NUMBER_IN_MEMO.findall((memo or "").upper()):
        if token not in found:
            found.append(token)
    return found


# --------------------------------------------------------------------------- shapes


class ExpenseLeg(BaseModel):
    account: str
    name: str = ""
    amount: Decimal                      # signed: a debit (cost) is positive

    @property
    def label(self) -> str:
        return f"{self.account} {self.name}".strip()


class Posting(BaseModel):
    """A ledger entry that books an invoice (or reduces one) through accounts payable."""

    entry: str
    date: dt.date
    payee: str = ""
    memo: str = ""
    numbers: list[str] = Field(default_factory=list)
    total: Decimal                       # increase in payables; negative for a credit note or a correction
    tax: Decimal = ZERO                  # recoverable tax debited
    expense: list[ExpenseLeg] = Field(default_factory=list)

    @property
    def spend(self) -> Decimal:
        return sum((leg.amount for leg in self.expense), ZERO)

    def ref(self) -> SourceRef:
        return SourceRef(kind="ledger", locator=self.entry)


class Allocation(BaseModel):
    payment_entry: str
    amount: Decimal
    ledger_date: dt.date
    bank_date: dt.date | None = None
    how: Literal["bank", "total_only", "not_cleared", "not_from_bank"] = "not_cleared"
    paid_from: str = ""
    with_others: list[str] = Field(default_factory=list)   # other invoices paid by the same payment


class Payment(BaseModel):
    entry: str
    date: dt.date
    payee: str = ""
    memo: str = ""
    numbers: list[str] = Field(default_factory=list)
    amount: Decimal
    paid_from: str = ""
    from_bank: bool = True
    cleared: Cleared | None = None
    unallocated: Decimal = ZERO

    def ref(self) -> SourceRef:
        return SourceRef(kind="ledger", locator=self.entry)


class OpenItem(BaseModel):
    """An unpaid invoice carried from one month to the next."""

    vendor: str
    number: str
    invoice_date: dt.date | None = None
    total: Decimal                       # amount still owed
    due: dt.date | None = None
    origin: str = ""                     # month it was invoiced in, or "workbook"
    notes: str = ""


class OpenCorrection(BaseModel):
    """A difference between the ledger's payables and the documents that still needs an entry."""

    key: str
    description: str
    amount: Decimal                      # ledger payables are overstated by this much (negative: understated)
    since: str = ""


class InvoiceRecord(BaseModel):
    """One row of the invoice log: a vendor invoice with everything known about it."""

    key: str
    vendor: str
    number: str = ""
    date: dt.date | None = None
    due: dt.date | None = None
    kind: str = "invoice"
    doc_file: str | None = None
    reader: str = ""
    posting_entry: str | None = None
    posting_date: dt.date | None = None
    gl_accounts: list[str] = Field(default_factory=list)
    subtotal: Decimal | None = None      # before all tax
    hst: Decimal = ZERO                  # recoverable tax
    other_tax: Decimal = ZERO            # tax that is a cost (retail sales tax)
    total: Decimal | None = None
    spend: Decimal | None = None         # total less recoverable tax
    amounts_from: Literal["document", "ledger"] = "document"
    counts_this_month: bool = True
    set_aside: str = ""                  # why it is not counted, if it is not
    service_month: dt.date | None = None
    lines: list[InvoiceLine] = Field(default_factory=list)
    payments: list[Allocation] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    # Filled in by the contract check.
    is_contract: bool = False
    contract_amount: Decimal | None = None
    contract_variance: Decimal | None = None

    @property
    def paid(self) -> Decimal:
        return sum((a.amount for a in self.payments), ZERO)

    @property
    def outstanding(self) -> Decimal:
        return (self.total or ZERO) - self.paid

    def sources(self) -> list[SourceRef]:
        refs = []
        if self.doc_file:
            refs.append(SourceRef(kind="file", file=self.doc_file, page=1))
        if self.posting_entry:
            refs.append(SourceRef(kind="ledger", locator=self.posting_entry))
        return refs


class Payables(BaseModel):
    records: list[InvoiceRecord] = Field(default_factory=list)
    set_aside: list[InvoiceRecord] = Field(default_factory=list)      # documents not counted this month
    postings: list[Posting] = Field(default_factory=list)
    adjustments: list[Posting] = Field(default_factory=list)          # corrections and credits booked without a document
    payments: list[Payment] = Field(default_factory=list)
    opening: list[OpenItem] = Field(default_factory=list)
    opening_paid: dict[str, list[Allocation]] = Field(default_factory=dict)   # opening item number -> payments
    closing: list[OpenItem] = Field(default_factory=list)
    corrections: list[OpenCorrection] = Field(default_factory=list)
    opening_total: Decimal = ZERO        # last month's unpaid invoices, per documents
    opening_corrections: Decimal = ZERO  # ledger differences still open at the start of the month
    booked_total: Decimal = ZERO         # payables credited this month, per ledger
    paid_total: Decimal = ZERO           # payables debited by payments this month, per ledger
    ledger_closing: Decimal = ZERO       # opening + booked - paid
    documents_closing: Decimal = ZERO    # sum of the unpaid list
    unexplained: Decimal = ZERO
    awaited_arrived: list[str] = Field(default_factory=list)      # ledger entries whose invoice has now turned up
    findings: list[Finding] = Field(default_factory=list)


# --------------------------------------------------------------------------- reading the ledger's payables


def read_payables_entries(ledger: Ledger, profile: Profile) -> tuple[list[Posting], list[Posting], list[Payment], dict[str, list[LedgerLine]]]:
    """Sort every entry that touches accounts payable into invoices booked, adjustments, and payments."""
    payables = profile.payables_account
    postings: list[Posting] = []
    adjustments: list[Posting] = []
    payments: list[Payment] = []
    bank_legs_of: dict[str, list[LedgerLine]] = {}
    if payables is None:
        return postings, adjustments, payments, bank_legs_of

    for entry, lines in ledger.by_entry().items():
        on_payables = [line for line in lines if line.account == payables]
        if not on_payables:
            continue
        net_credit = sum((line.credit - line.debit for line in on_payables), ZERO)
        others = [line for line in lines if line.account != payables]
        bank_legs = [line for line in others if line.account in profile.bank_accounts]
        tax_legs = [line for line in others if line.account in profile.tax_accounts]
        rest = [line for line in others if line not in bank_legs and line not in tax_legs]
        first = on_payables[0]
        memo = first.memo or (others[0].memo if others else "")
        payee = first.payee or (others[0].payee if others else "")

        def as_posting() -> Posting:
            return Posting(
                entry=entry, date=first.date, payee=payee, memo=memo, numbers=numbers_in(memo), total=net_credit,
                tax=sum((line.amount for line in tax_legs), ZERO),
                expense=[ExpenseLeg(account=line.account, name=line.account_name, amount=line.amount) for line in rest],
            )

        if net_credit > 0 and not bank_legs:
            postings.append(as_posting())
        elif net_credit < 0 and bank_legs:
            payments.append(Payment(
                entry=entry, date=first.date, payee=payee, memo=memo, numbers=numbers_in(memo), amount=-net_credit,
                paid_from=account_label(ledger, bank_legs[0].account), from_bank=True,
            ))
            bank_legs_of[entry] = bank_legs
        elif net_credit < 0 and (tax_legs or _ADJUSTMENT_WORDS.search(memo)):
            adjustments.append(as_posting())
        elif net_credit < 0:
            # Payables reduced against another account: paid by head office, a credit card, and so on.
            other = rest[0] if rest else None
            payments.append(Payment(
                entry=entry, date=first.date, payee=payee, memo=memo, numbers=numbers_in(memo), amount=-net_credit,
                paid_from=account_label(ledger, other.account) if other else "", from_bank=False,
            ))
        elif net_credit > 0:
            postings.append(as_posting())   # unusual: payables credited alongside a bank line
    return postings, adjustments, payments, bank_legs_of


# --------------------------------------------------------------------------- the main step


def build_payables(
    ledger: Ledger,
    profile: Profile,
    docs: list[InvoiceDoc],
    recs: list[AccountRec],
    opening: list[OpenItem],
    known_numbers: dict[str, str] | None = None,
    carried_corrections: list[OpenCorrection] | None = None,
    excluded: dict[str, str] | None = None,
    awaiting: list[tuple[str, str, Decimal, str]] | None = None,
    not_ours: dict[str, str] | None = None,
) -> Payables:
    """Tie invoices, ledger and payments together for the month.

    ``known_numbers`` maps invoice keys already logged in earlier months to the month they
    were logged in, so a late copy of an old invoice is not counted twice. ``excluded`` maps a
    document's hash to the controller's reason for leaving it out. ``awaiting`` lists ledger
    entries from earlier months still waiting for an invoice, as (vendor, entry, total, month).
    """
    excluded = excluded or {}
    awaiting = awaiting or []
    not_ours = not_ours or {}     # file -> why it is not this clinic's (set aside unless the ledger booked it here)
    known_numbers = known_numbers or {}
    carried_corrections = [c.model_copy() for c in (carried_corrections or [])]
    result = Payables(opening=list(opening), opening_total=sum((item.total for item in opening), ZERO),
                      opening_corrections=sum((c.amount for c in carried_corrections), ZERO))
    postings, adjustments, payments, bank_legs_of = read_payables_entries(ledger, profile)
    result.postings, result.adjustments, result.payments = postings, adjustments, payments

    cleared: dict[str, Cleared] = {}
    for rec in recs:
        cleared.update(rec.cleared)
    for payment in payments:
        for leg in bank_legs_of.get(payment.entry, []):
            if leg.id in cleared:
                payment.cleared = cleared[leg.id]

    invoices = [doc for doc in docs if doc.kind in {"invoice", "credit_note"}]
    links = _link_documents(invoices, postings, adjustments)

    # ---- one record per document, and one per ledger posting that has no document
    used_postings: set[str] = set()
    for doc in invoices:
        posting = links.get(doc.file)
        if posting:
            used_postings.add(posting.entry)
        record = _record_from(doc, posting, ledger, profile)
        why_not = _why_set_aside(doc, posting, ledger, known_numbers, record.key)
        if doc.sha and doc.sha in excluded:
            why_not = f"Excluded by the controller: {excluded[doc.sha]}"
            if posting:
                result.findings.append(_excluded_but_booked(doc, posting, record, ledger, profile, result))
        elif why_not:
            why_not = _awaited(doc, record, why_not, awaiting, result)
        elif posting is None and doc.file in not_ours:
            why_not = not_ours[doc.file]
        if why_not:
            record.counts_this_month, record.set_aside = False, why_not
            result.set_aside.append(record)
        else:
            result.records.append(record)
        if posting and not why_not:
            result.findings.extend(_compare_with_ledger(doc, posting, record, ledger, profile, result))
        elif not posting and not why_not:
            result.findings.append(_not_in_ledger(doc, record, ledger, profile))

    for posting in postings:
        if posting.entry in used_postings:
            continue
        record = _record_from_ledger(posting, ledger)
        result.records.append(record)
        result.findings.append(Finding(
            rule="no_invoice_on_file", family="ledger", scope="document",
            identity=f"no_invoice_on_file:{vendor_key(posting.payee)}:{posting.entry}",
            facts={"total": str(posting.total)}, amount=posting.total,
            title=f"{posting.payee}: {fmt(posting.total)} is in the ledger ({posting.entry}) with no invoice on file",
            detail=f"Ledger memo: \"{posting.memo}\". The amounts in the invoice log come from the ledger entry, not a document.",
            suggestion="Get the invoice from the vendor and add it to the month's folder. It will be matched automatically.",
            sources=[posting.ref()],
        ))

    for adjustment in adjustments:
        if adjustment.entry in used_postings:
            continue
        _apply_adjustment(adjustment, result, carried_corrections)

    result.records.sort(key=lambda r: (r.date or dt.date.max, r.vendor, r.number))
    _duplicate_postings(postings, result)
    _allocate_payments(result, payments, opening)
    _roll_forward(result, ledger, carried_corrections)
    return result


# --------------------------------------------------------------------------- linking documents to postings


def _link_documents(docs: list[InvoiceDoc], postings: list[Posting], adjustments: list[Posting]) -> dict[str, Posting]:
    links: dict[str, Posting] = {}
    taken: set[str] = set()
    candidates = postings + adjustments
    by_number: dict[str, list[Posting]] = {}
    for posting in candidates:
        for number in posting.numbers:
            by_number.setdefault(norm_number(number), []).append(posting)

    # 1. By invoice number.
    for doc in docs:
        for posting in by_number.get(norm_number(doc.number), []):
            if posting.entry in taken:
                continue
            links[doc.file] = posting
            taken.add(posting.entry)
            break

    # 2. By vendor, amount and date, for documents whose number is not in any memo.
    for doc in docs:
        if doc.file in links or doc.total is None or doc.date is None:
            continue
        options = [
            posting for posting in candidates
            if posting.entry not in taken and posting.total == doc.total
            and abs((posting.date - doc.date).days) <= 5
            and (same_vendor(doc.vendor, posting.payee) or payee_score(doc.vendor, posting.payee) >= 0.5)
        ]
        if len(options) == 1:
            links[doc.file] = options[0]
            taken.add(options[0].entry)
    return links


def _record_from(doc: InvoiceDoc, posting: Posting | None, ledger: Ledger, profile: Profile) -> InvoiceRecord:
    vendor = posting.payee if posting and posting.payee else doc.vendor
    record = InvoiceRecord(
        key=f"{vendor_key(vendor)}:{norm_number(doc.number)}",
        vendor=vendor, number=doc.number, date=doc.date, due=doc.due_date, kind=doc.kind,
        doc_file=doc.file, reader=doc.reader,
        posting_entry=posting.entry if posting else None, posting_date=posting.date if posting else None,
        subtotal=doc.subtotal, hst=doc.recoverable_tax, other_tax=doc.other_tax, total=doc.total, spend=doc.spend,
        service_month=doc.service_month, lines=doc.lines,
    )
    if posting:
        record.gl_accounts = [leg.label for leg in posting.expense]
        if posting.payee and doc.vendor and not same_vendor(doc.vendor, posting.payee) and payee_score(doc.vendor, posting.payee) < 0.5:
            record.notes.append(f"The document's vendor name reads '{doc.vendor}'; the ledger has '{posting.payee}'.")
        if doc.problems and doc.total != posting.total:
            # The document could not be read reliably and does not agree with the ledger: rather than
            # drop it from the month, show the ledger's figures and say so.
            record.amounts_from = "ledger"
            record.subtotal, record.hst, record.other_tax = posting.total - posting.tax, posting.tax, ZERO
            record.total, record.spend = posting.total, posting.spend
            record.notes.append(
                f"The document could not be read reliably, so these amounts are from ledger entry {posting.entry}."
            )
    else:
        known = profile.vendor(vendor)
        if known and known.usual_account():
            record.gl_accounts = [known.usual_account()]
    if doc.computed:
        record.notes.append("Not readable on the document and worked out from it: " + "; ".join(doc.computed) + ".")
    record.notes.extend(doc.annotations)
    if doc.other_tax:
        labels = ", ".join(tax.label for tax in doc.taxes if not tax.recoverable)
        record.notes.append(f"{labels} of {fmt(doc.other_tax)} is not recoverable, so it is part of the cost.")
    return record


def _record_from_ledger(posting: Posting, ledger: Ledger) -> InvoiceRecord:
    number = posting.numbers[0] if posting.numbers else ""
    return InvoiceRecord(
        key=f"{vendor_key(posting.payee)}:{norm_number(number) or posting.entry}",
        vendor=posting.payee, number=number, date=posting.date, posting_entry=posting.entry, posting_date=posting.date,
        gl_accounts=[leg.label for leg in posting.expense],
        subtotal=posting.total - posting.tax, hst=posting.tax, total=posting.total, spend=posting.spend,
        amounts_from="ledger",
        notes=[f"No invoice on file. Amounts are from ledger entry {posting.entry}: \"{posting.memo}\"."],
    )


def _why_set_aside(doc: InvoiceDoc, posting: Posting | None, ledger: Ledger, known_numbers: dict[str, str], key: str) -> str:
    """Reasons a document is not counted in this month's spend. Empty when it is counted."""
    if posting is not None:
        return ""   # the ledger booked it this month, so it is this month's
    if key in known_numbers:
        return f"Already recorded in {known_numbers[key]}; this is a late copy."
    if doc.date is None:
        return ""
    if doc.date < ledger.period_start:
        return f"Dated {doc.date:%b %d, %Y}, before this month, and not in this month's ledger."
    if doc.date > ledger.period_end:
        return f"Dated {doc.date:%b %d, %Y}, after this month."
    return ""


def _excluded_but_booked(doc: InvoiceDoc, posting: Posting, record: InvoiceRecord, ledger: Ledger,
                         profile: Profile, result: Payables) -> Finding:
    """The controller excluded a document that is in the ledger: the entry should come out too."""
    payables_name = account_label(ledger, profile.payables_account or "")
    tax_name = account_label(ledger, profile.tax_accounts[0]) if profile.tax_accounts else "Recoverable tax"
    lines = [(payables_name, posting.total, ZERO)] + [(leg.label, ZERO, leg.amount) for leg in posting.expense]
    if posting.tax:
        lines.append((tax_name, ZERO, posting.tax))
    result.corrections.append(OpenCorrection(
        key=f"excluded:{record.key}", amount=posting.total,
        description=f"{record.vendor} {doc.number}: excluded by the controller, but ledger entry {posting.entry} still books it",
    ))
    return Finding(
        rule="excluded_but_in_ledger", family="ledger", scope="document",
        identity=f"excluded_but_in_ledger:{record.key}",
        facts={"total": str(posting.total)}, amount=posting.total,
        title=f"{record.vendor} {doc.number} was excluded, but it is still in the ledger ({posting.entry}, {fmt(posting.total)})",
        detail="It is left out of this month's spend. The ledger entry needs reversing so the books agree.",
        suggestion="Book the reversing entry.",
        entry=SuggestedEntry(date=ledger.period_end, memo=f"Reverse {doc.number}: excluded", lines=lines,
                             reason="Document excluded by the controller."),
        sources=[doc.ref(), posting.ref()],
    )


def _awaited(doc: InvoiceDoc, record: InvoiceRecord, why_not: str, awaiting: list[tuple[str, str, Decimal, str]],
             result: Payables) -> str:
    """Is this late document the invoice an earlier ledger entry was waiting for? If so, say that instead."""
    for vendor, entry, total, month in awaiting:
        if not (same_vendor(vendor, doc.vendor) or payee_score(doc.vendor, vendor) >= 0.6):
            continue
        result.awaited_arrived.append(entry)
        if doc.total == total:
            result.findings.append(Finding(
                rule="awaited_invoice_arrived", family="ledger", scope="document", severity="info",
                identity=f"awaited_invoice_arrived:{vendor_key(vendor)}:{entry}",
                title=f"{vendor}: the invoice for ledger entry {entry} ({month}) has arrived and agrees ({fmt(total)})",
                detail=f"{doc.file} matches what was booked and paid. It was already counted in {month}.",
                sources=[doc.ref(), SourceRef(kind="ledger", locator=f"{entry} ({month})")],
            ))
            return f"This is the invoice for ledger entry {entry}, booked in {month}. Already counted then."
        result.findings.append(Finding(
            rule="awaited_invoice_differs", family="ledger", scope="document",
            identity=f"awaited_invoice_differs:{vendor_key(vendor)}:{entry}",
            facts={"booked": str(total), "invoice": str(doc.total)},
            amount=abs((doc.total or ZERO) - total),
            title=(f"{vendor}: the invoice that has now arrived totals {fmt(doc.total)}, but {fmt(total)} was booked "
                   f"and paid in {month} ({entry})"),
            detail=f"A difference of {fmt(abs((doc.total or ZERO) - total))}. The spend counted in {month} came from the ledger entry.",
            suggestion="Ask the vendor for a refund or a further invoice, and correct the ledger for the difference.",
            sources=[doc.ref(), SourceRef(kind="ledger", locator=f"{entry} ({month})")],
        ))
        return f"This is the invoice for ledger entry {entry}, booked in {month}; its total differs from what was booked."
    return why_not


def _compare_with_ledger(doc: InvoiceDoc, posting: Posting, record: InvoiceRecord, ledger: Ledger,
                         profile: Profile, result: Payables) -> list[Finding]:
    findings: list[Finding] = []
    if doc.total is None or record.amounts_from == "ledger":
        return findings
    over = posting.total - doc.total
    if over != ZERO:
        spend_over = posting.spend - (doc.spend or ZERO)
        tax_over = posting.tax - doc.recoverable_tax
        payables_name = account_label(ledger, profile.payables_account or "")
        expense_name = posting.expense[0].label if posting.expense else "Expense"
        tax_name = account_label(ledger, profile.tax_accounts[0]) if profile.tax_accounts else "Recoverable tax"
        if over > 0:
            lines = [(payables_name, over, ZERO), (expense_name, ZERO, spend_over), (tax_name, ZERO, tax_over)]
        else:
            lines = [(expense_name, -spend_over, ZERO), (tax_name, -tax_over, ZERO), (payables_name, ZERO, -over)]
        lines = [line for line in lines if line[1] or line[2]]
        result.corrections.append(OpenCorrection(
            key=f"keying:{record.key}", amount=over,
            description=f"{record.vendor} {doc.number}: ledger entry {posting.entry} is {fmt(posting.total)}, the invoice is {fmt(doc.total)}",
        ))
        record.notes.append(f"Ledger entry {posting.entry} books {fmt(posting.total)}; the invoice totals {fmt(doc.total)}.")
        findings.append(Finding(
            rule="ledger_amount_differs", family="ledger", scope="document",
            identity=f"ledger_amount_differs:{record.key}",
            facts={"ledger": str(posting.total), "document": str(doc.total)},
            amount=abs(over),
            title=(f"{record.vendor} {doc.number}: entered in the ledger as {fmt(posting.total)} but the invoice totals "
                   f"{fmt(doc.total)} ({fmt(abs(over))} {'too high' if over > 0 else 'too low'})"),
            detail=(f"Ledger entry {posting.entry}: expense {fmt(posting.spend)}, recoverable tax {fmt(posting.tax)}. "
                    f"Invoice: before tax {fmt(doc.subtotal)}, tax {fmt(doc.tax_total)}, total {fmt(doc.total)}."
                    + (" The invoice total is not readable on the document and was worked out from its line items."
                       if any("total" in c for c in doc.computed) else "")),
            suggestion="Book the correcting entry, so payables and the expense agree with the invoice.",
            entry=SuggestedEntry(date=ledger.period_end, memo=f"Correct {doc.number} to the invoice amount", lines=lines,
                                 reason="Ledger and invoice differ."),
            sources=[doc.ref(), posting.ref()],
        ))
    if doc.date and abs((posting.date - doc.date).days) > 10:
        record.notes.append(f"Invoice dated {doc.date:%b %d}; entered in the ledger on {posting.date:%b %d}.")
    return findings


def _not_in_ledger(doc: InvoiceDoc, record: InvoiceRecord, ledger: Ledger, profile: Profile) -> Finding:
    expense = record.gl_accounts[0] if record.gl_accounts else "Expense (account to choose)"
    lines = [(expense, doc.spend or ZERO, ZERO)]
    if doc.recoverable_tax:
        lines.append((account_label(ledger, profile.tax_accounts[0]) if profile.tax_accounts else "Recoverable tax",
                      doc.recoverable_tax, ZERO))
    lines.append((account_label(ledger, profile.payables_account or "") or "Accounts payable", ZERO, doc.total or ZERO))
    record.notes.append("Not in the ledger yet.")
    return Finding(
        rule="invoice_not_in_ledger", family="ledger", scope="document",
        identity=f"invoice_not_in_ledger:{record.key}",
        facts={"total": str(doc.total)}, amount=abs(doc.total) if doc.total is not None else None,
        title=f"{record.vendor} {doc.number}: this {'credit note' if doc.kind == 'credit_note' else 'invoice'} for {fmt(doc.total)} is not in the ledger",
        detail=f"Dated {doc.date:%b %d, %Y}." if doc.date else "",
        suggestion="Enter it, or exclude it with a reason if it should not be here.",
        entry=SuggestedEntry(date=doc.date or ledger.period_end, memo=f"Invoice {doc.number}", lines=lines,
                             reason="Invoice on file, not in the ledger."),
        sources=[doc.ref()],
    )


def _apply_adjustment(adjustment: Posting, result: Payables, carried: list[OpenCorrection]) -> None:
    """A payables reduction with no document: a correction of an earlier entry, or an unsupported credit."""
    targets = {norm_number(n) for n in adjustment.numbers}
    for correction in list(carried) + result.corrections:
        number = correction.key.rsplit(":", 1)[-1]
        if number in targets and correction.amount == -adjustment.total:
            correction.amount = ZERO
            result.findings.append(Finding(
                rule="correction_booked", family="ledger", scope="document", severity="info",
                identity=f"correction_booked:{correction.key}",
                title=f"The correction for {correction.description.split(':')[0]} has been booked ({adjustment.entry})",
                detail=f"Entry {adjustment.entry}, {fmt(-adjustment.total)}: \"{adjustment.memo}\". It belongs to an earlier month and is not this month's spend.",
                sources=[adjustment.ref()],
            ))
            return
    result.findings.append(Finding(
        rule="payables_reduced_without_document", family="ledger", scope="document",
        identity=f"payables_reduced_without_document:{adjustment.entry}",
        facts={"total": str(adjustment.total)}, amount=abs(adjustment.total),
        title=f"{adjustment.payee}: payables were reduced by {fmt(-adjustment.total)} ({adjustment.entry}) with no credit note on file",
        detail=f"Ledger memo: \"{adjustment.memo}\".",
        suggestion="Add the vendor's credit note to the folder, or note what this entry corrects.",
        sources=[adjustment.ref()],
    ))


def _duplicate_postings(postings: list[Posting], result: Payables) -> None:
    seen: dict[tuple[str, str], Posting] = {}
    for posting in postings:
        for number in posting.numbers:
            key = (vendor_key(posting.payee), norm_number(number))
            if key in seen and seen[key].entry != posting.entry:
                first = seen[key]
                result.findings.append(Finding(
                    rule="entered_twice", family="ledger", scope="document",
                    identity=f"entered_twice:{key[0]}:{key[1]}",
                    facts={"entries": f"{first.entry},{posting.entry}"}, amount=posting.total,
                    title=f"{posting.payee} {number}: entered in the ledger twice ({first.entry} and {posting.entry})",
                    detail=f"{fmt(first.total)} and {fmt(posting.total)}.",
                    suggestion="Reverse one of the two entries.",
                    sources=[first.ref(), posting.ref()],
                ))
            seen.setdefault(key, posting)


# --------------------------------------------------------------------------- payments


class _Target:
    """Something a payment can be applied to: one of this month's invoices or an unpaid one from before."""

    def __init__(self, vendor: str, number: str, total: Decimal, record: InvoiceRecord | None, item: OpenItem | None):
        self.vendor, self.number, self.total = vendor, number, total
        self.record, self.item = record, item
        self.paid = ZERO

    @property
    def outstanding(self) -> Decimal:
        return self.total - self.paid


def _allocate_payments(result: Payables, payments: list[Payment], opening: list[OpenItem]) -> None:
    targets: list[_Target] = [_Target(item.vendor, item.number, item.total, None, item) for item in opening]
    targets += [_Target(r.vendor, r.number, r.total or ZERO, r, None) for r in result.records]

    def find(number: str, payee: str) -> _Target | None:
        wanted = norm_number(number)
        matches = [t for t in targets if norm_number(t.number) == wanted and wanted]
        named = [t for t in matches if same_vendor(t.vendor, payee) or payee_score(payee, t.vendor) >= 0.5]
        return (named or matches or [None])[0]

    for payment in sorted(payments, key=lambda p: (p.date, p.entry)):
        remaining = payment.amount
        named = [t for n in payment.numbers if (t := find(n, payment.payee)) is not None]
        chosen: list[tuple[_Target, Decimal]] = []
        note = ""
        if named:
            owed = sum((t.outstanding for t in named), ZERO)
            if owed == remaining:
                chosen = [(t, t.outstanding) for t in named]
            else:
                for target in named:
                    part = min(target.outstanding, remaining) if target.outstanding > 0 else target.outstanding
                    if part != ZERO:
                        chosen.append((target, part))
                        remaining -= part
                remaining_after = payment.amount - sum((amount for _, amount in chosen), ZERO)
                if remaining_after != ZERO or owed != payment.amount:
                    result.findings.append(_payment_differs(payment, named, owed))
        else:
            same_payee = [t for t in targets if t.outstanding != ZERO
                          and (same_vendor(t.vendor, payment.payee) or payee_score(payment.payee, t.vendor) >= 0.6)]
            exact = [t for t in same_payee if t.outstanding == remaining]
            if len(exact) >= 1:
                chosen = [(exact[0], remaining)]
                note = "The payment's memo names no invoice; matched by payee and amount."
            elif same_payee:
                for target in sorted(same_payee, key=lambda t: (t.record.date if t.record and t.record.date else dt.date.min)):
                    part = min(target.outstanding, remaining)
                    if part > 0:
                        chosen.append((target, part))
                        remaining -= part
                note = "The payment's memo names no invoice; applied to the vendor's oldest unpaid invoices."

        applied = ZERO
        others = [t.number for t, _ in chosen]
        for target, amount in chosen:
            target.paid += amount
            applied += amount
            allocation = Allocation(
                payment_entry=payment.entry, amount=amount, ledger_date=payment.date, paid_from=payment.paid_from,
                with_others=[n for n in others if n != target.number],
            )
            if not payment.from_bank:
                allocation.how = "not_from_bank"
            elif payment.cleared is not None:
                allocation.how = payment.cleared.how
                allocation.bank_date = payment.cleared.date
            if target.record is not None:
                target.record.payments.append(allocation)
                if note:
                    target.record.notes.append(note)
            elif target.item is not None:
                result.opening_paid.setdefault(target.item.number, []).append(allocation)
        payment.unallocated = payment.amount - applied
        if payment.unallocated != ZERO and not named:
            result.findings.append(Finding(
                rule="payment_without_invoice", family="payments", scope="document",
                identity=f"payment_without_invoice:{payment.entry}",
                facts={"amount": str(payment.amount)}, amount=payment.unallocated,
                title=f"{payment.payee}: payment of {fmt(payment.amount)} ({payment.entry}) does not match any unpaid invoice",
                detail=f"Ledger memo: \"{payment.memo}\". {fmt(payment.unallocated)} could not be applied.",
                suggestion="Check for a duplicate payment, a payment on account, or a missing invoice.",
                sources=[payment.ref()],
            ))

    # Closing unpaid list: whatever is still owed, document amounts wherever there is a document.
    for target in targets:
        if target.outstanding == ZERO:
            continue
        if target.record is not None:
            record = target.record
            result.closing.append(OpenItem(vendor=record.vendor, number=record.number, invoice_date=record.date,
                                           total=target.outstanding, due=record.due,
                                           origin=f"{record.date:%Y-%m}" if record.date else ""))
        elif target.item is not None:
            result.closing.append(target.item.model_copy(update={"total": target.outstanding}))


def _payment_differs(payment: Payment, named: list[_Target], owed: Decimal) -> Finding:
    difference = payment.amount - owed
    names = " and ".join(t.number for t in named)
    already = [t for t in named if t.outstanding <= 0 and t.total > 0]
    if already and difference > 0:
        title = f"{payment.payee}: payment of {fmt(payment.amount)} ({payment.entry}) is for {names}, already paid in full"
        suggestion = "This looks like a duplicate payment. Ask the vendor for a refund or a credit."
    elif difference < 0:
        title = f"{payment.payee}: payment of {fmt(payment.amount)} ({payment.entry}) is {fmt(-difference)} short of {names}"
        suggestion = "Confirm whether a discount or credit was agreed; otherwise the balance is still owed."
    else:
        title = f"{payment.payee}: payment of {fmt(payment.amount)} ({payment.entry}) is {fmt(difference)} more than {names}"
        suggestion = "Confirm what the extra amount paid for; ask for a refund or credit if it was an overpayment."
    return Finding(
        rule="payment_differs", family="payments", scope="document",
        identity=f"payment_differs:{payment.entry}",
        facts={"paid": str(payment.amount), "owed": str(owed)}, amount=abs(difference),
        title=title, detail=f"Owed on {names}: {fmt(owed)}. Ledger memo: \"{payment.memo}\".",
        suggestion=suggestion, sources=[payment.ref()],
    )


# --------------------------------------------------------------------------- the roll-forward


def _roll_forward(result: Payables, ledger: Ledger, carried: list[OpenCorrection]) -> None:
    """Opening unpaid list + invoices booked - payments = closing unpaid list, or we say exactly why not."""
    result.booked_total = sum((p.total for p in result.postings), ZERO) + sum((a.total for a in result.adjustments), ZERO)
    result.paid_total = sum((p.amount for p in result.payments), ZERO)
    # The ledger's own payables opened higher than the unpaid list by any differences not yet corrected.
    result.ledger_closing = result.opening_total + result.opening_corrections + result.booked_total - result.paid_total
    result.documents_closing = sum((item.total for item in result.closing), ZERO)

    known = {c.key: c for c in result.corrections}
    for correction in carried:
        if correction.amount != ZERO and correction.key not in known:
            result.corrections.append(correction)
    result.corrections = [c for c in result.corrections if c.amount != ZERO]

    explained = sum((c.amount for c in result.corrections), ZERO)
    # Documents not yet in the ledger are owed but not booked; unapplied payments are booked but not owed.
    not_booked = sum((r.total or ZERO for r in result.records if r.posting_entry is None and r.amounts_from == "document"), ZERO)
    unapplied = sum((p.unallocated for p in result.payments), ZERO)
    result.unexplained = result.ledger_closing - result.documents_closing - explained + not_booked + unapplied
    for item in result.closing:
        if item.due is not None and item.due < ledger.period_end and item.total > 0:
            days = (ledger.period_end - item.due).days
            result.findings.append(Finding(
                rule="invoice_overdue", family="payments", scope="document",
                identity=f"invoice_overdue:{vendor_key(item.vendor)}:{norm_number(item.number)}",
                facts={"total": str(item.total)}, amount=item.total,
                title=f"{item.vendor} {item.number}: {fmt(item.total)} is unpaid and {days} days past its due date ({item.due:%b %d})",
                suggestion="Pay it, or note why it is being held.",
                sources=[SourceRef(kind="memory", locator=item.origin)] if item.origin else [],
            ))
    if result.unexplained != ZERO:
        result.findings.append(Finding(
            rule="payables_do_not_roll", family="ledger", scope="month",
            identity=f"payables_do_not_roll:{ledger.period_end}",
            facts={"unexplained": str(result.unexplained)}, amount=abs(result.unexplained),
            title=f"Payables do not roll forward: {fmt(abs(result.unexplained))} is unexplained",
            detail=(f"Opening unpaid {fmt(result.opening_total)} plus booked {fmt(result.booked_total)} less paid "
                    f"{fmt(result.paid_total)} gives {fmt(result.ledger_closing)} per the ledger; the unpaid invoices on "
                    f"file come to {fmt(result.documents_closing)}; known differences explain {fmt(explained)}."),
            suggestion="Check the opening unpaid list against last month's close.",
        ))
