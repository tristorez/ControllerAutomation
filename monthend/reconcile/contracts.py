"""Contract vendors: what each contract says the price is, what was invoiced, and the gap.

The price in force is the latest signed term (original agreement or amendment) effective
for the month the invoice covers. Dana's own contract tab is compared with the contracts,
not trusted in their place.

Invoiced amounts are remembered by the month they cover, and the running variance is worked
out from the contract as it stands today. So a catch-up invoice nets an earlier shortfall
to zero, and a back-dated amendment restates the months it covers.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from ..dates import month_key, parse_date
from ..models import ORIGINAL_AGREEMENT, Contract, Finding, SourceRef
from ..money import ZERO, fmt, parse_money
from ..names import plain, same_vendor, vendor_key
from ..readers.workbook import ContractVendorRow, TrackingWorkbook
from .payables import InvoiceRecord

KEY_DATE_DAYS = 90      # how far ahead a notice deadline is mentioned to the controller
RENEWAL_DAYS = 60       # how far ahead the operating partner's report lists a renewal to decide on

# The ways a contract vendor can be billed above its contract this month. The operating partner
# asked about anything above contract, so the report shows these in red and counts them.
ABOVE_FLAGS = {"price_rise", "extra_charges", "billed_twice"}


class ContractRow(BaseModel):
    """One line of the contract table on the vendor spend report."""

    vendor: str
    covers: str = ""
    term_label: str = ""
    term_effective: dt.date | None = None
    contract_amount: Decimal | None = None       # price in force this month, before tax
    invoiced: Decimal | None = ZERO              # this month's invoices, before tax; None when one could not be read
    variance: Decimal | None = None              # invoiced less contract
    running_variance: Decimal | None = None      # since the tool started tracking this vendor
    months_tracked: int = 0
    paid: Decimal = ZERO                         # paid this month, including tax
    invoice_numbers: list[str] = Field(default_factory=list)
    gl_account: str = ""
    workbook_amount: Decimal | None = None
    contract_file: str | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    note: str = ""
    # How this month stands against the contract. "price_rise": above the price in force with no
    # signed amendment for it. "extra_charges": lines beyond the contract price. "billed_twice": two
    # invoices for one month. "below": under the price in force. "caught_up": off contract this
    # month, but nil with the earlier months. "no_invoice": nothing billed yet. "not_checked": an
    # invoice's amount before tax could not be read, so no difference is stated. Blank: at contract.
    flag: Literal["", "price_rise", "extra_charges", "billed_twice", "below", "caught_up", "no_invoice", "not_checked"] = ""


def _add_months(date: dt.date, months: int) -> dt.date:
    index = date.month - 1 + months
    year, month = date.year + index // 12, index % 12 + 1
    return dt.date(year, month, min(date.day, calendar.monthrange(year, month)[1]))


def amount_before_tax(record: InvoiceRecord) -> Decimal | None:
    """An invoice's amount before tax, to compare with a contract price; None when it cannot be known.

    The subtotal as read; else the total less the tax read, when some tax was read; else the
    linked ledger entry's total less the recoverable tax it booked. Never 0.00 for "not read":
    that would show the whole fee as billed below contract.
    """
    if record.subtotal is not None:
        return record.subtotal
    if record.total is not None and (record.hst or record.other_tax):
        return record.total - record.hst - record.other_tax
    if record.posting_entry and record.ledger_before_tax is not None:
        return record.ledger_before_tax
    return None


def _service_key(record: InvoiceRecord, period_start: dt.date) -> str:
    """The month an invoice covers, as a month key: the month its lines name, else its date's, else this month."""
    return month_key(record.service_month or record.date or period_start)


# The term label of a contract vendor with no contract on file, priced from Dana's contract tab.
_PER_TAB = "Per the workbook's contract tab"


# Steps of a month's run, by name, whose failure Marcus's report must show as "not checked" (report_sheet.py).
NOTICE_DATES_STEP = "looking for contract notice dates"
CONTRACT_STEP = "checking the contract vendors against their contracts"
MERGE_STEP = "combining this month's contracts with those on file"
LETTERS_STEP = "reading vendors' letters about prices"


def check_contracts(
    contracts: list[Contract],
    records: list[InvoiceRecord],
    workbook: TrackingWorkbook | None,
    period_start: dt.date,
    period_end: dt.date,
    history: dict[str, dict[str, str]] | None = None,
    paid_on_earlier: list[tuple[str, str, Decimal]] | None = None,
) -> tuple[list[ContractRow], list[Finding], dict[str, dict[str, str]]]:
    """Build the contract table and its findings.

    ``history`` is what earlier months recorded: vendor key -> {service month -> amount invoiced}.
    The updated history is returned for the month's snapshot. ``paid_on_earlier`` lists what was
    paid this month on invoices from earlier months, as (vendor, invoice number, amount): cash
    paid to a contract vendor this month counts as paid this month whichever invoice it settles.
    """
    history = {vendor: dict(months) for vendor, months in (history or {}).items()}
    findings: list[Finding] = []
    rows: list[ContractRow] = []
    this_month = month_key(period_start)

    tab_rows: list[ContractVendorRow] = list(workbook.contract_vendors) if workbook else []
    order = list(workbook.layout.contract_vendors) if workbook else []

    # Every contract vendor we know of: from the contract files, and from Dana's tab.
    names: list[str] = []
    for name in order + [c.vendor for c in contracts] + [r.vendor for r in tab_rows]:
        if name and not any(same_vendor(name, known) for known in names):
            names.append(name)

    for name in names:
        contract = next((c for c in contracts if same_vendor(c.vendor, name)), None)
        tab = next((r for r in tab_rows if same_vendor(r.vendor, name)), None)
        mine = [r for r in records if r.counts_this_month and same_vendor(r.vendor, name)]
        key = vendor_key(contract.vendor if contract else name)
        row = ContractRow(vendor=name, covers=(contract.covers if contract and contract.covers else (tab.covers if tab else "")),
                          gl_account=tab.gl_account if tab else (mine[0].gl_accounts[0] if mine and mine[0].gl_accounts else ""),
                          workbook_amount=_tab_amount(tab), contract_file=contract.file if contract else None)

        term = contract.rate_for(period_start) if contract else None
        if term is not None:
            row.contract_amount, row.term_label, row.term_effective = term.amount, term.label, term.effective
            row.sources.append(contract.ref(term))
        elif tab is not None and row.workbook_amount is not None:
            row.contract_amount, row.term_label = row.workbook_amount, _PER_TAB
            findings.append(Finding(
                rule="contract_not_on_file", family="contracts", scope="standing", identity=f"contract_not_on_file:{key}",
                facts={"amount": str(row.workbook_amount)},
                title=f"{name}: no contract could be read, so the workbook's amount of {fmt(row.workbook_amount)} was used",
                suggestion="Add the signed contract (and any amendments) to the contracts folder.",
            ))

        # ---- this month's invoices
        amounts = [(record, amount_before_tax(record)) for record in mine]
        # An invoice whose amount before tax is not known leaves the month unchecked, and out of the
        # price history: next month's running difference is then worked out from known months only.
        unread = [record for record, amount in amounts if amount is None]
        months = dict(history.get(key, {})) if unread else history.setdefault(key, {})
        in_month = ZERO
        for record, amount in amounts:
            record.is_contract = True
            row.invoiced += amount or ZERO
            row.paid += sum((a.amount for a in record.payments if period_start <= a.ledger_date <= period_end), ZERO)
            if record.number:
                row.invoice_numbers.append(record.number)
            row.sources.extend(record.sources()[:1])
            if unread:
                continue
            service = _service_key(record, period_start)
            if service == this_month:
                in_month += amount
                continue
            # An invoice for another month (a catch-up or a late bill) is filed under the month it covers.
            months[service] = str(Decimal(months.get(service, "0")) + amount)
        # A vendor that bills in arrears sends this month's bill next month: when every invoice this month
        # covers an earlier month, this month is not yet billed, not billed at nothing. With no invoice at
        # all, this month counts as nothing billed, as before.
        if not unread and (any(_service_key(record, period_start) == this_month for record in mine) or not mine):
            months[this_month] = str(in_month)

        if unread:
            row.invoiced = None          # shown blank: part of it is not known, and 0.00 would say nothing was billed
        if row.contract_amount is not None:
            row.variance = None if unread else row.invoiced - row.contract_amount
            for record in mine:
                record.contract_amount = row.contract_amount
                record.contract_variance = row.variance if len(mine) == 1 else None
            if contract is not None:
                running = ZERO
                for month, amount in months.items():
                    year, number = (int(part) for part in month.split("-"))
                    rate = contract.rate_for(dt.date(year, number, 1))
                    if rate is not None:
                        running += Decimal(amount) - rate.amount
                row.running_variance = running
                row.months_tracked = len(months)

        findings.extend(_row_findings(row, contract, tab, mine, period_start, period_end, key, unread))
        earlier = [(number, amount) for vendor, number, amount in (paid_on_earlier or []) if same_vendor(vendor, name)]
        if earlier:
            row.paid += sum((amount for _, amount in earlier), ZERO)
            listed = ", ".join(f"{number} ({fmt(amount)})" for number, amount in earlier)
            row.note = (row.note + f" Paid this month includes {listed} from an earlier month.").strip()
        rows.append(row)

    for contract in contracts:
        for problem in contract.problems:
            findings.append(Finding(
                rule="contract_reading", family="contracts", scope="document",
                identity=f"contract_reading:{vendor_key(contract.vendor) or contract.file}:{problem[:40]}",
                title=f"{contract.vendor or contract.file}: {problem}",
                suggestion="Check the contract by eye; its amounts feed the report.",
                sources=[SourceRef(kind="file", file=contract.file)],
            ))
    return rows, findings, history


def _tab_amount(tab: ContractVendorRow | None) -> Decimal | None:
    if tab is None:
        return None
    return tab.amended_amount if tab.amended_amount is not None else tab.monthly_amount


def _row_findings(row: ContractRow, contract: Contract | None, tab: ContractVendorRow | None, mine: list[InvoiceRecord],
                  period_start: dt.date, period_end: dt.date, key: str, unread: list[InvoiceRecord] | None = None) -> list[Finding]:
    findings: list[Finding] = []
    name = row.vendor
    amendment = row.term_label not in {"", ORIGINAL_AGREEMENT, _PER_TAB}

    # Dana's tab against the contract itself.
    if contract is not None and tab is not None and row.contract_amount is not None and row.workbook_amount != row.contract_amount:
        findings.append(Finding(
            rule="contract_tab_out_of_date", family="contracts", scope="standing", severity="info",
            identity=f"contract_tab_out_of_date:{key}",
            facts={"tab": str(row.workbook_amount), "contract": str(row.contract_amount)},
            title=(f"{name}: the workbook's contract tab shows {fmt(row.workbook_amount)} a month, but {row.term_label} "
                   f"makes it {fmt(row.contract_amount)} from {row.term_effective:%b %d, %Y}"),
            detail="The contract tab in the completed workbook has been updated to match the signed document.",
            sources=row.sources[:1],
        ))

    if not mine:
        if row.contract_amount is not None:
            findings.append(Finding(
                rule="contract_no_invoice", family="contracts", scope="month", for_marcus=True,
                identity=f"contract_no_invoice:{key}:{month_key(period_start)}",
                facts={"contract": str(row.contract_amount)}, amount=row.contract_amount,
                title=f"{name}: no invoice this month (contract price {fmt(row.contract_amount)})",
                detail="The service is under contract, so this cost is still to come.",
                suggestion="Ask the vendor for the invoice. If the service was provided this month, the contract amount may need accruing.",
                sources=row.sources[:1],
            ))
        row.note = "No invoice received this month."
        row.flag = "no_invoice"
        return findings

    months_billed: dict[str, list[InvoiceRecord]] = {}
    for record in mine:
        months_billed.setdefault(_service_key(record, period_start), []).append(record)
    doubled = {month: recs for month, recs in months_billed.items() if len(recs) > 1}
    for month, recs in doubled.items():
        before_tax = [amount_before_tax(r) for r in recs]
        findings.append(Finding(
            rule="contract_billed_twice", family="contracts", scope="month", for_marcus=True,
            identity=f"contract_billed_twice:{key}:{month}",
            facts={"invoices": ",".join(r.number for r in recs)},
            amount=None if None in before_tax else sum(before_tax, ZERO),
            title=f"{name}: {len(recs)} invoices cover {month} ({', '.join(r.number for r in recs)})",
            suggestion="Check with the vendor whether both stand. If only one does, a credit for the other is due.",
            sources=[ref for r in recs for ref in r.sources()[:1]],
        ))

    if unread:
        row.flag = "not_checked"
        named = [r.number or (r.doc_file or "").rsplit("/", 1)[-1] or "with no number" for r in unread]
        which = f"invoice {named[0]}" if len(named) == 1 else "invoices " + ", ".join(named[:-1]) + f" and {named[-1]}"
        row.note = f"Not checked: the amount before tax could not be read from {which}."
        return findings

    if row.variance is None or row.variance == ZERO:
        if amendment and row.variance == ZERO:
            row.note = f"In line with {row.term_label} ({fmt(row.contract_amount)} from {row.term_effective:%b %d, %Y})."
        return findings

    extras = _extra_lines(mine, row.contract_amount, contract)
    if row.running_variance == ZERO and row.months_tracked > 1:
        # This month is off contract, but it puts right an earlier month: over the months tracked, nothing is over or under.
        direction = "above" if row.variance > 0 else "below"
        row.flag = "caught_up"
        row.note = (f"Catch-up for an earlier month: {fmt(abs(row.variance))} {direction} the contract price this month, and "
                    f"over {row.months_tracked} months the vendor has billed exactly the contract amount.")
        findings.append(Finding(
            rule="contract_caught_up", family="contracts", scope="standing", severity="info", for_marcus=True,
            identity=f"contract_variance:{key}",
            facts={"contract": str(row.contract_amount), "invoiced": str(row.invoiced), "running": "0.00"},
            amount=abs(row.variance),
            title=(f"{name}: invoiced {fmt(row.invoiced)} against {fmt(row.contract_amount)} this month; with earlier months "
                   "it nets to the contract price"),
            detail=(extras + " " if extras else "") + f"Running total over {row.months_tracked} months: nil.",
            sources=row.sources,
        ))
        return findings
    running = ""
    if row.running_variance is not None and row.months_tracked > 1:
        running = f" Running total over {row.months_tracked} months: {fmt(row.running_variance)}."
    rule = (contract.change_rule if contract and contract.change_rule else "")
    if row.variance > 0:
        on_file = (f"No signed amendment for {fmt(row.invoiced)} is on file. The contract says: \"{rule}\""
                   if rule else "No signed amendment for this price is on file.")
        if doubled:
            row.flag = "billed_twice"
            billed = "; ".join(f"{len(recs)} invoices cover {month} ({', '.join(r.number for r in recs)})"
                               for month, recs in doubled.items())
            row.note = f"Above contract by {fmt(row.variance)}: {billed}."
        elif extras:
            row.flag = "extra_charges"
            row.note = f"Above contract by {fmt(row.variance)}. {extras}"
        else:
            # The price itself has gone up, and nothing signed says it may. What the operating
            # partner needs is the gap and what it adds up to over a year if it carries on.
            row.flag = "price_rise"
            waiting = [term for term in (contract.unsigned if contract else []) if term.amount == row.invoiced]
            row.note = (f"Price rise without a signed amendment: {fmt(row.variance)} a month above contract "
                        f"({fmt(row.variance * 12)} a year if it continues)."
                        + (f" {waiting[0].label} is on file but not signed by both parties." if waiting else "")
                        + running)
        findings.append(Finding(
            rule="above_contract", family="contracts", scope="standing", for_marcus=True,
            identity=f"contract_variance:{key}",
            facts={"contract": str(row.contract_amount), "invoiced": str(row.invoiced)}, amount=row.variance,
            # Named for what it is wherever it is listed, not only when the controller's note explains it.
            title=(f"{name}: " + ("a price rise with no signed amendment, " if row.flag == "price_rise" else "")
                   + f"invoiced {fmt(row.invoiced)} against a contract price of {fmt(row.contract_amount)} "
                   f"({fmt(row.variance)} above)"),
            detail=(on_file + (f" {extras}" if extras else "") + running).strip(),
            suggestion=("If the new price was agreed, a signed amendment would settle it. If it was not, the vendor could be "
                        "asked to bill at the contract price and credit the difference."),
            sources=row.sources,
        ))
    else:
        since = f" in force from {row.term_effective:%b %d, %Y}" if amendment and row.term_effective else ""
        row.flag = "below"
        row.note = (f"Billed {fmt(-row.variance)} below {row.term_label}{since}. Expect a catch-up invoice."
                    if amendment else f"Below contract by {fmt(-row.variance)}.")
        findings.append(Finding(
            rule="below_contract", family="contracts", scope="standing", for_marcus=True,
            identity=f"contract_variance:{key}",
            facts={"contract": str(row.contract_amount), "invoiced": str(row.invoiced)}, amount=-row.variance,
            title=(f"{name}: invoiced {fmt(row.invoiced)} against {fmt(row.contract_amount)}{since} "
                   f"({fmt(-row.variance)} below)"),
            detail=((f"{row.term_label} raised the price and the vendor has billed the old amount. " if amendment else "")
                    + "A catch-up invoice is likely." + running),
            suggestion=(f"If the contract price is in force, an accrual of {fmt(-row.variance)} would bring the month to the "
                        "contract cost. The difference may come on a later invoice."),
            sources=row.sources,
        ))

    return findings


def _extra_lines(mine: list[InvoiceRecord], contract_amount: Decimal | None, contract: Contract | None) -> str:
    """Name the invoice lines that take a contract vendor's bill past the contract price."""
    lines = [line for record in mine for line in record.lines if line.amount]
    if len(lines) <= 1 or contract_amount is None:
        return ""
    base = min(lines, key=lambda line: abs((line.amount or ZERO) - contract_amount))
    others = [line for line in lines if line is not base]
    if not others:
        return ""
    described = "; ".join(f"{line.description} {fmt(line.amount)}" for line in others[:3])
    text = f"Extra lines beyond the contract price: {described}."
    if contract:
        for item in contract.included_items:
            words = set(re.findall(r"[a-z]{5,}", item.lower()))
            if any(words & set(re.findall(r"[a-z]{5,}", line.description.lower())) for line in others):
                text += f" The contract includes at no extra charge: \"{item.rstrip('.')}\"."
                break
    return text


def _term_end(contract: Contract, period_end: dt.date) -> dt.date | None:
    """The last day of the fixed term running at month-end, renewals rolled forward; None if there is no such term."""
    if not contract.terms or not contract.initial_term_months:
        return None
    start = min(term.effective for term in contract.terms)
    term_end = _add_months(start, contract.initial_term_months) - dt.timedelta(days=1)
    while term_end < period_end and contract.renewal_months:
        term_end = _add_months(term_end + dt.timedelta(days=1), contract.renewal_months) - dt.timedelta(days=1)
    return term_end if term_end >= period_end else None


def _notice_deadline(contract: Contract, period_end: dt.date) -> tuple[dt.date, dt.date] | None:
    """The end of the fixed term running at month-end and the last day to give notice; None with no notice period or no such term."""
    if not contract.notice_days:
        return None
    term_end = _term_end(contract, period_end)
    if term_end is None:
        return None
    return term_end, term_end - dt.timedelta(days=contract.notice_days)


class Renewal(BaseModel):
    """A fixed-term contract that renews unless notice is given, and the last day to give it."""

    vendor: str
    deadline: dt.date                    # the last day notice can be given
    term_end: dt.date
    renewal_months: int
    monthly: Decimal | None = None       # the price in force at month-end, before tax
    contract_file: str = ""

    @property
    def yearly(self) -> Decimal | None:
        """A year at the price in force."""
        return self.monthly * 12 if self.monthly is not None else None


def renewals_due(contracts: list[Contract], period_end: dt.date, within_days: int = RENEWAL_DAYS) -> list[Renewal]:
    """Fixed-term contracts that renew unless notice is given, whose last day for notice falls within
    ``within_days`` of month-end, soonest first. A contract with no fixed term, or one that simply ends,
    is not one: there is no renewal to decide on."""
    due: list[Renewal] = []
    for contract in contracts:
        dates = _notice_deadline(contract, period_end) if contract.renewal_months else None
        if dates is None:
            continue
        term_end, deadline = dates
        if not (0 <= (deadline - period_end).days <= within_days):
            continue
        current = contract.rate_for(period_end)
        due.append(Renewal(vendor=contract.vendor, deadline=deadline, term_end=term_end,
                           renewal_months=contract.renewal_months, monthly=current.amount if current else None,
                           contract_file=contract.file))
    return sorted(due, key=lambda renewal: (renewal.deadline, renewal.vendor))


def key_date_findings(contracts: list[Contract], period_end: dt.date) -> list[Finding]:
    """Notice deadlines coming up: when a contract renews unless someone says otherwise."""
    findings: list[Finding] = []
    for contract in contracts:
        dates = _notice_deadline(contract, period_end)
        if dates is None:
            continue
        term_end, deadline = dates
        days = (deadline - period_end).days
        if not (0 <= days <= KEY_DATE_DAYS):
            continue
        current = contract.rate_for(period_end)
        renewal = (f"renews for {contract.renewal_months} months" if contract.renewal_months else "ends")
        findings.append(Finding(
            rule="contract_notice_date", family="contracts", scope="standing", severity="info", for_marcus=True,
            identity=f"contract_notice_date:{vendor_key(contract.vendor)}:{deadline}",
            facts={"deadline": str(deadline)}, amount=current.amount if current else None,
            title=(f"{contract.vendor}: the current term ends {term_end:%b %d, %Y} and {renewal} unless notice is given "
                   f"by {deadline:%b %d, %Y}"),
            detail=(f"{contract.notice_days} days' notice is required. "
                    + (f"The price in force is {fmt(current.amount)} a month." if current else "")),
            suggestion="Whether to renew, renegotiate or give notice needs deciding before the notice date.",
            sources=[contract.ref()],
        ))
    return findings


# --------------------------------------------------------------------------- notices of a new price


_NEW_PRICE = re.compile(r"\$\s?([\d,]+\.\d{2})\s*(?:per|a|/|each)\s*month", re.IGNORECASE)
_FROM_DATE = re.compile(r"\b(?:from|effective|starting|beginning|as of)\s+([A-Za-z]+\.? \d{1,2},? \d{4})", re.IGNORECASE)
_NOTICE_BY = re.compile(r"notice[^.]{0,80}?\bby\s+([A-Z][a-z]+\.? \d{1,2},? \d{4})", re.IGNORECASE)


def price_notices(papers: list[tuple[str, str]], contracts: list[Contract], period_end: dt.date) -> list[Finding]:
    """A contract vendor's letter announcing a new price: raised, but never applied.

    Every contract here changes price only by an amendment signed by both parties, so a letter
    is a proposal. It still matters: the new price is coming, and a renewal letter usually sets
    a date by which notice must be given to avoid it.
    """
    findings: list[Finding] = []
    for name, text in papers:
        flat = plain(text)
        contract = next((c for c in contracts if c.vendor and plain(c.vendor) in flat), None)
        if contract is None:
            continue
        current = contract.rate_for(period_end)
        prices = [parse_money(m.group(1)) for m in _NEW_PRICE.finditer(text)]
        new = next((p for p in prices if p is not None and (current is None or p != current.amount)), None)
        if new is None:
            continue
        starts = _FROM_DATE.search(text)
        start = parse_date(starts.group(1)) if starts else None
        deadline_match = _NOTICE_BY.search(text)
        deadline = parse_date(deadline_match.group(1)) if deadline_match else None
        detail = [f"{name} says the price becomes {fmt(new)} a month" + (f" from {start:%b %d, %Y}" if start else "") + "."]
        if current is not None:
            detail.append(f"The contract price is {fmt(current.amount)} ({current.label}). A letter is not a signed "
                          "amendment, so that price stays until one is signed.")
        if deadline is not None:
            soon = deadline <= period_end + dt.timedelta(days=15)
            detail.append(f"Notice must reach them by {deadline:%b %d, %Y}"
                          + (", which falls at this month-end: decide now." if soon else "."))
        findings.append(Finding(
            rule="price_change_notice", family="contracts", scope="document",
            identity=f"price_change_notice:{vendor_key(contract.vendor)}:{new}",
            facts={"new": str(new), "from": str(start or ""), "deadline": str(deadline or "")},
            amount=new,
            title=(f"{contract.vendor}: a letter announces a new price of {fmt(new)} a month"
                   + (f" from {start:%b %d, %Y}" if start else "")),
            detail=" ".join(detail),
            suggestion=("The choice is between accepting the new price and giving notice. If it is accepted, a copy of the "
                        "amendment signed by both parties belongs in the contracts folder."),
            sources=[SourceRef(kind="file", file=name)],
            for_marcus=True,
        ))
    return findings
