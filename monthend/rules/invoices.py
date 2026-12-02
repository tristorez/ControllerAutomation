"""Checks on the invoice documents themselves."""

from __future__ import annotations

import re
from decimal import Decimal

from .. import currency
from ..dates import parse_date

from ..models import Finding, InvoiceDoc, Ledger, SourceRef
from ..money import ZERO, fmt, percent_of
from ..names import plain, same_payee, same_vendor, vendor_key
from ..profile import Profile
from ..readers.workbook import TrackingWorkbook
from ..reconcile.payables import InvoiceRecord, Payables, norm_number
from ..text import file_name

_POSTCODE = re.compile(r"\b([A-Z]\d[A-Z])\s?(\d[A-Z]\d)\b")
_STREET = re.compile(r"\b(\d{1,5}\s+[A-Z]+(?:\s+[A-Z]+)?\s+(?:ROW|STREET|ST|ROAD|RD|AVENUE|AVE|DRIVE|DR|LANE|LN|WAY|BLVD|BOULEVARD|COURT|CRESCENT))\b")
_RISKY_NOTE = re.compile(r"do not pay|don.?t pay|void|disput|hold|duplicate|cancel|wrong|incorrect|short ?pay|credit|overcharg|not received|return", re.IGNORECASE)
_BANK_CHANGE = re.compile(r"new bank(?:ing)? (?:details|account|information)|chang\w+ (?:of|to|in)? ?(?:our )?bank|updated (?:bank|payment|remittance) (?:details|information|instructions)|remit (?:payment )?to (?:our )?new", re.IGNORECASE)
_LATE_FEE = re.compile(r"\blate (?:payment )?(?:fee|charge|penalt)|\binterest on (?:overdue|past due)|\boverdue (?:interest|charge|fee)|\bfinance charge", re.IGNORECASE)
_PERIOD = re.compile(
    r"([A-Z][a-z]{2,8}\.? \d{1,2},? \d{4})\s*(?:to|through|until|-|\u2013)\s*([A-Z][a-z]{2,8}\.? \d{1,2},? \d{4})")
_A_YEAR = re.compile(r"\b(annual|yearly|12[- ]month|twelve[- ]month)\b", re.IGNORECASE)
_HST_PERCENT = 13                # Ontario


def _announces_bank_change(text: str) -> bool:
    """A change of banking details is announced, not denied ('we have not changed our banking details')."""
    for match in _BANK_CHANGE.finditer(text):
        before = text[max(0, match.start() - 30):match.start()].lower()
        if not re.search(r"\b(not|never|no)\b|n't", before):
            return True
    return False


_NOT_INVOICE = {
    "statement_of_account": "a statement of account, not an invoice",
    "reminder": "a payment reminder, not an invoice",
    "quote": "a quote or estimate, not an invoice",
    "receipt": "a receipt, not an invoice",
    "other": "not an invoice",
}


def split_duplicates(documents: list[InvoiceDoc]) -> tuple[list[InvoiceDoc], list[Finding]]:
    """The same invoice supplied twice (a PDF and a photo of it, say) is counted once."""
    kept: list[InvoiceDoc] = []
    findings: list[Finding] = []
    seen: dict[tuple[str, str], InvoiceDoc] = {}
    for doc in documents:
        key = (vendor_key(doc.vendor), norm_number(doc.number))
        if not key[1] or doc.kind not in {"invoice", "credit_note"}:
            kept.append(doc)
            continue
        twin = seen.get(key) or next((d for k, d in seen.items() if k[1] == key[1] and same_vendor(d.vendor, doc.vendor)), None)
        if twin is None:
            seen[key] = doc
            kept.append(doc)
            continue
        if twin.total == doc.total:
            findings.append(Finding(
                rule="same_invoice_twice", family="invoices", scope="document", severity="info",
                identity=f"same_invoice_twice:{key[0]}:{key[1]}",
                title=f"{doc.vendor} {doc.number} is in the folder twice ({twin.file} and {doc.file}); counted once",
                sources=[twin.ref(), doc.ref()],
            ))
        else:
            findings.append(Finding(
                rule="same_number_different_amount", family="invoices", scope="document",
                identity=f"same_number_different_amount:{key[0]}:{key[1]}",
                facts={"first": str(twin.total), "second": str(doc.total)},
                amount=abs((doc.total or ZERO) - (twin.total or ZERO)),
                title=(f"{doc.vendor} {doc.number}: two documents carry this number with different totals "
                       f"({fmt(twin.total)} in {twin.file}, {fmt(doc.total)} in {doc.file})"),
                detail=f"{twin.file} was counted. The other may be a revised invoice.",
                suggestion="Ask the vendor which one stands. The other can then be left out with a reason.",
                sources=[twin.ref(), doc.ref()],
            ))
    return kept, findings


def documents_for_other_clinics(documents: list[InvoiceDoc], profile: Profile) -> dict[str, str]:
    """Documents whose bill-to names a different clinic: file -> reason. Used to set them aside before the month is added up."""
    _learn_addresses(documents, profile)
    return {
        doc.file: f"Addressed to another clinic: \"{doc.bill_to}\"."
        for doc in documents
        if doc.kind in {"invoice", "credit_note"} and _bill_to_status(doc, profile) == "other_clinic"
    }


def invoice_findings(
    documents: list[InvoiceDoc],
    payables: Payables,
    profile: Profile,
    ledger: Ledger,
    texts: dict[str, str],
    single_readings: list[str],
    workbook: TrackingWorkbook | None,
    read_alone: list[str] = (),
) -> list[Finding]:
    findings: list[Finding] = []
    records_by_file = {r.doc_file: r for r in payables.records + payables.set_aside if r.doc_file}
    _learn_addresses(documents, profile)

    for doc in documents:
        record = records_by_file.get(doc.file)
        short = file_name(doc.file)
        who = f"{(record.vendor if record else doc.vendor) or short} {doc.number}".strip()

        text = texts.get(doc.file, "")
        if _announces_bank_change(text):
            paid_since = [payment for payment in payables.payments if doc.vendor and doc.date and payment.date >= doc.date
                          and (same_vendor(doc.vendor, payment.payee) or vendor_key(doc.vendor) == vendor_key(payment.payee))]
            findings.append(Finding(
                rule="bank_details_changed", family="invoices", scope="document",
                identity=f"bank_details_changed:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                title=f"{who}: {'the invoice' if doc.kind in {'invoice', 'credit_note'} else 'a letter in the folder'} announces new bank details",
                detail=("Changed payment details are a common fraud. " + (
                    "Paid since then: " + "; ".join(f"{fmt(p.amount)} on {p.date:%b %d} ({p.memo})" for p in paid_since)
                    + ". Check with the vendor that it arrived." if paid_since else "")).strip(),
                suggestion="Confirm the change by phoning the vendor on a number you already hold before paying.",
                sources=[doc.ref()],
            ))

        if doc.kind in _NOT_INVOICE:
            findings.append(Finding(
                rule="not_an_invoice", family="invoices", scope="document",
                severity="action" if doc.kind == "reminder" else "info",
                identity=f"not_an_invoice:{doc.short_id or doc.file}",
                title=f"{short} is {_NOT_INVOICE[doc.kind]} ({doc.vendor or 'vendor not read'}); it was not logged",
                suggestion=("Check the reminder against what has been paid." if doc.kind == "reminder" else ""),
                sources=[doc.ref()],
            ))
            continue

        if doc.problems:
            findings.append(Finding(
                rule="reading_not_reliable", family="invoices", scope="document",
                identity=f"reading_not_reliable:{doc.short_id or doc.file}",
                facts={"problems": " ".join(doc.problems)},
                title=f"{who}: the document could not be read reliably ({short})",
                detail=" ".join(doc.problems) + (
                    " The amounts in the log come from the ledger entry." if record and record.amounts_from == "ledger" else ""),
                suggestion="Check this document by eye and correct the log row if needed.",
                sources=[doc.ref()],
            ))

        if doc.kind == "expense_claim":
            if doc.missing_receipts:
                findings.append(Finding(
                    rule="receipt_missing", family="invoices", scope="document",
                    identity=f"receipt_missing:{vendor_key(doc.vendor)}:{doc.short_id or doc.file}",
                    facts={"items": "; ".join(doc.missing_receipts)},
                    title=f"{who}: the expense claim has no receipt for {'; '.join(doc.missing_receipts)}",
                    detail="Without a receipt the expense is unsupported, and no HST can be claimed on it.",
                    suggestion="Ask for a replacement receipt, or a note signed by the approver, and keep it with the claim.",
                    sources=[doc.ref()],
                ))
            continue

        status = _bill_to_status(doc, profile)
        if status == "other_clinic":
            booked_here = record is not None and record.counts_this_month
            findings.append(Finding(
                rule="wrong_clinic", family="invoices", scope="document",
                identity=f"wrong_clinic:{vendor_key(doc.vendor)}:{norm_number(doc.number) or doc.file}",
                amount=abs(doc.total) if doc.total is not None else None,
                title=(f"{who}: addressed to a different clinic" + (
                    ", but entered in this clinic's ledger" if booked_here else "; set aside and not counted")),
                detail=f"Bill-to reads: \"{doc.bill_to}\". This month is for {profile.clinic}.",
                suggestion=("If it is not this clinic's, leaving it out with a reason makes the tool suggest the reversing "
                            "entry." if booked_here
                            else "Pass it to the clinic it belongs to."),
                sources=[doc.ref()],
            ))
        elif status == "ours" and doc.bill_to and profile.entity:
            first = plain(doc.bill_to.split(",")[0]).split()
            company = [w for w in plain(profile.entity).split() if len(w) > 3 and w not in {"GROUP", "VETERINARY", "INC"}]
            if company and set(first) & profile.clinic_words() and not set(first) & set(company):
                findings.append(Finding(
                    rule="billed_to_other_name", family="invoices", scope="document", severity="info",
                    identity=f"billed_to_other_name:{vendor_key(doc.vendor)}:{norm_number(doc.number) or doc.file}",
                    title=f"{who}: billed to \"{doc.bill_to.split(',')[0].strip()}\", not {profile.entity}",
                    detail=f"Bill-to reads: \"{doc.bill_to}\". The address is the clinic's, so it is counted here.",
                    suggestion=f"Ask the vendor to bill {profile.entity}: the HST is claimed in the company's name.",
                    sources=[doc.ref()],
                ))
        elif status == "unknown":
            findings.append(Finding(
                rule="bill_to_not_confirmed", family="invoices", scope="document", severity="info",
                identity=f"bill_to_not_confirmed:{vendor_key(doc.vendor)}:{norm_number(doc.number) or doc.file}",
                title=f"{who}: could not confirm it is for {profile.clinic}",
                detail=f"Bill-to reads: \"{doc.bill_to or 'not read'}\".",
                sources=[doc.ref()],
            ))

        home = profile.currency
        if doc.currency != home:
            findings.append(_foreign_currency(doc, record, who, home))
        elif doc.currency_note:
            # Read as the clinic's own currency, but something on the page suggests another.
            findings.append(Finding(
                rule="currency_unclear", family="invoices", scope="document", severity="info",
                identity=f"currency_unclear:{vendor_key(doc.vendor)}:{norm_number(doc.number) or doc.file}",
                title=f"{who}: check which currency it is billed in",
                detail=doc.currency_note,
                suggestion=(f"If it is billed in another currency, the amount to count is what was paid in {home}: "
                            "check the ledger entry against the bank."),
                sources=[doc.ref()],
            ))
        if doc.previous_balance and doc.previous_balance > 0:
            findings.append(Finding(
                rule="previous_balance_unpaid", family="invoices", scope="document",
                identity=f"previous_balance_unpaid:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                facts={"previous": str(doc.previous_balance)}, amount=doc.previous_balance,
                title=f"{who}: the bill shows an unpaid previous balance of {fmt(doc.previous_balance)}",
                suggestion="Check last month's payment reached the vendor.",
                sources=[doc.ref()],
            ))
        late = [line for line in doc.lines if _LATE_FEE.search(line.description)]
        if late:
            amount = sum((line.amount or ZERO for line in late), ZERO)
            findings.append(Finding(
                rule="late_fee", family="invoices", scope="document",
                identity=f"late_fee:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                facts={"amount": str(amount)}, amount=amount,
                title=f"{who}: includes a late-payment charge of {fmt(amount)}",
                suggestion="An avoidable cost. Ask the vendor to waive it if the payment was on time.",
                sources=[doc.ref()],
            ))
        if doc.annotations:
            risky = any(_RISKY_NOTE.search(note) for note in doc.annotations)
            findings.append(Finding(
                rule="handwritten_note", family="invoices", scope="document", severity="action" if risky else "info",
                identity=f"handwritten_note:{vendor_key(doc.vendor)}:{norm_number(doc.number) or doc.file}",
                facts={"note": " | ".join(doc.annotations)},
                title=f"{who}: there is a handwritten or stuck-on note on the document",
                detail=" ".join(doc.annotations),
                suggestion="Read the note before paying; it may change what is owed." if risky else "",
                sources=[doc.ref()],
            ))
        hst = [tax for tax in doc.taxes if tax.kind == "HST" and tax.amount]
        if doc.kind == "invoice" and len(doc.taxes) == 1 and hst and doc.subtotal and doc.subtotal > 0:
            expected = percent_of(doc.subtotal, _HST_PERCENT)
            over = hst[0].amount - expected
            if over > Decimal("0.02"):
                findings.append(Finding(
                    rule="tax_overcharged", family="invoices", scope="document",
                    identity=f"tax_overcharged:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                    facts={"tax": str(hst[0].amount), "expected": str(expected)}, amount=over,
                    title=f"{who}: HST of {fmt(hst[0].amount)} is more than 13% of {fmt(doc.subtotal)} ({fmt(expected)})",
                    detail=f"{fmt(over)} too much tax is charged. Only the correct 13% can be claimed back.",
                    suggestion="Ask the vendor for a corrected invoice before paying it.",
                    sources=[doc.ref()],
                ))
        if any(tax.kind == "QST" for tax in doc.taxes):
            qst = sum((tax.amount or ZERO for tax in doc.taxes if tax.kind == "QST"), ZERO)
            findings.append(Finding(
                rule="quebec_tax_charged", family="invoices", scope="document",
                identity=f"quebec_tax_charged:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                facts={"qst": str(qst)}, amount=qst,
                title=f"{who}: charges Quebec sales tax (QST/TVQ) of {fmt(qst)} to an Ontario clinic",
                detail=("Goods delivered to Ontario carry 13% HST. QST cannot be claimed back here, so as billed it is a "
                        "cost; only the GST is recoverable."),
                suggestion="Ask the vendor to reissue the invoice with 13% HST.",
                sources=[doc.ref()],
            ))
        for line in doc.lines:
            months = _months_covered(line.description)
            if months >= 3 and line.amount and abs(line.amount) >= Decimal("200"):
                findings.append(Finding(
                    rule="covers_several_months", family="invoices", scope="document",
                    identity=f"covers_several_months:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                    facts={"months": str(months), "amount": str(line.amount)}, amount=abs(line.amount),
                    title=f"{who}: {fmt(line.amount)} covers {months} months, not just this one",
                    detail=f"\"{line.description}\". Booked in full this month, it overstates this month's spend.",
                    suggestion=(f"It could be booked as a prepaid expense, at {fmt(line.amount / months)} a month over the "
                                f"{months} months it covers."),
                    sources=[doc.ref()],
                ))
                break
        known = profile.vendor(record.vendor if record else doc.vendor)
        if known and known.tax_number and doc.vendor_tax_number and known.tax_number != doc.vendor_tax_number:
            findings.append(Finding(
                rule="tax_number_changed", family="invoices", scope="document",
                identity=f"tax_number_changed:{vendor_key(doc.vendor)}",
                facts={"was": known.tax_number, "now": doc.vendor_tax_number},
                title=f"{who}: the vendor's GST/HST number differs from earlier invoices",
                detail=f"Earlier: {known.tax_number}. This invoice: {doc.vendor_tax_number}.",
                suggestion="Confirm the invoice is genuine before paying.",
                sources=[doc.ref()],
            ))
        if doc.recoverable_tax > Decimal("5") and not doc.vendor_tax_number:
            findings.append(Finding(
                rule="tax_number_missing", family="invoices", scope="document", severity="info",
                identity=f"tax_number_missing:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                title=f"{who}: charges {fmt(doc.recoverable_tax)} of tax but shows no GST/HST registration number",
                detail="The tax may not be recoverable without the vendor's number on the invoice.",
                sources=[doc.ref()],
            ))

    for record in payables.set_aside:
        if record.set_aside.startswith("Addressed to another clinic") or record.set_aside.startswith("This is the invoice for"):
            continue        # already reported, under its own heading
        if record.set_aside.startswith("Excluded by the controller"):
            findings.append(Finding(
                rule="document_excluded", family="invoices", scope="document", severity="info", for_marcus=True,
                identity=f"document_excluded:{record.key}",
                amount=abs(record.total) if record.total is not None else None,
                title=f"{record.vendor} {record.number} ({fmt(record.total)}) is left out of this month. {record.set_aside}",
                sources=record.sources(),
            ))
            continue
        findings.append(Finding(
            rule="invoice_set_aside", family="invoices", scope="document",
            identity=f"invoice_set_aside:{record.key}",
            amount=abs(record.total) if record.total is not None else None,
            title=f"{record.vendor} {record.number}: not counted in this month ({fmt(record.total)})",
            detail=record.set_aside,
            suggestion="If it was never recorded, enter it in the month it belongs to.",
            sources=record.sources(),
        ))

    findings.extend(_against_vendor_statements(documents, payables))
    findings.extend(_likely_duplicates(payables.records))
    findings.extend(_against_danas_log(payables.records, workbook, ledger))

    read_once = read_once_note(single_readings, list(read_alone), ledger.period_end)
    if read_once is not None:
        findings.append(read_once)
    return findings


def _foreign_currency(doc: InvoiceDoc, record: InvoiceRecord | None, who: str, home: str) -> Finding:
    """An invoice billed in another currency: counted at what the ledger paid in the clinic's own, or flagged if it cannot be.

    A ledger entry with the very figure the invoice prints has not been converted: 1,000.00 US
    dollars is not 1,000.00 Canadian dollars.
    """
    identity = f"foreign_currency:{vendor_key(doc.vendor)}:{norm_number(doc.number)}"
    converted = record is not None and record.amounts_from == "ledger" and record.posting_entry
    doubt = f" {doc.currency_note}" if doc.currency_note else ""
    if converted:
        return Finding(
            rule="foreign_currency", family="invoices", scope="document", severity="info", identity=identity,
            title=(f"{who}: billed in {doc.currency} ({fmt(doc.total)}); the log uses the {home} {fmt(record.total)} the "
                   f"ledger paid (entry {record.posting_entry})"),
            detail=doubt.strip(), sources=[doc.ref()],
        )
    if record is not None and record.posting_entry and doc.total is not None and record.total == doc.total:
        return Finding(
            rule="foreign_currency", family="invoices", scope="document", identity=identity,
            title=(f"{who}: billed in {doc.currency} {fmt(doc.total)}, and ledger entry {record.posting_entry} books the "
                   f"same figure in {home}: it looks unconverted"),
            detail=(f"{fmt(doc.total)} {currency.name(doc.currency)} is not {fmt(doc.total)} {currency.name(home)}. "
                    "The amounts shown are the invoice's." + doubt),
            suggestion=(f"Check the entry against what the bank paid. If it was booked at the invoice's figure, it can be "
                        f"corrected to the {home} amount paid."),
            amount=doc.total, sources=[doc.ref()],
        )
    return Finding(
        rule="foreign_currency", family="invoices", scope="document", identity=identity,
        title=f"{who}: billed in {doc.currency}; amounts are shown as printed, not converted",
        detail=doubt.strip(),
        suggestion=f"Enter the amount actually paid in {currency.name(home)}.",
        sources=[doc.ref()],
    )


def read_once_note(single_readings: list[str], read_alone: list[str], period_end) -> Finding | None:
    """The scans and photos read once only, with what to do about them.

    ``single_readings`` missed a second reading that an AI key would give. ``read_alone`` are
    read on this computer only, on purpose (a file of several invoices, a scanned expense
    claim form), so an AI key would not change them, and they are the ones to check by eye.
    """
    once = sorted([*single_readings, *read_alone])
    if not once:
        return None
    detail = "Files: " + ", ".join(once) + ". Their arithmetic was still checked."
    if read_alone:
        one = len(read_alone) == 1
        detail += (f" {', '.join(sorted(read_alone))} {'is' if one else 'are'} read on this computer only, on purpose, "
                   f"and an AI key would not give {'it' if one else 'them'} a second reading: a file holding several "
                   "invoices is read invoice by invoice, and an expense claim from its form.")
    advice = []
    if single_readings:
        advice.append("Run again with the AI key in place for a second reading and for any handwriting.")
    if read_alone:
        advice.append(f"Check {'that file' if len(read_alone) == 1 else 'those files'} against the paper.")
    return Finding(
        rule="single_reading", family="inputs", scope="month", severity="info",
        identity=f"single_reading:{period_end}",
        # File names without their folders: the same files in a differently named folder are the same facts.
        facts={"files": ",".join(sorted(file_name(name) for name in once))},
        title=f"{len(once)} scan(s) or photo(s) were read once only, with no AI second reading",
        detail=detail,
        suggestion=" ".join(advice),
    )


# --------------------------------------------------------------------------- helpers


_REFERENCE = re.compile(r"\b([A-Z]{1,5}-?[A-Z]{0,3}-?\d{3,}[A-Z0-9]*)\b")


def _same_supplier(a: str | None, b: str | None) -> bool:
    """The same vendor, however the two names are written (a ledger payee may be shortened)."""
    return same_payee(a, b) or same_payee(b, a)


def _against_vendor_statements(documents: list[InvoiceDoc], payables: Payables) -> list[Finding]:
    """A vendor's statement of account against the clinic's own books, invoice by invoice.

    The statement says what the vendor thinks is owed. Two things matter to a controller: an
    invoice on it that the clinic has never seen (an unrecorded cost), and an invoice the books
    show as paid that the vendor still shows as owing (a payment that never arrived).
    """
    findings: list[Finding] = []
    records = payables.records + payables.set_aside
    for doc in documents:
        if doc.kind != "statement_of_account" or not doc.vendor:
            continue
        # This vendor's invoices only. Numbers repeat between vendors ("1001"): another vendor's
        # paid invoice of the same number would read as a payment this vendor never received.
        ours = {norm_number(r.number): r for r in records if r.number and _same_supplier(r.vendor, doc.vendor)}
        opening = {norm_number(item.number): item for item in payables.opening if _same_supplier(item.vendor, doc.vendor)}
        charged: dict[str, tuple[str, Decimal]] = {}
        settled: set[str] = set()
        for line in doc.lines:
            found = _REFERENCE.search(line.description or "")
            if not found:
                continue
            number = norm_number(found.group(1))
            amount = line.unit_price if line.unit_price is not None else line.amount
            if re.search(r"\b(payment|paid|received|credit)\b", line.description, re.IGNORECASE):
                settled.add(number)
            elif amount is not None:
                charged[number] = (found.group(1), amount)
        when = f"{doc.date:%b %d}" if doc.date else "its date"
        for number, (printed, amount) in charged.items():
            if number in settled:
                continue
            record = ours.get(number)
            if record is None and number not in opening:
                findings.append(Finding(
                    rule="statement_shows_unknown_invoice", family="payments", scope="document",
                    identity=f"statement_shows_unknown_invoice:{vendor_key(doc.vendor)}:{number}",
                    facts={"amount": str(amount)}, amount=amount,
                    title=f"{doc.vendor} {printed}: on the vendor's statement ({fmt(amount)}) but not in the folder or the ledger",
                    detail=f"{doc.file} lists it as owing at {when}. Nothing in this month's files or the ledger records it.",
                    suggestion="Ask the vendor for the invoice. If the goods or service came this month, it may be a cost to accrue.",
                    sources=[doc.ref(printed)],
                ))
            elif record is not None and record.payments and record.outstanding <= ZERO:
                paid = "; ".join(f"{fmt(a.amount)} on {a.ledger_date:%b %d} (entry {a.payment_entry})" for a in record.payments)
                findings.append(Finding(
                    rule="statement_shows_paid_invoice_owing", family="payments", scope="document",
                    identity=f"statement_shows_paid_invoice_owing:{vendor_key(doc.vendor)}:{number}",
                    facts={"amount": str(amount)}, amount=amount,
                    title=f"{doc.vendor} {printed}: paid per the ledger, but the vendor's statement still shows it owing",
                    detail=(f"The ledger paid it: {paid}. {doc.file} shows no payment received for it at {when}. "
                            "The payment may not have reached the vendor."),
                    suggestion=("Ask the vendor whether the payment arrived, and where it was sent. If the bank details were "
                                "changed recently, treat it as a possible fraud and call the bank at once."),
                    sources=[doc.ref(printed)] + [SourceRef(kind="ledger", locator=a.payment_entry) for a in record.payments],
                ))
    return findings


def _months_covered(description: str) -> int:
    """How many months a line says it covers: '... November 1, 2026 to October 31, 2027' is 12. One when it says nothing."""
    match = _PERIOD.search(description)
    if match:
        start, end = parse_date(match.group(1)), parse_date(match.group(2))
        if start and end and end > start:
            return max(1, (end.year - start.year) * 12 + end.month - start.month + (1 if end.day >= start.day - 1 else 0))
    return 12 if _A_YEAR.search(description) else 1


def _learn_addresses(documents: list[InvoiceDoc], profile: Profile) -> None:
    """Remember the postal codes and street names seen on documents that name the clinic."""
    words = profile.clinic_words()
    for doc in documents:
        text = plain(doc.bill_to)
        if not words or not (words & set(text.split())):
            continue
        for match in _POSTCODE.finditer(text):
            marker = f"{match.group(1)} {match.group(2)}"
            if marker not in profile.address_markers:
                profile.address_markers.append(marker)
        for match in _STREET.finditer(text):
            if match.group(1) not in profile.address_markers:
                profile.address_markers.append(match.group(1))


def _bill_to_status(doc: InvoiceDoc, profile: Profile) -> str:
    """'ours', 'other_clinic' or 'unknown' for the clinic a document is addressed to."""
    text = plain(doc.bill_to)
    if not text:
        return "unknown"
    words = profile.clinic_words()
    if words and words & set(text.split()):
        return "ours"
    for marker in profile.address_markers:      # plain() has already reduced every run of spaces to one
        if marker in text or marker.replace(" ", "") in text.replace(" ", ""):
            return "ours"
    if re.search(r"\b(CLINIC|HOSPITAL)\b", text):
        return "other_clinic"
    return "unknown"


def _likely_duplicates(records: list[InvoiceRecord]) -> list[Finding]:
    """Same vendor, identical lines, different numbers, dated within five days of each other."""
    findings: list[Finding] = []
    with_lines = [r for r in records if r.lines and r.date and r.kind == "invoice"]
    reported: set[frozenset] = set()
    for i, first in enumerate(with_lines):
        for second in with_lines[i + 1:]:
            if not same_vendor(first.vendor, second.vendor) or norm_number(first.number) == norm_number(second.number):
                continue
            if abs((first.date - second.date).days) > 5:
                continue
            if _line_signature(first) != _line_signature(second):
                continue
            pair = frozenset((first.key, second.key))
            if pair in reported:
                continue
            reported.add(pair)
            both_paid = first.outstanding == ZERO and second.outstanding == ZERO
            findings.append(Finding(
                rule="likely_duplicate", family="invoices", scope="document",
                identity="likely_duplicate:" + ":".join(sorted((first.key, second.key))),
                facts={"total": str(second.total)}, amount=second.total,
                title=(f"{first.vendor}: invoices {first.number} ({first.date:%b %d}) and {second.number} "
                       f"({second.date:%b %d}) are identical, {fmt(second.total)} each"),
                detail=("Same lines, quantities and prices, dated within days of each other."
                        + (" Both have been paid." if both_paid else "")),
                suggestion=("Ask the vendor whether both are valid; if not, ask for a credit of "
                            f"{fmt(second.total)}."),
                sources=first.sources()[:1] + second.sources()[:1],
            ))
    return findings


def _line_signature(record: InvoiceRecord) -> list[tuple]:
    """An invoice's lines in a form that compares equal however they were read (2 and 2.00 are the same quantity)."""
    def number(value):
        return None if value is None else value.normalize()

    return sorted((plain(line.description), str(number(line.quantity)), str(number(line.unit_price)), str(number(line.amount)))
                  for line in record.lines)


def _against_danas_log(records: list[InvoiceRecord], workbook: TrackingWorkbook | None, ledger: Ledger) -> list[Finding]:
    """Dana's own log rows for this month compared with what the documents say.

    Rows dated in another month are left alone: a workbook carried over from last month
    still holds last month's log, and that is not this month's business.
    """
    findings: list[Finding] = []
    if workbook is None:
        return findings
    by_number: dict[str, list[InvoiceRecord]] = {}
    for r in records:
        if r.number:
            by_number.setdefault(norm_number(r.number), []).append(r)
    for row in workbook.invoice_log:
        if row.invoice_date is None or not (ledger.period_start <= row.invoice_date <= ledger.period_end):
            continue
        # Two vendors can both send an INV-1001: the row is that number from its own vendor. The number
        # alone decides only when one invoice has it (Dana may write a vendor's name her own way).
        candidates = by_number.get(norm_number(row.number), [])
        own = [r for r in candidates if same_payee(row.vendor, r.vendor)]
        record = own[-1] if own else (candidates[0] if len(candidates) == 1 else None)
        if record is None:
            findings.append(Finding(
                rule="logged_without_document", family="invoices", scope="document",
                identity=f"logged_without_document:{vendor_key(row.vendor)}:{norm_number(row.number)}",
                title=f"{row.vendor} {row.number} is in the workbook's invoice log but no such invoice is in the folder or the ledger",
                suggestion="Check the invoice number in the log.",
                sources=[SourceRef(kind="file", file=workbook.file, locator=f"Invoice log row {row.row}")],
            ))
            continue
        differences = []
        if row.total is not None and record.total is not None and row.total != record.total:
            differences.append(f"total {fmt(row.total)} in the log, {fmt(record.total)} on the invoice")
        if row.subtotal is not None and record.subtotal is not None and row.subtotal != record.subtotal:
            differences.append(f"subtotal {fmt(row.subtotal)} in the log, {fmt(record.subtotal)} on the invoice")
        if row.invoice_date and record.date and row.invoice_date != record.date:
            differences.append(f"date {row.invoice_date} in the log, {record.date} on the invoice")
        if differences:
            findings.append(Finding(
                rule="log_differs_from_invoice", family="invoices", scope="document",
                identity=f"log_differs_from_invoice:{record.key}",
                facts={"differences": "; ".join(differences)},
                title=f"{record.vendor} {record.number}: the workbook's log row differs from the invoice",
                detail="; ".join(differences) + ". The completed log uses the invoice.",
                sources=[SourceRef(kind="file", file=workbook.file, locator=f"Invoice log row {row.row}")] + record.sources()[:1],
            ))
    return findings
