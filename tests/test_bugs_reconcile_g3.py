"""Ledger entries that undo each other, and credit notes not yet booked: what the controller sees.

A voided cheque, or an entry reversed by a later one, cancels out in the ledger. Neither half
can ever reach the bank, so both used to be reported, and carried, every month. A credit note
not yet in the ledger used to get an entry with negative amounts.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from monthend.models import BankLine, BankStatement, InvoiceDoc, InvoiceLine, Ledger, LedgerLine, TaxLine
from monthend.profile import Profile
from monthend.reconcile.bank import reconcile_account
from monthend.reconcile.payables import build_payables

D = Decimal
OCT1, OCT31 = dt.date(2026, 10, 1), dt.date(2026, 10, 31)
NAMES = {"1000": "Operating bank account", "2000": "Accounts payable", "1300": "HST recoverable",
         "5010": "Medical supplies", "6340": "Linen and laundry"}


def _ledger(entries, opening="10000.00") -> Ledger:
    """entries: (entry, date, payee, memo, [(account, debit, credit), ...])."""
    lines, row = [], 2
    for entry, date, payee, memo, legs in entries:
        for account, debit, credit in legs:
            lines.append(LedgerLine(row=row, date=date, entry=entry, account=account, account_name=NAMES.get(account, ""),
                                    payee=payee, memo=memo, debit=D(str(debit)), credit=D(str(credit))))
            row += 1
    return Ledger(file="gl.xlsx", period_start=OCT1, period_end=OCT31, account_names=dict(NAMES),
                  opening_balances={"1000": D(opening)}, lines=lines)


def _statement(lines=(), opening="10000.00", closing="10000.00") -> BankStatement:
    return BankStatement(file="bank/oct.pdf", reader="text", account="100-1", label="Operating account",
                         period_start=OCT1, period_end=OCT31, opening=D(opening), closing=D(closing), lines=list(lines))


def _paid(entry, date, payee, memo, amount):
    return (entry, date, payee, memo, [("1000", 0, amount), ("2000", amount, 0)])


def _undone(entry, date, payee, memo, amount):
    return (entry, date, payee, memo, [("1000", amount, 0), ("2000", 0, amount)])


def _ledger_rows(rec):
    return {entry: row for row in rec.rows if row.side == "ledger" for entry in row.ledger_entries}


# --------------------------------------------------------------------------- A. entries that undo each other


def test_last_months_cheque_voided_this_month_clears_against_its_void():
    """Cheque 1045 was still out at September's close; in October Dana voids it as stale."""
    cheque = LedgerLine(row=40, date=dt.date(2026, 9, 28), entry="JE-4210", account="1000", account_name=NAMES["1000"],
                        payee="Northline Pharma", memo="Cheque 1045, invoice NPW-07610", credit=D("500.00"))
    ledger = _ledger([_undone("JE-5002", dt.date(2026, 10, 6), "Northline Pharma",
                              "Void cheque 1045 (stale), reverses JE-4210", "500.00")], opening="9500.00")
    rec = reconcile_account(_statement(), ledger, "1000", carry_ledger=[("2026-09", cheque)])
    assert rec.open_ledger == []                              # nothing left to carry into November
    assert not [f for f in rec.findings if f.rule in {"ledger_not_on_bank", "ledger_item_still_outstanding", "in_transit"}]
    rows = _ledger_rows(rec)
    assert rows["JE-4210"].status == rows["JE-5002"].status == "Matched"
    assert "JE-5002" in rows["JE-4210"].reason and "JE-4210" in rows["JE-5002"].reason
    assert rec.difference == D("0.00")


def test_a_void_that_names_only_the_cheque_clears_it_and_a_replacement_cheque_does_not():
    """'Void cheque 1045' names no entry; 'Cheque 1060, replaces voided cheque 1045' is a new cheque, still out."""
    day = dt.date(2026, 10, 2)
    ledger = _ledger([
        _paid("JE-5001", day, "Northline Pharma", "Cheque 1045, invoice NPW-07610", "500.00"),
        _undone("JE-5002", dt.date(2026, 10, 6), "Northline Pharma", "Void cheque 1045, lost in the mail", "500.00"),
        _paid("JE-5003", dt.date(2026, 10, 6), "Northline Pharma", "Cheque 1060, replaces voided cheque 1045", "500.00"),
    ])
    rec = reconcile_account(_statement(closing="10000.00"), ledger, "1000")
    assert [line.entry for line in rec.open_ledger] == ["JE-5003"]
    assert _ledger_rows(rec)["JE-5003"].status == "Exception"


def test_an_entry_reversed_by_a_later_one_clears_and_unclear_ones_stay_open():
    """JE-5020 is reversed by JE-5030 by name. A bare 'Void', a part reversal and a doubly-claimed entry stay open."""
    ledger = _ledger([
        _paid("JE-5020", dt.date(2026, 10, 5), "Beta Labs", "EFT, invoice BL-5501", "300.00"),
        _undone("JE-5030", dt.date(2026, 10, 7), "Beta Labs", "Reverse JE-5020, entered twice", "300.00"),
        _paid("JE-5040", dt.date(2026, 10, 9), "Port Ashby Locksmith", "Cheque 1061", "120.00"),
        _undone("JE-5041", dt.date(2026, 10, 12), "Port Ashby Locksmith", "Void", "120.00"),
        _paid("JE-5050", dt.date(2026, 10, 14), "QuickShip Courier", "EFT, invoice QS-09031", "86.16"),
        _undone("JE-5051", dt.date(2026, 10, 15), "QuickShip Courier", "Reverses JE-5050 in part", "20.00"),
        _paid("JE-5060", dt.date(2026, 10, 16), "Atlas Animal Health", "EFT, invoice AAH-05009", "250.00"),
        _undone("JE-5061", dt.date(2026, 10, 20), "Atlas Animal Health", "Reverses JE-5060", "250.00"),
        _undone("JE-5062", dt.date(2026, 10, 21), "Atlas Animal Health", "Reverses JE-5060, keyed again", "250.00"),
    ])
    rec = reconcile_account(_statement(), ledger, "1000")
    still_open = sorted(line.entry for line in rec.open_ledger)
    assert still_open == ["JE-5040", "JE-5041", "JE-5050", "JE-5051", "JE-5060", "JE-5061", "JE-5062"]
    rows = _ledger_rows(rec)
    assert rows["JE-5020"].status == rows["JE-5030"].status == "Matched"


# --------------------------------------------------------------------------- B. a credit note not yet booked


def test_a_credit_note_not_in_the_ledger_gets_a_conventional_entry():
    """Fresh Linen's credit note FLS-CN-0012 (108.00 plus 14.04 HST) is on file but not booked."""
    doc = InvoiceDoc(file="FreshLinen_credit_note.pdf", vendor="Fresh Linen Service", number="FLS-CN-0012",
                     date=dt.date(2026, 10, 9), kind="credit_note", subtotal=D("-108.00"),
                     taxes=[TaxLine(label="HST 13%", kind="HST", rate=D("13"), amount=D("-14.04"))], total=D("-122.04"),
                     lines=[InvoiceLine(description="Credit, invoice billed twice", amount=D("-108.00"))])
    profile = Profile(clinic="Test Clinic", bank_accounts={"1000": "Operating bank account"}, payables_account="2000",
                      tax_accounts=["1300"])
    payables = build_payables(_ledger([]), profile, [doc], [], [])
    finding = next(f for f in payables.findings if f.rule == "invoice_not_in_ledger")
    entry = finding.entry
    assert entry.memo == "Invoice FLS-CN-0012" and entry.reason == "Invoice on file, not in the ledger."
    assert entry.lines[0] == ("2000 Accounts payable", D("122.04"), D("0"))
    assert [(debit, credit) for _, debit, credit in entry.lines[1:]] == [(D("0"), D("108.00")), (D("0"), D("14.04"))]
    assert entry.lines[2][0] == "1300 HST recoverable"
    assert all(debit >= 0 and credit >= 0 for _, debit, credit in entry.lines)


def test_a_credit_note_with_no_tax_has_no_tax_line():
    doc = InvoiceDoc(file="credit.pdf", vendor="Fresh Linen Service", number="FLS-CN-0013", date=dt.date(2026, 10, 9),
                     kind="credit_note", subtotal=D("-50.00"), total=D("-50.00"),
                     lines=[InvoiceLine(description="Goodwill credit", amount=D("-50.00"))])
    profile = Profile(clinic="Test Clinic", bank_accounts={"1000": "Operating bank account"}, payables_account="2000",
                      tax_accounts=["1300"])
    entry = next(f for f in build_payables(_ledger([]), profile, [doc], [], []).findings
                 if f.rule == "invoice_not_in_ledger").entry
    assert [(debit, credit) for _, debit, credit in entry.lines] == [(D("50.00"), D("0")), (D("0"), D("50.00"))]


# --------------------------------------------------------------------------- C. a contract invoice whose subtotal was not read


def _cleanslate():
    from monthend.models import Contract, ContractTerm
    return Contract(file="contracts/cleanslate.pdf", vendor="CleanSlate Janitorial",
                    terms=[ContractTerm(amount=D("1808.00"), effective=dt.date(2025, 1, 1))])


def test_a_contract_invoice_with_hst_read_but_no_subtotal_is_checked_at_its_amount_before_tax():
    """CleanSlate's subtotal is under a sticker; the HST (235.04) and total (2,043.04) are read: 1,808.00, at contract."""
    from monthend.reconcile.contracts import check_contracts
    from monthend.reconcile.payables import InvoiceRecord
    record = InvoiceRecord(key="cleanslate-janitorial:CS-05330", vendor="CleanSlate Janitorial", number="CS-05330",
                           date=dt.date(2026, 10, 1), subtotal=None, hst=D("235.04"), total=D("2043.04"), spend=D("1808.00"))
    rows, findings, _ = check_contracts([_cleanslate()], [record], None, OCT1, OCT31)
    assert (rows[0].invoiced, rows[0].variance, rows[0].flag) == (D("1808.00"), D("0.00"), "")
    assert not [f for f in findings if f.rule in {"below_contract", "above_contract"}]


def test_a_contract_invoice_with_nothing_but_its_total_read_uses_the_ledger_entry_that_booked_it():
    """No subtotal or tax read from the invoice; the ledger booked 1,808.00 plus 235.04 HST as entry JE-5100."""
    from monthend.reconcile.contracts import check_contracts
    doc = InvoiceDoc(file="CleanSlate_CS-05330.pdf", vendor="CleanSlate Janitorial", number="CS-05330",
                     date=dt.date(2026, 10, 1), kind="invoice", subtotal=None, total=D("2043.04"))
    ledger = _ledger([("JE-5100", dt.date(2026, 10, 1), "CleanSlate Janitorial", "Invoice CS-05330",
                       [("5010", "1808.00", 0), ("1300", "235.04", 0), ("2000", 0, "2043.04")])])
    profile = Profile(clinic="Test Clinic", bank_accounts={"1000": "Operating bank account"}, payables_account="2000",
                      tax_accounts=["1300"])
    payables = build_payables(ledger, profile, [doc], [], [])
    rows, findings, _ = check_contracts([_cleanslate()], payables.records, None, OCT1, OCT31)
    assert (rows[0].invoiced, rows[0].variance, rows[0].flag) == (D("1808.00"), D("0.00"), "")
    assert not [f for f in findings if f.rule in {"below_contract", "above_contract"}]


def test_a_contract_invoice_whose_amount_before_tax_cannot_be_known_is_not_checked_and_not_remembered():
    """Only the total was read and the ledger does not have it yet: no difference, and September's history is untouched."""
    from monthend.reconcile.contracts import check_contracts
    from monthend.reconcile.payables import InvoiceRecord
    record = InvoiceRecord(key="cleanslate-janitorial:CS-05330", vendor="CleanSlate Janitorial", number="CS-05330",
                           date=dt.date(2026, 10, 1), subtotal=None, total=D("2043.04"), spend=D("2043.04"))
    september = {"cleanslate-janitorial": {"2026-09": "1808.00"}}
    rows, findings, history = check_contracts([_cleanslate()], [record], None, OCT1, OCT31, september)
    row = rows[0]
    assert row.flag == "not_checked" and row.variance is None
    assert row.note == "Not checked: the amount before tax could not be read from invoice CS-05330."
    assert not [f for f in findings if f.rule in {"below_contract", "above_contract", "contract_caught_up"}]
    assert history == {"cleanslate-janitorial": {"2026-09": "1808.00"}}
    # "Invoiced this month" is blank, not 0.00, on the report sheet; an older result, always a number there, still reads.
    assert row.invoiced is None
    import openpyxl
    from monthend.outputs import report_sheet
    from monthend.reconcile.contracts import ContractRow
    from monthend.results import MonthResult
    result = MonthResult(run_at=dt.datetime(2026, 11, 2, 9, 0), source="October")
    result.report.contract_rows = rows
    sheet = openpyxl.Workbook().active
    report_sheet._contract_table(sheet, 5, result)
    assert sheet.cell(row=6, column=1).value == "CleanSlate Janitorial"
    assert sheet.cell(row=6, column=3).value is None and sheet.cell(row=6, column=4).value == "Not checked"
    assert ContractRow.model_validate({"vendor": "CleanSlate Janitorial", "invoiced": "1808.00"}).invoiced == D("1808.00")


# --------------------------------------------------------------------------- Q1. one entry booking several invoices


def _profile():
    return Profile(clinic="Test Clinic", bank_accounts={"1000": "Operating bank account"}, payables_account="2000",
                   tax_accounts=["1300"])


def _doc(file, vendor, number, subtotal, date=dt.date(2026, 10, 5)):
    sub = D(subtotal)
    tax = (sub * D("0.13")).quantize(D("0.01"))
    return InvoiceDoc(file=file, vendor=vendor, number=number, date=date, kind="invoice", subtotal=sub,
                      taxes=[TaxLine(label="HST 13%", kind="HST", rate=D("13"), amount=tax)], total=sub + tax,
                      lines=[InvoiceLine(description="Goods", amount=sub)])


def test_one_ledger_entry_booking_two_invoices_links_both():
    """JE-1 books AAH-1001 (113.00) and AAH-1002 (226.00) as one entry: both are in the ledger, nothing differs."""
    from monthend.reconcile.report import _bridge
    day = dt.date(2026, 10, 5)
    ledger = _ledger([("JE-1", day, "Atlas Animal Health", "Invoices AAH-1001 and AAH-1002",
                       [("5010", "300.00", 0), ("1300", "39.00", 0), ("2000", 0, "339.00")])])
    docs = [_doc("a1.pdf", "Atlas Animal Health", "AAH-1001", "100.00"), _doc("a2.pdf", "Atlas Animal Health", "AAH-1002", "200.00")]
    payables = build_payables(ledger, _profile(), docs, [], [])
    assert {r.doc_file: r.posting_entry for r in payables.records} == {"a1.pdf": "JE-1", "a2.pdf": "JE-1"}
    assert not [f for f in payables.findings if f.rule in {"invoice_not_in_ledger", "ledger_amount_differs", "no_invoice_on_file"}]
    assert not [f for f in payables.findings if f.entry is not None]          # nothing to book, so nothing booked twice
    assert payables.unexplained == D("0.00")
    spend = sum((r.spend for r in payables.records), D(0))
    lines, _ = _bridge(payables, ledger, _profile(), spend)
    assert not [line for line in lines if line.kind == "adjust"]

    # The same entry for more than the two invoices add up to: linked to the first, as before.
    ledger = _ledger([("JE-1", day, "Atlas Animal Health", "Invoices AAH-1001 and AAH-1002",
                       [("5010", "320.00", 0), ("1300", "41.60", 0), ("2000", 0, "361.60")])])
    payables = build_payables(ledger, _profile(), docs, [], [])
    assert {r.doc_file: r.posting_entry for r in payables.records} == {"a1.pdf": "JE-1", "a2.pdf": None}
    assert {f.rule for f in payables.findings} >= {"ledger_amount_differs", "invoice_not_in_ledger"}


def test_one_ledger_entry_booking_two_vendors_invoices_gives_each_its_vendor_and_account():
    """A payment-run style journal books Atlas's AAH-1001 to 5010 and Fresh Linen's FLS-03580 to 6340 in one entry."""
    day = dt.date(2026, 10, 5)
    ledger = _ledger([])
    for row, (account, payee, memo, debit, credit) in enumerate([
        ("5010", "Atlas Animal Health", "Invoice AAH-1001", "100.00", "0"),
        ("6340", "Fresh Linen Service", "Invoice FLS-03580", "200.00", "0"),
        ("1300", "", "HST", "39.00", "0"),
        ("2000", "Atlas Animal Health", "Invoice AAH-1001", "0", "113.00"),
        ("2000", "Fresh Linen Service", "Invoice FLS-03580", "0", "226.00"),
    ], 2):
        ledger.lines.append(LedgerLine(row=row, date=day, entry="JE-1", account=account, account_name=NAMES.get(account, ""),
                                       payee=payee, memo=memo, debit=D(debit), credit=D(credit)))
    docs = [_doc("a1.pdf", "Atlas Animal Health", "AAH-1001", "100.00"), _doc("f1.pdf", "Fresh Linen Service", "FLS-03580", "200.00")]
    payables = build_payables(ledger, _profile(), docs, [], [])
    got = {r.doc_file: (r.posting_entry, r.vendor, r.gl_accounts) for r in payables.records}
    assert got == {"a1.pdf": ("JE-1", "Atlas Animal Health", ["5010 Medical supplies"]),
                   "f1.pdf": ("JE-1", "Fresh Linen Service", ["6340 Linen and laundry"])}
    assert not [f for f in payables.findings if f.rule in {"invoice_not_in_ledger", "ledger_amount_differs"}]
    assert payables.unexplained == D("0.00")


# --------------------------------------------------------------------------- Q3. a void on the payables side


def test_a_payment_voided_in_the_same_month_leaves_its_invoice_owed():
    """Cheque 1045 (JE-4210) pays NPW-07610; JE-5002 voids it. NPW-07610 is owed again; no invoice numbered JE-4210."""
    ledger = _ledger([
        ("JE-4100", dt.date(2026, 10, 2), "Northline Pharma", "Invoice NPW-07610",
         [("5010", "442.48", 0), ("1300", "57.52", 0), ("2000", 0, "500.00")]),
        _paid("JE-4210", dt.date(2026, 10, 3), "Northline Pharma", "Cheque 1045, invoice NPW-07610", "500.00"),
        _undone("JE-5002", dt.date(2026, 10, 20), "Northline Pharma", "Void cheque 1045, reverses JE-4210", "500.00"),
    ])
    doc = InvoiceDoc(file="npw.pdf", vendor="Northline Pharma", number="NPW-07610", date=dt.date(2026, 10, 2), kind="invoice",
                     subtotal=D("442.48"), taxes=[TaxLine(label="HST 13%", kind="HST", amount=D("57.52"))], total=D("500.00"))
    payables = build_payables(ledger, _profile(), [doc], [], [])
    assert [(i.number, i.total) for i in payables.closing] == [("NPW-07610", D("500.00"))]
    assert not [f for f in payables.findings if f.rule in {"no_invoice_on_file", "payment_differs"}]
    assert [r.number for r in payables.records] == ["NPW-07610"]
    assert payables.unexplained == D("0.00")


def test_last_months_cheque_voided_this_month_puts_its_invoice_back_on_the_unpaid_list():
    """Cheque 1045 paid NPW-07610 in September and was never cashed; October voids it naming only the cheque."""
    cheque = LedgerLine(row=40, date=dt.date(2026, 9, 28), entry="JE-4210", account="1000", account_name=NAMES["1000"],
                        payee="Northline Pharma", memo="Cheque 1045, invoice NPW-07610", credit=D("500.00"))
    ledger = _ledger([
        _undone("JE-5002", dt.date(2026, 10, 6), "Northline Pharma", "Void cheque 1045 (stale)", "500.00"),
        _undone("JE-5003", dt.date(2026, 10, 7), "Port Ashby Locksmith", "Refund, no reference", "300.00"),
    ], opening="9500.00")
    rec = reconcile_account(_statement(closing="10300.00",
                                       lines=[BankLine(account="100-1", seq=1, date=dt.date(2026, 10, 7),
                                                       description="DEPOSIT PORT ASHBY LOCKSMITH", deposit=D("300.00"))]),
                            ledger, "1000", carry_ledger=[("2026-09", cheque)])
    payables = build_payables(ledger, _profile(), [], [rec], [])
    assert [(i.vendor, i.number, i.total, i.origin) for i in payables.closing if i.number] == [
        ("Northline Pharma", "NPW-07610", D("500.00"), "2026-09")]
    assert "JE-4210" not in {i.number for i in payables.closing}
    # A refund that names nothing is left as it was: in the ledger with no invoice on file.
    assert [f.identity.rsplit(":", 1)[-1] for f in payables.findings if f.rule == "no_invoice_on_file"] == ["JE-5003"]
    assert payables.unexplained == D("0.00")
