"""Wrong figures and false or missed exceptions in the reconciliations, each on a small made-up month.

Every case is something a realistic clinic month can contain and September's files do not:
two vendors using the same invoice number, a batch payment, a vendor that bills in arrears,
last month's cheque still out when an EFT to the same vendor clears, and so on.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from monthend.models import (BankLine, BankStatement, Contract, ContractTerm, Finding, InvoiceDoc, InvoiceLine, Ledger,
                             LedgerLine, TaxLine)
from monthend.profile import Profile
from monthend.readers.workbook import Category, LoggedInvoice, TrackingWorkbook
from monthend.reconcile.bank import link_across_accounts, reconcile_account
from monthend.reconcile.contracts import check_contracts
from monthend.reconcile.payables import InvoiceRecord, OpenItem, build_payables
from monthend.reconcile.report import _categories
from monthend.rules.invoices import _against_danas_log
from monthend.rules.payroll import payroll_findings

D = Decimal
OCT1, OCT31 = dt.date(2026, 10, 1), dt.date(2026, 10, 31)
NAMES = {"1000": "Operating bank account", "1010": "Savings account", "1020": "Payroll account",
         "2000": "Accounts payable", "1300": "HST recoverable", "5010": "Medical supplies", "5020": "Lab fees",
         "5100": "Wages and salaries", "2200": "Source deductions payable"}


def _ledger(entries, opening=None) -> Ledger:
    """entries: (entry, date, payee, memo, [(account, debit, credit), ...])."""
    lines, row = [], 2
    for entry, date, payee, memo, legs in entries:
        for account, debit, credit in legs:
            lines.append(LedgerLine(row=row, date=date, entry=entry, account=account, account_name=NAMES.get(account, ""),
                                    payee=payee, memo=memo, debit=D(str(debit)), credit=D(str(credit))))
            row += 1
    return Ledger(file="gl.xlsx", period_start=OCT1, period_end=OCT31, account_names=dict(NAMES),
                  opening_balances=opening if opening is not None else {"1000": D("10000.00")}, lines=lines)


def _profile() -> Profile:
    return Profile(clinic="Test Clinic", bank_accounts={"1000": "Operating bank account"}, payables_account="2000",
                   tax_accounts=["1300"])


def _invoice(file, vendor, number, subtotal, date=dt.date(2026, 10, 5)) -> InvoiceDoc:
    sub = D(subtotal)
    tax = (sub * D("0.13")).quantize(D("0.01"))
    return InvoiceDoc(file=file, vendor=vendor, number=number, date=date, kind="invoice", subtotal=sub,
                      taxes=[TaxLine(label="HST 13%", kind="HST", rate=D("13"), amount=tax)], total=sub + tax,
                      lines=[InvoiceLine(description="Goods", amount=sub)])


def _statement(lines, opening, closing, account="100-1", label="Operating account") -> BankStatement:
    return BankStatement(file=f"bank/{account}.pdf", reader="text", account=account, label=label,
                         period_start=OCT1, period_end=OCT31, opening=D(opening), closing=D(closing), lines=lines)


def _out(seq, date, description, amount, account="100-1") -> BankLine:
    return BankLine(account=account, seq=seq, date=date, description=description, withdrawal=D(amount))


# --------------------------------------------------------------------------- invoices and payables


def test_two_vendors_using_the_same_invoice_number_each_link_to_their_own_entry():
    """Alpha's INV-1001 and Beta's INV-1001, both booked correctly: no swapped vendors, no false differences."""
    day = dt.date(2026, 10, 5)
    ledger = _ledger([
        ("JE-1", day, "Beta Labs", "Invoice INV-1001", [("5020", "250.00", 0), ("1300", "32.50", 0), ("2000", 0, "282.50")]),
        ("JE-2", day, "Alpha Medical Supply", "Invoice INV-1001",
         [("5010", "100.00", 0), ("1300", "13.00", 0), ("2000", 0, "113.00")]),
    ])
    docs = [_invoice("alpha.pdf", "Alpha Medical Supply", "INV-1001", "100.00"),
            _invoice("beta.pdf", "Beta Labs", "INV-1001", "250.00")]
    payables = build_payables(ledger, _profile(), docs, [], [])
    assert {r.doc_file: (r.posting_entry, r.vendor) for r in payables.records} == {
        "alpha.pdf": ("JE-2", "Alpha Medical Supply"), "beta.pdf": ("JE-1", "Beta Labs")}
    assert not [f for f in payables.findings if f.rule == "ledger_amount_differs"]


def test_a_payment_naming_another_vendors_invoice_number_leaves_that_invoice_unpaid():
    """Beta Labs is paid 'invoice INV-1001'; Alpha's unpaid INV-1001 from September stays on the unpaid list."""
    ledger = _ledger([("JE-7", dt.date(2026, 10, 12), "Beta Labs", "EFT, invoice INV-1001",
                       [("2000", "113.00", 0), ("1000", 0, "113.00")])])
    opening = [OpenItem(vendor="Alpha Medical Supply", number="INV-1001", total=D("113.00"), origin="2026-09")]
    payables = build_payables(ledger, _profile(), [], [], opening)
    assert [(item.vendor, item.total) for item in payables.closing] == [("Alpha Medical Supply", D("113.00"))]
    assert [f.rule for f in payables.findings if f.rule == "payment_without_invoice"] == ["payment_without_invoice"]


def test_a_payment_entry_with_one_payables_line_per_invoice_pays_every_invoice():
    """A batch payment run: one entry, one payables line per invoice, one bank line for the batch."""
    day, pay_day = dt.date(2026, 10, 5), dt.date(2026, 10, 20)
    ledger = _ledger([
        ("JE-1", day, "Atlas Animal Health", "Invoice AAH-1001", [("5010", "100.00", 0), ("1300", "13.00", 0), ("2000", 0, "113.00")]),
        ("JE-2", day, "Atlas Animal Health", "Invoice AAH-1002", [("5010", "200.00", 0), ("1300", "26.00", 0), ("2000", 0, "226.00")]),
    ])
    ledger.lines += [
        LedgerLine(row=90, date=pay_day, entry="JE-9", account="2000", payee="Atlas Animal Health", memo="Pay AAH-1001", debit=D("113.00")),
        LedgerLine(row=91, date=pay_day, entry="JE-9", account="2000", payee="Atlas Animal Health", memo="Pay AAH-1002", debit=D("226.00")),
        LedgerLine(row=92, date=pay_day, entry="JE-9", account="1000", payee="Atlas Animal Health", memo="EFT batch", credit=D("339.00")),
    ]
    docs = [_invoice("a1.pdf", "Atlas Animal Health", "AAH-1001", "100.00"),
            _invoice("a2.pdf", "Atlas Animal Health", "AAH-1002", "200.00")]
    payables = build_payables(ledger, _profile(), docs, [], [])
    assert payables.closing == []
    assert not [f for f in payables.findings if f.rule == "payment_differs"]


def test_danas_log_row_is_compared_with_the_invoice_from_the_same_vendor():
    """Two vendors' INV-1001 in the log, each as on its own invoice: no 'log differs' exception for either."""
    records = [
        InvoiceRecord(key="alpha-medical-supply:INV1001", vendor="Alpha Medical Supply", number="INV-1001",
                      date=dt.date(2026, 10, 5), subtotal=D("100.00"), total=D("113.00")),
        InvoiceRecord(key="beta-labs:INV1001", vendor="Beta Labs", number="INV-1001",
                      date=dt.date(2026, 10, 5), subtotal=D("250.00"), total=D("282.50")),
    ]
    workbook = TrackingWorkbook(file="tracking.xlsx", invoice_log=[
        LoggedInvoice(row=5, invoice_date=dt.date(2026, 10, 5), vendor="Alpha Medical Supply", number="INV-1001",
                      subtotal=D("100.00"), total=D("113.00")),
        LoggedInvoice(row=6, invoice_date=dt.date(2026, 10, 5), vendor="Beta Labs", number="INV-1001",
                      subtotal=D("250.00"), total=D("282.50")),
    ])
    assert _against_danas_log(records, workbook, _ledger([])) == []


def test_a_duplicate_note_names_the_two_invoices_and_not_a_third_with_a_similar_key():
    """Happy Paws Pharmacy billed 1001 and 1002 twice over; Paws Pharmacy's own 1001 is not one of the pair."""
    def record(vendor, key, number, day):
        return InvoiceRecord(key=key, vendor=vendor, number=number, date=dt.date(2026, 10, day), doc_file=f"{key}.pdf",
                             gl_accounts=["5010 Medical supplies"], subtotal=D("400.00"), total=D("452.00"), spend=D("400.00"))

    from monthend.reconcile.payables import Payables
    payables = Payables(records=[record("Paws Pharmacy", "paws-pharmacy:1001", "1001", 2),
                                 record("Happy Paws Pharmacy", "happy-paws-pharmacy:1001", "1001", 5),
                                 record("Happy Paws Pharmacy", "happy-paws-pharmacy:1002", "1002", 6)])
    duplicate = Finding(rule="likely_duplicate", family="invoices", scope="document",
                        identity="likely_duplicate:happy-paws-pharmacy:1001:happy-paws-pharmacy:1002", title="")
    rows = _categories([Category(code="5010", name="Medical supplies")], payables, [duplicate])
    note = rows[0].note
    assert "1001 and 1002 look like the same invoice billed twice" in note
    assert "1001 and 1001" not in note


# --------------------------------------------------------------------------- bank


def test_unrelated_transfers_in_and_out_with_the_same_wording_are_not_a_bank_reversal():
    lines = [BankLine(account="100-1", seq=1, date=dt.date(2026, 10, 6), description="INTERAC E-TRANSFER 4471", deposit=D("250.00")),
             BankLine(account="100-1", seq=2, date=dt.date(2026, 10, 10), description="INTERAC E-TRANSFER 9902", withdrawal=D("250.00"))]
    rec = reconcile_account(_statement(lines, "10000.00", "10000.00"), _ledger([]), "1000")
    assert len(rec.open_bank) == 2
    assert len([f for f in rec.findings if f.rule == "bank_only"]) == 2


def test_last_months_cheque_is_not_ticked_to_this_months_eft():
    """Cheque 1045 is still out; this month's EFT to the same vendor for the same amount clears as the EFT."""
    cheque = LedgerLine(row=40, date=dt.date(2026, 9, 28), entry="JE-4210", account="1000", account_name=NAMES["1000"],
                        payee="Northline Pharma Wholesale", memo="Cheque 1045", credit=D("500.00"))
    ledger = _ledger([("JE-5010", dt.date(2026, 10, 15), "Northline Pharma Wholesale", "EFT, invoice NPW-07700",
                       [("1000", 0, "500.00"), ("2000", "500.00", 0)])], opening={"1000": D("9500.00")})
    eft = _out(1, dt.date(2026, 10, 15), "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "500.00")
    rec = reconcile_account(_statement([eft], "10000.00", "9500.00"), ledger, "1000", carry_ledger=[("2026-09", cheque)])
    assert [line.entry for line in rec.open_ledger] == ["JE-4210"]
    assert not [f for f in rec.findings if f.rule == "ledger_not_on_bank"]


def _three_accounts(entries_b, entries_c, bank_lines):
    ledger = _ledger(entries_b + entries_c, opening={"1000": D("10000.00"), "1010": D("5000.00"), "1020": D("5000.00")})
    closing = D("10000.00") - sum((line.withdrawal for line in bank_lines), D(0))
    a = reconcile_account(_statement(bank_lines, "10000.00", str(closing)), ledger, "1000")
    b = reconcile_account(_statement([], "5000.00", "5000.00", account="100-2", label="Savings account"), ledger, "1010")
    c = reconcile_account(_statement([], "5000.00", "5000.00", account="100-3", label="Payroll account"), ledger, "1020")
    return a, b, c


def test_a_bank_line_that_fits_entries_in_two_other_accounts_is_not_reclassified_twice():
    """Paid from the operating account; the ledger has a matching entry against savings and another against payroll."""
    day = dt.date(2026, 10, 9)
    a, b, c = _three_accounts(
        [("JE-21", day, "Atlas Animal Health", "Invoice AAH-1001", [("1010", 0, "500.00"), ("2000", "500.00", 0)])],
        [("JE-22", day, "Atlas Animal Health", "Invoice AAH-1007", [("1020", 0, "500.00"), ("2000", "500.00", 0)])],
        [_out(1, dt.date(2026, 10, 10), "EFT PAYMENT ATLAS ANIMAL HEALTH", "500.00")])
    link_across_accounts([a, b, c])
    reclassified = [f for rec in (a, b, c) for f in rec.findings if f.rule == "booked_to_other_account"]
    assert len(reclassified) <= 1
    # Whatever is not settled by a reclassifying entry is still raised on its own account.
    raised = {f.identity.split(":")[2] for rec in (b, c) for f in rec.findings if f.rule == "ledger_not_on_bank"}
    settled = {f.identity.split(":")[2] for f in reclassified}
    assert raised | settled == {"JE-21", "JE-22"}


def test_two_bank_lines_are_not_both_reclassified_against_one_entry():
    """Two withdrawals of 500 to Atlas on the operating account, one entry of 500 against savings."""
    a, b, c = _three_accounts(
        [("JE-21", dt.date(2026, 10, 9), "Atlas Animal Health", "Invoice AAH-1001", [("1010", 0, "500.00"), ("2000", "500.00", 0)])],
        [],
        [_out(1, dt.date(2026, 10, 10), "EFT PAYMENT ATLAS ANIMAL HEALTH", "500.00"),
         _out(2, dt.date(2026, 10, 12), "EFT PAYMENT ATLAS ANIMAL HEALTH", "500.00")])
    link_across_accounts([a, b, c])
    reclassified = [f for f in a.findings if f.rule == "booked_to_other_account"]
    assert len(reclassified) <= 1
    assert len(reclassified) + len([f for f in a.findings if f.rule == "bank_only"]) == 2


# --------------------------------------------------------------------------- contracts and payroll


def test_a_catch_up_from_a_vendor_billing_in_arrears_is_not_a_price_rise():
    """CleanSlate bills each month for the month before: August at contract, September 8.00 short, October 8.00 over."""
    contract = Contract(file="c.pdf", vendor="CleanSlate Janitorial",
                        terms=[ContractTerm(amount=D("1808.00"), effective=dt.date(2025, 1, 1))])

    def bill(number, date, service, subtotal):
        return InvoiceRecord(key=f"cleanslate-janitorial:{number}", vendor="CleanSlate Janitorial", number=number, date=date,
                             service_month=service, subtotal=D(subtotal), total=D(subtotal), spend=D(subtotal))

    history = None
    for start, end, record in [
        (dt.date(2026, 9, 1), dt.date(2026, 9, 30), bill("CS-1", dt.date(2026, 9, 5), dt.date(2026, 8, 1), "1808.00")),
        (OCT1, OCT31, bill("CS-2", dt.date(2026, 10, 5), dt.date(2026, 9, 1), "1800.00")),
        (dt.date(2026, 11, 1), dt.date(2026, 11, 30), bill("CS-3", dt.date(2026, 11, 5), dt.date(2026, 10, 1), "1816.00")),
    ]:
        rows, findings, history = check_contracts([contract], [record], None, start, end, history)
        assert rows[0].running_variance in {D("0.00"), D("-8.00")}      # never short by a whole month's fee
    assert rows[0].flag == "caught_up"
    assert not [f for f in findings if f.rule == "above_contract"]


def test_a_payroll_journal_paying_net_wages_from_the_bank_still_counts_deductions_held_back():
    """Dr wages 36,000; Cr bank 24,000 (net pay); Cr source deductions 12,000: 12,000 is due next month."""
    ledger = _ledger([("JE-10", dt.date(2026, 10, 9), "Payroll service", "Payroll, pay date Oct 9",
                       [("5100", "36000.00", 0), ("1000", 0, "24000.00"), ("2200", 0, "12000.00")])])
    _, held = payroll_findings(ledger, _profile(), None)
    assert held == D("12000.00")
