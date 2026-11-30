"""Inputs and failures the live run must survive: a CSV ledger, an unreadable amount, a zip
inside the month's folder, a missing page whose totals do not tie, and one account failing."""

from __future__ import annotations

import datetime as dt
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from monthend.cache import ReadingCache
from monthend.intake import take_inventory
from monthend.models import BalanceGap, BankLine, BankStatement, Ledger, LedgerLine
from monthend.readers.ledger import read_ledger
from monthend.reconcile.bank import MAX_POOL, _subsets_summing_to, reconcile_account

D = Decimal
SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"

CSV_LEDGER = (
    "Ledgerline Accounting: general ledger detail\n"
    "Date,Entry,Source,Account,Account name,Payee / payer,Memo,Debit,Credit\n"
    "2026-09-30,JE-1,DEP,1000,Operating bank account,Counter deposit,Back-dated,100.00,\n"
    "2026-09-30,JE-1,DEP,1110,Undeposited funds,Counter deposit,Back-dated,,100.00\n"
    '2026-10-01,JE-2,AP,6100,Rent,Lakeshore Property Holdings,Invoice LPH-1,"6,200.00",-\n'
    '2026-10-01,JE-2,AP,2000,Accounts payable,Lakeshore Property Holdings,Invoice LPH-1,,"6,200.00"\n'
    "2026-10-05,JE-3,AP,6350,Courier,QuickShip Courier,Invoice QS-1,n/a,\n"
    "2026-10-05,JE-3,AP,2000,Accounts payable,QuickShip Courier,Invoice QS-1,,51.70\n"
)


def test_csv_ledger_export_is_read(tmp_path):
    path = tmp_path / "GL_Export.csv"
    path.write_text(CSV_LEDGER, encoding="utf-8")
    ledger = read_ledger(path)
    # The month is the one most entries fall in, not the earliest (JE-1 is back-dated into September).
    assert (ledger.period_start, ledger.period_end) == (dt.date(2026, 10, 1), dt.date(2026, 10, 31))
    rent = next(line for line in ledger.lines if line.account == "6100")
    assert rent.debit == D("6200.00") and rent.credit == D("0.00")   # a lone dash is zero


def test_unreadable_amount_is_reported_not_read_as_zero(tmp_path):
    path = tmp_path / "GL_Export.csv"
    path.write_text(CSV_LEDGER, encoding="utf-8")
    ledger = read_ledger(path)
    assert not [line for line in ledger.lines if line.account == "6350"]
    assert any("'n/a' could not be read" in problem for problem in ledger.problems)
    assert any("JE-3 does not balance" in problem for problem in ledger.problems)


def test_csv_ledger_and_old_excel_are_classified(tmp_path):
    month = tmp_path / "October"
    month.mkdir()
    (month / "GL_Export.csv").write_text(CSV_LEDGER, encoding="utf-8")
    (month / "Old_workbook.xls").write_bytes(b"\xd0\xcf\x11\xe0 not really excel")
    inventory = take_inventory(month, ReadingCache(tmp_path / "cache"))
    kinds = {item.name: item for item in inventory.items}
    assert kinds["GL_Export.csv"].kind == "ledger"
    assert kinds["Old_workbook.xls"].kind == "other" and "save it as .xlsx" in kinds["Old_workbook.xls"].note


def test_zip_inside_the_folder_is_read_once_and_the_folder_is_left_alone(tmp_path):
    month = tmp_path / "October"
    month.mkdir()
    with zipfile.ZipFile(month / "extras.zip", "w") as bundle:
        bundle.writestr("notes/README.txt", "Read me.")
    before = sorted(p.relative_to(month).as_posix() for p in month.rglob("*"))
    cache = ReadingCache(tmp_path / "cache")
    for _ in range(2):   # a re-run must see exactly the same files
        inventory = take_inventory(month, cache)
        assert [item.name for item in inventory.items] == ["extras/notes/README.txt"]
    assert sorted(p.relative_to(month).as_posix() for p in month.rglob("*")) == before


def _gap_case(stated_deposits: str, stated_withdrawals: str):
    """A statement with lines missing between Oct 01 and Oct 20. The ledger's entries in the gap
    (+300, -100) always make up the jump in the balance (+200); the statement's own totals decide."""
    ledger_lines = []
    for row, (date, entry, payee, amount) in enumerate([
        ("2026-10-01", "JE-1", "Counter deposit", "100.00"),
        ("2026-10-10", "JE-2", "Counter deposit", "300.00"),
        ("2026-10-12", "JE-3", "Atlas Animal Health Distribution", "-100.00"),
        ("2026-10-20", "JE-4", "Counter deposit", "50.00"),
    ], 10):
        value = D(amount)
        ledger_lines.append(LedgerLine(row=row, date=dt.date.fromisoformat(date), entry=entry, account="1000",
                                       payee=payee, debit=max(value, D(0)), credit=max(-value, D(0))))
    ledger = Ledger(file="ledger.xlsx", period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31),
                    opening_balances={"1000": D("1000.00")}, account_names={"1000": "Operating bank account"},
                    lines=ledger_lines)
    statement = BankStatement(
        file="statement.pdf", reader="text", account="100-0000-001", label="Operating account",
        period_start=dt.date(2026, 10, 1), period_end=dt.date(2026, 10, 31),
        opening=D("1000.00"), closing=D("1350.00"),
        stated_deposits=D(stated_deposits), stated_withdrawals=D(stated_withdrawals),
        lines=[
            BankLine(account="100-0000-001", seq=1, date=dt.date(2026, 10, 1), description="BRANCH DEPOSIT",
                     deposit=D("100.00"), balance=D("1100.00"), page=1),
            BankLine(account="100-0000-001", seq=2, date=dt.date(2026, 10, 20), description="BRANCH DEPOSIT",
                     deposit=D("50.00"), balance=D("1350.00"), page=3),
        ],
        gaps=[BalanceGap(before_seq=1, after_seq=2, net=D("200.00"), from_date=dt.date(2026, 10, 1),
                         to_date=dt.date(2026, 10, 20), missing_pages=[2])],
        pages_seen=[1, 3], pages_expected=3,
    )
    return reconcile_account(statement, ledger, "1000")


def test_missing_page_is_confirmed_when_the_statement_totals_tie():
    rec = _gap_case(stated_deposits="450.00", stated_withdrawals="100.00")
    assert len(rec.gap_confirmed) == 2
    assert rec.reconciled


def test_missing_page_is_not_confirmed_on_the_net_alone():
    # Net +200 ties, but the statement says the missing lines were +500 and -300.
    rec = _gap_case(stated_deposits="650.00", stated_withdrawals="300.00")
    assert rec.gap_confirmed == []
    assert not [row for row in rec.rows if row.status == "Confirmed in total"]
    assert {line.entry for line in rec.open_ledger} == {"JE-2", "JE-3"}
    assert "statement_incomplete" in [f.rule for f in rec.findings]


def test_group_search_does_not_guess_from_part_of_a_large_pool():
    pool = [(f"line-{i}", D("1.00")) for i in range(MAX_POOL + 1)]
    assert _subsets_summing_to(D("2.00"), pool) is None
    assert _subsets_summing_to(D("2.00"), pool[:3])   # a small pool is still searched


def test_one_account_failing_does_not_stop_the_month(settings, monkeypatch):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    import monthend.engine as engine

    real = engine.reconcile_account

    def payroll_fails(statement, ledger, ledger_account, **kwargs):
        if ledger_account == "1010":
            raise RuntimeError("simulated failure")
        return real(statement, ledger, ledger_account, **kwargs)

    monkeypatch.setattr(engine, "reconcile_account", payroll_fails)
    result = engine.run_month(SEPTEMBER, settings)
    assert [account.ledger_account for account in result.accounts] == ["1000"]
    assert result.accounts[0].reconciled
    failed = [f for f in result.findings if f.rule == "account_not_reconciled"]
    assert len(failed) == 1 and "simulated failure" in failed[0].detail
