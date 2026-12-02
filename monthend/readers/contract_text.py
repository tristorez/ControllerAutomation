"""Pattern reading of a contract's price terms from its text.

Contracts are prose, so the AI reader is the main reader for them. This plain reader does
two jobs beside it: it is an independent check on the one thing that matters most (the
monthly amount and the date it applies from), and it is what the tool falls back on when
there is no AI key.
"""

from __future__ import annotations

import re

from ..dates import day_text, parse_date
from ..models import ORIGINAL_AGREEMENT, Contract, ContractTerm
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
# 'Signed by both parties on June 14, 2026.' A deadline ('return it signed on or before October 31') is not a signing.
_SIGNED = re.compile(r"signed\s+(?:by\s+both\s+parties\s+)?on\s+(?!(?:or\s+)?(?:before|prior|after|by)\b)(.{0,40})",
                     re.IGNORECASE)
# The same, saying in so many words that both parties signed: what decides on a scan, where ink signatures can't be read.
_SIGNED_BY_BOTH = re.compile(r"signed\s+by\s+both\s+parties\s+on\s+(?!(?:or\s+)?(?:before|prior|after|by)\b)(.{0,40})",
                             re.IGNORECASE)
# 'replacing $385.00 with $410.00 per month', 'increased from $385.00 to $410.00': the new price is the second.
_NEW_PRICE = re.compile(
    r"(?:replac\w*\s+\$\s?[\d,]+(?:\.\d{2})?(?:\s+(?:per|a)\s+month)?\s+with"
    r"|(?:increas|chang|amend|rais)\w*\s+(?:from\s+\$\s?[\d,]+(?:\.\d{2})?\s+)?to)\s+\$\s?([\d,]+(?:\.\d{2})?)",
    re.IGNORECASE)
# A signature block opens 'For the Contractor:'; the line it is signed on carries a mark of
# signing ('/s/ R. Delgado', an e-signature stamp). A blank line, or a name printed under one,
# is not a signature.
_BLOCK_START = re.compile(r"^\s*For\s+the\s+([A-Z][A-Za-z]+)\s*:\s*(.*)$")
_OPENING = re.compile(r"For\s+the\s+([A-Z][A-Za-z]+)\s*:")
# A mark of signing followed by a name. '/s/ ____' with only a rule after it is a place to sign, and so
# is '/s/ Name: ____' or '/s/ Signature ____': a label, then a rule, is not a name.
_NOT_A_NAME = r"(?![A-Za-z]+\s*:)(?![A-Za-z]+\s*_{2,})"
_SIGNATURE_MARK = re.compile(
    r"(?:^|\s)/s/\s*" + _NOT_A_NAME + r"[A-Za-z]"
    r"|\b(?:docusigned by|signed electronically by|electronically signed by|digitally signed by)\s*:?\s*"
    + _NOT_A_NAME + r"[A-Za-z]",
    re.IGNORECASE)
# One party's place on a line of signatures side by side: a signature, or a blank rule.
_SLOT = re.compile(r"/s/\s*[A-Za-z][^/_]*|(?:docusigned by|signed electronically by|electronically signed by|"
                   r"digitally signed by)\s*:?\s*[A-Za-z][^/_]*|/s/\s*_{2,}|_{3,}", re.IGNORECASE)
_DATE_VALUE = re.compile(r"\bDate\s*:\s*((?:[A-Za-z]+\.? \d{1,2},? \d{4})|(?:\d{4}-\d{1,2}-\d{1,2})|(?:\d{1,2}/\d{1,2}/\d{2,4}))")
_DATE_LABEL = re.compile(r"\bDate\s*:\s*(.+)$")
_AMENDMENT_HEADING = re.compile(r"amend(?:ment|ing)", re.IGNORECASE)
_CLAUSE_HEADING = re.compile(r"^\d+\.\s*[A-Za-z ]+\.\s*")     # '7. Price changes. ' before a clause's sentence
_NUMBER_WORDS = {
    "twelve": 12, "eighteen": 18, "twenty-four": 24, "thirty-six": 36, "forty-eight": 48, "sixty": 60,
    "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10,
}


def read_contract_text(pages: list[Page], file: str, sha: str = "", customer_hint: str = "", reader: str = "") -> Contract:
    """``reader`` is how the file's words were read ("text", "ocr:<engine>", "text+ocr:<engine>"): an amendment
    read from a scan or a photo is judged as one (see ``_signed_on``)."""
    contract = Contract(file=file, sha=sha, reader="text")
    texts = [page.text() for page in pages]
    # Pages read from a picture: the whole file by OCR, a scanner's own OCR behind a scan, or a scanned page in a
    # typed file, whose words carry the OCR engine's line numbers (a text layer's do not).
    pictured = [reader.startswith("ocr:") or page.hidden or any(word.line >= 0 for word in page.words) for page in pages]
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
    section_pages: list[list[int]] = []
    for number, text in enumerate(texts, 1):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        heading = next((line for line in lines[:3] if line.isupper() or _AMENDMENT_HEADING.search(line)), lines[0] if lines else "")
        # A vendor's letterhead may sit above the heading of an amendment sent on its own.
        titled = next((line for line in lines[:3] if len(line) <= 80 and _AMENDMENT_HEADING.search(line)
                       and (line.isupper() or re.match(r"^(?:amendment|lease amending|amending)\b", line, re.IGNORECASE))), None)
        # An amendment usually follows its agreement in the same file. One sent as a file of its
        # own opens with its heading as the very first line: it is an amendment all the same.
        # (Only the first line counts there: "may be amended only in writing" further down
        # the first page of an agreement does not make the agreement an amendment.)
        alone = number == 1 and bool(lines) and (
            (len(lines[0]) <= 80 and bool(_AMENDMENT_HEADING.search(lines[0]))) or titled is not None)
        is_amendment = (bool(_AMENDMENT_HEADING.search(heading)) and number > 1) or alone
        if alone:
            heading = lines[0] if _AMENDMENT_HEADING.search(lines[0]) else titled
        if is_amendment or not sections:
            label = _tidy_label(heading) if is_amendment else ORIGINAL_AGREEMENT
            sections.append((label, number, text))
            section_pages.append([number])
        else:
            label, page, earlier = sections[-1]
            sections[-1] = (label, page, earlier + "\n" + text)
            section_pages[-1].append(number)

    for (label, page, text), numbers in zip(sections, section_pages):
        body = re.sub(r"\s+", " ", text)
        amounts = ((_NEW_PRICE.findall(body) if label != ORIGINAL_AGREEMENT else [])
                   or _PER_MONTH.findall(body) or _MONTHLY.findall(body))
        if not amounts:
            continue
        amount = parse_money(amounts[0])
        # An amendment says when it applies from; the agreement, or an amendment that states its own, has an 'Effective date:'.
        applies = [] if label == ORIGINAL_AGREEMENT else [parse_date(m.group(1)) for m in _APPLIES_FROM.finditer(body)]
        effective = next((date for date in applies if date), None)
        if effective is None and (start := _START.search(body)):
            effective = parse_date(start.group(1))
        if amount is None or effective is None:
            contract.problems.append(f"{label}: the monthly amount or the date it applies from could not be read.")
            continue
        # Its signature blocks are on a scan or a photo when every page that holds one was read from a picture.
        on_blocks = [number for number in numbers if _OPENING.search(texts[number - 1])]
        scanned = bool(on_blocks) and all(pictured[number - 1] for number in on_blocks)
        signed_on, note = _signed_on(label, text, body, scanned)
        contract.terms.append(ContractTerm(
            amount=amount, effective=effective, label=label, page=page, signed_on=signed_on, note=note,
        ))

    sentences = re.split(r"(?<=[.;])\s+", flat)
    for sentence in sentences:
        lowered = sentence.lower()
        if not contract.change_rule and re.search(r"only by|in writing|written amendment", lowered) and re.search(
            r"price|fee|rent|payment|amend|chang|variation", lowered
        ):
            contract.change_rule = _CLAUSE_HEADING.sub("", sentence).strip()
            contract.needs_written_amendment = True
        if re.search(r"included in|at no additional charge|at no extra charge|provides all|will supply|no additional cost", lowered):
            contract.included_items.append(_CLAUSE_HEADING.sub("", sentence).strip())
        if "invoice" in lowered and not contract.invoice_timing and re.search(r"first day|monthly|in advance|due", lowered):
            contract.invoice_timing = _CLAUSE_HEADING.sub("", sentence).strip()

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


def _signed_on(label: str, text: str, body: str, scanned: bool = False):
    """(date signed, what is missing) for one part of a contract.

    An amendment counts only once both parties have signed it, so its signature blocks are
    judged first: a blank line in them leaves it unsigned whatever its sentences say ('signed
    by both parties on ...' typed above a blank line, or 'return it signed on or before ...').
    A sentence giving the signing date is used only where the blocks cannot settle it: there
    are none, or every party has signed and the lines carry no dates.

    On a scan or a photo (``scanned``) a line signed in ink reads as blank, so there a line that
    looks blank does not decide: 'Signed by both parties on <date>' does, and the note says so.
    A deadline ('return it signed on or before ...') never counts as a signing.
    """
    stated = _SIGNED.search(body)
    stated_on = parse_date(stated.group(1)) if stated else None
    if label == ORIGINAL_AGREEMENT:
        return stated_on, ""
    signed_on, note = _signature_blocks(text)
    if signed_on is None and note in ("", _UNDATED) and stated_on is not None:
        return stated_on, ""
    if signed_on is None and note not in ("", _UNDATED) and scanned and (both := _SIGNED_BY_BOTH.search(body)):
        if said_on := parse_date(both.group(1)):
            return said_on, (f"The signature lines can't be read on a scan; the amendment says it was signed by both "
                             f"parties on {day_text(said_on)}, which is taken as its signing date.")
    return signed_on, note


_UNDATED = "Every party has signed, but not every signature is dated."


def _signature_blocks(text: str):
    """(date signed, what is missing) from the 'For the X:' blocks at the foot of an amendment.

    Each block is judged on its own lines only: the line it is signed on (the rest of the
    'For the X:' line, or the line under it) and at most two more, stopping at the next block
    or a blank line. A block is signed only when that signature line carries a mark of
    signing. Its date counts only from a 'Date:' label in its own lines, and only when the
    block is signed. So a date typed beside a blank line, a covering letter's date further
    down, or 'dated' in a sentence can never make an unsigned paper look signed.

    Signed by every party and every signature dated: the later date. Otherwise no date, and
    the reason: the commonest case is the vendor's copy sent for countersigning.
    """
    lines = [line.strip() for line in text.splitlines()]
    blocks: list[tuple[str, bool, object]] = []
    for index, line in enumerate(lines):
        opening = _BLOCK_START.match(line)
        if not opening:
            continue
        side_by_side = [m.group(1).lower() for m in _OPENING.finditer(line)]
        if len(side_by_side) > 1:
            blocks += _blocks_side_by_side(side_by_side, lines[index + 1:index + 4])
            continue
        party, rest = opening.group(1).lower(), opening.group(2).strip()
        own = _own_lines(lines[index + 1:index + 4])
        signature_line = rest or (own.pop(0) if own else "")
        signed = bool(_SIGNATURE_MARK.search(signature_line))
        when = None
        if signed:
            for candidate in [signature_line] + own:
                if label := _DATE_LABEL.search(candidate):
                    when = parse_date(label.group(1))
                    break
        blocks.append((party, signed, when))
    if len(blocks) < 2:
        return None, ""
    signed = [party for party, has, _ in blocks if has]
    unsigned = [party for party, has, _ in blocks if not has]
    if unsigned:
        lines_blank = " and ".join(f"the {party}'s" for party in unsigned) + (
            " signature lines are blank." if len(unsigned) > 1 else " signature line is blank.")
        if not signed:
            return None, f"Neither party has signed: {lines_blank}"
        return None, f"Signed by {' and '.join(f'the {party}' for party in signed)} only; {lines_blank}"
    dates = [when for _, _, when in blocks if when]
    if len(dates) < len(blocks):
        return None, _UNDATED
    return max(dates), ""


def _blocks_side_by_side(parties: list[str], below: list[str]) -> list[tuple[str, bool, object]]:
    """Signature blocks laid out in columns: 'For the Contractor: For the Client:' on one line.

    The text runs the columns together, left to right, so the line under the openings is cut
    into one place per party, in the same order: a signature, or a blank rule. When the places
    cannot be told apart, nobody is taken to have signed. Dates are read in the same order from
    the 'Date:' labels of the next lines.
    """
    own = _own_lines(below)
    slots = _SLOT.findall(own[0]) if own else []
    if len(slots) != len(parties):
        return [(party, False, None) for party in parties]
    dates = [parse_date(m.group(1)) for line in own for m in _DATE_VALUE.finditer(line)]
    dates = dates if len(dates) == len(parties) else [None] * len(parties)
    signed = [bool(_SIGNATURE_MARK.search(" " + slot)) for slot in slots]
    return [(party, has, when if has else None) for party, has, when in zip(parties, signed, dates)]


def _own_lines(below: list[str]) -> list[str]:
    """A signature block's own lines: those under its opening, up to a blank line or the next block."""
    own: list[str] = []
    for line in below:
        if not line or _BLOCK_START.match(line):
            break
        own.append(line)
    return own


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
