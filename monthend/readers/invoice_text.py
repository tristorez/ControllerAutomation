"""Reads an invoice, bill or credit note from words with positions (a text PDF or OCR output).

This is a pattern reader: it looks for the labels invoices carry ("Invoice number", "Bill
to", "Subtotal", "HST 13%", "Total due") wherever they sit on the page. It is deliberately
strict about what counts as a complete reading. If any required field is missing, or the
arithmetic does not hold, the document is passed up to the AI reader, so a layout it has
never seen cannot slip through on totals alone.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal

from .. import currency
from ..dates import in_month_of, parse_date
from ..models import InvoiceDoc, InvoiceLine, TaxLine
from ..money import CENT, ZERO, is_printed_amount, parse_money, percent_of
from .words import Page, Word, left_block, row_text

# Rows that are headings, not a vendor's name.
_NOT_A_NAME = re.compile(r"^(tax\s+)?invoice$|^your bill$|^amount due|^credit (note|memo)$|^statement|^page \d", re.IGNORECASE)

_NUMBER = re.compile(
    r"(?:(?:invoice|bill|credit\s*(?:note|memo)|reference|document)\s*(?:number|no\.?|num\.?|#)"
    r"|num[ée]ro\s+de\s+facture|facture\s*(?:n[o°º]\.?|#))\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*\d[A-Za-z0-9\-/]*)",
    re.IGNORECASE,
)
# The same, under the invoice's own labels only: an invoice number is taken over a reference or document
# number printed above it ('Reference No.: PO-7781', then 'Invoice No.: 10234').
_OWN_NUMBER = re.compile(
    r"(?:(?:invoice|bill|credit\s*(?:note|memo))\s*(?:number|no\.?|num\.?|#)"
    r"|num[ée]ro\s+de\s+facture|facture\s*(?:n[o°º]\.?|#))\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*\d[A-Za-z0-9\-/]*)",
    re.IGNORECASE,
)


def _number(rows: list[list[Word]]) -> str | None:
    """The document's number: under an invoice's own label if it has one, else under a reference or document label.

    A number printed in groups after a year ('Invoice No. 2026 0042') is read whole, as printed: the
    groups of two to six digits that follow it on its row a word's space apart, up to the first that
    is not one. Read as '2026' alone, two of one vendor's invoices would look like the same one billed
    twice. Only a year opens such a number: 'Invoice No. 10234 4471' is invoice 10234, with a customer
    number set a space after it.
    """
    texts = [row_text(row) for row in rows]
    everything = "\n".join(texts)
    found = _OWN_NUMBER.search(everything) or _NUMBER.search(everything)
    if not found:
        return None
    number = found.group(1).upper()
    if not re.fullmatch(r"(?:19|20)\d{2}", number):
        return number
    start = 0
    for row, text in zip(rows, texts):
        if start <= found.start(1) < start + len(text):
            # The word the number ends on, then the words after it on the row.
            offset = start
            for index, word in enumerate(row):
                if offset + len(word.text) == found.end(1):
                    previous = word
                    for after in row[index + 1:]:
                        if not re.fullmatch(r"\d{2,6}", after.text) or after.x0 - previous.x1 > max(after.height, previous.height):
                            break
                        number += " " + after.text
                        previous = after
                    break
                offset += len(word.text) + 1
            break
        start += len(text) + 1
    return number


_TAX_NUMBER = re.compile(r"\b(\d{5})\s?(\d{4})\s?R\s?T\s?([0-9O]{4})\b", re.IGNORECASE)
_BILL_TO = re.compile(r"\b(bill(?:ed)?\s+to|invoice\s+to|sold\s+to|customer|service\s+address|client|factur[ée]r?\s+[àa])(?=\W|$)", re.IGNORECASE)

_SUBTOTAL = re.compile(r"^\s*(sub\s*-?\s*total|sous\s*-?\s*total|net amount|current charges|total before tax|amount before tax)\b", re.IGNORECASE)
_TOTAL = re.compile(r"^\s*(total amount due|total due|balance due|amount due|invoice total|grand total|total payable|total)\b", re.IGNORECASE)
_TAX = re.compile(r"\b(hst|gst|pst|qst|rst|tvq|tps|vat|sales tax|tax)\b", re.IGNORECASE)
_RATE = re.compile(r"(\d{1,2}(?:[.,]\d{1,3})?)\s*%")
_TABLE_HEADER = {"description", "item", "items", "details", "qty", "quantity", "rate", "price", "amount", "total"}

_KINDS = (
    ("credit_note", re.compile(r"\bcredit\s+(note|memo)\b", re.IGNORECASE)),
    ("statement_of_account", re.compile(r"\bstatement of account\b|\baccount statement\b", re.IGNORECASE)),
    ("reminder", re.compile(r"\b(past due|overdue|final notice|payment reminder|reminder notice)\b", re.IGNORECASE)),
    ("quote", re.compile(r"\b(quotation|quote|estimate|pro\s*-?forma)\b", re.IGNORECASE)),
    ("expense_claim", re.compile(r"\b(expense claim|expense report|claim for expenses|reimbursement claim)\b", re.IGNORECASE)),
    # "Due on receipt" is payment terms, not a receipt.
    ("receipt", re.compile(r"(?<!on )(?<!upon )(?<!of )\breceipt\b|\bpaid in full\b", re.IGNORECASE)),
    # Papers that come with the bills and are not bills: a packing slip, a letter to customers.
    ("other", re.compile(r"\b(packing (?:slip|list)|delivery (?:note|slip)|bill of lading|to our valued customers|"
                         r"dear (?:customer|client)s?|updated? banking information)\b", re.IGNORECASE)),
)


def split_invoices(pages: list[Page]) -> list[list[Page]]:
    """The pages of one file, grouped one invoice to a group: a scan of several invoices fed through together.

    A new invoice starts on a page that names an invoice number different from the one before,
    once the pages before it have reached their own total. A page with no number of its own
    (the second page of a long invoice) belongs to the invoice before it.
    """
    groups: list[list[Page]] = []
    number, totalled = None, False
    for page in pages:
        texts = [row_text(row) for row in page.rows()]
        here = _number(page.rows())
        if groups and here and number and here != number and totalled:
            groups.append([page])
            number, totalled = here, False
        else:
            if not groups:
                groups.append([])
            groups[-1].append(page)
            number = number or here
        totalled = totalled or any(_TOTAL.match(text) for text in texts)
    return groups or [pages]


def read_invoice(pages: list[Page], file: str, reader: str, sha: str = "", home: str = currency.DEFAULT,
                 month: tuple[dt.date, dt.date] | None = None) -> InvoiceDoc:
    """Read one document. Whatever could not be read is listed in ``problems``.

    ``home`` is the clinic's own currency (the Default currency setting): the one a document
    is in when it does not say, and the one a bare "$" is when it is a dollar. ``month`` is the
    first and last day of the ledger's month: it settles a date such as 03/09/2026 only when
    nothing on the invoice itself says which way round its dates are written.
    """
    doc = InvoiceDoc(file=file, sha=sha, reader=reader, pages=len(pages), currency=currency.clean(home))
    rows: list[list[Word]] = [row for page in pages for row in page.rows()]
    page_of = [number for number, page in enumerate(pages) for _ in page.rows()]
    texts = [row_text(row) for row in rows]
    everything = "\n".join(texts)

    doc.kind = _kind(texts)
    if doc.kind == "expense_claim":
        _read_expense_claim(doc, pages)
        return doc
    doc.vendor = _vendor(rows)
    doc.currency, doc.currency_note = currency.from_text(texts, home)
    if number := _number(rows):
        doc.number = number.rstrip("-/")
    if m := _TAX_NUMBER.search(everything):
        doc.vendor_tax_number = f"{m.group(1)} {m.group(2)} RT{m.group(3).upper().replace('O', '0')}"
    order = _date_order(texts)
    if order is None and month is not None:
        order = _order_by_month(texts, month)
        if order is not None:
            doc.computed.append("invoice date (day and month order taken from the ledger's month)")
    doc.date = _invoice_date(texts, order)
    doc.due_date = _labelled_date(texts, r"due date|pay by|payment due|\bdue\b", near=doc.date, order=order)
    doc.bill_to = _bill_to(pages)
    if m := re.search(r"previous balance:?\s*(nil|none|\$?\s*[\d,]+\.\d{2})", everything, re.IGNORECASE):
        doc.previous_balance = ZERO if m.group(1).lower() in {"nil", "none"} else parse_money(m.group(1))

    _table_and_totals(doc, rows, texts, page_of)
    finish(doc)
    return doc


def finish(doc: InvoiceDoc) -> None:
    """What every reading of an invoice ends with, whoever read it: the month its lines cover, if it does not say,
    a credit note's amounts made negative, totals worked out where they could not be read, and the checks."""
    for line in doc.lines:
        if doc.service_month is None:
            doc.service_month = _service_month(line.description, doc.date)
    if doc.kind == "credit_note":
        _negate(doc)
    complete_from_lines(doc)
    doc.problems.extend(check_invoice(doc))


# --------------------------------------------------------------------------- pieces




_INVOICE_TITLE = re.compile(r"^\s*(?:(?:tax|sales)\s+)?invoice\s*$|^\s*facture\s*$", re.IGNORECASE)


def _kind(texts: list[str]) -> str:
    """What the paper is, from its first rows. A row that is only a title decides it: a paper headed
    INVOICE is an invoice whatever its header mentions ('As per Quote Q-2231', 'Past due amount: 0.00'),
    unless another row is the title of something else ('PAST DUE', 'PAID IN FULL' stamped on it)."""
    head_rows = texts[:8]
    head = "\n".join(head_rows)
    credit_note = _KINDS[0][1]
    if credit_note.search(head):
        return "credit_note"
    if any(_INVOICE_TITLE.match(text) for text in head_rows) and not any(
            pattern.fullmatch(text.strip()) for _, pattern in _KINDS[1:] for text in head_rows):
        return "invoice"
    for kind, pattern in _KINDS:
        if pattern.search(head):
            return kind
    return "invoice"


def _vendor(rows: list[list[Word]]) -> str:
    """The vendor's name: the left-hand block of the first row that is not a generic heading."""
    for row in rows[:5]:
        name = row_text(left_block(row)).strip()
        if name and not _NOT_A_NAME.match(name) and re.search(r"[A-Za-z]{2}", name):
            return name
    return ""


def _labelled_date(texts: list[str], label_pattern: str, near: dt.date | None = None,
                   order: str | None = None) -> dt.date | None:
    pattern = re.compile(rf"(?:{label_pattern})\s*:?\s*(.{{0,40}})", re.IGNORECASE)
    for text in texts:
        for m in pattern.finditer(text):
            date = parse_date(m.group(1), near=near, order=order)
            if date:
                return date
    return None


_INVOICE_DATE = r"invoice date|billing date|bill date|date of issue|issue date|date issued"
_ANY_DATE = r"(?<!due )(?<!pay by )\bdate"
_NUMBER_DATE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\b")     # 03/09/2026


def _invoice_date(texts: list[str], order: str | None = None) -> dt.date | None:
    return _labelled_date(texts, _INVOICE_DATE, order=order) or _labelled_date(texts, _ANY_DATE, order=order)


def _date_order(texts: list[str]) -> str | None:
    """How the invoice writes its all-number dates, if any of them says: "dmy" when one has a first part over 12
    (15/09/2026: the invoice date, the due date, a service date), "mdy" when one has a second part over 12.
    None when none says, or when they say both."""
    day_first = month_first = False
    for text in texts:
        for m in _NUMBER_DATE.finditer(text):
            first, second = int(m.group(1)), int(m.group(2))
            day_first = day_first or (first > 12 and second <= 12)
            month_first = month_first or (second > 12 and first <= 12)
    if day_first == month_first:
        return None
    return "dmy" if day_first else "mdy"


def _order_by_month(texts: list[str], month: tuple[dt.date, dt.date]) -> str | None:
    """For an invoice date that reads as two dates (03/09/2026: March 9 or September 3), the order that puts it in
    the ledger's month, or nearer to it. None when the invoice date reads only one way."""
    day_first, month_first = _invoice_date(texts, "dmy"), _invoice_date(texts, "mdy")
    if day_first is None or month_first is None or day_first == month_first:
        return None

    def away(date: dt.date) -> int:
        return 0 if month[0] <= date <= month[1] else min(abs((date - month[0]).days), abs((date - month[1]).days))

    if away(day_first) == away(month_first):
        return None
    return "dmy" if away(day_first) < away(month_first) else "mdy"


def _bill_to(pages: list[Page]) -> str:
    """The block under 'Bill to' / 'Customer' / 'Service address': the words in that column on the rows below."""
    if not pages:
        return ""
    page = pages[0]
    rows = page.rows()
    for index, row in enumerate(rows):
        text = row_text(row)
        m = _BILL_TO.search(text)
        if not m:
            continue
        # Which word starts the label, and so where the column begins.
        offset, label_word = 0, None
        for word in row:
            if offset <= m.start() < offset + len(word.text) + 1:
                label_word = word
                break
            offset += len(word.text) + 1
        if label_word is None:
            continue
        left_edge = label_word.x0 - page.width * 0.03
        collected: list[str] = []
        same_row_rest = [w.text for w in row if w.x0 > label_word.x1 and w.x0 >= left_edge][len(m.group(0).split()) - 1:]
        if same_row_rest and not _BILL_TO.fullmatch(" ".join(same_row_rest)):
            collected.append(" ".join(same_row_rest))
        for below in rows[index + 1: index + 8]:
            if _is_table_header(below):
                break
            in_column = [w.text for w in below if w.x0 >= left_edge]
            if not in_column:
                if collected:
                    break
                continue
            collected.append(" ".join(in_column))
        block = ", ".join(piece.strip(" ,") for piece in collected if piece.strip(" ,"))
        if block:
            return block
    return ""


def _is_table_header(row: list[Word]) -> bool:
    labels = {word.text.strip(":").lower() for word in row}
    return len(labels & _TABLE_HEADER) >= 2


def _amounts(row: list[Word]) -> list[Word]:
    return [word for word in row if is_printed_amount(word.text)]


def _table_and_totals(doc: InvoiceDoc, rows: list[list[Word]], texts: list[str], page_of: list[int] | None = None) -> None:
    """Find the totals block, the line items directly above it, and the amounts in it."""

    def is_noise(row: list[Word]) -> bool:
        """An OCR artefact: a short row of low-confidence scraps with no amount in it (a ruled line read as letters)."""
        return bool(row) and not _amounts(row) and sum(w.conf for w in row) / len(row) < 70 and len(row) <= 8

    page_of = page_of or [0] * len(rows)
    kept = [(row, text, page) for row, text, page in zip(rows, texts, page_of) if not is_noise(row)]
    rows, texts, page_of = [row for row, _, _ in kept], [text for _, text, _ in kept], [page for _, _, page in kept]

    def ends_with_amount(row: list[Word]) -> bool:
        return bool(row) and is_printed_amount(row[-1].text)

    def is_totals_row(text: str) -> bool:
        return bool(_SUBTOTAL.match(text) or _TOTAL.match(text) or (_TAX.search(text) and (_RATE.search(text) or "exempt" in text.lower())))

    # The totals block starts at the first subtotal-like row that has line items directly above it.
    anchor = None
    for wanted in (_SUBTOTAL.match, is_totals_row):
        for index, text in enumerate(texts):
            if wanted(text) and index > 0 and ends_with_amount(rows[index - 1]) and not is_totals_row(texts[index - 1]):
                anchor = index
                break
        if anchor is not None:
            break
    if anchor is None:
        return

    # Line items: the unbroken run of rows ending in an amount, directly above the totals block.
    first = anchor
    while first - 1 >= 0 and ends_with_amount(rows[first - 1]) and not is_totals_row(texts[first - 1]) \
            and not _is_table_header(rows[first - 1]):
        first -= 1
    for index in _carried_over(rows, texts, page_of, first, ends_with_amount, is_totals_row):
        doc.lines.append(_line_item(rows[index]))
    for row in rows[first:anchor]:
        doc.lines.append(_line_item(row))

    # The totals block itself.
    leftovers: list[str] = []
    totals: list[Decimal] = []
    for row, text in zip(rows[anchor:], texts[anchor:]):
        amounts = _amounts(row)
        value = parse_money(amounts[-1].text) if amounts else None
        if _SUBTOTAL.match(text):
            if doc.subtotal is None:
                doc.subtotal = value
            leftovers.append(_extra_words(row, _SUBTOTAL.match(text).end()))
        elif _TAX.search(text) and not _TOTAL.match(text):
            if "exempt" in text.lower() and value is None:
                continue
            doc.taxes.append(_tax_line(text, value))
            leftovers.append(_extra_words(row, None))
        elif _TOTAL.match(text):
            if value is not None:
                totals.append(value)
            leftovers.append(_extra_words(row, _TOTAL.match(text).end()))
    # The last total-like row, unless an earlier one is the subtotal plus tax and the last is not: under
    # 'Total 226.00' may come 'Payment received (226.00)' and 'Balance due 0.00', which is not what was billed.
    if totals:
        subtotal = doc.subtotal if doc.subtotal is not None else doc.lines_total
        billed = (subtotal + sum(tax.amount for tax in doc.taxes)
                  if subtotal is not None and all(tax.amount is not None for tax in doc.taxes) else None)
        doc.total = billed if billed is not None and billed in totals else totals[-1]
    note = " ".join(piece for piece in leftovers if piece).strip()
    if re.search(r"[A-Za-z]{2}", note):
        doc.annotations.append(f"Words written or stuck over the totals: \"{note}\"")

    # A total printed in a box at the top of the page should agree with the one at the bottom.
    for index, text in enumerate(texts[:first]):
        if "amount due" in text.lower():
            for row in rows[index: index + 3]:
                boxed = _amounts(row)
                if boxed:
                    box_total = parse_money(boxed[-1].text if row is rows[index] else boxed[0].text)
                    if doc.total is not None and box_total is not None and box_total != doc.total:
                        doc.problems.append(
                            f"The amount due at the top ({box_total:,.2f}) differs from the total at the bottom ({doc.total:,.2f})."
                        )
                    break
            break


def _read_expense_claim(doc: InvoiceDoc, pages: list[Page]) -> None:
    """An employee's expense claim: the form on the first page, the receipts photographed behind it.

    Only the form is read for amounts: the receipts are its evidence, not more spending. The
    claimant takes the vendor's place, each claimed item is a line (tax included, as paid),
    and an item marked as having no receipt is noted.
    """
    rows = pages[0].rows() if pages else []
    texts = [row_text(row) for row in rows]
    for text in texts:
        if m := re.match(r"^\s*(?:employee|claimant|name|submitted by)\s*:\s*(.+)$", text, re.IGNORECASE):
            doc.vendor = m.group(1).strip()
            break
    doc.date = (_labelled_date(texts, r"claimed by|submitted|signed") or _labelled_date(texts, r"approved")
                or _labelled_date(texts, r"\bdate"))
    tax = None
    for row, text in zip(rows, texts):
        amounts = _amounts(row)
        if not amounts:
            continue
        if re.match(r"^\s*total", text, re.IGNORECASE) or re.search(r"\btotal claimed\b", text, re.IGNORECASE):
            doc.total = parse_money(amounts[0].text)
            tax = parse_money(amounts[1].text) if len(amounts) > 1 else None
            continue
        words = [word.text for word in row if word not in amounts]
        # What was bought and where; the GL code and the receipt column are not part of it.
        description = " ".join(w for w in words if not re.fullmatch(r"\d{4}|attached|lost|missing|none", w, re.IGNORECASE))
        amount = parse_money(amounts[0].text)
        doc.lines.append(InvoiceLine(description=description, amount=amount))
        if amount is not None and re.search(r"\b(lost|missing|no receipt)\b", text, re.IGNORECASE):
            doc.missing_receipts.append(f"{description} ({amount:,.2f})")
    if tax:
        doc.taxes.append(TaxLine(label="HST on the receipts", kind="HST", amount=tax))
    if doc.total is not None:
        doc.subtotal = doc.total - (tax or ZERO)
    if not doc.vendor:
        doc.problems.append("Could not read who is claiming.")
    if doc.total is None:
        doc.problems.append("Could not read the total claimed.")
    elif doc.lines_total is not None and doc.lines_total != doc.total:
        doc.problems.append(f"The items claimed add up to {doc.lines_total:,.2f} but the total claimed reads {doc.total:,.2f}.")


def _carried_over(rows, texts, page_of, first, ends_with_amount, is_totals_row) -> list[int]:
    """Line items on earlier pages, when the item table runs over a page break.

    The run of items above the totals starts under a table header. If that header opens a
    later page, the same table carried on from the page before: its items sit under that
    page's own header, followed at most by a 'continued' line or a footer.
    """
    found: list[int] = []
    header = first - 1
    while header > 0 and _is_table_header(rows[header]) and page_of[header] > 0:
        earlier = [i for i in range(header) if page_of[i] == page_of[header] - 1]
        if not earlier:
            break
        end = earlier[-1]
        while end >= earlier[0] and not ends_with_amount(rows[end]):
            if is_totals_row(texts[end]):
                return found
            end -= 1
        start = end
        while start >= earlier[0] and ends_with_amount(rows[start]) and not is_totals_row(texts[start]) \
                and not _is_table_header(rows[start]):
            start -= 1
        if start == end or start < earlier[0] or not _is_table_header(rows[start]):
            break
        found = list(range(start + 1, end + 1)) + found
        header = start
    return found


def _line_item(row: list[Word]) -> InvoiceLine:
    amounts = _amounts(row)
    amount_word = amounts[-1]
    line = InvoiceLine(amount=parse_money(amount_word.text))
    end = row.index(amount_word)
    if len(amounts) >= 2 and row.index(amounts[-2]) == end - 1:
        line.unit_price = parse_money(amounts[-2].text)
        end -= 1
        if end >= 1 and re.fullmatch(r"\d{1,6}(?:\.\d{1,3})?", row[end - 1].text):
            line.quantity = Decimal(row[end - 1].text)
            end -= 1
    line.description = " ".join(word.text for word in row[:end]).strip()
    return line


def _tax_line(text: str, amount: Decimal | None) -> TaxLine:
    lowered = text.lower()
    kind = "other"
    for name in ("hst", "gst", "pst", "qst", "rst"):
        if re.search(rf"\b{name}\b", lowered):
            kind = name.upper()
            break
    if kind == "other" and "tvq" in lowered:
        kind = "QST"
    if kind == "other" and "tps" in lowered:
        kind = "GST"
    rate_match = _RATE.search(text)
    rate = Decimal(rate_match.group(1).replace(",", ".")) if rate_match else None   # 9,975 % in French
    if rate_match:
        label = text[: rate_match.end()].strip() + (")" if text[rate_match.end(): rate_match.end() + 1] == ")" else "")
    else:
        label = re.sub(r"\s+\$?[\d,]+\.\d{2}\s*$", "", text).strip()
    return TaxLine(label=label, kind=kind, rate=rate, amount=amount)


def _extra_words(row: list[Word], label_end: int | None) -> str:
    """Words on a totals row that are neither its label nor its amount: usually a stamp, or a note stuck over it.

    Where the row still shows its amount, anything before the amount is the label ("Total
    credit", "Balance due (CAD)"), so only words after the amount count. Where the amount is
    missing, something is covering it, and every word after the label counts.
    """
    amounts = _amounts(row)
    if amounts:
        after = row[row.index(amounts[-1]) + 1:]
        words = [w.text for w in after]
    else:
        text = row_text(row)
        rest = text[label_end:] if label_end is not None else re.sub(r"^.*?%\)?", "", text, count=1)
        if re.search(r"\bcad\b|\breg\b|registration|exempt", rest, re.IGNORECASE):
            return ""     # ordinary wording on a totals row, not a note
        words = rest.split()
    kept = [w for w in words if not is_printed_amount(w) and not re.fullmatch(r"[\$\(\)%:,.\-]*", w)]
    return " ".join(kept).strip()


def _service_month(description: str, invoice_date: dt.date | None) -> dt.date | None:
    """The month a line says it covers: '..., September 2026', or 'August usage' on a September bill."""
    named = in_month_of(description)
    if named:
        return named
    m = re.search(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(usage|service|rent|period)\b",
                  description, re.IGNORECASE)
    if m and invoice_date:
        month = parse_date(f"{m.group(1)} 1, {invoice_date.year}")
        if month and month > invoice_date:
            month = month.replace(year=month.year - 1)
        return month
    return None


def _negate(doc: InvoiceDoc) -> None:
    """A credit note reduces what is owed: store every amount as negative, however it was printed."""
    def negative(value: Decimal | None) -> Decimal | None:
        return None if value is None else -abs(value)

    doc.subtotal, doc.total = negative(doc.subtotal), negative(doc.total)
    for line in doc.lines:
        line.amount = negative(line.amount)
    for tax in doc.taxes:
        tax.amount = negative(tax.amount)


# --------------------------------------------------------------------------- checks


def complete_from_lines(doc: InvoiceDoc) -> None:
    """Work out totals that could not be read (a note stuck over them, a photo cut off) from what could.

    Only arithmetic on the document's own printed figures: line amounts, and the tax rate
    printed beside the hidden tax. Anything worked out is listed in ``doc.computed``.
    """
    if doc.subtotal is None and doc.lines_total is not None:
        doc.subtotal = doc.lines_total
        doc.computed.append("subtotal (sum of the line items)")
    if doc.subtotal is not None:
        for tax in doc.taxes:
            if tax.amount is None and tax.rate is not None:
                tax.amount = percent_of(doc.subtotal, tax.rate)
                doc.computed.append(f"{tax.label or tax.kind} ({tax.rate}% of the subtotal)")
    if doc.total is None and doc.subtotal is not None and all(tax.amount is not None for tax in doc.taxes):
        doc.total = doc.subtotal + doc.tax_total
        doc.computed.append("total (subtotal plus tax)")


def check_invoice(doc: InvoiceDoc) -> list[str]:
    """Everything that stops this reading from being trusted as it stands. An empty list means it is complete and adds up."""
    problems: list[str] = []
    for label, value in (("vendor name", doc.vendor), ("invoice number", doc.number), ("invoice date", doc.date),
                         ("bill-to block", doc.bill_to), ("total", doc.total), ("subtotal", doc.subtotal)):
        if value in (None, ""):
            problems.append(f"Could not read the {label}.")
    if not doc.lines:
        problems.append("Could not read any line items.")

    for line in doc.lines:
        if line.quantity is not None and line.unit_price is not None and line.amount is not None:
            # Half-up, as invoices round, and with the unit price to every decimal printed
            # (a kilowatt-hour at 0.1212), so a correct line is never called wrong by a cent.
            expected = (line.quantity * line.unit_price).quantize(CENT, rounding=ROUND_HALF_UP)
            if abs(abs(expected) - abs(line.amount)) > CENT:
                problems.append(
                    f"Line '{line.description}': {line.quantity:,} x {line.unit_price:,} is {expected:,.2f}, not {line.amount:,.2f}."
                )
    if doc.lines_total is not None and doc.subtotal is not None and doc.lines_total != doc.subtotal:
        problems.append(f"The line items add up to {doc.lines_total:,.2f} but the subtotal reads {doc.subtotal:,.2f}.")
    if doc.subtotal is not None and doc.total is not None and doc.subtotal + doc.tax_total != doc.total:
        problems.append(
            f"Subtotal {doc.subtotal:,.2f} plus tax {doc.tax_total:,.2f} is {doc.subtotal + doc.tax_total:,.2f}, "
            f"but the total reads {doc.total:,.2f}."
        )
    if doc.date and doc.due_date and not (-10 <= (doc.due_date - doc.date).days <= 200):
        problems.append(f"The due date ({doc.due_date}) is implausible for an invoice dated {doc.date}; one of them may be misread.")
    return problems
