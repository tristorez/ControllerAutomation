"""The second month: a made-up October run against September's memory.

September's files cannot test what only a second month brings: last month's open items
being settled, opening balances rolling, late paperwork, catch-up billing, and a month
that arrives without its contracts or workbook. `make_october.py` builds a month with
those situations planted in it. This is the rehearsal for the live run.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from monthend.engine import remember_outputs, run_month  # noqa: E402
from monthend.outputs import write_outputs  # noqa: E402

D = Decimal


@pytest.fixture(scope="module")
def october(rehearsal):
    return rehearsal.october


def _account(result, word):
    return next(a for a in result.accounts if word in a.label.lower())


def _rules(result):
    return [f.rule for f in result.findings]


def _finding(result, rule, contains=""):
    matches = [f for f in result.findings if f.rule == rule and contains.lower() in f.title.lower()]
    assert matches, f"no {rule} finding containing {contains!r}; have {sorted(set(_rules(result)))}"
    return matches[0]


def test_october_is_built_on_september(october):
    assert october.month == "2026-10" and october.previous_month == "2026-09"
    assert october.clinic == "Lakeshore Clinic"


def test_files_are_classified_whatever_they_are_called(october):
    kinds = {}
    for row in october.inventory:
        kinds[row.kind] = kinds.get(row.kind, 0) + 1
    assert kinds == {"ledger": 1, "statement": 2, "invoice": 21, "cover_note": 1}


def test_no_contracts_and_no_workbook_came_with_the_month(october):
    # Both come from the clinic's memory: the five contracts, and the layout Dana's report uses.
    assert len(october.contracts) == 5
    assert all("Carried from an earlier month" in c.reading_note for c in october.contracts)
    assert [row.vendor for row in october.report.contract_rows][0] == "PawPrint Practice Software Ltd."
    assert [row.code for row in october.report.category_rows][:3] == ["5010", "5020", "5030"]


def test_opening_balances_roll_and_both_accounts_reconcile(october, figures):
    _, expected = figures
    operating, payroll = _account(october, "operating"), _account(october, "payroll")
    assert not [f for f in october.findings if f.rule == "opening_balance_differs"]
    assert operating.bank_closing == expected["operating_bank_closing"]
    assert operating.ledger_closing == expected["operating_ledger_closing"]
    assert operating.reconciled and payroll.reconciled
    assert payroll.bank_closing == D("24569.85")


def test_septembers_bank_items_booked_as_one_net_entry_are_settled(october):
    operating = _account(october, "operating")
    net = [m for m in operating.matches if m.kind == "carry_in"]
    assert len(net) == 1 and len(net[0].bank_ids) == 3 and len(net[0].ledger_ids) == 1
    # None of September's three bank items is still open; October has three of its own, plus the duplicate payment.
    assert not [line for line in operating.open_bank if line.carried_from]
    assert sorted(line.amount for line in operating.open_bank) == [D("-1750.00"), D("-1356.00"), D("-42.50"), D("15.20")]
    cleared = {memo.rule for memo in october.resolved}
    assert "bank_only" in cleared


def test_new_ledger_accounts_do_not_stop_the_run_or_enter_vendor_spend(october):
    assert not [f for f in october.findings if f.rule == "ledger_accounts"]
    outside = {line.label.split(":")[0] for line in october.report.bridge if line.kind == "info"}
    assert "6710 Bank charges" in outside and "6720 Merchant fees" in outside
    assert not [row for row in october.report.category_rows if row.code in {"6710", "6720", "4900"}]


def test_matching_situations_september_did_not_have(october):
    operating = _account(october, "operating")
    by_description = {}
    for row in operating.rows:
        by_description.setdefault(row.description, []).append(row)
    # An automatic debit that reached the bank five days before its ledger date.
    debit = by_description["PRE-AUTHORIZED DEBIT TELNORTH COMMUNICATIO"][0]
    assert debit.status == "Matched" and "days apart" in debit.reason
    # A card settlement net of a chargeback: one bank line, two ledger entries of opposite sign.
    net = next(row for row in by_description["MERCHANT SETTLEMENT KMS"] if row.deposit == D("4880.00"))
    assert net.status == "Matched" and len(net.ledger_entries) == 2
    # A bank error and its reversal: set aside, nothing to book.
    assert by_description["DEBIT ADJUSTMENT"][0].status == "Matched"
    assert by_description["DEBIT ADJUSTMENT REVERSAL"][0].status == "Matched"
    # The same payment taken twice.
    duplicate = _finding(october, "bank_only", "PAWS & PRINT")
    assert "duplicate payment" in duplicate.detail


def test_items_in_transit_over_the_weekend_month_end(october):
    operating = _account(october, "operating")
    assert sorted(line.amount for line in operating.open_ledger) == [D("-904.00"), D("7600.00")]
    assert len([f for f in october.findings if f.rule == "in_transit"]) == 2


def test_late_paperwork_and_corrections_clear_septembers_open_items(october):
    arrived = _finding(october, "awaited_invoice_arrived", "QF Plumbing")
    assert arrived.severity == "info"
    booked = _finding(october, "correction_booked")
    assert booked.severity == "info"
    assert october.payables.corrections == []
    cleared = {memo.rule for memo in october.resolved}
    assert {"no_invoice_on_file", "ledger_amount_differs"} <= cleared
    # The plumber's invoice is not counted again in October.
    assert not [r for r in october.payables.records if r.vendor == "QF Plumbing"]


def test_nothing_drops_off_the_list_by_itself(october):
    still_open = [f for f in october.findings if f.rule == "still_open_from_earlier"]
    titles = " | ".join(f.title for f in still_open)
    assert "statement is incomplete" in titles          # September's missing page was never supplied
    assert "FLS-03561" in titles                        # the duplicate linen invoice was never closed
    assert all(f.title.startswith("Still open from September 2026") for f in still_open)


def test_documents_that_are_not_octobers_are_set_aside(october):
    reasons = {record.number: record.set_aside for record in october.payables.set_aside}
    assert "Riverside Clinic" in reasons["AAH-05007"]
    assert "before this month" in reasons["QS-08970"]
    assert "JE-4136" in reasons["QF-1182"]
    _finding(october, "wrong_clinic", "AAH-05007")
    assert not [r for r in october.payables.records if r.number in reasons]


def test_payables_roll_forward_through_a_credit_note(october):
    payables = october.payables
    assert payables.opening_total == D("7841.19") and payables.opening_corrections == D("500.00")
    assert payables.unexplained == D("0.00")
    assert sorted(item.number for item in payables.closing) == ["CDL-06150", "DS-08736", "HV-2231", "TN-06270"]
    credit = next(r for r in payables.records if r.number == "FLS-CN-0012")
    assert credit.total == D("-122.04") and credit.kind == "credit_note"
    paid = next(r for r in payables.records if r.number == "FLS-03580")
    assert paid.outstanding == D("0.00") and "FLS-CN-0012" in paid.payments[0].with_others
    linen = next(row for row in october.report.category_rows if row.code == "6340")
    assert linen.invoiced == D("108.00")                # two invoices of 108.00 less the credit of 108.00
    overdue = _finding(october, "invoice_overdue", "DS-08736")
    assert overdue.amount == D("367.76")


def test_contract_vendors_in_the_second_month(october):
    rows = {row.vendor: row for row in october.report.contract_rows}
    pawprint = rows["PawPrint Practice Software Ltd."]
    assert (pawprint.contract_amount, pawprint.invoiced, pawprint.variance) == (D("1620.00"), D("1790.00"), D("170.00"))
    assert pawprint.running_variance == D("0.00")
    caught_up = _finding(october, "contract_caught_up", "PawPrint")
    assert caught_up.severity == "info"                 # the catch-up nets September's shortfall to nil

    medwaste = _finding(october, "above_contract", "MedWaste")
    assert medwaste.status == "Open" and medwaste.first_seen == "2026-09" and "rep said prices went up" in medwaste.note
    assert rows["MedWaste Solutions Canada"].running_variance == D("50.00")

    cleanslate = _finding(october, "above_contract", "CleanSlate")
    assert cleanslate.status == "New" and cleanslate.amount == D("85.00")
    assert "Consumables" in cleanslate.detail and "consumables" in cleanslate.detail.lower().split("the contract says")[-1]


def test_other_findings_planted_in_october(october):
    _finding(october, "late_fee", "Lakeshore Hydro")
    _finding(october, "new_vendor", "Northside HVAC")
    assert not [f for f in october.findings if f.rule in {"remittance_differs", "remittance_missing"}]
    assert october.payroll_deductions == D("24000.00")


def test_the_photographed_invoice_is_in_the_log(october):
    lab = next(r for r in october.payables.records if r.number == "CDL-06150")
    assert lab.total == D("2260.00") and lab.gl_accounts == ["5020 Lab fees"]


def test_report_ties_to_the_ledger(october):
    assert not [f for f in october.findings if f.rule == "bridge_does_not_tie"]
    adjustments = [line for line in october.report.bridge if line.kind == "adjust"]
    assert any("CDL" in line.label or "Clearwater" in line.label for line in adjustments)     # September's correction, not October spend


def test_the_cover_note_is_shown_and_changes_nothing(october):
    assert len(october.cover_notes) == 1 and "PawPrint billed the new rate" in october.cover_notes[0][1]


def test_october_outputs(october, tmp_path_factory):
    written = write_outputs(october, tmp_path_factory.mktemp("october-out"))
    assert "errors" not in written
    import openpyxl
    import pypdfium2

    document = pypdfium2.PdfDocument(str(written["report"]))
    try:
        assert len(document) == 1
    finally:
        document.close()
    book = openpyxl.load_workbook(str(written["workbook"]))
    # Last month-end's list (with what was paid since) and this month-end's. Older lists stay in older workbooks.
    payables_tabs = [name for name in book.sheetnames if name.startswith("Open payables")]
    assert payables_tabs == ["Open payables Sep 30", "Open payables Oct 31"]
    assert book["Vendor spend report"]["A1"].value.endswith("October 2026")


def test_october_is_not_stale_and_knows_what_it_was_built_on(rehearsal):
    from monthend.engine import memory_of

    memory = memory_of(rehearsal.settings, rehearsal.october)
    assert memory.months() == ["2026-09", "2026-10"]
    assert memory.stale_months() == []
    assert memory.snapshot("2026-10").based_on_hash == memory.snapshot("2026-09").fingerprint()


def test_running_october_twice_gives_the_same_answer(rehearsal, figures):
    """A re-run must not build on its own outputs: same exceptions, same figures, nothing new."""
    settings = rehearsal.settings
    written = write_outputs(rehearsal.october, settings.workspace / "october-outputs")
    remember_outputs(settings, rehearsal.october, written["workbook"])
    folder, _ = figures
    again = run_month(folder, settings)
    assert again.snapshot_hash == rehearsal.october.snapshot_hash
    assert sorted(f.identity for f in again.findings) == sorted(f.identity for f in rehearsal.october.findings)
    assert not [f for f in again.findings if f.rule.startswith("open_payables_list")]


def test_a_clinic_worded_differently_still_finds_its_memory(rehearsal):
    """The review, exclusion and template calls all follow the memory the month was built on."""
    from monthend.engine import memory_of

    assert rehearsal.october.clinic_key == rehearsal.september.clinic_key == "lakeshore-clinic"
    assert memory_of(rehearsal.settings, rehearsal.october).base == "lakeshore-clinic"


def test_suggested_entries_use_the_clinics_own_accounts_once_it_has_them(rehearsal):
    """September's ledger had no account for bank charges; October's does, because Dana booked September's."""
    def suggested(result, words):
        finding = next(f for f in result.findings if f.rule == "bank_only" and words in f.title)
        return [name for name, _, _ in finding.entry.lines]

    assert "Bank charges" in suggested(rehearsal.september, "MONTHLY ACCOUNT FEE")
    assert "6710 Bank charges" in suggested(rehearsal.october, "MONTHLY ACCOUNT FEE")
    assert "6720 Merchant fees" in suggested(rehearsal.october, "MERCHANT SERVICES FEES")
    assert "4900 Interest income" in suggested(rehearsal.october, "INTEREST CREDIT")


def test_a_monthly_fee_is_not_called_a_duplicate_of_last_months(october):
    fee = _finding(october, "bank_only", "MONTHLY ACCOUNT FEE")
    assert "duplicate" not in fee.detail
    twice = _finding(october, "bank_only", "PAWS & PRINT")
    assert "Oct 13" in twice.detail and "paid twice" in twice.suggestion


def test_a_first_month_with_last_months_items_points_at_what_explains_the_opening_difference(figures, workspace, tmp_path):
    """A new clinic's first month is rarely clean: last month's bank charges get booked in it."""
    import dataclasses
    import shutil

    from monthend.settings import get_settings

    shutil.copytree(workspace / "readings", tmp_path / "readings")
    settings = dataclasses.replace(get_settings(workspace=tmp_path, use_ai=False), model="claude-opus-5-5")
    folder, _ = figures
    alone = run_month(folder, settings, remember=False)          # October with no September behind it
    operating = _account(alone, "operating")
    assert not operating.reconciled                              # it cannot know what was open at September 30
    finding = _finding(alone, "opening_balance_differs")
    assert finding.amount == D("-1918.33")
    assert "JE-4218" in finding.detail and "last month's open items" in finding.detail
    # The run still completes: invoices are logged and the report is built.
    assert len(alone.payables.records) == 18 and alone.report.category_rows


def test_a_month_with_nothing_behind_it_says_so_and_the_next_one_does_not(rehearsal):
    """Dana's own copy starts with no memory. A month run there must say it is building on nothing."""
    first = [f for f in rehearsal.september.findings if f.rule == "no_earlier_month"]
    assert len(first) == 1 and first[0].severity == "info"
    assert "run that month on this computer first" in first[0].detail
    assert not [f for f in rehearsal.october.findings if f.rule == "no_earlier_month"]


def test_a_month_uploaded_as_a_zip_or_as_loose_files_gives_the_same_answer(rehearsal, figures, tmp_path):
    """How the month arrives must not matter: a folder on disk, a zip, or files dropped in the browser."""
    import io
    import shutil
    import zipfile

    from monthend import service

    folder, _ = figures
    files = sorted(path for path in folder.rglob("*") if path.is_file())

    def fresh_copy(name):
        copy = tmp_path / name
        shutil.copytree(rehearsal.settings.workspace, copy)
        return dataclasses_replace(rehearsal.settings, workspace=copy)

    # 1. One zip, as the browser would hand it over.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in files:
            archive.write(path, f"October close/{path.relative_to(folder).as_posix()}")
    settings = fresh_copy("zip")
    run_id, source = service.stash_uploads(settings, [("October close.zip", buffer.getvalue())])
    assert source.suffix == ".zip"
    zipped, written = service.run_now(settings, source, run_id=run_id)
    assert zipped.snapshot_hash == rehearsal.october.snapshot_hash and "workbook" in written

    # 2. Loose files with Windows-style folder names, two of them sharing a file name.
    settings = fresh_copy("loose")
    uploads = [(str(path.relative_to(folder)).replace("/", "\\"), path.read_bytes()) for path in files]
    statement = next(path for path in files if "Operating" in path.name)
    uploads.append(("copy\\" + statement.name, statement.read_bytes()))    # the same statement twice, in another folder
    invoice = next(path for path in files if "HV-2231" in path.name)
    uploads.append(("copy\\" + invoice.name, invoice.read_bytes()))        # and the same invoice twice
    uploads.append(("..\\..\\outside.txt", b"a name that tries to leave the folder"))
    run_id, source = service.stash_uploads(settings, uploads)
    assert source.is_dir() and (source / "bills").is_dir()
    assert not (source.parent.parent / "outside.txt").exists() and (source / "outside.txt").exists()
    loose = service.run_now(settings, source, run_id=run_id)[0]
    assert all(account.reconciled for account in loose.accounts)
    assert loose.report.report_spend == rehearsal.october.report.report_spend
    assert [f.identity for f in loose.report.exceptions] == [f.identity for f in rehearsal.october.report.exceptions]
    assert len(loose.payables.records) == len(rehearsal.october.payables.records)     # the repeated invoice is counted once
    assert len(loose.accounts) == 2                                                   # and the repeated statement reconciled once
    twice = _finding(loose, "statement_supplied_twice")
    assert twice.severity == "info" and "They read the same" in twice.detail


def test_of_two_copies_of_a_statement_the_complete_one_is_used(rehearsal, figures):
    """Dana is asked for the full statement. If she adds it beside the one with a page missing, the full one wins."""
    from monthend.engine import _completeness, _one_statement_per_account
    from monthend.models import BalanceGap
    from monthend.results import MonthResult

    whole = next(s for s in _statements_of(figures) if "Operating" in s.file)
    partial = whole.model_copy(deep=True)
    partial.file = "bank/first_download.pdf"
    partial.lines = partial.lines[:20] + partial.lines[30:]
    partial.pages_seen = [1]
    partial.gaps = [BalanceGap(before_seq=20, after_seq=31, net=D("1234.56"), missing_pages=[2])]
    assert not whole.gaps and _completeness(whole) > _completeness(partial)
    for order in ([partial, whole], [whole, partial]):
        result = MonthResult(run_at=rehearsal.october.run_at, source="")
        kept = _one_statement_per_account(order, result)
        assert kept == [whole]
        note = result.findings[0]
        assert note.rule == "statement_supplied_twice" and "first_download.pdf" in note.detail and "more complete" in note.detail


def _statements_of(figures):
    from monthend.intake import read_words
    from monthend.cache import ReadingCache, file_hash
    from monthend.readers.statement import read_statement

    folder, _ = figures
    found = []
    for path in sorted((folder / "bank").glob("*.pdf")):
        read_by, pages, _ = read_words(path, file_hash(path), ReadingCache(folder / ".cache"))
        found.append(read_statement(pages, f"bank/{path.name}", read_by, default_year=2026))
    return found


def dataclasses_replace(settings, **changes):
    import dataclasses

    return dataclasses.replace(settings, **changes)
