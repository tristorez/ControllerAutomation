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
    # remember=False: this run must not write memory into the shared test workspace, or later
    # tests would see what it learned (the September fixture would start from it).
    result = engine.run_month(SEPTEMBER, settings, remember=False)
    assert [account.ledger_account for account in result.accounts] == ["1000"]
    assert result.accounts[0].reconciled
    failed = [f for f in result.findings if f.rule == "account_not_reconciled"]
    assert len(failed) == 1 and "simulated failure" in failed[0].detail


# --------------------------------------------------------------------------- OCR word boundaries
#
# The Windows test run read the scanned statement's totals row as 'Total deposits:$77,350.00'
# (no space), where macOS read 'Total deposits: $77,350.00'. The amount was then missed and the
# closing balance from the row above was taken as the statement's total deposits.


def _row(top, *cells):
    from monthend.readers.words import Word

    return [Word(text=text, x0=x0, x1=x0 + 8 * len(text), top=top, bottom=top + 20, conf=95, line=int(top))
            for x0, text in cells]


def test_an_amount_glued_to_its_label_is_split_out():
    from monthend.readers.words import Word, split_glued_amounts

    glued = Word(text="deposits:$77,350.00", x0=100, x1=290, top=0, bottom=20)
    assert [w.text for w in split_glued_amounts([glued])] == ["deposits:", "$77,350.00"]
    # Things that must stay whole: a bare amount, a bracketed or signed amount, account and invoice numbers.
    for text in ("$77,350.00", "(1,234.56)", "1,234.56-", "1,234.56CR", "100-4471-882", "AAH-04963", "$0.1212"):
        assert [w.text for w in split_glued_amounts([Word(text=text, x0=0, x1=80, top=0, bottom=20)])] == [text]
    two = Word(text="withdrawals:$74,874.54Total", x0=0, x1=270, top=0, bottom=20)
    assert [w.text for w in split_glued_amounts([two])] == ["withdrawals:", "$74,874.54", "Total"]


def test_statement_totals_survive_ocr_gluing_words_together():
    from decimal import Decimal

    from monthend.readers.statement import read_statement
    from monthend.readers.words import Page, split_glued_amounts

    words = []
    words += _row(0, (40, "Kestrel"), (110, "Commercial"), (200, "Bank"))
    words += _row(40, (40, "Payroll"), (110, "account"), (180, "100-4471-890"))
    words += _row(80, (40, "Statement"), (130, "period:"), (200, "September"), (290, "1"), (310, "to"),
                  (340, "September"), (430, "30,"), (470, "2026"))
    words += _row(120, (40, "Opening"), (110, "balance"), (900, "$21,950.00"))
    words += _row(160, (40, "Date"), (120, "Description"), (600, "Withdrawals"), (760, "Deposits"), (920, "Balance"))
    words += _row(200, (40, "Sep"), (75, "10"), (120, "TRANSFER"), (200, "FROM"), (250, "100-4471-882"),
                  (752, "38,400.00"), (904, "60,350.00"))
    words += _row(240, (40, "Sep"), (75, "11"), (120, "PAYROLL"), (190, "DIRECT"), (250, "DEPOSIT"),
                  (616, "26,557.01"), (904, "33,792.99"))
    words += _row(280, (40, "Closing"), (110, "balance"), (900, "$33,792.99"))
    # The row as Windows read it: the second label and its amount run together.
    words += _row(320, (40, "Total"), (90, "withdrawals:"), (200, "$26,557.01"), (300, "Total"),
                  (350, "deposits:$38,400.00"), (540, "Number"), (600, "of"), (625, "items:"), (680, "2"))
    page = Page(number=1, width=1100, height=400, words=split_glued_amounts(words))
    statement = read_statement([page], "scan.pdf", "ocr:test")
    assert statement.stated_withdrawals == Decimal("26557.01")
    assert statement.stated_deposits == Decimal("38400.00")
    assert statement.closing == Decimal("33792.99")
    assert (statement.withdrawals, statement.deposits) == (Decimal("26557.01"), Decimal("38400.00"))


def test_a_total_that_cannot_be_read_is_left_blank_not_borrowed_from_another_row():
    from decimal import Decimal

    from monthend.readers.statement import read_statement
    from monthend.readers.words import Page

    words = []
    words += _row(0, (40, "Payroll"), (110, "account"), (180, "100-4471-890"))
    words += _row(40, (40, "Opening"), (110, "balance"), (900, "$100.00"))
    words += _row(80, (40, "Date"), (120, "Description"), (600, "Withdrawals"), (760, "Deposits"), (920, "Balance"))
    words += _row(120, (40, "Sep"), (75, "10"), (120, "DEPOSIT"), (760, "50.00"), (920, "150.00"))
    words += _row(160, (40, "Closing"), (110, "balance"), (900, "$150.00"))
    # Still glued (not split): the deposits total is unreadable, and must not become the 150.00 above it.
    words += _row(200, (40, "Total"), (90, "withdrawals:"), (200, "$0.00"), (300, "Total"), (350, "deposits:$50.OO"))
    statement = read_statement([Page(number=1, width=1100, height=300, words=words)], "scan.pdf", "ocr:test", default_year=2026)
    assert statement.stated_withdrawals == Decimal("0.00")
    assert statement.stated_deposits is None


# --------------------------------------------------------------------------- finding the clinic's memory


def _memory_case(tmp_path, ledger_clinic: str, statement_number: str):
    from monthend.engine import find_clinic_memory
    from monthend.intake import Inventory, Item
    from monthend.memory import ClinicMemory, LocalStore
    from monthend.profile import Profile
    from monthend.readers.words import Page, Word
    from monthend.results import MonthResult
    from monthend.settings import get_settings

    settings = get_settings(workspace=tmp_path, use_ai=False)
    ClinicMemory(LocalStore(tmp_path / "clinics"), "Lakeshore Clinic").save_profile(
        Profile(clinic="Lakeshore Clinic", statement_accounts={"100-4471-882": "1000", "100-4471-890": "1010"}))
    ledger = Ledger(file="GL_Export_Oct2026.xlsx", clinic=ledger_clinic, period_start=dt.date(2026, 10, 1),
                    period_end=dt.date(2026, 10, 31))
    words = [Word(text=text, x0=60.0 * i, x1=60.0 * i + 50, top=10, bottom=20)
             for i, text in enumerate(["Operating", "account", statement_number])]
    statement = Item(path=tmp_path / "statement.pdf", name="statement.pdf", sha="", kind="statement", read_by="text",
                     pages=[Page(number=1, width=600, height=800, words=words)])
    result = MonthResult(run_at=dt.datetime(2026, 11, 2, 9, 0), source=str(tmp_path))
    memory = find_clinic_memory(settings, ledger, Inventory(source=tmp_path, items=[statement]), result)
    return memory, [f.rule for f in result.findings]


def test_memory_is_found_by_bank_account_when_the_export_names_the_clinic_differently(tmp_path):
    memory, rules = _memory_case(tmp_path, ledger_clinic="Lakeshore", statement_number="100-4471-882")
    assert memory.base == "lakeshore-clinic"
    assert rules == ["clinic_matched_by_bank_account"]


def test_a_clinic_with_no_memory_says_it_starts_fresh(tmp_path):
    memory, rules = _memory_case(tmp_path, ledger_clinic="Harbourview Clinic", statement_number="200-9999-001")
    assert memory.base == "harbourview-clinic"
    assert rules == ["no_earlier_month"]


def test_the_named_clinic_is_used_when_it_has_memory(tmp_path):
    memory, rules = _memory_case(tmp_path, ledger_clinic="Lakeshore Clinic", statement_number="999-0000-000")
    assert memory.base == "lakeshore-clinic" and rules == []


def test_an_overdrawn_balance_is_read_as_negative():
    from decimal import Decimal

    from monthend.money import is_printed_amount, parse_money
    from monthend.readers.statement import read_statement
    from monthend.readers.words import Page

    for text in ("-1,867.18", "1,867.18-", "(1,867.18)"):
        assert is_printed_amount(text) and parse_money(text) == Decimal("-1867.18")
    words = []
    words += _row(0, (40, "Operating"), (130, "account"), (200, "100-4471-882"))
    words += _row(40, (40, "Opening"), (110, "balance"), (900, "$500.00"))
    words += _row(80, (40, "Date"), (120, "Description"), (600, "Withdrawals"), (760, "Deposits"), (920, "Balance"))
    words += _row(120, (40, "Oct"), (75, "27"), (120, "TRANSFER"), (200, "TO"), (240, "100-4471-801"), (608, "2,000.00"), (904, "-1,500.00"))
    words += _row(160, (40, "Oct"), (75, "29"), (120, "MERCHANT"), (210, "SETTLEMENT"), (752, "1,800.00"), (920, "300.00"))
    words += _row(200, (40, "Closing"), (110, "balance"), (900, "$300.00"))
    statement = read_statement([Page(number=1, width=1100, height=300, words=words)], "s.pdf", "text", default_year=2026)
    assert [line.amount for line in statement.lines] == [Decimal("-2000.00"), Decimal("1800.00")]
    assert statement.lines[0].balance == Decimal("-1500.00") and statement.gaps == []
