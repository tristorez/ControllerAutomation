"""Golden test: September's bank reconciliation. These are the answers we know to be right."""

from decimal import Decimal


def _account(result, label_word):
    return next(a for a in result.accounts if label_word in a.label.lower())


def test_month_is_anchored_on_the_ledger(september):
    assert september.clinic == "Lakeshore Clinic"
    assert september.entity == "Harbourline Veterinary Group Inc."
    assert september.month == "2026-09" and september.month_label == "September 2026"


def test_every_file_is_classified_by_content(september):
    kinds = {}
    for row in september.inventory:
        kinds[row.kind] = kinds.get(row.kind, 0) + 1
    assert kinds == {"ledger": 1, "workbook": 1, "statement": 2, "invoice": 32, "contract": 5, "cover_note": 1, "info": 1}


def test_operating_account_reconciles_with_three_bank_only_items(september):
    operating = _account(september, "operating")
    assert operating.ledger_account == "1000"
    assert operating.bank_line_count == 53
    assert operating.matched_count == 50
    assert sorted(line.amount for line in operating.open_bank) == [Decimal("-1894.27"), Decimal("-42.50"), Decimal("18.44")]
    assert operating.open_ledger == []
    assert operating.ledger_closing == Decimal("49084.28")
    assert operating.adjusted_ledger == Decimal("47165.95") == operating.bank_closing
    assert operating.reconciled


def test_missing_statement_page_is_found_and_confirmed_in_total(september):
    operating = _account(september, "operating")
    confirmed = [row for row in operating.rows if row.status == "Confirmed in total"]
    assert len(confirmed) == 20
    assert sum(row.deposit for row in confirmed) == Decimal("53067.94")
    assert sum(row.withdrawal for row in confirmed) == Decimal("50677.29")
    incomplete = [f for f in september.findings if f.rule == "statement_incomplete"]
    assert len(incomplete) == 1
    assert "page 3 of 4 is missing" in incomplete[0].title
    assert incomplete[0].facts["lines_missing"] == "20" and incomplete[0].facts["confirmed"] == "20"


def test_one_deposit_made_of_two_ledger_entries(september):
    operating = _account(september, "operating")
    pawsure = next(row for row in operating.rows if row.deposit == Decimal("4180.00"))
    assert pawsure.status == "Matched"
    assert pawsure.ledger_entries == ["JE-4125", "JE-4126"]


def test_bank_only_items_come_with_an_entry_to_book(september):
    bank_only = {f.amount: f for f in september.findings if f.rule == "bank_only"}
    assert set(bank_only) == {Decimal("42.50"), Decimal("18.44"), Decimal("1894.27")}
    fee = bank_only[Decimal("42.50")].entry
    assert fee.lines[0][0] == "Bank charges" and fee.lines[0][1] == Decimal("42.50")
    interest = bank_only[Decimal("18.44")].entry
    assert interest.lines[1][0] == "Interest income" and interest.lines[1][2] == Decimal("18.44")


def test_repeated_wordings_are_learned_not_flagged(september):
    operating = _account(september, "operating")
    assert operating.aliases.get("BRANCH DEPOSIT") == "Counter deposit"
    branch = [row for row in operating.rows if row.description == "BRANCH DEPOSIT"]
    assert branch and all(row.status == "Matched" for row in branch)
    # Learned from amount-and-date matches, so the rows say that rather than claiming a name match.
    assert all("remembered as Counter deposit" in row.reason for row in branch)
    learned = [m for m in operating.matches if "remembered as Counter deposit" in m.note]
    assert learned and all(m.kind == "amount_date" for m in learned)


def test_scanned_payroll_statement_reconciles(september):
    payroll = _account(september, "payroll")
    assert payroll.ledger_account == "1010"
    assert payroll.reader.startswith("ocr")
    assert payroll.bank_line_count == 5 and payroll.matched_count == 5
    assert payroll.bank_closing == Decimal("24425.46") == payroll.ledger_closing
    assert payroll.reconciled
