"""Bank reconciliation for one account: every bank line against the ledger, to the cent.

The passes run from most certain to least, and nothing is ever matched on a guess:

1. Carried-in items first. Anything left open last month settles before this month's items.
2. One to one: same amount, the payee named in the bank description, dates close together.
3. One to one: same amount and close dates, when the names do not confirm it.
4. One to one over a wider date window, only when amount and payee point to a single pair.
5. Groups: one line on one side equals several on the other, only when exactly one
   combination fits.
6. Near misses (same payee, different amount) are linked as one exception, never matched.
7. Leftovers become reconciling items, each with a reason.

A statement with a missing page is handled honestly: ledger entries that fall in the gap are
confirmed in total against the statement's own totals, and marked as not ticked line by line.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, Field

from ..dates import month_key
from ..models import BankLine, BankStatement, Finding, Ledger, LedgerLine, Match, SourceRef, SuggestedEntry
from ..money import ZERO, fmt
from ..names import payee_score, slug

WINDOW = (-1, 7)          # bank date minus ledger date, in days, for an ordinary match
WIDE_WINDOW = (-7, 14)    # allowed only when amount and payee single out one pair
NAME_OK = 0.6             # payee score needed to call two names the same
MAX_GROUP = 4             # most lines in a grouped match
MAX_POOL = 14             # most candidates searched for a group
IN_TRANSIT_DAYS = 5       # a ledger entry this close to month-end is normal timing


class RecRow(BaseModel):
    """One row of the reconciliation as Dana's tab shows it."""

    side: Literal["bank", "ledger"]
    date: dt.date
    description: str
    withdrawal: Decimal = ZERO
    deposit: Decimal = ZERO
    ledger_entries: list[str] = Field(default_factory=list)
    ledger_amount: Decimal | None = None
    status: Literal["Matched", "Confirmed in total", "Exception"]
    reason: str = ""
    page: int | None = None
    carried_from: str | None = None


class Cleared(BaseModel):
    """How a ledger entry on a bank account was confirmed against the statement."""

    how: Literal["bank", "total_only"]       # ticked to a bank line, or proven only in total (missing page)
    date: dt.date | None = None              # the bank's date
    page: int | None = None
    description: str = ""
    file: str = ""

    def ref(self) -> SourceRef:
        return SourceRef(kind="bank", file=self.file, page=self.page,
                         locator=f"{self.date:%b %d} {self.description}" if self.date else self.description)


class AccountRec(BaseModel):
    statement_file: str
    reader: str
    bank_account: str
    label: str
    ledger_account: str
    ledger_account_name: str = ""
    period_end: dt.date | None = None
    bank_opening: Decimal | None = None
    bank_closing: Decimal | None = None
    ledger_opening: Decimal | None = None
    ledger_closing: Decimal | None = None
    rows: list[RecRow] = Field(default_factory=list)
    matches: list[Match] = Field(default_factory=list)
    open_bank: list[BankLine] = Field(default_factory=list)       # on the bank, not in the ledger
    open_ledger: list[LedgerLine] = Field(default_factory=list)   # in the ledger, not on the bank
    open_ledger_from: dict[str, str] = Field(default_factory=dict)  # ledger line id -> month it was first open
    gap_confirmed: list[str] = Field(default_factory=list)        # ledger line ids proven in total only
    aliases: dict[str, str] = Field(default_factory=dict)         # bank wordings learned to mean a ledger payee
    cleared: dict[str, Cleared] = Field(default_factory=dict)     # ledger line id -> how it cleared the bank
    adjusted_ledger: Decimal | None = None
    adjusted_bank: Decimal | None = None
    difference: Decimal | None = None
    findings: list[Finding] = Field(default_factory=list)

    @property
    def title(self) -> str:
        return f"{self.label} {self.bank_account}".strip()

    @property
    def reconciled(self) -> bool:
        return self.difference is not None and self.difference == ZERO

    @property
    def bank_line_count(self) -> int:
        return sum(1 for row in self.rows if row.side == "bank" and not row.carried_from)

    @property
    def matched_count(self) -> int:
        return sum(1 for row in self.rows if row.side == "bank" and not row.carried_from and row.status == "Matched")


# --------------------------------------------------------------------------- pairing accounts


def pair_accounts(statements: list[BankStatement], ledger: Ledger, known: dict[str, str] | None = None,
                  bank_accounts: list[str] | None = None) -> list[tuple[BankStatement, str | None]]:
    """Decide which ledger account each statement belongs to.

    ``known`` is the mapping remembered from earlier months. Otherwise a statement is paired
    with the ledger bank account whose name it shares a word with ("Operating account" and
    "Operating bank account"), with equal opening balances as the tie-breaker.
    """
    known = known or {}
    candidates = bank_accounts or list(ledger.opening_balances) or [
        account for account, name in ledger.account_names.items() if "bank" in name.lower()
    ]
    pairs: list[tuple[BankStatement, str | None]] = []
    taken: set[str] = set()
    for statement in statements:
        if statement.account in known and known[statement.account] in candidates:
            pairs.append((statement, known[statement.account]))
            taken.add(known[statement.account])
            continue
        best, best_score = None, 0.0
        for account in candidates:
            if account in taken:
                continue
            name = ledger.account_names.get(account, "")
            score = payee_score(statement.label.replace("account", ""), name)
            if statement.opening is not None and ledger.opening_balances.get(account) == statement.opening:
                score += 0.5
            if score > best_score:
                best, best_score = account, score
        if best is not None:
            taken.add(best)
        pairs.append((statement, best))
    return pairs


# --------------------------------------------------------------------------- the reconciliation


def reconcile_account(
    statement: BankStatement,
    ledger: Ledger,
    ledger_account: str,
    carry_bank: list[BankLine] | None = None,
    carry_ledger: list[tuple[str, LedgerLine]] | None = None,
    aliases: dict[str, str] | None = None,
    chart: dict[str, str] | None = None,
) -> AccountRec:
    """Reconcile one statement to one ledger bank account.

    ``carry_bank`` are bank lines left unbooked in earlier months (each has ``carried_from``
    set). ``carry_ledger`` are ledger lines left outstanding in earlier months, as
    (month, line) pairs. ``aliases`` are bank wordings already known to mean a ledger payee.
    """
    rec = AccountRec(
        statement_file=statement.file, reader=statement.reader, bank_account=statement.account,
        label=statement.label, ledger_account=ledger_account,
        ledger_account_name=ledger.account_names.get(ledger_account, ""),
        period_end=statement.period_end or ledger.period_end,
        bank_opening=statement.opening, bank_closing=statement.closing,
        ledger_opening=ledger.opening_balances.get(ledger_account),
    )
    if rec.ledger_opening is not None:
        rec.ledger_closing = ledger.closing_balance(ledger_account)

    carry_bank = list(carry_bank or [])
    carry_ledger = list(carry_ledger or [])
    carry_bank, carry_ledger = _settle_backdated(rec, carry_bank, carry_ledger)

    bank: dict[str, BankLine] = {line.id: line for line in carry_bank}
    bank.update({line.id: line for line in statement.lines})
    books: dict[str, LedgerLine] = {}
    carried_ledger_month: dict[str, str] = {}
    for month, line in carry_ledger:
        key = f"{month}:{line.id}"
        books[key] = line
        carried_ledger_month[key] = month
    books.update({line.id: line for line in ledger.on_account(ledger_account)})

    state = _State(bank, books, carried_ledger_month, aliases)
    state.chart = {**(chart or {}), **ledger.account_names}     # every account the clinic's ledger is known to have
    _pass_one_to_one(state, need_name=True, window=WINDOW, kind="exact")
    _pass_one_to_one(state, need_name=False, window=WINDOW, kind="amount_date")
    _pass_wide_window(state)
    _pass_groups(state, rec)
    _pass_reversals(state)
    near_misses = _pass_near_misses(state)
    _confirm_gaps(state, statement, rec)

    rec.matches = state.matches
    rec.aliases = state.aliases
    for match in state.matches:
        bank_lines = [state.bank[i] for i in match.bank_ids]
        for ledger_id in match.ledger_ids:
            if match.kind == "gap_total":
                rec.cleared[ledger_id] = Cleared(how="total_only", file=statement.file,
                                                 description="statement page missing; confirmed in total")
            elif bank_lines:
                last = max(bank_lines, key=lambda line: line.date)
                rec.cleared[ledger_id] = Cleared(how="bank", date=last.date, page=last.page,
                                                 description=last.description, file=statement.file)
    _leftovers(state, statement, ledger, rec, near_misses)
    _explain_opening_difference(rec)
    _statement_findings(statement, rec, state)
    _proof(rec)
    _rows(state, statement, rec, near_misses)
    return rec


def _explain_opening_difference(rec: AccountRec) -> None:
    """Where the opening balances differ and nothing carried explains it, say which of this month's items would.

    This is what a clinic's first month looks like when last month's reconciliation had open
    items: the bank charges booked this month for last month, or last month's payment
    reaching the bank this month. The tool has no earlier month to carry them from, so it
    cannot settle them, but it can point at them. Only a single exact combination of at most
    four leftover items is offered, and it is offered as something to confirm.
    """
    finding = next((f for f in rec.findings if f.rule == "opening_balance_differs"), None)
    if finding is None or not finding.amount:
        return
    pool = [("ledger", line) for line in rec.open_ledger] + [("bank", line) for line in rec.open_bank if not line.carried_from]
    if not pool or len(pool) > 40:
        return
    fits = []
    for size in range(1, 5):
        for combo in combinations(pool, size):
            net = sum((line.amount if side == "ledger" else -line.amount for side, line in combo), ZERO)
            if net == finding.amount:
                fits.append(combo)
                if len(fits) > 1:
                    return           # more than one way to explain it is no explanation
    if len(fits) != 1:
        return
    named = "; ".join(
        (f"ledger entry {line.entry} ({line.payee}, {fmt(line.amount)})" if side == "ledger"
         else f"bank line {line.date:%b %d} {line.description} ({fmt(line.amount)})") for side, line in fits[0])
    finding.detail += (f" This month's leftover items include exactly that amount: {named}. They look like last month's "
                       "open items being booked or reaching the bank. If so, the account reconciles once they are set "
                       "against the opening difference.")
    finding.suggestion = ("Check them against last month's reconciliation. From the second month the tool carries open "
                          "items forward itself, so this only arises in a clinic's first month.")
    finding.facts["explained_by"] = named


def _alias_key(description: str) -> str:
    """A bank description with its numbers removed: 'BRANCH DEPOSIT', 'TRANSFER TO'."""
    return " ".join(word for word in description.upper().split() if not any(ch.isdigit() for ch in word))


class _State:
    def __init__(self, bank: dict[str, BankLine], books: dict[str, LedgerLine], carried_ledger_month: dict[str, str],
                 aliases: dict[str, str] | None = None):
        self.bank = bank
        self.books = books
        self.carried_ledger_month = carried_ledger_month
        self.aliases: dict[str, str] = dict(aliases or {})   # bank wording -> ledger payee
        self.bank_match: dict[str, Match] = {}
        self.ledger_match: dict[str, Match] = {}
        self.matches: list[Match] = []

    def bank_is_carried(self, bank_id: str) -> bool:
        return self.bank[bank_id].carried_from is not None

    def ledger_is_carried(self, ledger_id: str) -> bool:
        return ledger_id in self.carried_ledger_month

    def open_bank(self) -> list[str]:
        return [i for i in self.bank if i not in self.bank_match]

    def open_ledger(self) -> list[str]:
        return [i for i in self.books if i not in self.ledger_match]

    def record(self, match: Match) -> None:
        self.matches.append(match)
        for bank_id in match.bank_ids:
            self.bank_match[bank_id] = match
        for ledger_id in match.ledger_ids:
            self.ledger_match[ledger_id] = match

    def days(self, bank_id: str, ledger_id: str) -> int:
        return (self.bank[bank_id].date - self.books[ledger_id].date).days

    def name(self, bank_id: str, ledger_id: str) -> float:
        entry = self.books[ledger_id]
        description = self.bank[bank_id].description
        score = payee_score(description, entry.payee, entry.memo)
        # A transfer says "transfer" on both sides and names an account number, not a payee.
        if "transfer" in description.lower() and "transfer" in f"{entry.payee} {entry.memo}".lower():
            score = max(score, 0.75)
        # A wording pair already seen to be the same thing (this run or an earlier month).
        if self.aliases.get(_alias_key(description)) == entry.payee:
            score = max(score, 0.9)
        return score

    def eligible(self, bank_id: str, ledger_id: str, window: tuple[int, int]) -> bool:
        """May these two be the same transaction, as far as dates go?"""
        bank_carried, ledger_carried = self.bank_is_carried(bank_id), self.ledger_is_carried(ledger_id)
        if bank_carried and ledger_carried:
            return False   # both were open against each other last month and did not match then
        if bank_carried or ledger_carried:
            return True    # an older open item can settle at any later date
        return window[0] <= self.days(bank_id, ledger_id) <= window[1]


# --------------------------------------------------------------------------- passes


def _settle_backdated(rec: AccountRec, carry_bank: list[BankLine], carry_ledger: list[tuple[str, LedgerLine]]):
    """Check that the opening balances roll from last month, and drop carried items booked back into last month.

    At last month's close: ledger closing + unbooked bank items = bank closing + outstanding
    ledger items. So this month the bank's opening balance should equal the ledger's opening
    balance plus carried bank items less carried ledger items. If Dana booked some of those
    bank items back into last month after the export, the ledger's opening balance already
    includes them, and they are no longer open.
    """
    if rec.bank_opening is None or rec.ledger_opening is None:
        return carry_bank, carry_ledger
    required = rec.bank_opening - rec.ledger_opening
    items: list[tuple[str, int, Decimal]] = [("bank", i, line.amount) for i, line in enumerate(carry_bank)]
    items += [("ledger", i, -line.amount) for i, (_, line) in enumerate(carry_ledger)]
    everything = sum((amount for _, _, amount in items), ZERO)
    if everything == required:
        return carry_bank, carry_ledger

    # Which carried items are still open? Look for the one subset that explains the difference.
    solutions = []
    for size in range(0, len(items) + 1):
        if len(items) > MAX_POOL:
            break
        for subset in combinations(range(len(items)), size):
            if sum((items[i][2] for i in subset), ZERO) == required:
                solutions.append(set(subset))
                if len(solutions) > 1:
                    break
        if len(solutions) > 1:
            break
    if len(solutions) == 1:
        still_open = solutions[0]
        keep_bank: list[BankLine] = []
        keep_ledger: list[tuple[str, LedgerLine]] = []
        settled: list[str] = []
        for position, (side, index, _) in enumerate(items):
            if side == "bank":
                line = carry_bank[index]
                if position in still_open:
                    keep_bank.append(line)
                else:
                    settled.append(f"{line.description} {fmt(abs(line.amount))}")
            else:
                month, entry = carry_ledger[index]
                if position in still_open:
                    keep_ledger.append((month, entry))
                else:
                    settled.append(f"{entry.entry} {fmt(abs(entry.amount))}")
        if settled:
            rec.findings.append(Finding(
                rule="carried_items_backdated", family="bank", scope="month", severity="info",
                identity=f"carried_items_backdated:{rec.bank_account}:{rec.period_end}",
                facts={"items": "; ".join(settled)},
                title=f"{rec.title}: {len(settled)} item(s) carried from last month were booked back into last month",
                detail="The ledger's opening balance already includes: " + "; ".join(settled)
                       + ". They are no longer open.",
            ))
        return keep_bank, keep_ledger

    rec.findings.append(Finding(
        rule="opening_balance_differs", family="bank", scope="month",
        identity=f"opening_balance_differs:{rec.bank_account}:{rec.period_end}",
        facts={"bank_opening": str(rec.bank_opening), "ledger_opening": str(rec.ledger_opening),
               "carried": str(everything)},
        amount=required - everything,
        title=f"{rec.title}: the opening balances do not roll from last month",
        detail=(f"Bank opening {fmt(rec.bank_opening)} less ledger opening {fmt(rec.ledger_opening)} is "
                f"{fmt(required)}, but the items carried from last month come to {fmt(everything)}. "
                f"Unexplained: {fmt(required - everything)}."),
        suggestion="Check for entries posted to last month after its close, or a statement for a different period.",
    ))
    return carry_bank, carry_ledger


def _pass_one_to_one(state: _State, need_name: bool, window: tuple[int, int], kind: str) -> None:
    by_amount: dict[Decimal, list[str]] = {}
    for ledger_id in state.open_ledger():
        by_amount.setdefault(state.books[ledger_id].amount, []).append(ledger_id)

    pairs = []
    for bank_id in state.open_bank():
        line = state.bank[bank_id]
        for ledger_id in by_amount.get(line.amount, []):
            if not state.eligible(bank_id, ledger_id, window):
                continue
            score = state.name(bank_id, ledger_id)
            if need_name and score < NAME_OK:
                continue
            carried = state.bank_is_carried(bank_id) or state.ledger_is_carried(ledger_id)
            entry = state.books[ledger_id]
            # Oldest open items settle first; then the closest dates; then statement and entry order.
            pairs.append((0 if carried else 1, 0 if carried else abs(state.days(bank_id, ledger_id)), -score,
                          line.date, line.seq, entry.date, entry.row, bank_id, ledger_id, score))
    pairs.sort()
    for *_, bank_id, ledger_id, score in pairs:
        if bank_id in state.bank_match or ledger_id in state.ledger_match:
            continue
        carried = state.bank_is_carried(bank_id) or state.ledger_is_carried(ledger_id)
        note = ""
        if score < NAME_OK:
            note = (f"Matched on amount and date. Bank says '{state.bank[bank_id].description}', "
                    f"ledger says '{state.books[ledger_id].payee}'.")
        state.record(Match(kind="carry_in" if carried else kind, bank_ids=[bank_id], ledger_ids=[ledger_id],
                           days_apart=state.days(bank_id, ledger_id), note=note))

    if not need_name:
        _learn_aliases(state)


def _learn_aliases(state: _State) -> None:
    """A bank wording that matched the same ledger payee on amount and date twice or more is that payee.

    'BRANCH DEPOSIT' never names 'Counter deposit', but five exact amount-and-date matches in
    a month settle what it means. The wording is remembered for later months, where it counts
    as the payee's name. This month's matches stay recorded as amount-and-date matches, with a
    short note, because that is the evidence they rest on.
    """
    seen: dict[tuple[str, str], list[Match]] = {}
    for match in state.matches:
        if match.kind != "amount_date" or len(match.bank_ids) != 1 or len(match.ledger_ids) != 1:
            continue
        key = (_alias_key(state.bank[match.bank_ids[0]].description), state.books[match.ledger_ids[0]].payee)
        seen.setdefault(key, []).append(match)
    for (wording, payee), matches in seen.items():
        if wording and payee and len(matches) >= 2:
            state.aliases[wording] = payee
            for match in matches:
                match.note = (f"Matched on amount and date. '{wording}' matched {payee} {len(matches)} times "
                              f"this month, so it is remembered as {payee}.")


def _pass_wide_window(state: _State) -> None:
    """Same amount and payee, dates further apart: accepted only when the pair is the sole candidate both ways."""
    candidates: dict[str, list[str]] = {}
    for bank_id in state.open_bank():
        if state.bank_is_carried(bank_id):
            continue
        line = state.bank[bank_id]
        for ledger_id in state.open_ledger():
            if state.ledger_is_carried(ledger_id) or state.books[ledger_id].amount != line.amount:
                continue
            if WIDE_WINDOW[0] <= state.days(bank_id, ledger_id) <= WIDE_WINDOW[1] and state.name(bank_id, ledger_id) >= NAME_OK:
                candidates.setdefault(bank_id, []).append(ledger_id)
    claimed: dict[str, list[str]] = {}
    for bank_id, ledger_ids in candidates.items():
        for ledger_id in ledger_ids:
            claimed.setdefault(ledger_id, []).append(bank_id)
    for bank_id, ledger_ids in candidates.items():
        if len(ledger_ids) == 1 and len(claimed[ledger_ids[0]]) == 1:
            days = state.days(bank_id, ledger_ids[0])
            state.record(Match(kind="wide_window", bank_ids=[bank_id], ledger_ids=ledger_ids, days_apart=days,
                               note=f"Same amount and payee, {abs(days)} days apart."))


def _subsets_summing_to(target: Decimal, pool: list[tuple[str, Decimal]], limit: int = 2) -> list[list[str]] | None:
    """Every combination of 2 to MAX_GROUP pool items that adds up to target (stops after ``limit``).

    Returns None for a pool larger than MAX_POOL: searching only part of it could find one
    combination without proving it is the only one, so nothing is matched from that pool.
    """
    if len(pool) > MAX_POOL:
        return None
    found: list[list[str]] = []
    for size in range(2, min(MAX_GROUP, len(pool)) + 1):
        for combo in combinations(pool, size):
            if sum((amount for _, amount in combo), ZERO) == target:
                found.append([identity for identity, _ in combo])
                if len(found) >= limit:
                    return found
    return found


def _pass_groups(state: _State, rec: AccountRec) -> None:
    def same_sign(a: Decimal, b: Decimal) -> bool:
        return (a > 0) == (b > 0)

    # One bank line made up of several ledger entries.
    for bank_id in state.open_bank():
        line = state.bank[bank_id]
        if bank_id in state.bank_match:
            continue
        eligible = [i for i in state.open_ledger() if state.eligible(bank_id, i, WINDOW)]
        named = [(i, state.books[i].amount) for i in eligible if state.name(bank_id, i) >= NAME_OK]
        same_day = [(i, state.books[i].amount) for i in eligible
                    if state.books[i].date == line.date and same_sign(state.books[i].amount, line.amount)]
        for pool, note in ((named, ""), (same_day, "Matched on amounts and date; the names did not confirm it.")):
            solutions = _subsets_summing_to(line.amount, pool)
            if solutions is None:
                continue
            if len(solutions) == 1:
                ids = solutions[0]
                parts = " + ".join(f"{state.books[i].entry} {fmt(abs(state.books[i].amount))}" for i in ids)
                state.record(Match(kind="group", bank_ids=[bank_id], ledger_ids=ids,
                                   note=(f"{len(ids)} ledger entries add up to this bank line: {parts}. " + note).strip()))
                break
            if len(solutions) > 1:
                rec.findings.append(_ambiguous(rec, f"{line.date:%b %d} {line.description} {fmt(abs(line.amount))}",
                                               SourceRef(kind="bank", file=rec.statement_file, page=line.page,
                                                         locator=f"{line.date:%b %d} {line.description}")))
                break

    # One ledger entry made up of several bank lines (including several of last month's open items booked as one).
    for ledger_id in state.open_ledger():
        if ledger_id in state.ledger_match:
            continue
        entry = state.books[ledger_id]
        eligible = [i for i in state.open_bank() if state.eligible(i, ledger_id, WINDOW)]
        named = [(i, state.bank[i].amount) for i in eligible
                 if not state.bank_is_carried(i) and state.name(i, ledger_id) >= NAME_OK]
        same_day = [(i, state.bank[i].amount) for i in eligible
                    if not state.bank_is_carried(i) and state.bank[i].date == entry.date
                    and same_sign(state.bank[i].amount, entry.amount)]
        carried = [(i, state.bank[i].amount) for i in eligible if state.bank_is_carried(i)]
        for pool, note in (
            (named, ""),
            (carried, "Books several items left open last month as one entry."),
            (same_day, "Matched on amounts and date; the names did not confirm it."),
        ):
            solutions = _subsets_summing_to(entry.amount, pool)
            if solutions is None:
                continue
            if len(solutions) == 1:
                ids = solutions[0]
                parts = " + ".join(f"{state.bank[i].description} {fmt(state.bank[i].amount)}" for i in ids)
                kind = "carry_in" if any(state.bank_is_carried(i) for i in ids) else "group"
                state.record(Match(kind=kind, bank_ids=ids, ledger_ids=[ledger_id],
                                   note=(f"{len(ids)} bank lines add up to ledger entry {entry.entry}: {parts}. " + note).strip()))
                break
            if len(solutions) > 1:
                rec.findings.append(_ambiguous(rec, f"ledger entry {entry.entry} {fmt(abs(entry.amount))}", entry.ref()))
                break


def _ambiguous(rec: AccountRec, what: str, source: SourceRef) -> Finding:
    return Finding(
        rule="ambiguous_group", family="bank", scope="document",
        identity=f"ambiguous_group:{rec.bank_account}:{slug(what)}",
        title=f"{rec.title}: more than one combination could make up {what}",
        detail="Several different sets of lines add up to this amount, so I did not choose between them.",
        suggestion="Tick this one by hand.",
        sources=[source],
    )


def _pass_reversals(state: _State) -> None:
    """A bank line and the bank's own reversal of it (an error put right): pair them and set both aside.

    Only when neither is in the ledger, the amounts are equal and opposite, they are within a
    week of each other, and the wording says so (a reversal, correction or adjustment) or is
    the same on both lines.
    """
    open_ids = [i for i in state.open_bank() if not state.bank_is_carried(i)]
    for index, first_id in enumerate(open_ids):
        if first_id in state.bank_match:
            continue
        first = state.bank[first_id]
        for second_id in open_ids[index + 1:]:
            if second_id in state.bank_match:
                continue
            second = state.bank[second_id]
            if first.amount != -second.amount or abs((second.date - first.date).days) > 7:
                continue
            words_a = {w for w in first.description.upper().split() if not any(ch.isdigit() for ch in w)}
            words_b = {w for w in second.description.upper().split() if not any(ch.isdigit() for ch in w)}
            says_so = any(key in f"{first.description} {second.description}".upper()
                          for key in ("REVERS", "CORRECTION", "ADJUST", "ERROR", "RETURN"))
            shared = len(words_a & words_b) >= max(1, min(len(words_a), len(words_b)) - 1)
            if says_so and shared or words_a == words_b:
                later = max(first, second, key=lambda line: (line.date, line.seq))
                state.record(Match(kind="reversal", bank_ids=[first_id, second_id],
                                   note=f"The bank reversed this itself ({later.date:%b %d}: {later.description}). Nothing to book."))
                break


def _pass_near_misses(state: _State) -> list[tuple[str, str]]:
    """Same payee and close dates but a different amount: probably one transaction keyed wrongly."""
    wants: dict[str, list[str]] = {}
    for bank_id in state.open_bank():
        if state.bank_is_carried(bank_id):
            continue
        line = state.bank[bank_id]
        for ledger_id in state.open_ledger():
            entry = state.books[ledger_id]
            if state.ledger_is_carried(ledger_id) or entry.amount == line.amount:
                continue
            if (entry.amount > 0) != (line.amount > 0):
                continue
            if WINDOW[0] <= state.days(bank_id, ledger_id) <= WINDOW[1] and state.name(bank_id, ledger_id) >= NAME_OK:
                wants.setdefault(bank_id, []).append(ledger_id)
    claimed: dict[str, list[str]] = {}
    for bank_id, ledger_ids in wants.items():
        for ledger_id in ledger_ids:
            claimed.setdefault(ledger_id, []).append(bank_id)
    return [
        (bank_id, ledger_ids[0])
        for bank_id, ledger_ids in wants.items()
        if len(ledger_ids) == 1 and len(claimed[ledger_ids[0]]) == 1
    ]


def _confirm_gaps(state: _State, statement: BankStatement, rec: AccountRec) -> None:
    """Ledger entries that fall where statement lines are missing: confirm them in total if the sums agree.

    Each gap's entries must add up to the jump in the running balance. When the statement
    prints its own total withdrawals and deposits, those must be met as well, each on its own:
    a net figure alone could hide a missing deposit and a missing payment of the same size.
    If they are not met, nothing is confirmed and the entries stay open as exceptions.
    """
    candidates: list[list[str]] = []
    for gap in statement.gaps:
        if gap.from_date is None or gap.to_date is None:
            continue
        inside = [
            i for i in state.open_ledger()
            if not state.ledger_is_carried(i) and gap.from_date <= state.books[i].date <= gap.to_date
        ]
        total_inside = sum((state.books[i].amount for i in inside), ZERO)
        if inside and total_inside == gap.net:
            candidates.append(inside)
    if not candidates:
        return
    if statement.stated_withdrawals is not None and statement.stated_deposits is not None:
        chosen = [i for inside in candidates for i in inside]
        deposits = sum((state.books[i].amount for i in chosen if state.books[i].amount > 0), ZERO)
        withdrawals = -sum((state.books[i].amount for i in chosen if state.books[i].amount < 0), ZERO)
        if (statement.deposits + deposits != statement.stated_deposits
                or statement.withdrawals + withdrawals != statement.stated_withdrawals):
            return
    for inside in candidates:
        state.record(Match(kind="gap_total", ledger_ids=inside,
                           note="Falls in the missing part of the statement; confirmed in total only."))
        rec.gap_confirmed.extend(inside)


# --------------------------------------------------------------------------- results


_ENTRY_HINTS = (
    # (words in the bank description, deposit?, account to suggest)
    (("interest",), True, "Interest income"),
    (("interest",), False, "Interest expense"),
    (("merchant", "fee"), False, "Merchant (card processing) fees"),
    (("nsf",), False, "Accounts receivable (returned item)"),
    (("returned",), False, "Accounts receivable (returned item)"),
    (("chargeback",), False, "Card settlements clearing (chargeback)"),
    (("fee",), False, "Bank charges"),
    (("charge",), False, "Bank charges"),
)


# How the clinic's own ledger might name each suggested account. Where its chart has one, the
# suggestion uses that account's number and name instead of a general description.
_CHART_WORDS = {
    "Interest income": ("interest income", "interest earned", "interest revenue"),
    "Interest expense": ("interest expense", "interest paid"),
    "Merchant (card processing) fees": ("merchant fee", "merchant services", "card processing", "card fees"),
    "Bank charges": ("bank charge", "bank fee", "service charge"),
    "Card settlements clearing (chargeback)": ("card settlement", "settlements clearing"),
    "Accounts receivable (returned item)": ("accounts receivable", "trade receivable"),
}


def _named_in_chart(label: str, chart: dict[str, str]) -> str:
    for account, name in sorted(chart.items()):
        if any(words in name.lower() for words in _CHART_WORDS.get(label, ())):
            return f"{account} {name}"
    return label


def _suggest_entry(line: BankLine, rec: AccountRec, chart: dict[str, str] | None = None) -> SuggestedEntry:
    lowered = line.description.lower()
    is_deposit = line.amount > 0
    other = "Unidentified deposit (to be identified)" if is_deposit else "Unidentified payment (to be identified)"
    for words, deposit, account in _ENTRY_HINTS:
        if deposit == is_deposit and all(word in lowered for word in words):
            other = _named_in_chart(account, chart or {})
            break
    bank_account = f"{rec.ledger_account} {rec.ledger_account_name}".strip()
    amount = abs(line.amount)
    lines = [(bank_account, amount, ZERO), (other, ZERO, amount)] if is_deposit else [(other, amount, ZERO), (bank_account, ZERO, amount)]
    return SuggestedEntry(date=line.date, memo=f"{line.description.title()} per bank statement, {line.date:%b %d}",
                          lines=lines, reason="On the bank statement but not in the ledger.")


def _leftovers(state: _State, statement: BankStatement, ledger: Ledger, rec: AccountRec,
               near_misses: list[tuple[str, str]]) -> None:
    near_bank = {b: l for b, l in near_misses}
    near_ledger = {l: b for b, l in near_misses}
    period_end = rec.period_end or ledger.period_end
    # This month's matched bank lines, to spot the same payment leaving the account twice.
    matched_payments = [state.bank[i] for i in state.bank_match if not state.bank[i].carried_from]

    for bank_id in state.open_bank():
        line = state.bank[bank_id]
        rec.open_bank.append(line)
        source = SourceRef(kind="bank", file=rec.statement_file, page=line.page,
                           locator=f"{line.date:%b %d} {line.description}")
        if bank_id in near_bank:
            entry = state.books[near_bank[bank_id]]
            rec.findings.append(Finding(
                rule="bank_amount_differs", family="bank", scope="document",
                identity=f"bank_amount_differs:{rec.bank_account}:{entry.entry}",
                facts={"bank": str(line.amount), "ledger": str(entry.amount)},
                amount=abs(line.amount) - abs(entry.amount),
                title=f"{rec.title}: the bank shows {fmt(abs(line.amount))} but ledger entry {entry.entry} is {fmt(abs(entry.amount))}",
                detail=f"{line.date:%b %d} {line.description} on the bank; {entry.payee}, {entry.memo} in the ledger. "
                       f"Same payee and date, different amount (difference {fmt(abs(abs(line.amount) - abs(entry.amount)))}).",
                suggestion="One of the two is wrong. Check the source document and correct the ledger entry if needed.",
                sources=[source, entry.ref()],
            ))
            continue
        if line.carried_from:
            rec.findings.append(Finding(
                rule="bank_item_still_unbooked", family="bank", scope="document",
                identity=f"bank_only:{line.account}:{line.date}:{slug(line.description)}:{line.amount}",
                facts={"amount": str(line.amount), "months_open": line.carried_from},
                amount=abs(line.amount),
                title=f"{rec.title}: {line.description} {fmt(abs(line.amount))} from {line.date:%b %d} is still not in the ledger",
                detail=f"First reported in {line.carried_from}. It has not been booked since.",
                suggestion="Book the entry suggested when it was first reported.",
                entry=_suggest_entry(line, rec, state.chart),
                sources=[SourceRef(kind="memory", locator=line.carried_from)],
            ))
            continue
        duplicate_hint, what_to_do = "", "Book the suggested entry once you have confirmed it."
        twin = next((other for other in matched_payments if other.description == line.description
                     and other.amount == line.amount and abs((other.date - line.date).days) <= 7), None)
        if twin is not None and line.amount < 0:
            duplicate_hint = (f" The same payee and amount also left the account on {twin.date:%b %d} and is matched to the "
                              "ledger, so this may be a duplicate payment.")
            what_to_do = ("Check with the payee whether it was paid twice before booking anything. If it was, ask for a "
                          "refund or a credit.")
        rec.findings.append(Finding(
            rule="bank_only", family="bank", scope="document",
            identity=f"bank_only:{line.account}:{line.date}:{slug(line.description)}:{line.amount}",
            facts={"amount": str(line.amount)},
            amount=abs(line.amount),
            title=f"{rec.title}: {line.description} {fmt(abs(line.amount))} on {line.date:%b %d} is on the bank but not in the ledger",
            detail=("A deposit" if line.amount > 0 else "A withdrawal") + " with no ledger entry." + duplicate_hint,
            suggestion=what_to_do,
            entry=_suggest_entry(line, rec, state.chart),
            sources=[source],
        ))

    for ledger_id in state.open_ledger():
        entry = state.books[ledger_id]
        rec.open_ledger.append(entry)
        first_open = state.carried_ledger_month.get(ledger_id) or month_key(entry.date)
        rec.open_ledger_from[entry.id] = first_open
        if ledger_id in near_ledger:
            continue   # reported once, from the bank side
        days_to_end = (period_end - entry.date).days
        what = f"ledger entry {entry.entry} ({entry.payee}, {fmt(abs(entry.amount))})"
        if state.ledger_is_carried(ledger_id):
            rec.findings.append(Finding(
                rule="ledger_item_still_outstanding", family="bank", scope="document",
                identity=f"ledger_not_on_bank:{rec.ledger_account}:{entry.entry}:{entry.amount}",
                facts={"amount": str(entry.amount), "since": first_open},
                amount=abs(entry.amount),
                title=f"{rec.title}: {what} has still not reached the bank",
                detail=f"Outstanding since {first_open} ({entry.date:%b %d}, {entry.memo}).",
                suggestion="Check whether the payment was sent or the deposit was made; void and reissue if it was lost.",
                sources=[entry.ref()],
            ))
        elif 0 <= days_to_end <= IN_TRANSIT_DAYS:
            rec.findings.append(Finding(
                rule="in_transit", family="bank", scope="document", severity="info",
                identity=f"ledger_not_on_bank:{rec.ledger_account}:{entry.entry}:{entry.amount}",
                facts={"amount": str(entry.amount)},
                amount=abs(entry.amount),
                title=f"{rec.title}: {what} is in the ledger but had not reached the bank by month-end",
                detail=f"Dated {entry.date:%b %d}, {days_to_end} day(s) before month-end. Normal timing; it should appear on next month's statement.",
                sources=[entry.ref()],
            ))
        else:
            in_gap = any(g.from_date and g.to_date and g.from_date <= entry.date <= g.to_date for g in statement.gaps)
            rec.findings.append(Finding(
                rule="ledger_not_on_bank", family="bank", scope="document",
                identity=f"ledger_not_on_bank:{rec.ledger_account}:{entry.entry}:{entry.amount}",
                facts={"amount": str(entry.amount)},
                amount=abs(entry.amount),
                title=f"{rec.title}: {what} is in the ledger but not on the bank statement",
                detail=(f"Dated {entry.date:%b %d} ({entry.memo}). "
                        + ("It falls where statement lines are missing, and the missing amounts do not add up to the ledger entries there."
                           if in_gap else "No bank line matches it.")),
                suggestion="Confirm the transaction happened; reverse the entry if it did not.",
                sources=[entry.ref()],
            ))


def _statement_findings(statement: BankStatement, rec: AccountRec, state: _State) -> None:
    """Findings about the statement itself: missing pages, totals that do not hold."""
    visible = len(statement.lines)
    for problem in statement.problems:
        rec.findings.append(Finding(
            rule="statement_reading", family="inputs", scope="month",
            identity=f"statement_reading:{rec.bank_account}:{slug(problem)[:60]}",
            title=f"{rec.title}: {problem}", sources=[SourceRef(kind="file", file=statement.file)],
        ))

    if statement.gaps or statement.missing_pages:
        confirmed = [state.books[i] for i in rec.gap_confirmed]
        missing_count = (statement.stated_count - visible) if statement.stated_count is not None else None
        net_missing = sum((gap.net for gap in statement.gaps), ZERO)
        pages = statement.missing_pages
        where = (f"page {', '.join(str(p) for p in pages)} of {statement.pages_expected} is missing"
                 if pages else "some lines are missing")
        dates = ""
        gap_dates = [(g.from_date, g.to_date) for g in statement.gaps if g.from_date and g.to_date]
        if gap_dates:
            dates = f" between {min(d[0] for d in gap_dates):%b %d} and {max(d[1] for d in gap_dates):%b %d}"
        detail = [f"The statement we have shows {visible} lines"
                  + (f" of {statement.stated_count}" if statement.stated_count is not None else "")
                  + f"; {where}{dates}. The running balance jumps by {fmt(net_missing)} there."]
        if confirmed:
            deposits = sum((e.amount for e in confirmed if e.amount > 0), ZERO)
            withdrawals = -sum((e.amount for e in confirmed if e.amount < 0), ZERO)
            detail.append(
                f"The ledger has {len(confirmed)} entries in that period (deposits {fmt(deposits)}, withdrawals "
                f"{fmt(withdrawals)}), and they add up to the missing amount exactly."
            )
            if statement.stated_deposits is not None and statement.stated_withdrawals is not None:
                totals_tie = (statement.deposits + deposits == statement.stated_deposits
                              and statement.withdrawals + withdrawals == statement.stated_withdrawals)
                count_ties = missing_count is None or missing_count == len(confirmed)
                if totals_tie:
                    detail.append("With them, the statement's own total deposits and total withdrawals are met to the cent"
                                  + (", and so is its item count." if count_ties else
                                     f", though the item count differs ({missing_count} lines missing, {len(confirmed)} ledger entries)."))
                else:
                    detail.append("The statement's own totals are not fully met, so something else may also be missing.")
            detail.append("These entries are confirmed in total but cannot be ticked line by line.")
        else:
            detail.append("The ledger entries in that period do not account for the missing lines (their total, or the "
                          "statement's own withdrawal and deposit totals, do not agree), so none of them is confirmed.")
        rec.findings.append(Finding(
            rule="statement_incomplete", family="inputs", scope="month",
            identity=f"statement_incomplete:{rec.bank_account}:{month_key(rec.period_end) if rec.period_end else ''}",
            facts={"pages_missing": ",".join(str(p) for p in pages), "net": str(net_missing),
                   "lines_missing": str(missing_count), "confirmed": str(len(confirmed))},
            amount=abs(net_missing),
            title=f"{rec.title}: the statement is incomplete ({where})",
            detail=" ".join(detail),
            suggestion="Download the full statement from the bank and run the month again.",
            sources=[SourceRef(kind="file", file=statement.file)],
            for_marcus=False,
        ))
    elif statement.stated_deposits is not None and statement.stated_withdrawals is not None:
        if statement.deposits != statement.stated_deposits or statement.withdrawals != statement.stated_withdrawals:
            rec.findings.append(Finding(
                rule="statement_totals", family="inputs", scope="month",
                identity=f"statement_totals:{rec.bank_account}:{month_key(rec.period_end) if rec.period_end else ''}",
                facts={"read_deposits": str(statement.deposits), "read_withdrawals": str(statement.withdrawals)},
                title=f"{rec.title}: the lines read do not add up to the statement's own totals",
                detail=(f"Lines read: deposits {fmt(statement.deposits)}, withdrawals {fmt(statement.withdrawals)}. "
                        f"Statement says: deposits {fmt(statement.stated_deposits)}, withdrawals {fmt(statement.stated_withdrawals)}."),
                suggestion="A line may have been misread. Check the statement against the bank rec tab.",
                sources=[SourceRef(kind="file", file=statement.file)],
            ))
    if statement.stated_count is not None and not statement.gaps and statement.stated_count != visible:
        rec.findings.append(Finding(
            rule="statement_count", family="inputs", scope="month",
            identity=f"statement_count:{rec.bank_account}:{month_key(rec.period_end) if rec.period_end else ''}",
            facts={"read": str(visible), "stated": str(statement.stated_count)},
            title=f"{rec.title}: {visible} lines were read but the statement says it has {statement.stated_count}",
            sources=[SourceRef(kind="file", file=statement.file)],
        ))


def _proof(rec: AccountRec) -> None:
    """Ledger balance plus unbooked bank items must equal bank balance plus outstanding ledger items."""
    if rec.ledger_closing is None or rec.bank_closing is None:
        return
    rec.adjusted_ledger = rec.ledger_closing + sum((line.amount for line in rec.open_bank), ZERO)
    rec.adjusted_bank = rec.bank_closing + sum((line.amount for line in rec.open_ledger), ZERO)
    rec.difference = rec.adjusted_ledger - rec.adjusted_bank
    if rec.difference != ZERO:
        rec.findings.append(Finding(
            rule="not_reconciled", family="bank", scope="month",
            identity=f"not_reconciled:{rec.bank_account}:{month_key(rec.period_end) if rec.period_end else ''}",
            facts={"difference": str(rec.difference)},
            amount=abs(rec.difference),
            title=f"{rec.title}: does not reconcile; {fmt(abs(rec.difference))} is unexplained",
            detail=(f"Ledger balance {fmt(rec.ledger_closing)} adjusted for bank-only items is {fmt(rec.adjusted_ledger)}; "
                    f"bank balance {fmt(rec.bank_closing)} adjusted for outstanding items is {fmt(rec.adjusted_bank)}."),
            suggestion="Look first at statement lines flagged as hard to read and at any missing pages.",
        ))


def _rows(state: _State, statement: BankStatement, rec: AccountRec, near_misses: list[tuple[str, str]]) -> None:
    near_bank = {b: l for b, l in near_misses}
    near_ledger = {l: b for b, l in near_misses}

    def bank_row(line: BankLine) -> RecRow:
        match = state.bank_match.get(line.id)
        row = RecRow(side="bank", date=line.date, description=line.description, withdrawal=line.withdrawal,
                     deposit=line.deposit, status="Exception", page=line.page, carried_from=line.carried_from)
        if match:
            entries = [state.books[i] for i in match.ledger_ids]
            row.ledger_entries = [e.entry for e in entries]
            row.ledger_amount = abs(sum((e.amount for e in entries), ZERO)) if entries else None
            row.status = "Matched"
            row.reason = match.note
            if match.kind == "carry_in" and line.carried_from:
                row.reason = (f"Open since {line.carried_from}; booked this month. " + match.note).strip()
        elif line.id in near_bank:
            entry = state.books[near_bank[line.id]]
            row.ledger_entries = [entry.entry]
            row.ledger_amount = abs(entry.amount)
            row.reason = f"Ledger entry {entry.entry} has a different amount ({fmt(abs(entry.amount))}). One of the two is wrong."
        elif line.carried_from:
            row.reason = f"On the bank since {line.carried_from}, still not in the ledger."
        else:
            row.reason = "On the bank statement, not in the ledger. See Entries to book."
        return row

    for line in statement.lines:
        rec.rows.append(bank_row(line))
    for bank_id, line in state.bank.items():
        if line.carried_from:
            rec.rows.append(bank_row(line))

    for ledger_id, entry in state.books.items():
        match = state.ledger_match.get(ledger_id)
        if match and match.kind != "gap_total":
            if match.bank_ids:
                continue          # shown on its bank line
        row = RecRow(side="ledger", date=entry.date, description=f"{entry.payee}: {entry.memo}".strip(": "),
                     withdrawal=abs(entry.amount) if entry.amount < 0 else ZERO,
                     deposit=entry.amount if entry.amount > 0 else ZERO,
                     ledger_entries=[entry.entry], ledger_amount=abs(entry.amount), status="Exception",
                     carried_from=state.carried_ledger_month.get(ledger_id))
        if match and match.kind == "gap_total":
            row.status = "Confirmed in total"
            row.reason = "The statement page with this line is missing. Confirmed against the statement totals, not ticked to a bank line."
        elif ledger_id in near_ledger:
            continue              # shown on the bank line it nearly matches
        elif state.ledger_is_carried(ledger_id):
            row.reason = f"In the ledger since {state.carried_ledger_month[ledger_id]}, still not on the bank."
        else:
            days_to_end = ((rec.period_end or entry.date) - entry.date).days
            row.reason = ("In the ledger, not yet on the bank at month-end (timing)."
                          if 0 <= days_to_end <= IN_TRANSIT_DAYS else "In the ledger, not on the bank statement.")
        rec.rows.append(row)
