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
from ..dates import month_key, month_label, parse_date
from ..money import ZERO, fmt
from ..names import same_payee, same_vendor, vendor_key, words
from ..profile import Profile, account_label
from .bank import AccountRec, Cleared, _names_entry

# AAH-04963, LH-02516, and credit notes with a second letter group such as FLS-CN-0012.
_NUMBER_IN_MEMO = re.compile(r"\b([A-Z]{1,6}(?:-[A-Z]{1,6})*-?\d{2,}[A-Z0-9\-]*)\b")
_ADJUSTMENT_WORDS = re.compile(r"credit note|credit memo|correct|revers|adjust|void|write.?off", re.IGNORECASE)


def norm_number(number: str | None) -> str:
    """Invoice numbers compare without case, spaces or punctuation: 'ds-08729' is 'DS08729'."""
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


def numbers_in(memo: str) -> list[str]:
    """Invoice numbers named in a ledger memo: 'EFT, invoices AAH-04963 and AAH-04965'."""
    return list(dict.fromkeys(_NUMBER_IN_MEMO.findall((memo or "").upper())))


# --------------------------------------------------------------------------- shapes


class ExpenseLeg(BaseModel):
    account: str
    name: str = ""
    amount: Decimal                      # signed: a debit (cost) is positive
    memo: str = Field(default="", exclude=True)    # the ledger line's own memo, for an entry booking several invoices; run only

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
    direct: bool = False                 # paid straight from the bank in the same entry; never in payables
    # What the entry credits each payee in payables, when it books invoices from more than one. Run only; never saved.
    credit_by_payee: dict[str, Decimal] = Field(default_factory=dict, exclude=True)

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
    # The linked ledger entry's total less the recoverable tax it booked: the contract check's last way to
    # an amount before tax when the document's could not be read. Used during the run only; never saved.
    ledger_before_tax: Decimal | None = Field(default=None, exclude=True)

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
    direct: list[Posting] = Field(default_factory=list)               # invoices paid straight from the bank, not through payables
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
    cancelled: list[str] = Field(default_factory=list)            # entries undone by a reversing journal (both sides)
    entered_again: dict[str, str] = Field(default_factory=dict)   # a second ledger entry for a logged invoice -> its label
    findings: list[Finding] = Field(default_factory=list)


# --------------------------------------------------------------------------- reading the ledger's payables


def _split_legs(lines: list[LedgerLine], profile: Profile) -> tuple[list[LedgerLine], list[LedgerLine], list[LedgerLine]]:
    """An entry's lines as (bank legs, recoverable-tax legs, everything else)."""
    bank_legs = [line for line in lines if line.account in profile.bank_accounts]
    tax_legs = [line for line in lines if line.account in profile.tax_accounts]
    rest = [line for line in lines if line.account not in profile.bank_accounts and line.account not in profile.tax_accounts]
    return bank_legs, tax_legs, rest


def _expense_legs(lines: list[LedgerLine]) -> list[ExpenseLeg]:
    return [ExpenseLeg(account=line.account, name=line.account_name, amount=line.amount, memo=line.memo) for line in lines]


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
        bank_legs, tax_legs, rest = _split_legs(others, profile)
        first = on_payables[0]
        memo = first.memo or (others[0].memo if others else "")
        payee = first.payee or (others[0].payee if others else "")
        # A batch payment run writes one payables line per invoice, each naming its own invoice; so may an
        # entry that books several invoices at once.
        paid_numbers = numbers_in(" ".join([memo] + [line.memo for line in on_payables[1:]]))
        by_payee: dict[str, Decimal] = {}
        for line in on_payables:
            by_payee[line.payee or payee] = by_payee.get(line.payee or payee, ZERO) + line.credit - line.debit

        def as_posting() -> Posting:
            return Posting(
                entry=entry, date=first.date, payee=payee, memo=memo, numbers=paid_numbers, total=net_credit,
                tax=sum((line.amount for line in tax_legs), ZERO),
                expense=_expense_legs(rest), credit_by_payee=by_payee,
            )

        if net_credit > 0 and not bank_legs:
            postings.append(as_posting())
        elif net_credit < 0 and bank_legs:
            payments.append(Payment(
                entry=entry, date=first.date, payee=payee, memo=memo, numbers=paid_numbers, amount=-net_credit,
                paid_from=account_label(ledger, bank_legs[0].account), from_bank=True,
            ))
            bank_legs_of[entry] = bank_legs
        elif net_credit < 0 and (tax_legs or _ADJUSTMENT_WORDS.search(memo)):
            adjustments.append(as_posting())
        elif net_credit < 0:
            # Payables reduced against another account: paid by head office, a credit card, and so on.
            other = rest[0] if rest else None
            payments.append(Payment(
                entry=entry, date=first.date, payee=payee, memo=memo, numbers=paid_numbers, amount=-net_credit,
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
    fixed_fee_vendors: list[str] | None = None,
) -> Payables:
    """Tie invoices, ledger and payments together for the month.

    ``known_numbers`` maps invoice keys already logged in earlier months to the month they
    were logged in, so a late copy of an old invoice is not counted twice. ``excluded`` maps a
    document's hash to the controller's reason for leaving it out. ``awaiting`` lists ledger
    entries from earlier months still waiting for an invoice, as (vendor, entry, total, month).
    ``fixed_fee_vendors`` are vendors billed the same amount every month (the contract vendors):
    for them an equal amount says nothing about which month an invoice belongs to.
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
    reversed_pairs = _reversed_pairs(postings, adjustments)
    cancelled = {entry for pair in reversed_pairs for entry in (pair[0].entry, pair[1].entry)}
    result.cancelled = sorted(cancelled)
    for posting, reversal in reversed_pairs:
        result.findings.append(Finding(
            rule="entry_reversed", family="ledger", scope="document", severity="info",
            identity=f"entry_reversed:{posting.entry}",
            title=(f"{posting.payee}: ledger entry {posting.entry} ({fmt(posting.total)}) was reversed by entry "
                   f"{reversal.entry}, so neither is counted"),
            detail=f"The reversing entry's memo: \"{reversal.memo}\".",
            sources=[posting.ref(), reversal.ref()],
        ))
    postings = [p for p in postings if p.entry not in cancelled]
    adjustments = [a for a in adjustments if a.entry not in cancelled]
    # A payment undone by a later entry that puts the money back ('Void cheque 1045, reverses JE-4210'): neither
    # entry is an invoice or a payment, and the invoice the payment was for is owed again.
    voids = _voided_payments(ledger, profile, postings, payments, bank_legs_of, recs)
    undone = {void.entry for void, _, _ in voids} | {paid.entry for _, paid, _ in voids if paid is not None}
    reopened = [item for _, _, item in voids if item is not None]
    result.cancelled = sorted(cancelled | undone)
    postings = [p for p in postings if p.entry not in undone]

    cleared: dict[str, Cleared] = {}
    for rec in recs:
        cleared.update(rec.cleared)
    for payment in payments:
        for leg in bank_legs_of.get(payment.entry, []):
            if leg.id in cleared:
                payment.cleared = cleared[leg.id]

    invoices = [doc for doc in docs if doc.kind in {"invoice", "credit_note", "expense_claim"}]
    links = _link_documents(invoices, postings, adjustments, excluded)
    paid_direct = _paid_straight_from_bank(invoices, links, ledger, profile, cleared)
    linked_to: dict[str, int] = {}
    for linked in links.values():
        linked_to[linked.entry] = linked_to.get(linked.entry, 0) + 1
    shared = {entry for entry, count in linked_to.items() if count > 1}     # one entry booking several invoices

    # ---- one record per document, and one per ledger posting that has no document
    used_postings: set[str] = set()
    for doc in invoices:
        posting = links.get(doc.file)
        payment = None
        if posting is None and doc.file in paid_direct:
            posting, payment = paid_direct[doc.file]
        if posting:
            used_postings.add(posting.entry)
        record = _record_from(doc, posting, profile, shared=posting is not None and posting.entry in shared)
        why_not = _why_set_aside(doc, posting, ledger, known_numbers, record.key)
        late_copy = record.key in known_numbers
        same_every_month = _same_amount_every_month(doc, invoices, postings, fixed_fee_vendors or [])
        if doc.sha and doc.sha in excluded:
            why_not = f"Excluded by the controller: {excluded[doc.sha]}"
            if posting:
                result.findings.append(_excluded_but_booked(doc, posting, record, ledger, profile, result))
        elif why_not:
            # Not this month's by its date. It may be the invoice an earlier entry was waiting for
            # (never a late copy of something already logged: that has an entry of its own).
            if not late_copy:
                why_not = _awaited(doc, why_not, awaiting, result, ledger, same_every_month)
        elif posting is None and doc.file in not_ours:
            why_not = not_ours[doc.file]
        elif posting is None:
            # Dated this month and not in this month's ledger. It is the paperwork for something
            # booked and paid earlier only if it says so: a tradesman who writes the invoice weeks
            # after the call-out names the day of the call-out. The amount alone is not enough.
            why_not = _awaited(doc, "", awaiting, result, ledger, same_every_month)
        if why_not:
            record.counts_this_month, record.set_aside = False, why_not
            result.set_aside.append(record)
        else:
            result.records.append(record)
        if posting and posting.direct and not why_not:
            result.direct.append(posting)
            record.payments.append(payment)
            record.notes.append(f"Paid straight from the bank (ledger entry {posting.entry}); it did not go through accounts payable.")
            result.findings.append(Finding(
                rule="paid_without_payables", family="ledger", scope="document", severity="info",
                identity=f"paid_without_payables:{record.key}",
                title=(f"{record.vendor} {doc.number}: paid straight from the bank (ledger entry {posting.entry}, {fmt(posting.total)}), "
                       "not entered through accounts payable"),
                detail=((f"The invoice is in {doc.currency} ({fmt(doc.total)}); the entry names it and paid "
                         f"{profile.currency} {fmt(posting.total)}, which is the amount counted. "
                         if doc.currency != profile.currency else
                         "The invoice is on file and the entry agrees with it. ")
                        + "It is counted in this month's spend and is not on the unpaid list."),
                sources=[doc.ref(), posting.ref()],
            ))
        elif posting and not why_not:
            result.findings.extend(_compare_with_ledger(doc, posting, record, ledger, profile, result,
                                                        shared=posting.entry in shared))
            again = None if late_copy else _entered_again(doc, posting, record, awaiting, result, ledger, same_every_month)
            if again is not None:
                result.findings.append(again)
        elif not posting and not why_not:
            hint = _still_awaited(doc, awaiting, result, same_every_month)
            result.findings.append(_not_in_ledger(doc, record, ledger, profile, hint))

    logged = {(vendor_key(r.vendor), norm_number(r.number)): r for r in result.records + result.set_aside if r.number}
    for posting in postings:
        if posting.entry in used_postings:
            continue
        keys = [(vendor_key(posting.payee), norm_number(n)) for n in posting.numbers]
        twin = next((logged[key] for key in keys if key in logged), None)
        if twin is not None and twin.total == posting.total:
            # The same invoice entered again. It is counted once; the extra entry overstates payables
            # until it is reversed, and that is what the roll-forward is told.
            result.corrections.append(OpenCorrection(
                key=f"twice:{twin.key}", amount=posting.total,
                description=f"{twin.vendor} {twin.number}: entered again as ledger entry {posting.entry}",
            ))
            twin.notes.append(f"Entered in the ledger a second time (entry {posting.entry}); counted once.")
            result.entered_again[posting.entry] = f"{twin.vendor} {twin.number}"
            continue
        record = _record_from_ledger(posting)
        if record.number:
            logged.setdefault((vendor_key(record.vendor), norm_number(record.number)), record)
        result.records.append(record)
        result.findings.append(Finding(
            rule="no_invoice_on_file", family="ledger", scope="document",
            identity=f"no_invoice_on_file:{vendor_key(posting.payee)}:{posting.entry}",
            facts={"total": str(posting.total)}, amount=posting.total,
            title=f"{posting.payee}: {fmt(posting.total)} is in the ledger (entry {posting.entry}) with no invoice on file",
            detail=f"Ledger memo: \"{posting.memo}\". The amounts in the invoice log come from the ledger entry, not a document.",
            suggestion="Get the invoice from the vendor and add it to the month's folder. It will be matched automatically.",
            sources=[posting.ref()],
        ))

    for adjustment in adjustments:
        if adjustment.entry in used_postings:
            continue
        _apply_adjustment(adjustment, result, carried_corrections)
    # A keying error corrected in the month itself is no longer an exception: the ledger agrees with
    # the invoice, as it does from the next month for a correction booked then. Only one entry for
    # exactly the difference, naming the invoice, settles it (``_apply_adjustment``).
    corrected = {c.key.split(":", 1)[1] for c in result.corrections if c.key.startswith("keying:") and c.amount == ZERO}
    result.findings = [f for f in result.findings
                       if not (f.rule == "ledger_amount_differs" and f.identity.split(":", 1)[1] in corrected)]

    result.records.sort(key=lambda r: (r.date or dt.date.max, r.vendor, r.number))
    _duplicate_postings(postings, result, ledger, profile)
    payees_of = {entry: {line.payee for line in lines if line.account == profile.payables_account and line.payee}
                 for entry, lines in ledger.by_entry().items()}
    _allocate_payments(result, [p for p in payments if p.entry not in undone], opening + reopened, payees_of)
    _say_voided(result, voids)
    _roll_forward(result, ledger, carried_corrections)
    return result


# --------------------------------------------------------------------------- linking documents to postings


def _link_documents(docs: list[InvoiceDoc], postings: list[Posting], adjustments: list[Posting],
                    excluded: dict[str, str] | None = None) -> dict[str, Posting]:
    links: dict[str, Posting] = {}
    taken: set[str] = set()
    candidates = postings + adjustments
    by_number: dict[str, list[Posting]] = {}
    for posting in candidates:
        for number in posting.numbers:
            by_number.setdefault(norm_number(number), []).append(posting)

    # 0. One entry booking several invoices ('Invoices AAH-1001 and AAH-1002'): each invoice is named in it, and
    #    for every vendor on it their totals add up to exactly what it credits that vendor in payables. Otherwise
    #    the entry is linked to one invoice by the steps below, as before.
    for posting in postings:
        if len(posting.numbers) < 2 or posting.total <= 0:
            continue
        named = {norm_number(n) for n in posting.numbers}
        group: list[InvoiceDoc] = []
        for payee, credit in posting.credit_by_payee.items():
            mine = [doc for doc in docs if doc.file not in links and doc not in group and doc.total is not None
                    and norm_number(doc.number) in named and same_payee(doc.vendor, payee)
                    and not (doc.sha and doc.sha in (excluded or {}))]
            if not mine or len({norm_number(doc.number) for doc in mine}) != len(mine) or sum(
                    (doc.total for doc in mine), ZERO) != credit:
                group = []
                break
            group += mine
        if len(group) >= 2:
            for doc in group:
                links[doc.file] = posting
            taken.add(posting.entry)

    # 1. By invoice number, to an entry for the same vendor: two vendors can both send an INV-1001.
    for doc in docs:
        for posting in by_number.get(norm_number(doc.number), []):
            if posting.entry not in taken and same_payee(doc.vendor, posting.payee):
                links[doc.file] = posting
                taken.add(posting.entry)
                break
    # 1b. By invoice number alone, for a vendor name read differently from the ledger's payee: only when
    #     every entry still free with that number is for one payee, so it cannot be another vendor's.
    for doc in docs:
        if doc.file in links:
            continue
        free = [p for p in by_number.get(norm_number(doc.number), []) if p.entry not in taken]
        if free and len({vendor_key(p.payee) for p in free}) == 1:
            links[doc.file] = free[0]
            taken.add(free[0].entry)

    # 2. By vendor, amount and date, for documents whose number is not in any memo.
    for doc in docs:
        if doc.file in links or doc.total is None or doc.date is None:
            continue
        options = [
            posting for posting in candidates
            if posting.entry not in taken and posting.total == doc.total
            and abs((posting.date - doc.date).days) <= 5
            and same_payee(doc.vendor, posting.payee)
        ]
        if len(options) == 1:
            links[doc.file] = options[0]
            taken.add(options[0].entry)
    return links


def _record_from(doc: InvoiceDoc, posting: Posting | None, profile: Profile, shared: bool = False) -> InvoiceRecord:
    """``shared``: the entry books this invoice with others, so its totals are theirs together, not this one's."""
    payee = posting.payee if posting else ""
    if posting and shared:
        payee = next((name for name in posting.credit_by_payee if same_payee(doc.vendor, name)), payee)
    vendor = payee or doc.vendor
    record = InvoiceRecord(
        key=f"{vendor_key(vendor)}:{norm_number(doc.number)}",
        vendor=vendor, number=doc.number, date=doc.date, due=doc.due_date, kind=doc.kind,
        doc_file=doc.file, reader=doc.reader,
        posting_entry=posting.entry if posting else None, posting_date=posting.date if posting else None,
        subtotal=doc.subtotal, hst=doc.recoverable_tax, other_tax=doc.other_tax, total=doc.total, spend=doc.spend,
        service_month=doc.service_month, lines=doc.lines,
    )
    if posting:
        legs = posting.expense
        if shared:      # the expense lines that name this invoice, when the entry has one per invoice
            legs = [leg for leg in legs if norm_number(doc.number) in {norm_number(n) for n in numbers_in(leg.memo)}] or legs
        record.gl_accounts = [leg.label for leg in legs]
        record.ledger_before_tax = None if shared else posting.total - posting.tax
        if not shared and doc.currency != profile.currency and doc.total != posting.total:
            # Billed in another currency; what it cost is what the ledger paid, in the ledger's own currency.
            _use_ledger_amounts(record, posting)
            record.notes.append(f"Billed {doc.currency} {fmt(doc.total)}; paid {profile.currency} {fmt(posting.total)} "
                                f"(ledger entry {posting.entry}: \"{posting.memo}\").")
        if payee and doc.vendor and not same_payee(doc.vendor, payee):
            record.notes.append(f"The document's vendor name reads '{doc.vendor}'; the ledger has '{payee}'.")
        if shared:
            others = ", ".join(n for n in posting.numbers if norm_number(n) != norm_number(doc.number))
            record.notes.append(f"Ledger entry {posting.entry} books this invoice together with {others}.")
        elif doc.problems and doc.total != posting.total:
            # The document could not be read reliably and does not agree with the ledger: rather than
            # drop it from the month, show the ledger's figures and say so.
            _use_ledger_amounts(record, posting)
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


def _use_ledger_amounts(record: InvoiceRecord, posting: Posting) -> None:
    """Show the ledger entry's amounts in place of the document's."""
    record.amounts_from = "ledger"
    record.subtotal, record.hst, record.other_tax = posting.total - posting.tax, posting.tax, ZERO
    record.total, record.spend = posting.total, posting.spend


def _record_from_ledger(posting: Posting) -> InvoiceRecord:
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


def _payables_label(ledger: Ledger, profile: Profile) -> str:
    return account_label(ledger, profile.payables_account or "") or "Accounts payable"


def _tax_label(ledger: Ledger, profile: Profile) -> str:
    return account_label(ledger, profile.tax_accounts[0]) if profile.tax_accounts else "Recoverable tax"


def _reversing_lines(first: str, posting: Posting, tax_label: str,
                     skip_zero: bool = False) -> list[tuple[str, Decimal, Decimal]]:
    """The lines that take a posting back out: ``first`` debited with its total, its expense and tax credited."""
    lines = [(first, posting.total, ZERO)]
    lines += [(leg.label, ZERO, leg.amount) for leg in posting.expense if leg.amount or not skip_zero]
    if posting.tax:
        lines.append((tax_label, ZERO, posting.tax))
    return lines


def _excluded_but_booked(doc: InvoiceDoc, posting: Posting, record: InvoiceRecord, ledger: Ledger,
                         profile: Profile, result: Payables) -> Finding:
    """The controller excluded a document that is in the ledger: the entry should come out too."""
    if posting.direct:
        return _excluded_but_paid(doc, posting, record, ledger, profile)
    lines = _reversing_lines(_payables_label(ledger, profile), posting, _tax_label(ledger, profile))
    result.corrections.append(OpenCorrection(
        key=f"excluded:{record.key}", amount=posting.total,
        description=f"{record.vendor} {doc.number}: excluded by the controller, but ledger entry {posting.entry} still books it",
    ))
    return Finding(
        rule="excluded_but_in_ledger", family="ledger", scope="document",
        identity=f"excluded_but_in_ledger:{record.key}",
        facts={"total": str(posting.total)}, amount=posting.total,
        title=f"{record.vendor} {doc.number} was excluded, but it is still in the ledger (entry {posting.entry}, {fmt(posting.total)})",
        detail="It is left out of this month's spend. The ledger entry needs reversing so the books agree.",
        suggestion="The suggested entry would take it out of the ledger.",
        entry=SuggestedEntry(date=ledger.period_end, memo=f"Reverse {doc.number}: excluded", lines=lines,
                             reason="Document excluded by the controller."),
        sources=[doc.ref(), posting.ref()],
    )


def _excluded_but_paid(doc: InvoiceDoc, posting: Posting, record: InvoiceRecord, ledger: Ledger, profile: Profile) -> Finding:
    """The controller excluded a document whose entry paid it straight from the bank: the cost is booked and the money has gone.

    Nothing was ever in accounts payable, so there is no payable to reverse. The cost comes
    out of expense and sits as an amount due back from the vendor until it is refunded.
    """
    lines = _reversing_lines(f"Refund due from {record.vendor} (account to choose)", posting, _tax_label(ledger, profile))
    return Finding(
        rule="excluded_but_in_ledger", family="ledger", scope="document",
        identity=f"excluded_but_in_ledger:{record.key}",
        facts={"total": str(posting.total)}, amount=posting.total,
        title=(f"{record.vendor} {doc.number} was excluded, but it was paid straight from the bank "
               f"(ledger entry {posting.entry}, {fmt(posting.total)})"),
        detail="It is left out of this month's spend. The cost is still in the ledger, and the money has left the bank.",
        suggestion=("A refund from the vendor may be due. The suggested entry would keep the cost out of expense until it "
                    "arrives."),
        entry=SuggestedEntry(date=ledger.period_end, memo=f"{doc.number}: excluded, refund due", lines=lines,
                             reason="Document excluded by the controller; it had been paid straight from the bank."),
        sources=[doc.ref(), posting.ref()],
    )


def _named(month: str) -> str:
    """'2026-09' -> 'September 2026', for wording a person reads. Anything else is left as it is."""
    try:
        year, number = (int(part) for part in month.split("-"))
        return month_label(dt.date(year, number, 1))
    except (TypeError, ValueError):
        return month


def _waiting_for(doc: InvoiceDoc, awaiting: list[tuple[str, str, Decimal, str]],
                 result: Payables) -> list[tuple[str, str, Decimal, str]]:
    """Earlier ledger entries from this document's vendor that still have no invoice, an equal amount first.

    One that an earlier document in this run has already answered is not offered again, so
    two call-outs by the same plumber are matched to two invoices, not both to the first.
    """
    waiting = [
        (vendor, entry, total, month) for vendor, entry, total, month in awaiting
        if entry not in result.awaited_arrived
        and same_payee(doc.vendor, vendor, at=0.6)
    ]
    return sorted(waiting, key=lambda item: item[2] != doc.total)


def _says_it_is_for(doc: InvoiceDoc, month: str, month_named_only: bool = False) -> bool:
    """Does the document itself place its work in ``month`` ('2026-09')?

    By the month its lines say they cover, or by a date written in one of them ('Emergency
    call-out, September 9'). This is what ties an invoice written weeks later to the job
    that was paid for on the day. For a vendor billed the same amount every month only the
    month it says it covers counts: a billing period that starts in the earlier month and
    runs into this one mentions a date there without being that month's invoice.
    """
    if doc.service_month is not None and month_key(doc.service_month) == month:
        return True
    if month_named_only:
        return False
    year = doc.date.year if doc.date else None
    for line in doc.lines:
        named = parse_date(line.description, default_year=year, near=doc.date)
        if named is not None and month_key(named) == month:
            return True
    return False


def _same_amount_every_month(doc: InvoiceDoc, docs: list[InvoiceDoc], postings: list[Posting],
                             fixed_fee_vendors: list[str]) -> bool:
    """Is this a vendor whose invoices are for the same amount each time? Then an equal amount proves nothing.

    Rent, cleaning, a lease, a software subscription: the contract vendors. And any vendor with
    a second invoice or entry for exactly this amount in the month (a weekly linen service).
    """
    if any(same_vendor(doc.vendor, name) for name in fixed_fee_vendors):
        return True
    others = sum(1 for other in docs if other is not doc and other.total == doc.total and same_vendor(other.vendor, doc.vendor))
    booked = sum(1 for posting in postings if posting.total == doc.total and same_vendor(posting.payee, doc.vendor))
    return others >= 1 or booked >= 2


def _awaited(doc: InvoiceDoc, why_not: str, awaiting: list[tuple[str, str, Decimal, str]], result: Payables,
             ledger: Ledger, same_every_month: bool = False) -> str:
    """Is this document the invoice an earlier ledger entry was waiting for? If so, say that instead.

    ``why_not`` is the reason it would otherwise be set aside ('' if it would be counted this
    month). Something has to tie the document to the earlier entry besides the vendor: it is
    dated before this month, or it says its work was done in the entry's month. An invoice
    dated this month that merely has the same amount is this month's invoice: a cleaner or a
    landlord bills the same amount every month.
    """
    old = doc.date is not None and doc.date < ledger.period_start
    for vendor, entry, total, month in _waiting_for(doc, awaiting, result):
        if not (old or _says_it_is_for(doc, month, month_named_only=same_every_month)):
            continue
        sources = [doc.ref(), SourceRef(kind="ledger", locator=f"{entry} ({month})")]
        if doc.total == total:
            result.awaited_arrived.append(entry)
            dated = "" if old or doc.date is None else f" It is dated {doc.date:%b %d, %Y} and says its work was done in {_named(month)}."
            result.findings.append(Finding(
                rule="awaited_invoice_arrived", family="ledger", scope="document", severity="info",
                identity=f"awaited_invoice_arrived:{vendor_key(vendor)}:{entry}",
                title=f"{vendor}: the invoice for ledger entry {entry} ({_named(month)}) has arrived and agrees ({fmt(total)})",
                detail=f"{doc.file} matches what was booked and paid. It was already counted in {_named(month)}.{dated}",
                sources=sources,
            ))
            return f"This is the invoice for ledger entry {entry}, booked in {_named(month)}. Already counted then."
        if not old:
            continue        # for that month, it says, but another amount and dated now: leave it as this month's
        result.awaited_arrived.append(entry)
        result.findings.append(Finding(
            rule="awaited_invoice_differs", family="ledger", scope="document",
            identity=f"awaited_invoice_differs:{vendor_key(vendor)}:{entry}",
            facts={"booked": str(total), "invoice": str(doc.total)},
            amount=abs((doc.total or ZERO) - total),
            title=(f"{vendor}: the invoice that has now arrived totals {fmt(doc.total)}, but {fmt(total)} was booked "
                   f"and paid in {_named(month)} (ledger entry {entry})"),
            detail=f"A difference of {fmt(abs((doc.total or ZERO) - total))}. The spend counted in {_named(month)} came from the ledger entry.",
            suggestion=("Check with the vendor which amount is right. A refund, a further invoice or a ledger correction "
                        "for the difference may follow."),
            sources=sources,
        ))
        return f"This is the invoice for ledger entry {entry}, booked in {_named(month)}; its total differs from what was booked."
    return why_not


def _still_awaited(doc: InvoiceDoc, awaiting: list[tuple[str, str, Decimal, str]], result: Payables,
                   same_every_month: bool) -> str:
    """A word for the reader when an unentered invoice comes from a vendor with an earlier entry still waiting for one."""
    for vendor, entry, total, month in _waiting_for(doc, awaiting, result):
        if total == doc.total:
            if same_every_month:
                return ""       # the usual monthly amount: no reason to think it is last month's invoice
            return (f"{vendor} also has exactly this amount, {fmt(total)}, booked and paid in {_named(month)} (ledger entry "
                    f"{entry}) with no invoice on file. Nothing on this invoice says it is for that payment, so it is "
                    "counted this month. If it is the paperwork for that payment, leave it out of this month with that "
                    "as the reason: the cost was counted then.")
        return (f"{vendor} also has {fmt(total)} booked and paid in {_named(month)} (ledger entry {entry}) with no invoice on "
                "file. If this is that invoice, the amounts differ: leave it out of this month with that as the reason, "
                "and settle the difference with the vendor.")
    return ""


def _entered_again(doc: InvoiceDoc, posting: Posting, record: InvoiceRecord, awaiting: list[tuple[str, str, Decimal, str]],
                   result: Payables, ledger: Ledger, same_every_month: bool) -> Finding | None:
    """This month's ledger books an invoice an earlier month's entry was still waiting for: the same cost, twice.

    The usual way it happens: something is paid on the day and booked from the bank line; the
    invoice turns up weeks later and is entered as if it were new. It is counted this month,
    because the ledger books it here, and raised so one of the two entries can be reversed.

    When the invoice is tied to the earlier entry (dated before this month, or it names that
    month), it is that invoice, and the earlier entry stops waiting. When only the amount is
    the same, the tool says it may be, and leaves both as they are for the controller to
    decide. For a vendor billed the same amount every month it says nothing at all.
    """
    old = doc.date is not None and doc.date < ledger.period_start
    for vendor, entry, total, month in _waiting_for(doc, awaiting, result):
        if total != doc.total:
            break
        sources = [doc.ref(), posting.ref(), SourceRef(kind="ledger", locator=f"{entry} ({month})")]
        if old or _says_it_is_for(doc, month, month_named_only=same_every_month):
            result.awaited_arrived.append(entry)
            return Finding(
                rule="booked_in_two_months", family="ledger", scope="document",
                identity=f"booked_in_two_months:{vendor_key(vendor)}:{entry}",
                facts={"total": str(total), "entry": posting.entry}, amount=abs(record.spend or total),
                title=(f"{record.vendor} {doc.number}: entered this month (ledger entry {posting.entry}), but {fmt(total)} was "
                       f"already booked and paid in {_named(month)} (ledger entry {entry}) while its invoice was awaited"),
                detail=("The invoice that has now arrived is for exactly that amount, so this looks like one cost entered "
                        f"twice. It is in this month's spend because the ledger books it here, and it was in {_named(month)}'s."),
                suggestion=(f"If it is the same job, reverse ledger entry {posting.entry} and leave this document out of the "
                            "month, giving that as the reason. If it is a second job, accept this as it is."),
                sources=sources,
            )
        if same_every_month:
            return None
        return Finding(
            rule="may_be_booked_twice", family="ledger", scope="document",
            identity=f"may_be_booked_twice:{vendor_key(vendor)}:{entry}",
            facts={"total": str(total), "entry": posting.entry}, amount=abs(record.spend or total),
            title=(f"{record.vendor} {doc.number}: entered this month (ledger entry {posting.entry}) for exactly the {fmt(total)} "
                   f"booked and paid in {_named(month)} (ledger entry {entry}) with no invoice on file; it may be the same cost twice"),
            detail=("Only the amount connects the two, so nothing has been changed: this invoice is counted this month, "
                    f"and the {_named(month)} entry is still waiting for its invoice."),
            suggestion=(f"If it is the same job, reverse ledger entry {posting.entry}, leave this document out of the month "
                        f"giving that as the reason, and accept the {_named(month)} item as it is. If it is a separate "
                        "job, accept this as it is."),
            sources=sources,
        )
    return None


# Words in a claimant's name that say nothing about who they are, and particles too short to say much alone.
_TITLE_WORDS = {"DR", "DVM", "MR", "MRS", "MS", "MISS", "PROF", "EMPLOYEE", "STAFF"}
_NAME_PARTICLES = {"DE", "LA", "LE", "DA", "DI", "DU", "EL", "AL", "ST"}


def _name_words(text: str | None) -> set[str]:
    """The words of a person's name, two letters or more ("Wu"), also with apostrophes and hyphens closed up:
    "O'Neil" gives ONEIL as well as NEIL, as a bank or a ledger may write it."""
    closed = re.sub(r"['\u2019`-]", "", text or "")
    return {word for word in [*words(text), *words(closed)]
            if len(word) >= 2 and word not in _TITLE_WORDS and word not in _NAME_PARTICLES}


def _claimants_payment(doc: InvoiceDoc, posting: Posting) -> bool:
    """A payment that can be an employee's expense claim.

    Dana pays the employee under whatever name she gives them ("Dr. A. Patel" for "Dr. Amrita
    Patel, DVM"), so a shared name word is enough; or she books it as a claim or a
    reimbursement. A payment of the same amount to anyone else is not the claim: a round
    amount paid to a vendor would otherwise be taken for it, and that vendor's invoice then
    reported missing from the ledger.
    """
    if _name_words(doc.vendor) & _name_words(posting.payee):
        return True
    return bool(re.search(r"\b(expense|claim|reimburs)", f"{posting.payee} {posting.memo}", re.IGNORECASE))


def _paid_straight_from_bank(docs: list[InvoiceDoc], links: dict[str, Posting], ledger: Ledger, profile: Profile,
                             cleared: dict[str, Cleared]) -> dict[str, tuple[Posting, Allocation]]:
    """Invoices the ledger never put through accounts payable: one entry debits the expense and credits the bank.

    Without this an invoice paid at the counter would be reported as missing from the ledger,
    with a suggested entry that would book the cost a second time, and would sit on the unpaid
    list for ever. An entry is taken to be an invoice's only when it pays exactly the invoice's
    total, and either names the invoice number or is to the same payee within a few weeks of
    the invoice date; and only when just one entry fits.
    """
    payables = profile.payables_account
    candidates: list[tuple[Posting, list[LedgerLine]]] = []
    for entry, lines in ledger.by_entry().items():
        if any(line.account == payables for line in lines):
            continue
        bank_legs, tax_legs, rest = _split_legs(lines, profile)
        paid = sum((line.credit - line.debit for line in bank_legs), ZERO)
        if not bank_legs or not rest or paid <= ZERO or sum((line.amount for line in rest + tax_legs), ZERO) != paid:
            continue
        first = bank_legs[0]
        memo = first.memo or rest[0].memo
        candidates.append((Posting(
            entry=entry, date=first.date, payee=first.payee or rest[0].payee, memo=memo, numbers=numbers_in(memo),
            total=paid, tax=sum((line.amount for line in tax_legs), ZERO), direct=True, expense=_expense_legs(rest),
        ), bank_legs))

    found: dict[str, tuple[Posting, Allocation]] = {}
    taken: set[str] = set()
    for doc in docs:
        if doc.file in links or doc.kind not in {"invoice", "expense_claim"} or doc.total is None or doc.total <= ZERO:
            continue
        number = norm_number(doc.number)
        free = [(posting, legs) for posting, legs in candidates if posting.entry not in taken and (
            posting.total == doc.total
            or (doc.currency != profile.currency and number and number in {norm_number(n) for n in posting.numbers}))]
        options = [(posting, legs) for posting, legs in free
                   if number and number in {norm_number(n) for n in posting.numbers}]
        if not options and doc.date is not None:
            options = [(posting, legs) for posting, legs in free
                       if -5 <= (posting.date - doc.date).days <= 45
                       and ((doc.kind == "expense_claim" and _claimants_payment(doc, posting))
                            or same_payee(doc.vendor, posting.payee))]
        if len(options) != 1:
            continue
        posting, legs = options[0]
        taken.add(posting.entry)
        allocation = Allocation(payment_entry=posting.entry, amount=posting.total, ledger_date=posting.date,
                                paid_from=account_label(ledger, legs[0].account))
        on_bank = next((cleared[leg.id] for leg in legs if leg.id in cleared), None)
        if on_bank is not None:
            allocation.how, allocation.bank_date = on_bank.how, on_bank.date
        found[doc.file] = (posting, allocation)
    return found


def _compare_with_ledger(doc: InvoiceDoc, posting: Posting, record: InvoiceRecord, ledger: Ledger,
                         profile: Profile, result: Payables, shared: bool = False) -> list[Finding]:
    """``shared``: the entry books several invoices, which were linked to it only because together they add up to it."""
    findings: list[Finding] = []
    if doc.total is None or record.amounts_from == "ledger":
        return findings
    over = ZERO if shared else posting.total - doc.total
    if over != ZERO:
        spend_over = posting.spend - (doc.spend or ZERO)
        tax_over = posting.tax - doc.recoverable_tax
        payables_name = _payables_label(ledger, profile)
        expense_name = posting.expense[0].label if posting.expense else "Expense"
        tax_name = _tax_label(ledger, profile)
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
            suggestion="If the invoice is right, the suggested entry would bring payables and the expense into line with it.",
            entry=SuggestedEntry(date=ledger.period_end, memo=f"Correct {doc.number} to the invoice amount", lines=lines,
                                 reason="Ledger and invoice differ."),
            sources=[doc.ref(), posting.ref()],
        ))
    if doc.date and abs((posting.date - doc.date).days) > 10:
        record.notes.append(f"Invoice dated {doc.date:%b %d}; entered in the ledger on {posting.date:%b %d}.")
    return findings


def _not_in_ledger(doc: InvoiceDoc, record: InvoiceRecord, ledger: Ledger, profile: Profile, hint: str = "") -> Finding:
    expense = record.gl_accounts[0] if record.gl_accounts else "Expense (account to choose)"
    if (doc.total or ZERO) < 0:
        # A credit note is entered the other way round, in positive amounts: payables debited, the
        # expense and the recoverable tax credited.
        lines = [(_payables_label(ledger, profile), -(doc.total or ZERO), ZERO), (expense, ZERO, -(doc.spend or ZERO))]
        if doc.recoverable_tax:
            lines.append((_tax_label(ledger, profile), ZERO, -doc.recoverable_tax))
    else:
        lines = [(expense, doc.spend or ZERO, ZERO)]
        if doc.recoverable_tax:
            lines.append((_tax_label(ledger, profile), doc.recoverable_tax, ZERO))
        lines.append((_payables_label(ledger, profile), ZERO, doc.total or ZERO))
    record.notes.append("Not in the ledger yet.")
    return Finding(
        rule="invoice_not_in_ledger", family="ledger", scope="document",
        identity=f"invoice_not_in_ledger:{record.key}",
        facts={"total": str(doc.total)}, amount=abs(doc.total) if doc.total is not None else None,
        title=f"{record.vendor} {doc.number}: this {'credit note' if doc.kind == 'credit_note' else 'invoice'} for {fmt(doc.total)} is not in the ledger",
        detail=" ".join(part for part in (f"Dated {doc.date:%b %d, %Y}." if doc.date else "", hint) if part),
        suggestion=("If it belongs to this month, the suggested entry would record it. If it does not, it can be left out "
                    "with a reason."),
        entry=SuggestedEntry(date=doc.date or ledger.period_end, memo=f"Invoice {doc.number}", lines=lines,
                             reason="Invoice on file, not in the ledger."),
        sources=[doc.ref()],
    )


def _apply_adjustment(adjustment: Posting, result: Payables, carried: list[OpenCorrection]) -> None:
    """A payables reduction with no document: a correction of an earlier entry, or an unsupported credit."""
    targets = {norm_number(n) for n in adjustment.numbers}
    for correction in list(carried) + result.corrections:
        number = correction.key.rsplit(":", 1)[-1]
        if number in targets and correction.amount != ZERO and correction.amount == -adjustment.total:
            correction.amount = ZERO
            this_month = any(correction is mine for mine in result.corrections)
            if this_month:
                record = next((r for r in result.records if f"keying:{r.key}" == correction.key), None)
                if record is not None:
                    record.notes.append(f"Corrected to the invoice amount by ledger entry {adjustment.entry}.")
            result.findings.append(Finding(
                rule="correction_booked", family="ledger", scope="document", severity="info",
                identity=f"correction_booked:{correction.key}",
                title=f"The correction for {correction.description.split(':')[0]} has been booked (ledger entry {adjustment.entry})",
                detail=(f"Entry {adjustment.entry}, {fmt(-adjustment.total)}: \"{adjustment.memo}\". "
                        + ("It brings the ledger into line with the invoice this month, so the difference is no longer "
                           "an exception." if this_month else
                           "It belongs to an earlier month and is not this month's spend.")),
                sources=[adjustment.ref()],
            ))
            return
    result.findings.append(Finding(
        rule="payables_reduced_without_document", family="ledger", scope="document",
        identity=f"payables_reduced_without_document:{adjustment.entry}",
        facts={"total": str(adjustment.total)}, amount=abs(adjustment.total),
        title=f"{adjustment.payee}: payables were reduced by {fmt(-adjustment.total)} (ledger entry {adjustment.entry}) with no credit note on file",
        detail=f"Ledger memo: \"{adjustment.memo}\".",
        suggestion="Add the vendor's credit note to the folder, or note what this entry corrects.",
        sources=[adjustment.ref()],
    ))


def _duplicate_postings(postings: list[Posting], result: Payables, ledger: Ledger, profile: Profile) -> None:
    seen: dict[tuple[str, str], Posting] = {}
    for posting in postings:
        for number in posting.numbers:
            key = (vendor_key(posting.payee), norm_number(number))
            if key in seen and seen[key].entry != posting.entry:
                first = seen[key]
                same = first.total == posting.total
                entry = None
                if same:
                    lines = _reversing_lines(_payables_label(ledger, profile), posting, _tax_label(ledger, profile),
                                             skip_zero=True)
                    entry = SuggestedEntry(date=ledger.period_end, memo=f"Reverse {posting.entry}: {number} entered twice",
                                           lines=lines, reason="The same invoice entered twice.")
                result.findings.append(Finding(
                    rule="entered_twice", family="ledger", scope="document",
                    identity=f"entered_twice:{key[0]}:{key[1]}",
                    facts={"entries": f"{first.entry},{posting.entry}"}, amount=posting.total,
                    title=f"{posting.payee} {number}: entered in the ledger twice (entries {first.entry} and {posting.entry})",
                    detail=f"{fmt(first.total)} and {fmt(posting.total)}." + (
                        " It is counted once in the log and the report, and is not on the unpaid list a second time; "
                        "the ledger's payables are overstated by the second entry until it is reversed." if same else ""),
                    suggestion=("If it is the same invoice, the second entry would need reversing." if same else
                                "If it is the same invoice, one of the two would need reversing."),
                    entry=entry,
                    sources=[first.ref(), posting.ref()],
                ))
            seen.setdefault(key, posting)


_ENTRY_NUMBER = re.compile(r"\b[A-Z]{1,4}-?\d{3,}\b")


def _reversed_pairs(postings: list[Posting], adjustments: list[Posting]) -> list[tuple[Posting, Posting]]:
    """Entries undone by a later journal: the journal names the entry it reverses and takes off exactly its amount.

    Dana enters an invoice twice, sees it, and books 'Reverse JE-4219'. Neither is then a cost
    or a debt. Without a named entry, a reversal of the same vendor's same invoice number for
    the same amount counts too, if the invoice was entered more than once.
    """
    pairs: list[tuple[Posting, Posting]] = []
    taken: set[str] = set()
    for adjustment in adjustments:
        if adjustment.total >= 0 or not _ADJUSTMENT_WORDS.search(adjustment.memo or ""):
            continue
        named = set(_ENTRY_NUMBER.findall(adjustment.memo or ""))
        options = [p for p in postings if p.entry not in taken and p.entry in named and p.total == -adjustment.total]
        if not options:
            numbers = {norm_number(n) for n in adjustment.numbers}
            same = [p for p in postings if p.entry not in taken and p.total == -adjustment.total
                    and vendor_key(p.payee) == vendor_key(adjustment.payee) and numbers & {norm_number(n) for n in p.numbers}]
            options = same[1:] if len(same) > 1 else []     # the later of two entries is the one undone
        if options:
            posting = options[-1]
            taken.add(posting.entry)
            pairs.append((posting, adjustment))
    return pairs


# --------------------------------------------------------------------------- voided payments


def _voided_payments(ledger: Ledger, profile: Profile, postings: list[Posting], payments: list[Payment],
                     bank_legs_of: dict[str, list[LedgerLine]], recs: list[AccountRec],
                     ) -> list[tuple[Posting, Payment | None, OpenItem | None]]:
    """Payments undone by a later entry that puts the same money back in the bank and back in payables.

    The later entry names the payment as the bank reconciliation's own pairing does (bank.py,
    _names_entry): by its entry number as a whole word, or, for a cheque, by the cheque's
    number with a word saying it is void, reversed or cancelled. The payment is this month's,
    or last month's cheque still outstanding. Each is undone once; anything that could be
    paired two ways is left as it is.

    Returns (the void, this month's payment or None, the invoice owed again or None). For last
    month's cheque the invoice is the one its memo names; if it names none, or several, the
    void is left as it is.
    """
    by_entry = ledger.by_entry()
    voids: list[tuple[Posting, LedgerLine]] = []
    for posting in postings:
        legs = [line for line in by_entry.get(posting.entry, []) if line.account in profile.bank_accounts]
        if legs and posting.total > 0 and sum((line.debit - line.credit for line in legs), ZERO) == posting.total:
            voids.append((posting, legs[0].model_copy(update={"memo": f"{legs[0].memo} {posting.memo}".strip()})))
    if not voids:
        return []
    undoable: list[tuple[Payment | None, LedgerLine, str]] = []
    for payment in payments:
        legs = bank_legs_of.get(payment.entry, [])
        if payment.from_bank and legs:
            undoable.append((payment, legs[0].model_copy(update={"memo": f"{legs[0].memo} {payment.memo}".strip()}), ""))
    undoable += [(None, line, month) for rec in recs for month, line in rec.carried_lines]

    fits = [(v, u) for v, (void, leg) in enumerate(voids) for u, (payment, line, month) in enumerate(undoable)
            if (payment.amount if payment else -line.amount) == void.total
            and (month or (line.date, line.row) < (leg.date, leg.row)) and _names_entry(leg, line)]
    found: list[tuple[Posting, Payment | None, OpenItem | None]] = []
    for v, u in fits:
        if sum(1 for a, _ in fits if a == v) != 1 or sum(1 for _, b in fits if b == u) != 1:
            continue
        void, _ = voids[v]
        payment, line, month = undoable[u]
        if payment is not None:
            found.append((void, payment, None))
            continue
        numbers = [n for n in numbers_in(line.memo) if norm_number(n) not in {norm_number(line.entry), norm_number(void.entry)}]
        if len(numbers) != 1:
            continue       # last month's cheque names no single invoice: nothing says what is owed again
        found.append((void, None, OpenItem(
            vendor=line.payee or void.payee, number=numbers[0], total=void.total, origin=month,
            notes=f"Payment {line.entry} was voided by ledger entry {void.entry} ({void.date:%b %d}); the invoice is still owed.",
        )))
    return found


def _say_voided(result: Payables, voids: list[tuple[Posting, Payment | None, OpenItem | None]]) -> None:
    """Note, beside each invoice a voided payment of this month was for, that it is still owed and why."""
    for void, payment, _ in voids:
        if payment is None:
            continue
        said = f"Payment {payment.entry} was voided by ledger entry {void.entry} ({void.date:%b %d}); the invoice is still owed."
        wanted = {norm_number(n) for n in payment.numbers}
        logged = set()
        for record in result.records:
            if norm_number(record.number) in wanted and same_payee(payment.payee, record.vendor):
                record.notes.append(said)
                logged.add((vendor_key(record.vendor), norm_number(record.number)))
        for item in result.closing:
            if (norm_number(item.number) in wanted and same_payee(payment.payee, item.vendor)
                    and (vendor_key(item.vendor), norm_number(item.number)) not in logged):
                item.notes = f"{item.notes} {said}".strip()


# --------------------------------------------------------------------------- payments


class _Target:
    """Something a payment can be applied to: one of this month's invoices or an unpaid one from before."""

    def __init__(self, vendor: str, number: str, total: Decimal, record: InvoiceRecord | None, item: OpenItem | None):
        self.vendor, self.number, self.total = vendor, number, total
        self.record, self.item = record, item
        # An invoice paid straight from the bank arrives here already paid.
        self.paid = record.paid if record is not None else ZERO

    @property
    def outstanding(self) -> Decimal:
        return self.total - self.paid


def _allocate_payments(result: Payables, payments: list[Payment], opening: list[OpenItem],
                       payees_of: dict[str, set[str]] | None = None) -> None:
    """``payees_of`` gives the payees on each payment entry's payables lines (a batch run may pay several vendors)."""
    targets: list[_Target] = [_Target(item.vendor, item.number, item.total, None, item) for item in opening]
    targets += [_Target(r.vendor, r.number, r.total or ZERO, r, None) for r in result.records]

    def find(number: str, payees: list[str]) -> _Target | None:
        """The invoice a payment names. Two vendors can both have an INV-1001, so a payment to one
        never settles the other's: the number alone decides only when the entry names no payee."""
        wanted = norm_number(number)
        if not wanted:
            return None
        matches = [t for t in targets if norm_number(t.number) == wanted]
        if not payees:
            return (matches or [None])[0]
        named = [t for t in matches if any(same_payee(payee, t.vendor) for payee in payees)]
        return (named or [None])[0]

    for payment in sorted(payments, key=lambda p: (p.date, p.entry)):
        remaining = payment.amount
        payees = sorted({payment.payee, *(payees_of or {}).get(payment.entry, set())} - {""})
        named = [t for n in payment.numbers if (t := find(n, payees)) is not None]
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
                if remaining != ZERO or owed != payment.amount:
                    result.findings.append(_payment_differs(payment, named, owed))
        else:
            vendor_items = [t for t in targets if t.outstanding != ZERO
                            and same_payee(payment.payee, t.vendor, at=0.6)]
            exact = [t for t in vendor_items if t.outstanding == remaining]
            together = _adding_up_to(vendor_items, remaining) if not exact else []
            if exact:
                chosen = [(exact[0], remaining)]
                note = "The payment's memo names no invoice; matched by payee and amount."
            elif together:
                # Several of the vendor's open items, a credit note among them perhaps, come to exactly this payment.
                chosen = [(t, t.outstanding) for t in together]
                note = ("The payment's memo names no invoice; it equals these of the vendor's open items together: "
                        + ", ".join(t.number or "unnumbered" for t in together) + ".")
            elif vendor_items:
                for target in sorted(vendor_items, key=lambda t: (t.record.date if t.record and t.record.date else dt.date.min)):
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
                title=f"{payment.payee}: payment of {fmt(payment.amount)} (ledger entry {payment.entry}) does not match any unpaid invoice",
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


_LARGEST_SET = 5      # most open items one payment is taken to settle together
_MOST_ITEMS = 14      # most open items searched for such a set


def _adding_up_to(targets: list[_Target], amount: Decimal) -> list[_Target]:
    """The one set of a vendor's open items (invoices and credit notes) that comes to exactly ``amount``.

    Empty when no set does, or when more than one does: then nothing says which the payment
    was for, and the oldest-first rule is the honest fallback. Sets are kept small, as real
    remittances are, which also keeps the search short.
    """
    if not 2 <= len(targets) <= _MOST_ITEMS:
        return []
    from itertools import combinations

    fits: list[tuple[_Target, ...]] = []
    for size in range(2, min(_LARGEST_SET, len(targets)) + 1):
        for group in combinations(targets, size):
            if sum((t.outstanding for t in group), ZERO) == amount:
                fits.append(group)
                if len(fits) > 1:
                    return []
    return list(fits[0]) if fits else []


def _payment_differs(payment: Payment, named: list[_Target], owed: Decimal) -> Finding:
    difference = payment.amount - owed
    names = " and ".join(t.number for t in named)
    already = [t for t in named if t.outstanding <= 0 and t.total > 0]
    if already and difference > 0:
        title = f"{payment.payee}: payment of {fmt(payment.amount)} (ledger entry {payment.entry}) is for {names}, already paid in full"
        suggestion = "This may be a duplicate payment. If it is, the vendor owes a refund or a credit."
    elif difference < 0:
        title = f"{payment.payee}: payment of {fmt(payment.amount)} (ledger entry {payment.entry}) is {fmt(-difference)} short of {names}"
        suggestion = "Confirm whether a discount or credit was agreed; otherwise the balance is still owed."
    else:
        title = f"{payment.payee}: payment of {fmt(payment.amount)} (ledger entry {payment.entry}) is {fmt(difference)} more than {names}"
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
                suggestion="It may still need paying. If it is being held on purpose, a note can say why.",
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
