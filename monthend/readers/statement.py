"""Reads a bank statement from words with positions (a text PDF or an OCR'd scan).

Two independent signals give the direction of each line:

* which column the amount sits under (found from the page's own header row), and
* whether the running balance went up or down.

When the balance does not follow from the previous line at all, lines are missing in
between. That is recorded as a gap rather than guessed at.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

from ..dates import parse_date, parse_period
from ..models import BalanceGap, BankLine, BankStatement
from ..money import ZERO, is_printed_amount, parse_money
from .words import Page, Word, left_block, row_text

_WITHDRAWAL_LABELS = {"withdrawals", "withdrawal", "debits", "debit", "payments", "paid"}
_DEPOSIT_LABELS = {"deposits", "deposit", "credits", "credit", "received"}
_BALANCE_LABELS = {"balance"}

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_LINE_DATE = re.compile(
    rf"^(?:(?P<mon>{_MONTH})\s+(?P<day>\d{{1,2}})|(?P<day2>\d{{1,2}})\s+(?P<mon2>{_MONTH})|(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})|(?P<slash>\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?))\b",
    re.IGNORECASE,
)

_ACCOUNT = re.compile(r"\b([A-Z][A-Za-z ]{2,30}?)\s+account\s+(?:no\.?|number|#)?\s*:?\s*(\d[\d-]{5,})", re.IGNORECASE)
_ACCOUNT_BARE = re.compile(r"\baccount\s+(?:no\.?|number|#)?\s*:?\s*(\d[\d-]{5,})", re.IGNORECASE)
_AMOUNT = r"\$?\s*([\d,]+\.\d{2})"
# A dated row that only states a balance: the opening or closing balance, or one carried between pages.
_BALANCE_ROW = re.compile(r"^(?:opening|closing|ending|starting|beginning|previous)\s+balance\b|"
                          r"^balance\s+(?:brought\s+|carried\s+)?forward\b", re.IGNORECASE)
_DAY_AND_MONTH = re.compile(r"^(\d{1,2})/(\d{1,2})$")     # '09/03': a line's date with no year


def looks_like_statement(text: str) -> bool:
    lowered = text.lower()
    signals = sum(
        phrase in lowered
        for phrase in ("statement period", "opening balance", "closing balance", "account statement", "total withdrawals")
    )
    return signals >= 2


def read_statement(pages: list[Page], file: str, reader: str, default_year: int | None = None) -> BankStatement:
    statement = BankStatement(file=file, reader=reader)
    # In the order the bank printed them: pages scanned out of order would otherwise break the running balance.
    pages = sorted(pages, key=lambda page: _printed_page_number(page) or page.number)
    all_text = "\n".join(page.text() for page in pages)
    _read_header(statement, pages, all_text)

    year_hint = statement.period_end.year if statement.period_end else default_year
    columns: dict[str, float] | None = None
    previous_balance = statement.opening
    previous_line: BankLine | None = None
    seq = 0

    for page in pages:
        printed_page = _printed_page_number(page) or page.number
        if printed_page not in statement.pages_seen:
            statement.pages_seen.append(printed_page)
        rows = page.rows()
        page_columns = _find_columns(rows)
        if page_columns:
            columns = page_columns

        for row in rows:
            parsed = _transaction(row)
            if parsed is None:
                continue
            date_text, description, amount_word, balance_word = parsed
            if _BALANCE_ROW.match(description):
                continue     # 'Sep 01 Opening balance 1,000.00': a balance, read with the header, not a transaction
            date = _line_date(date_text, statement, year_hint)
            amount = parse_money(amount_word.text)
            amount = abs(amount) if amount is not None else None    # its column says which way it went
            balance = parse_money(balance_word.text) if balance_word else None
            if date is None or amount is None:
                statement.problems.append(f"Page {printed_page}: could not read the line '{' '.join(w.text for w in row)}'.")
                continue

            by_column = _direction_by_column(amount_word, columns)
            by_balance = _direction_by_balance(previous_balance, amount, balance)
            direction = by_balance or by_column or _direction_by_words(description)
            if by_balance and by_column and by_balance != by_column:
                statement.problems.append(
                    f"Page {printed_page}, {date:%b %d} {description}: the amount sits in the {by_column} column "
                    f"but the balance moved as a {by_balance}. I followed the balance."
                )
            if direction is None:
                direction = "withdrawal"
                statement.problems.append(
                    f"Page {printed_page}, {date:%b %d} {description}: could not tell withdrawal from deposit; "
                    "treated as a withdrawal."
                )

            seq += 1
            line = BankLine(
                account=statement.account, seq=seq, date=date, description=description,
                withdrawal=amount if direction == "withdrawal" else ZERO,
                deposit=amount if direction == "deposit" else ZERO,
                balance=balance, page=printed_page,
            )

            if by_balance is None and (gap := balance_gap(statement, previous_balance, previous_line, line)):
                statement.gaps.append(gap)

            if amount_word.conf < 60 or (balance_word is not None and balance_word.conf < 60):
                statement.problems.append(
                    f"Page {printed_page}, {date:%b %d} {description}: the amount was hard to read; check it against the scan."
                )

            statement.lines.append(line)
            previous_line = line
            previous_balance = carried_balance(previous_balance, line)

    _closing_checks(statement, previous_balance, previous_line)
    return statement


def balance_gap(statement: BankStatement, previous_balance: Decimal | None, previous_line: BankLine | None,
                line: BankLine) -> BalanceGap | None:
    """The break before ``line`` when its balance does not follow from the one before: something is missing in between."""
    if previous_balance is None or line.balance is None or previous_balance + line.amount == line.balance:
        return None
    return BalanceGap(
        before_seq=previous_line.seq if previous_line else None, after_seq=line.seq,
        net=line.balance - (previous_balance + line.amount),
        from_date=previous_line.date if previous_line else statement.period_start, to_date=line.date,
        missing_pages=list(range((previous_line.page or line.page) + 1, line.page)) if previous_line else [],
    )


def carried_balance(previous_balance: Decimal | None, line: BankLine) -> Decimal | None:
    """The running balance after ``line``: the one printed on it, or worked out from the one before."""
    if line.balance is not None:
        return line.balance
    return previous_balance + line.amount if previous_balance is not None else None


# --------------------------------------------------------------------------- header


def _read_header(statement: BankStatement, pages: list[Page], text: str) -> None:
    first_rows = pages[0].rows() if pages else []
    if first_rows:
        # The bank's name is the left-hand block of the first row; a wide gap ends it.
        statement.bank = row_text(left_block(first_rows[0])).strip()

    for line in text.splitlines():
        if m := _ACCOUNT.search(line):
            statement.label = f"{m.group(1).strip().split()[-1].capitalize()} account"
            statement.account = m.group(2)
            holder = line[: m.start()].strip(" ,;:-")
            if holder:
                statement.holder = holder
            break
    if not statement.account:
        if m := _ACCOUNT_BARE.search(text):
            statement.account = m.group(1)

    period_line = re.search(r"statement period:?\s*(.+)", text, re.IGNORECASE)
    period = parse_period(period_line.group(1) if period_line else text)
    if period:
        statement.period_start, statement.period_end = period

    statement.opening = _labelled_amount(pages, text, r"opening balance|balance forward|previous balance")
    statement.closing = _labelled_amount(pages, text, r"closing balance|ending balance")
    statement.stated_withdrawals = _labelled_amount(pages, text, r"total withdrawals|total debits")
    statement.stated_deposits = _labelled_amount(pages, text, r"total deposits|total credits")
    if m := re.search(r"number of items:?\s*(\d+)", text, re.IGNORECASE):
        statement.stated_count = int(m.group(1))
    expected = printed_page_count(text)
    if expected:
        statement.pages_expected = expected
    # On a scan the bank's name (often light text on a dark band) may not be read at all, and
    # the first row is then the account holder. Leave the bank blank rather than name the holder.
    if statement.bank and statement.holder and statement.bank.strip() == statement.holder.strip():
        statement.bank = None


def _labelled_amount(pages: list[Page], text: str, label_pattern: str) -> Decimal | None:
    """The amount printed beside a label such as 'Opening balance'.

    Found by position: the nearest amount to the right of the label, on its row or just
    above or below it. Right-aligned figures on a scan often sit a few pixels off the
    label's row, so reading the text line by line is not enough.
    """
    for page in pages:
        amounts = [w for w in page.words if is_printed_amount(w.text)]
        for row in page.rows():
            offsets, cursor = [], 0
            for word in row:
                offsets.append((cursor, cursor + len(word.text)))
                cursor += len(word.text) + 1
            row_text = " ".join(w.text for w in row)
            m = re.search(label_pattern, row_text, re.IGNORECASE)
            if not m:
                continue
            label_words = [w for w, (start, end) in zip(row, offsets) if start < m.end() and end > m.start()]
            if not label_words:
                continue
            label_end = max(w.x1 for w in label_words)
            label_mid = sum(w.mid for w in label_words) / len(label_words)
            height = max(w.height for w in label_words)
            on_row = [w for w in row if is_printed_amount(w.text)]
            if on_row:
                # The row has figures of its own: the label's amount is the next one to its right, or
                # it could not be read. Never borrow a figure from the row above or below.
                candidates = [w for w in on_row if w.x0 >= label_end - 1]
            else:
                candidates = [
                    w for w in amounts
                    if w.x0 >= label_end - 1 and abs(w.mid - label_mid) <= 2.2 * height
                ]
            if candidates:
                best = min(candidates, key=lambda w: (round(abs(w.mid - label_mid) / height), w.x0 - label_end))
                return parse_money(best.text)
    # Fall back to the text as read: the amount straight after the label on the same line.
    m = re.search(rf"(?:{label_pattern})[ \t]*:?[ \t]*{_AMOUNT}", text, re.IGNORECASE)
    return parse_money(m.group(1)) if m else None


def _printed_page_number(page: Page) -> int | None:
    m = re.search(r"page\s+(\d+)\s+of\s+\d+", page.text(), re.IGNORECASE)
    return int(m.group(1)) if m else None


def printed_page_count(text: str) -> int | None:
    """How many pages a document says it has: the largest N in its "Page n of N" lines, if it prints any."""
    counts = [int(n) for n in re.findall(r"page\s+\d+\s+of\s+(\d+)", text, re.IGNORECASE)]
    return max(counts) if counts else None


_OWN_NUMBERING = re.compile(r"\W*page\s+(\d+)\s+of\s+(\d+)\W*", re.IGNORECASE)


def own_page_numbering(page: Page) -> tuple[int, int] | None:
    """The page's own "Page n of N", if it prints one: (n, N).

    Only a "Page n of N" that is a piece of text of its own counts, alone on its line or set
    apart from the rest of the line by a wide gap, as page numbers are printed. One inside a
    sentence does not: "you are right that page 3 of 4 was left out" is about another document.
    """
    for row in page.rows():
        piece: list[Word] = []
        for word in [*row, None]:
            ends = word is None or (piece and word.x0 - piece[-1].x1 > 3 * max(word.height, piece[-1].height))
            if ends and piece:
                if found := _OWN_NUMBERING.fullmatch(" ".join(w.text for w in piece)):
                    return int(found.group(1)), int(found.group(2))
                piece = []
            if word is not None:
                piece.append(word)
    return None


def own_page_count(pages: list[Page]) -> int | None:
    """How many pages a document says it has, from its pages' own numbering (see ``own_page_numbering``)."""
    counts = [found[1] for found in map(own_page_numbering, pages) if found]
    return max(counts) if counts else None


def missing_pages(pages: list[Page]) -> list[int]:
    """The pages a document says it has but does not hold, judged from its pages' own numbering.

    Each page counts as the number it prints, or as its place in the file if it prints none.
    Nothing is missing from a document that prints no numbering of its own. The Add files page
    uses this for any typed PDF. A statement's reading (``read_statement``) takes its numbering
    from any "Page n of N" in its text; on a statement, which prints its own, the two agree.
    """
    numbering = [own_page_numbering(page) for page in pages]
    counts = [found[1] for found in numbering if found]
    if not counts:
        return []
    seen = {found[0] if found else page.number for page, found in zip(pages, numbering)}
    return [number for number in range(1, max(counts) + 1) if number not in seen]


# --------------------------------------------------------------------------- lines


def _find_columns(rows: list[list[Word]]) -> dict[str, float] | None:
    """Right edges of the Withdrawals, Deposits and Balance columns, from the page's header row."""
    for row in rows:
        found: dict[str, float] = {}
        for word in row:
            label = word.text.strip(" :").lower()
            if label in _WITHDRAWAL_LABELS:
                found["withdrawal"] = word.x1
            elif label in _DEPOSIT_LABELS:
                found["deposit"] = word.x1
            elif label in _BALANCE_LABELS:
                found["balance"] = word.x1
        if "withdrawal" in found and "deposit" in found:
            return found
    return None


def _transaction(row: list[Word]):
    """If the row is a statement line, return (date text, description, amount word, balance word or None)."""
    text = " ".join(w.text for w in row)
    m = _LINE_DATE.match(text)
    if not m:
        return None
    amounts = [w for w in row if is_printed_amount(w.text)]
    if not amounts:
        return None
    # The last amounts on the row are the transaction amount and the running balance.
    if len(amounts) >= 2:
        amount_word, balance_word = amounts[-2], amounts[-1]
    else:
        amount_word, balance_word = amounts[-1], None
    date_text = m.group(0)
    consumed = len(date_text.split())
    description_words = [w.text for w in row[consumed:] if w is not amount_word and w is not balance_word]
    return date_text, " ".join(description_words).strip(), amount_word, balance_word


def _line_date(date_text: str, statement: BankStatement, year_hint: int | None) -> dt.date | None:
    if _DAY_AND_MONTH.match(date_text) and year_hint:
        # The statement's year goes with it; of month/day and day/month, the one nearer the period's end is taken.
        date_text = f"{date_text}/{year_hint}"
    date = parse_date(date_text, default_year=year_hint, near=statement.period_end)
    if date is None:
        return None
    # A statement that runs over a year end: December lines belong to the earlier year.
    if statement.period_start and statement.period_end and statement.period_start.year != statement.period_end.year:
        if date.month >= statement.period_start.month and date > statement.period_end:
            date = date.replace(year=statement.period_start.year)
    return date


def _direction_by_column(amount_word: Word, columns: dict[str, float] | None) -> str | None:
    if not columns:
        return None
    to_withdrawal = abs(amount_word.x1 - columns["withdrawal"])
    to_deposit = abs(amount_word.x1 - columns["deposit"])
    if to_withdrawal == to_deposit:
        return None
    return "withdrawal" if to_withdrawal < to_deposit else "deposit"


def _direction_by_balance(previous: Decimal | None, amount: Decimal, balance: Decimal | None) -> str | None:
    if previous is None or balance is None or amount == ZERO:
        return None
    if previous + amount == balance:
        return "deposit"
    if previous - amount == balance:
        return "withdrawal"
    return None


def _direction_by_words(description: str) -> str | None:
    lowered = description.lower()
    if any(word in lowered for word in ("deposit", "credit", "settlement", "interest", "refund from")):
        return "deposit"
    if any(word in lowered for word in ("payment", "fee", "withdrawal", "debit", "transfer to", "cheque")):
        return "withdrawal"
    return None


# --------------------------------------------------------------------------- checks


def _closing_checks(statement: BankStatement, last_balance: Decimal | None, last_line: BankLine | None) -> None:
    if statement.closing is not None and last_balance is not None and last_balance != statement.closing:
        statement.gaps.append(BalanceGap(
            before_seq=last_line.seq if last_line else None,
            after_seq=None,
            net=statement.closing - last_balance,
            from_date=last_line.date if last_line else statement.period_start,
            to_date=statement.period_end,
        ))
    if not statement.lines:
        statement.problems.append("No transaction lines could be read from this statement.")
    if statement.opening is None:
        statement.problems.append("The opening balance could not be read.")
    if statement.closing is None:
        statement.problems.append("The closing balance could not be read.")
    statement.pages_seen.sort()
