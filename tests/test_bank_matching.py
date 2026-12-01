"""Bank matching on made-up data: the situations September's files do not contain.

October will bring timing items over a weekend month-end, last month's bank charges being
booked, and possibly a mis-keyed payment. Each case here is one of those, small enough to
read.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from monthend.models import BankLine, BankStatement, Ledger, LedgerLine
from monthend.reconcile.bank import reconcile_account

D = Decimal
ACCOUNT = "100-0000-001"


def _ledger(opening: str, lines: list[tuple[str, str, str, str, str]]) -> Ledger:
    """lines: (date, entry, payee, memo, signed amount on the bank account; negative is a payment)."""
    ledger_lines = []
    for row, (date, entry, payee, memo, amount) in enumerate(lines, 10):
        value = D(amount)
        ledger_lines.append(LedgerLine(
            row=row, date=dt.date.fromisoformat(date), entry=entry, account="1000", account_name="Operating bank account",
            payee=payee, memo=memo, debit=value if value > 0 else D(0), credit=-value if value < 0 else D(0),
        ))
    return Ledger(file="ledger.xlsx", clinic="Test Clinic", period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31),
                  opening_balances={"1000": D(opening)}, account_names={"1000": "Operating bank account"}, lines=ledger_lines)


def _statement(opening: str, lines: list[tuple[str, str, str]]) -> BankStatement:
    """lines: (date, description, signed amount; negative is a withdrawal). Balances are worked out."""
    balance = D(opening)
    bank_lines = []
    for seq, (date, description, amount) in enumerate(lines, 1):
        value = D(amount)
        balance += value
        bank_lines.append(BankLine(account=ACCOUNT, seq=seq, date=dt.date.fromisoformat(date), description=description,
                                   withdrawal=-value if value < 0 else D(0), deposit=value if value > 0 else D(0),
                                   balance=balance, page=1))
    return BankStatement(file="statement.pdf", reader="text", account=ACCOUNT, label="Operating account",
                         period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31),
                         opening=D(opening), closing=balance, lines=bank_lines, pages_seen=[1], pages_expected=1)


def _carried(date: str, description: str, amount: str, seq: int) -> BankLine:
    value = D(amount)
    return BankLine(account=ACCOUNT, seq=seq, date=dt.date.fromisoformat(date), description=description,
                    withdrawal=-value if value < 0 else D(0), deposit=value if value > 0 else D(0),
                    carried_from="2026-09")


SEPTEMBER_BANK_ITEMS = [
    _carried("2026-09-29", "MONTHLY ACCOUNT FEE", "-42.50", 1),
    _carried("2026-09-29", "INTEREST CREDIT", "18.44", 2),
    _carried("2026-09-29", "MERCHANT SERVICES FEES", "-1894.27", 3),
]


def test_last_months_bank_items_booked_as_one_net_entry():
    # Ledger opened 1,918.33 above the bank because September's three items were unbooked.
    ledger = _ledger("49084.28", [
        ("2026-10-02", "JE-4300", "Kestrel Commercial Bank", "September bank charges and interest", "-1918.33"),
        ("2026-10-05", "JE-4301", "Atlas Animal Health Distribution", "EFT, invoice AAH-1", "-500.00"),
    ])
    statement = _statement("47165.95", [("2026-10-05", "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-500.00")])
    rec = reconcile_account(statement, ledger, "1000", carry_bank=list(SEPTEMBER_BANK_ITEMS))
    net = next(m for m in rec.matches if m.kind == "carry_in")
    assert len(net.bank_ids) == 3 and net.ledger_ids == ["JE-4300/10"]
    assert rec.open_bank == [] and rec.open_ledger == []
    assert rec.reconciled
    assert not [f for f in rec.findings if f.rule == "opening_balance_differs"]


def test_last_months_bank_items_booked_one_by_one():
    ledger = _ledger("49084.28", [
        ("2026-10-02", "JE-4300", "Kestrel Commercial Bank", "September account fee", "-42.50"),
        ("2026-10-02", "JE-4301", "Kestrel Commercial Bank", "September interest", "18.44"),
        ("2026-10-02", "JE-4302", "Kestrel Merchant Services", "September merchant fees", "-1894.27"),
    ])
    # October has its own account fee of the same amount at month-end: it must stay open,
    # and September's fee must be the one that the October 2 entry settles.
    statement = _statement("47165.95", [("2026-10-29", "MONTHLY ACCOUNT FEE", "-42.50")])
    rec = reconcile_account(statement, ledger, "1000", carry_bank=list(SEPTEMBER_BANK_ITEMS))
    assert [line.date for line in rec.open_bank] == [dt.date(2026, 10, 29)]
    assert rec.open_ledger == []
    assert rec.reconciled


def test_bank_items_booked_back_into_last_month_are_no_longer_open():
    # Dana booked September's items dated in September after the export, so the ledger now opens level with the bank.
    ledger = _ledger("47165.95", [("2026-10-05", "JE-4301", "Atlas Animal Health Distribution", "EFT, invoice AAH-1", "-500.00")])
    statement = _statement("47165.95", [("2026-10-05", "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-500.00")])
    rec = reconcile_account(statement, ledger, "1000", carry_bank=list(SEPTEMBER_BANK_ITEMS))
    assert rec.open_bank == []
    assert [f.rule for f in rec.findings] == ["carried_items_backdated"]
    assert rec.reconciled


def test_opening_balance_that_does_not_roll_is_reported_and_the_run_continues():
    ledger = _ledger("48000.00", [("2026-10-05", "JE-4301", "Atlas Animal Health Distribution", "EFT, invoice AAH-1", "-500.00")])
    statement = _statement("47165.95", [("2026-10-05", "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-500.00")])
    rec = reconcile_account(statement, ledger, "1000", carry_bank=list(SEPTEMBER_BANK_ITEMS))
    assert "opening_balance_differs" in [f.rule for f in rec.findings]
    assert rec.matched_count == 1


def test_payment_in_transit_over_a_weekend_month_end():
    # October 31, 2026 is a Saturday: a payment entered on the 30th reaches the bank in November.
    ledger = _ledger("1000.00", [
        ("2026-10-15", "JE-1", "Northline Pharma Wholesale", "EFT, invoice NPW-1", "-200.00"),
        ("2026-10-30", "JE-2", "Clearwater Diagnostics Lab", "EFT, invoice CDL-1", "-300.00"),
    ])
    statement = _statement("1000.00", [("2026-10-15", "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-200.00")])
    rec = reconcile_account(statement, ledger, "1000")
    assert [entry.entry for entry in rec.open_ledger] == ["JE-2"]
    finding = next(f for f in rec.findings if f.rule == "in_transit")
    assert finding.severity == "info"
    assert rec.reconciled   # 700.00 per ledger; 800.00 per bank less the 300.00 still to clear


def test_mis_keyed_amount_is_linked_not_matched():
    ledger = _ledger("5000.00", [("2026-10-12", "JE-9", "Clearwater Diagnostics Lab", "EFT, invoice CDL-9", "-2834.87")])
    statement = _statement("5000.00", [("2026-10-12", "EFT PAYMENT CLEARWATER DIAGNOSTICS L", "-2384.87")])
    rec = reconcile_account(statement, ledger, "1000")
    assert rec.matched_count == 0
    finding = next(f for f in rec.findings if f.rule == "bank_amount_differs")
    assert "JE-9" in finding.title and finding.amount == D("-450.00")
    assert len([f for f in rec.findings if f.family == "bank"]) == 1   # reported once, not twice
    assert rec.reconciled   # both sides stay open, so the equation still holds


def test_duplicate_payment_on_the_bank_is_flagged():
    ledger = _ledger("5000.00", [("2026-10-12", "JE-9", "QuickShip Courier", "EFT, invoice QS-1", "-103.40")])
    statement = _statement("5000.00", [
        ("2026-10-12", "EFT PAYMENT QUICKSHIP COURIER", "-103.40"),
        ("2026-10-13", "EFT PAYMENT QUICKSHIP COURIER", "-103.40"),
    ])
    rec = reconcile_account(statement, ledger, "1000")
    assert rec.matched_count == 1
    extra = next(f for f in rec.findings if f.rule == "bank_only")
    assert "duplicate payment" in extra.detail


def test_same_amount_three_times_pairs_by_date():
    ledger = _ledger("5000.00", [
        ("2026-10-09", "JE-1", "Fresh Linen Service", "EFT, invoice FLS-1", "-122.04"),
        ("2026-10-23", "JE-2", "Fresh Linen Service", "EFT, invoice FLS-2", "-122.04"),
        ("2026-10-27", "JE-3", "Fresh Linen Service", "EFT, invoice FLS-3", "-122.04"),
    ])
    statement = _statement("5000.00", [
        ("2026-10-09", "EFT PAYMENT FRESH LINEN SERVICE", "-122.04"),
        ("2026-10-23", "EFT PAYMENT FRESH LINEN SERVICE", "-122.04"),
        ("2026-10-27", "EFT PAYMENT FRESH LINEN SERVICE", "-122.04"),
    ])
    rec = reconcile_account(statement, ledger, "1000")
    assert [row.ledger_entries for row in rec.rows if row.side == "bank"] == [["JE-1"], ["JE-2"], ["JE-3"]]


def test_automatic_debit_that_clears_before_its_ledger_date():
    ledger = _ledger("5000.00", [("2026-10-15", "JE-7", "TelNorth Communications", "EFT, invoice TN-1", "-326.57")])
    statement = _statement("5000.00", [("2026-10-10", "PRE-AUTHORIZED DEBIT TELNORTH COMMUNICATIO", "-326.57")])
    rec = reconcile_account(statement, ledger, "1000")
    match = rec.matches[0]
    assert match.kind == "wide_window" and match.days_apart == -5


def test_card_settlement_net_of_a_chargeback():
    ledger = _ledger("5000.00", [
        ("2026-10-12", "JE-1", "Kestrel Merchant Services", "Card settlement", "1000.00"),
        ("2026-10-12", "JE-2", "Kestrel Merchant Services", "Chargeback, card settlement", "-100.00"),
    ])
    statement = _statement("5000.00", [("2026-10-12", "MERCHANT SETTLEMENT KMS", "900.00")])
    rec = reconcile_account(statement, ledger, "1000")
    assert rec.matches[0].kind == "group" and len(rec.matches[0].ledger_ids) == 2
    assert rec.reconciled


def test_several_ways_to_make_an_amount_is_not_guessed():
    ledger = _ledger("5000.00", [
        ("2026-10-12", "JE-1", "Counter deposit", "Cash and cheques", "100.00"),
        ("2026-10-12", "JE-2", "Counter deposit", "Cash and cheques", "200.00"),
        ("2026-10-12", "JE-3", "Counter deposit", "Cash and cheques", "150.00"),
        ("2026-10-12", "JE-4", "Counter deposit", "Cash and cheques", "150.00"),
    ])
    statement = _statement("5000.00", [("2026-10-12", "BRANCH DEPOSIT", "300.00")])
    rec = reconcile_account(statement, ledger, "1000")
    assert rec.matched_count == 0
    assert "ambiguous_group" in [f.rule for f in rec.findings]


def test_this_months_fee_booked_on_its_date_pairs_with_this_months_line():
    """September's fee, interest and charges booked as one entry, and October's own fee booked on its date.

    October's 42.50 entry is October's fee, not September's identical one: that one belongs to the
    entry booking September's three items together.
    """
    ledger = _ledger("49084.28", [
        ("2026-10-02", "JE-4300", "Kestrel Commercial Bank", "September bank charges and interest", "-1918.33"),
        ("2026-10-30", "JE-4301", "Kestrel Commercial Bank", "Monthly Account Fee per bank statement, Oct 30", "-42.50"),
    ])
    statement = _statement("47165.95", [("2026-10-30", "MONTHLY ACCOUNT FEE", "-42.50")])
    rec = reconcile_account(statement, ledger, "1000", carry_bank=list(SEPTEMBER_BANK_ITEMS))
    together = next(m for m in rec.matches if m.ledger_ids == ["JE-4300/10"])
    assert together.kind == "carry_in" and len(together.bank_ids) == 3
    october = next(m for m in rec.matches if m.ledger_ids == ["JE-4301/11"])
    assert october.bank_ids == [statement.lines[0].id]
    assert rec.open_bank == [] and rec.open_ledger == [] and rec.reconciled


def test_last_months_items_and_this_months_fee_booked_one_by_one_each_find_their_own_line():
    ledger = _ledger("49084.28", [
        ("2026-10-02", "JE-4300", "Kestrel Commercial Bank", "September account fee", "-42.50"),
        ("2026-10-02", "JE-4301", "Kestrel Commercial Bank", "September interest", "18.44"),
        ("2026-10-02", "JE-4302", "Kestrel Commercial Bank", "September merchant fees", "-1894.27"),
        ("2026-10-30", "JE-4303", "Kestrel Commercial Bank", "October account fee", "-42.50"),
    ])
    statement = _statement("47165.95", [("2026-10-30", "MONTHLY ACCOUNT FEE", "-42.50")])
    rec = reconcile_account(statement, ledger, "1000", carry_bank=list(SEPTEMBER_BANK_ITEMS))
    paired = {m.ledger_ids[0]: m.bank_ids for m in rec.matches}
    assert paired["JE-4300/10"] == [SEPTEMBER_BANK_ITEMS[0].id]
    assert paired["JE-4303/13"] == [statement.lines[0].id]
    assert rec.open_bank == [] and rec.open_ledger == [] and rec.reconciled


def test_a_payment_left_outstanding_last_month_still_clears_before_a_new_one_of_the_same_amount():
    """Cheques clear in the order they were written: last month's outstanding payment takes the bank line."""
    september = LedgerLine(row=5, date=dt.date(2026, 9, 28), entry="JE-4190", account="1000",
                           account_name="Operating bank account", payee="Northside HVAC", memo="Payment, invoice HV-2200",
                           debit=D(0), credit=D("500.00"))
    ledger = _ledger("10000.00", [("2026-10-03", "JE-4300", "Northside HVAC", "Payment, invoice HV-2231", "-500.00")])
    statement = _statement("10500.00", [("2026-10-04", "EFT PAYMENT NORTHSIDE HVAC", "-500.00")])
    rec = reconcile_account(statement, ledger, "1000", carry_ledger=[("2026-09", september)])
    match = next(m for m in rec.matches if m.bank_ids == [statement.lines[0].id])
    assert match.ledger_ids == [f"2026-09:{september.id}"]
    assert [line.entry for line in rec.open_ledger] == ["JE-4300"]
