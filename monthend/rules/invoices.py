"""Checks on the invoice documents themselves."""

from __future__ import annotations

import re
from decimal import Decimal

from ..models import Finding, InvoiceDoc, Ledger, SourceRef
from ..money import ZERO, fmt
from ..names import plain, same_vendor, vendor_key
from ..profile import Profile
from ..readers.workbook import TrackingWorkbook
from ..reconcile.payables import InvoiceRecord, Payables, norm_number

_POSTCODE = re.compile(r"\b([A-Z]\d[A-Z])\s?(\d[A-Z]\d)\b")
_STREET = re.compile(r"\b(\d{1,5}\s+[A-Z]+(?:\s+[A-Z]+)?\s+(?:ROW|STREET|ST|ROAD|RD|AVENUE|AVE|DRIVE|DR|LANE|LN|WAY|BLVD|BOULEVARD|COURT|CRESCENT))\b")
_RISKY_NOTE = re.compile(r"do not pay|don.?t pay|void|disput|hold|duplicate|cancel|wrong|incorrect|short ?pay|credit|overcharg|not received|return", re.IGNORECASE)
_BANK_CHANGE = re.compile(r"new bank(?:ing)? (?:details|account|information)|chang\w+ (?:of|to|in)? ?(?:our )?bank|updated (?:bank|payment|remittance) (?:details|information|instructions)|remit (?:payment )?to (?:our )?new", re.IGNORECASE)
_LATE_FEE = re.compile(r"\blate (?:payment )?(?:fee|charge|penalt)|\binterest on (?:overdue|past due)|\boverdue (?:interest|charge|fee)|\bfinance charge", re.IGNORECASE)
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
                suggestion="Ask the vendor which one stands, and exclude the other.",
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
) -> list[Finding]:
    findings: list[Finding] = []
    records_by_file = {r.doc_file: r for r in payables.records + payables.set_aside if r.doc_file}
    _learn_addresses(documents, profile)

    for doc in documents:
        record = records_by_file.get(doc.file)
        who = f"{(record.vendor if record else doc.vendor) or doc.file} {doc.number}".strip()

        if doc.kind in _NOT_INVOICE:
            findings.append(Finding(
                rule="not_an_invoice", family="invoices", scope="document",
                severity="action" if doc.kind == "reminder" else "info",
                identity=f"not_an_invoice:{doc.sha[:16] or doc.file}",
                title=f"{doc.file} is {_NOT_INVOICE[doc.kind]} ({doc.vendor or 'vendor not read'}); it was not logged",
                suggestion=("Check the reminder against what has been paid." if doc.kind == "reminder" else ""),
                sources=[doc.ref()],
            ))
            continue

        if doc.problems:
            findings.append(Finding(
                rule="reading_not_reliable", family="invoices", scope="document",
                identity=f"reading_not_reliable:{doc.sha[:16] or doc.file}",
                facts={"problems": " ".join(doc.problems)},
                title=f"{who}: the document could not be read reliably ({doc.file})",
                detail=" ".join(doc.problems) + (
                    " The amounts in the log come from the ledger entry." if record and record.amounts_from == "ledger" else ""),
                suggestion="Check this document by eye and correct the log row if needed.",
                sources=[doc.ref()],
            ))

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
                suggestion=("Exclude it with a reason; the tool will then suggest the reversing entry." if booked_here
                            else "Pass it to the clinic it belongs to."),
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

        if doc.currency != "CAD":
            findings.append(Finding(
                rule="foreign_currency", family="invoices", scope="document",
                identity=f"foreign_currency:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                title=f"{who}: billed in {doc.currency}; amounts are shown as printed, not converted",
                suggestion="Enter the Canadian dollar amount actually paid.",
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
        text = texts.get(doc.file, "")
        if _BANK_CHANGE.search(text):
            findings.append(Finding(
                rule="bank_details_changed", family="invoices", scope="document",
                identity=f"bank_details_changed:{vendor_key(doc.vendor)}:{norm_number(doc.number)}",
                title=f"{who}: the invoice announces new bank details",
                detail="Changed payment details on an invoice are a common fraud. ",
                suggestion="Confirm the change by phoning the vendor on a number you already hold before paying.",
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

    findings.extend(_likely_duplicates(payables.records))
    findings.extend(_against_danas_log(payables.records, workbook, ledger))

    if single_readings:
        findings.append(Finding(
            rule="single_reading", family="inputs", scope="month", severity="info",
            identity=f"single_reading:{ledger.period_end}",
            # File names without their folders: the same files in a differently named folder are the same facts.
            facts={"files": ",".join(sorted(name.replace("\\", "/").rsplit("/", 1)[-1] for name in single_readings))},
            title=f"{len(single_readings)} scan(s) or photo(s) were read once only, with no AI second reading",
            detail="Files: " + ", ".join(sorted(single_readings)) + ". Their arithmetic was still checked.",
            suggestion="Run again with the AI key in place for a second reading and for any handwriting.",
        ))
    return findings


# --------------------------------------------------------------------------- helpers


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
    spaced = re.sub(r"\s+", " ", text)
    for marker in profile.address_markers:
        if marker in spaced or marker.replace(" ", "") in spaced.replace(" ", ""):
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
    by_number = {norm_number(r.number): r for r in records if r.number}
    for row in workbook.invoice_log:
        if row.invoice_date is None or not (ledger.period_start <= row.invoice_date <= ledger.period_end):
            continue
        record = by_number.get(norm_number(row.number))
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
