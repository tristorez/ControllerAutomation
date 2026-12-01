"""The vendor spend report: contract vendors against their contracts, everything else by category,
and a bridge from the ledger's figures to the report's.

The report is built from the invoices. The ledger is the cross-check, and the bridge shows
every difference between the two on its own line, so a reader comparing the report with
the ledger can see exactly why they differ.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from ..models import Finding, Ledger
from ..money import ZERO, fmt
from ..profile import Profile
from ..readers.workbook import Category, ReportLayout
from .contracts import ContractRow
from .payables import InvoiceRecord, Payables

_MONTH_YEAR = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4}", re.IGNORECASE
)
_EXPENSE_WORDS = re.compile(
    r"fee|charge|expense|interest|wage|salar|payroll cost|supplies|rent|insurance|utilit|repair|marketing|software|lease|"
    r"courier|linen|cleaning|waste|telephone|merchant|professional|travel|training|advertis|subscription",
    re.IGNORECASE,
)
_NOT_EXPENSE = re.compile(r"payable|receivable|clearing|undeposited|bank account|due from|due to|recoverable|deductions", re.IGNORECASE)
_FAMILY_ORDER = ["inputs", "bank", "contracts", "ledger", "invoices", "payments", "payroll", "review"]
# Contract differences lead, because they are what the report's reader asks about first. Within
# that, new and changed items come before ones the controller has already looked at, and
# anything she has marked resolved comes last.
_STATUS_ORDER = {"New": 0, "Changed": 0, "Review due": 0, "Open": 1, "Disputed": 1, "Accepted": 2, "Resolved": 3}
# A price above the contract leads them all, whatever status the controller has given it, until
# it is resolved: whether a price rise stands is the operating partner's question, so her status
# does not move it down his page. A signed amendment on file is what clears it.
_ABOVE_CONTRACT = {"above_contract", "amendment_not_signed"}
# The other contract items, among themselves: a bill below the contract usually means a catch-up to come.
_CONTRACT_ORDER = {"contract_billed_twice": 1, "contract_no_invoice": 2, "below_contract": 3}


class CategoryRow(BaseModel):
    code: str = ""
    name: str = ""
    invoiced: Decimal = ZERO                 # before recoverable tax
    count: int = 0                           # invoices on file
    without_document: int = 0                # ledger entries with no invoice on file
    largest_vendor: str = ""
    largest_amount: Decimal = ZERO
    numbers: list[str] = Field(default_factory=list)
    entries: list[str] = Field(default_factory=list)
    standard: bool = True                    # one of the rows in Dana's layout
    note: str = ""

    @property
    def label(self) -> str:
        return f"{self.code} {self.name}".strip()

    def source_text(self) -> str:
        parts = []
        if self.numbers:
            shown = ", ".join(self.numbers[:4]) + (f" and {len(self.numbers) - 4} more" if len(self.numbers) > 4 else "")
            parts.append(f"Invoices {shown} (Invoice log)")
        if self.entries:
            parts.append(("Ledger entry " if len(self.entries) == 1 else "Ledger entries ") + ", ".join(self.entries))
        return "; ".join(parts)


class BridgeLine(BaseModel):
    kind: Literal["start", "adjust", "end", "info"]
    label: str
    amount: Decimal
    note: str = ""


class ReportData(BaseModel):
    title: str = ""
    subtitle: str = ""
    contract_rows: list[ContractRow] = Field(default_factory=list)
    category_rows: list[CategoryRow] = Field(default_factory=list)
    bridge: list[BridgeLine] = Field(default_factory=list)
    ledger_spend: Decimal = ZERO
    report_spend: Decimal = ZERO
    exceptions: list[Finding] = Field(default_factory=list)     # for the controller, most important first
    notes: list[Finding] = Field(default_factory=list)          # for information
    findings: list[Finding] = Field(default_factory=list)       # raised while building the report


def build_report(
    entity: str,
    clinic: str,
    month_label: str,
    layout: ReportLayout | None,
    contract_rows: list[ContractRow],
    payables: Payables,
    ledger: Ledger,
    profile: Profile,
    all_findings: list[Finding],
) -> ReportData:
    report = ReportData(contract_rows=contract_rows)
    template_title = layout.title if layout and layout.title else ""
    if template_title and _MONTH_YEAR.search(template_title):
        report.title = _MONTH_YEAR.sub(month_label, template_title)
    else:
        report.title = f"{entity}, {clinic}: vendor spend report, {month_label}".strip(", ")
    subtitle = (layout.subtitle if layout and layout.subtitle else
                "All amounts before HST unless the column says otherwise. Every figure names its source.")
    # The blank template tells whoever fills it in that "every number needs a source". On the
    # finished report that reads as a note to ourselves, so it says what the report does.
    report.subtitle = re.sub(r"\b(every (?:number|figure)) needs a source\b", r"\1 names its source", subtitle,
                             flags=re.IGNORECASE)

    report.category_rows = _categories(layout.categories if layout else [], payables, all_findings)
    report.report_spend = (sum((row.invoiced for row in report.category_rows), ZERO)
                           + sum((r.spend or ZERO for r in payables.records if r.counts_this_month and r.is_contract), ZERO))
    report.bridge, report.ledger_spend = _bridge(payables, ledger, profile, report.report_spend)

    explained = sum((line.amount for line in report.bridge if line.kind in {"start", "adjust"}), ZERO)
    if explained != report.report_spend:
        report.findings.append(Finding(
            rule="bridge_does_not_tie", family="ledger", scope="month",
            identity=f"bridge_does_not_tie:{ledger.period_end}",
            facts={"difference": str(explained - report.report_spend)}, amount=abs(explained - report.report_spend),
            title=f"The ledger and the report differ by {fmt(abs(explained - report.report_spend))} that the bridge does not explain",
            detail=f"Ledger vendor spend with the known differences comes to {fmt(explained)}; the report shows {fmt(report.report_spend)}.",
            suggestion="Look for an entry through payables that is not a vendor invoice.",
        ))

    everything = all_findings + report.findings
    report.exceptions = sorted((f for f in everything if f.severity == "action"), key=_exception_order)
    report.notes = [f for f in everything if f.severity == "info"]
    return report


def _exception_order(finding: Finding) -> tuple:
    """Where an exception sits on the list: the operating partner's items first, a price above contract leading them."""
    return (finding.status == "Resolved", not finding.for_marcus, finding.rule not in _ABOVE_CONTRACT,
            _STATUS_ORDER.get(finding.status, 0), _CONTRACT_ORDER.get(finding.rule, 9),
            _FAMILY_ORDER.index(finding.family) if finding.family in _FAMILY_ORDER else 99, -(finding.amount or ZERO))


# --------------------------------------------------------------------------- categories


def _code_of(label: str) -> str:
    m = re.match(r"^\s*(\d{3,6})\b", label or "")
    return m.group(1) if m else ""


def _with_tax(total: Decimal | None, spend: Decimal | None, other_tax: Decimal, pattern: str) -> str:
    """The amount with tax, worded by ``pattern``, when it differs from the amount before tax; else nothing.

    The report's columns are before HST, but the exception list quotes totals as they were booked
    or paid. Giving both where an item appears in each lets a reader see they are the same thing.
    """
    if total is None or spend is None or total == spend:
        return ""
    return pattern.format(fmt(total)).replace("with HST", "with tax") if other_tax else pattern.format(fmt(total))


def _categories(standard: list[Category], payables: Payables, findings: list[Finding]) -> list[CategoryRow]:
    rows: dict[str, CategoryRow] = {}
    order: list[str] = []
    for category in standard:
        key = category.code or category.name
        rows[key] = CategoryRow(code=category.code, name=category.name, standard=True)
        order.append(key)

    members: dict[str, list[InvoiceRecord]] = {}
    for record in payables.records:
        if not record.counts_this_month or record.is_contract:
            continue
        label = record.gl_accounts[0] if record.gl_accounts else "Not yet categorised"
        key = _code_of(label) or label
        if key not in rows:
            name = label[len(_code_of(label)):].strip() if _code_of(label) else label
            rows[key] = CategoryRow(code=_code_of(label), name=name, standard=False, note="New category this month.")
            order.append(key)
        members.setdefault(key, []).append(record)

    booked = {p.entry: p for p in payables.postings + payables.adjustments}
    duplicates = [f for f in findings if f.rule == "likely_duplicate"]
    for key, records in members.items():
        row = rows[key]
        by_vendor: dict[str, Decimal] = {}
        notes: list[str] = []
        for record in records:
            row.invoiced += record.spend or ZERO
            by_vendor[record.vendor] = by_vendor.get(record.vendor, ZERO) + (record.spend or ZERO)
            if record.doc_file:
                row.count += 1
                if record.number:
                    row.numbers.append(record.number)
            else:
                row.without_document += 1
                row.entries.append(record.posting_entry or "")
                # The exception list quotes the ledger's total, tax and all; say it here too, so the two agree.
                notes.append(f"No invoice on file for {record.vendor}; amount from ledger entry {record.posting_entry}"
                             f"{_with_tax(record.total, record.spend, record.other_tax, ' ({} with HST)')}.")
            if record.other_tax:
                notes.append(f"Includes {fmt(record.other_tax)} of sales tax that is not recoverable.")
            if len(record.gl_accounts) > 1:
                notes.append(f"{record.number or record.vendor} is split across accounts in the ledger; shown here in full.")
            posting = booked.get(record.posting_entry or "")
            if posting is not None and record.amounts_from == "document" and posting.spend != (record.spend or ZERO):
                over = posting.spend - (record.spend or ZERO)
                with_tax = posting.total - record.total if record.total is not None else None
                # When the totals agree, only the split between expense and tax differs: there is no "with HST" gap to give.
                both = (f" before HST, {fmt(abs(with_tax))} with HST"
                        if with_tax is not None and with_tax != ZERO and abs(with_tax) != abs(over) else "")
                notes.append(f"{record.number} is {fmt(abs(over))} {'too high' if over > 0 else 'too low'} in the "
                             f"ledger{both} (entry {posting.entry}); this figure is from the invoice.")
            if record.service_month and record.date and (record.service_month.year, record.service_month.month) != (
                    record.date.year, record.date.month):
                notes.append(f"{record.vendor}'s bill covers {record.service_month:%B} usage.")
            if record.amounts_from == "ledger" and record.doc_file:
                notes.append(f"{record.number or record.doc_file} could not be read reliably; amount from the ledger.")
        for finding in duplicates:
            pair = [record for record in records if record.key in finding.identity]
            if len(pair) >= 2:
                first, second = pair[0], pair[1]
                each = ""
                if first.spend is not None and (first.spend, first.total) == (second.spend, second.total):
                    each = f" ({fmt(first.spend)} each before HST" + _with_tax(first.total, first.spend, first.other_tax,
                                                                                 ", {} with HST") + ")"
                notes.append(f"{first.number} and {second.number} look like the same invoice billed twice{each}.")
        if by_vendor:
            row.largest_vendor = max(by_vendor, key=by_vendor.get)
            row.largest_amount = by_vendor[row.largest_vendor]
        row.note = " ".join(dict.fromkeys([row.note] + notes)).strip()

    # A document the controller left out changes a figure, so the reason is shown beside that figure.
    for record in payables.set_aside:
        if not record.set_aside.startswith("Excluded by the controller"):
            continue
        label = record.gl_accounts[0] if record.gl_accounts else ""
        key = _code_of(label) or label
        if key in rows:
            amount = f" ({fmt(record.spend)} before HST)" if record.spend is not None else ""
            reason = record.set_aside.rstrip(".") + "."
            rows[key].note = f"{rows[key].note} {record.vendor} {record.number}{amount} is left out of this report. {reason}".strip()

    # Dana's standard rows first, in her order; anything new below them.
    ordered = [rows[key] for key in order if rows[key].standard]
    ordered += sorted((rows[key] for key in order if not rows[key].standard), key=lambda r: (r.code or "zzzz", r.name))
    return ordered


# --------------------------------------------------------------------------- bridge


def _bridge(payables: Payables, ledger: Ledger, profile: Profile, report_spend: Decimal) -> tuple[list[BridgeLine], Decimal]:
    lines: list[BridgeLine] = []
    ledger_spend = sum((p.spend for p in payables.postings), ZERO) + sum((a.spend for a in payables.adjustments), ZERO)
    lines.append(BridgeLine(kind="start", label="Vendor spend booked in the ledger through accounts payable", amount=ledger_spend))

    postings = {p.entry: p for p in payables.postings + payables.adjustments}
    paid_direct = {p.entry for p in payables.direct}
    for record in payables.records:
        posting = postings.get(record.posting_entry or "")
        if posting is None:
            if record.counts_this_month and record.posting_entry in paid_direct:
                lines.append(BridgeLine(
                    kind="adjust", amount=record.spend or ZERO,
                    label=(f"{record.vendor} {record.number}: paid straight from the bank (ledger entry {record.posting_entry}), "
                           "not through accounts payable"),
                ))
            elif record.counts_this_month and record.doc_file:
                lines.append(BridgeLine(kind="adjust", amount=record.spend or ZERO,
                                        label=f"{record.vendor} {record.number}: invoice on file, not yet in the ledger"))
            continue
        difference = (record.spend or ZERO) - posting.spend
        if difference != ZERO:
            lines.append(BridgeLine(
                kind="adjust", amount=difference,
                label=(f"{record.vendor} {record.number}: entered {fmt(abs(difference))} "
                       f"{'too high' if difference < 0 else 'too low'} in the ledger (entry {posting.entry})"),
            ))
    for record in payables.set_aside:
        posting = postings.get(record.posting_entry or "")
        if posting is not None:
            lines.append(BridgeLine(
                kind="adjust", amount=-posting.spend,
                label=f"{record.vendor} {record.number}: in the ledger (entry {posting.entry}) but left out of this report",
                note=record.set_aside,
            ))
    counted = {record.posting_entry for record in payables.records + payables.set_aside}
    for posting in payables.postings:
        if posting.entry in payables.entered_again:
            lines.append(BridgeLine(
                kind="adjust", amount=-posting.spend,
                label=(f"{payables.entered_again[posting.entry]}: entered in the ledger a second time (entry {posting.entry}); "
                       "counted once"),
            ))
    for adjustment in payables.adjustments:
        if adjustment.entry in counted or adjustment.entry in payables.cancelled:
            continue           # an entry and its reversal are both in the ledger figure, and cancel there
        lines.append(BridgeLine(
            kind="adjust", amount=-adjustment.spend,
            label=f"{adjustment.payee}: ledger entry {adjustment.entry} corrects or credits an earlier one, so it is not this month's spend",
            note=adjustment.memo,
        ))
    # Say plainly what the report figure is made of: an item with no invoice on file is in it,
    # taken from its ledger entry, so "from the invoices" alone would overstate the paperwork.
    counted_records = [r for r in payables.records if r.counts_this_month]
    on_file = [r for r in counted_records if r.doc_file]
    no_document = [r for r in counted_records if not r.doc_file]
    makeup = (f"From {len(on_file)} invoice{'s' if len(on_file) != 1 else ''} on file: "
              f"{fmt(sum((r.spend or ZERO for r in on_file), ZERO))}.")
    if no_document:
        listed = "; ".join(f"{r.vendor}, ledger entry {r.posting_entry}" for r in no_document)
        makeup += (f" From the ledger, with no invoice on file yet: "
                   f"{fmt(sum((r.spend or ZERO for r in no_document), ZERO))} ({listed}).")
    lines.append(BridgeLine(kind="end", label="Vendor spend on this report", amount=report_spend, note=makeup))

    # For information: expense booked by journal, never through a vendor invoice.
    payables_entries = {p.entry for p in payables.postings + payables.adjustments + payables.payments + payables.direct}
    known_expense = {leg.account for p in payables.postings for leg in p.expense}
    special = set(profile.bank_accounts) | set(profile.tax_accounts) | {profile.payables_account}
    outside: dict[str, Decimal] = {}
    for line in ledger.lines:
        if line.entry in payables_entries or line.account in special:
            continue
        name = ledger.account_names.get(line.account, "")
        if _NOT_EXPENSE.search(name):
            continue
        if line.account in known_expense or _EXPENSE_WORDS.search(name):
            outside[line.account] = outside.get(line.account, ZERO) + line.amount
    for account, amount in sorted(outside.items()):
        if amount != ZERO:
            lines.append(BridgeLine(
                kind="info", amount=amount,
                label=f"{account} {ledger.account_names.get(account, '')}: booked by journal, not a vendor invoice".strip(),
            ))
    return lines, ledger_spend
