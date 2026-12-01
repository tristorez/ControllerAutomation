"""Pattern reading of a contract's price terms from its text.

Contracts are prose, so the AI reader is the main reader for them. This plain reader does
two jobs beside it: it is an independent check on the one thing that matters most (the
monthly amount and the date it applies from), and it is what the tool falls back on when
there is no AI key.
"""

from __future__ import annotations

import re

from ..dates import parse_date
from ..models import Contract, ContractTerm
from ..money import parse_money
from ..names import same_vendor
from .words import Page

_PER_MONTH = re.compile(r"\$\s?([\d,]+(?:\.\d{2})?)\s+(?:per|a|each)\s+month", re.IGNORECASE)
# 'The monthly fee is amended to $410.00': the amount follows the words, with no 'per month' after it.
_MONTHLY = re.compile(r"monthly\s+(?:fee|rent|price|amount|payment|charge)\b[^$.;]{0,60}\$\s?([\d,]+(?:\.\d{2})?)", re.IGNORECASE)
_PARTIES = re.compile(r"between\s+(.+?)\s+\(the\s+\w+\)\s+and\s+(.+?)\s+\(the\s+\w+\)", re.IGNORECASE | re.DOTALL)
# 'between A and B' with no '(the Vendor)' after the names, as a short amendment often has it.
_PARTIES_PLAIN = re.compile(r"\bbetween\s+(.{3,80}?)\s+and\s+(.{3,80}?)(?=[.,;]|\s+dated\b|\s+\(|$)", re.IGNORECASE)
_START = re.compile(r"(?:effective|commencement)\s+date:?\s*(.{0,40})", re.IGNORECASE)
_APPLIES_FROM = re.compile(
    r"(?:payable\s+from|takes?\s+effect\s+(?:on|from)|effective\s+(?:on|from|as\s+of)?|with\s+effect\s+from|applies\s+from|beginning)\s+(.{0,40})",
    re.IGNORECASE,
)
_SIGNED = re.compile(r"signed\s+(?:by\s+both\s+parties\s+)?on\s+(.{0,40})", re.IGNORECASE)
_AMENDMENT_HEADING = re.compile(r"amend(?:ment|ing)", re.IGNORECASE)
_NUMBER_WORDS = {
    "twelve": 12, "eighteen": 18, "twenty-four": 24, "thirty-six": 36, "forty-eight": 48, "sixty": 60,
    "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10,
}


def read_contract_text(pages: list[Page], file: str, sha: str = "", customer_hint: str = "") -> Contract:
    contract = Contract(file=file, sha=sha, reader="text")
    texts = [page.text() for page in pages]
    whole = "\n".join(texts)
    flat = re.sub(r"\s+", " ", whole)

    if m := _PARTIES.search(flat) or _PARTIES_PLAIN.search(flat):
        first, second = m.group(1).strip(), m.group(2).strip()
        # The customer is the clinic's own company; the other party is the vendor.
        if customer_hint and same_vendor(first, customer_hint):
            contract.vendor, contract.customer = second, first
        else:
            contract.vendor, contract.customer = first, second

    # Split into the original agreement and each amendment. An amendment starts at a heading that says so.
    sections: list[tuple[str, int, str]] = []      # (label, page, text)
    for number, text in enumerate(texts, 1):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        heading = next((line for line in lines[:3] if line.isupper() or _AMENDMENT_HEADING.search(line)), lines[0] if lines else "")
        # An amendment usually follows its agreement in the same file. One sent as a file of its
        # own opens with its heading as the very first line: it is an amendment all the same.
        # (Only the first line counts there: "may be amended only in writing" further down
        # the first page of an agreement does not make the agreement an amendment.)
        alone = number == 1 and bool(lines) and len(lines[0]) <= 80 and bool(_AMENDMENT_HEADING.search(lines[0]))
        is_amendment = (bool(_AMENDMENT_HEADING.search(heading)) and number > 1) or alone
        if alone:
            heading = lines[0]
        if is_amendment or not sections:
            label = _tidy_label(heading) if is_amendment else "Original agreement"
            sections.append((label, number, text))
        else:
            label, page, earlier = sections[-1]
            sections[-1] = (label, page, earlier + "\n" + text)

    for label, page, text in sections:
        body = re.sub(r"\s+", " ", text)
        amounts = _PER_MONTH.findall(body) or _MONTHLY.findall(body)
        if not amounts:
            continue
        amount = parse_money(amounts[0])
        if label == "Original agreement":
            start = _START.search(body)
            effective = parse_date(start.group(1)) if start else None
        else:
            applies = [parse_date(m.group(1)) for m in _APPLIES_FROM.finditer(body)]
            effective = next((date for date in applies if date), None)
            if effective is None and (start := _START.search(body)):
                effective = parse_date(start.group(1))       # an amendment that states its own 'Effective date:'
        if amount is None or effective is None:
            contract.problems.append(f"{label}: the monthly amount or the date it applies from could not be read.")
            continue
        signed = _SIGNED.search(body)
        contract.terms.append(ContractTerm(
            amount=amount, effective=effective, label=label, page=page,
            signed_on=parse_date(signed.group(1)) if signed else None,
        ))

    sentences = re.split(r"(?<=[.;])\s+", flat)
    for sentence in sentences:
        lowered = sentence.lower()
        if not contract.change_rule and re.search(r"only by|in writing|written amendment", lowered) and re.search(
            r"price|fee|rent|payment|amend|chang|variation", lowered
        ):
            contract.change_rule = re.sub(r"^\d+\.\s*[A-Za-z ]+\.\s*", "", sentence).strip()
            contract.needs_written_amendment = True
        if re.search(r"included in|at no additional charge|at no extra charge|provides all|will supply|no additional cost", lowered):
            contract.included_items.append(re.sub(r"^\d+\.\s*[A-Za-z ]+\.\s*", "", sentence).strip())
        if "invoice" in lowered and not contract.invoice_timing and re.search(r"first day|monthly|in advance|due", lowered):
            contract.invoice_timing = re.sub(r"^\d+\.\s*[A-Za-z ]+\.\s*", "", sentence).strip()

    if m := re.search(r"(\d+|[a-z]+(?:-[a-z]+)?)\s+months\s+from\s+the\s+(?:effective|commencement)\s+date", flat, re.IGNORECASE):
        contract.initial_term_months = _number(m.group(1))
    elif m := re.search(r"initial\s+term\s+is\s+(\d+|[a-z-]+)\s+months", flat, re.IGNORECASE):
        contract.initial_term_months = _number(m.group(1))
    elif m := re.search(r"(\d+|[a-z]+)\s+years\s+from\s+the\s+(?:effective|commencement)\s+date", flat, re.IGNORECASE):
        years = _number(m.group(1))
        contract.initial_term_months = years * 12 if years else None
    if m := re.search(r"(\d+)-month\s+terms", flat, re.IGNORECASE):
        contract.renewal_months = int(m.group(1))
    if m := re.search(r"(\d+)\s+days['’]?\s+(?:written\s+)?notice", flat, re.IGNORECASE):
        contract.notice_days = int(m.group(1))

    if not contract.terms:
        contract.problems.append("No monthly amount could be read from this contract.")
    if not contract.vendor:
        contract.problems.append("The vendor's name could not be read from this contract.")
    return contract


def _tidy_label(heading: str) -> str:
    """'LEASE AMENDING AGREEMENT No. 1' -> 'Lease Amending Agreement No. 1'."""
    words = []
    for word in heading.split():
        words.append(word if re.fullmatch(r"No\.?|\d+", word) else word.capitalize())
    label = " ".join(words)
    m = re.match(r"^(.*?No\.?\s*\d+)", label)
    return m.group(1) if m else label


def _number(text: str) -> int | None:
    text = text.lower()
    if text.isdigit():
        return int(text)
    return _NUMBER_WORDS.get(text)
