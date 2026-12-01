"""The second month: a made-up October run against September's memory.

September's files cannot test what only a second month brings: last month's open items
being settled, opening balances rolling, late paperwork, catch-up billing, and a month
that arrives without its contracts or workbook. `make_october.py` builds a month with
those situations planted in it. This is the rehearsal for the live run.

The month was then made much harder from a controller's point of view: what Dana (or the
interviewer) might put in a real October, whatever the tool handles today. The tests below
the first section say what a controller would expect from each of those planted situations.
A failing test there is a question for the tool, not a fault in the test.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from monthend.engine import remember_outputs, run_month  # noqa: E402
from monthend.outputs import write_outputs  # noqa: E402

D = Decimal

# Every invoice and credit note October's log should hold, each once (Dr. Patel's expense claim is one more record).
EXPECTED_LOG = {
    # the first rehearsal's eighteen
    "BEL-03651", "CS-05318", "LPH-07102", "MW-05083", "PP-03120", "HIB-07720", "AAH-05002", "PPM-08650", "FLS-03580",
    "NPW-07650", "FLS-CN-0012", "QS-09010", "CDL-06150", "AAH-05011", "LH-02540", "HV-2231", "FLS-03588", "TN-06270",
    # the harder month's
    "AAH-05009", "AAH-05015", "AAH-05019", "AAH-05023", "AAH-CM-0412", "NPW-07658", "QS-09022", "QS-09031", "CDL-06162",
    "FLS-03574", "PPM-08667", "DS-08771", "BEL-03664", "LPH-07119", "FVL-2210", "INV-77812", "VX-40118", "VC-2026-1187",
    "PAL-118", "LGD-5521", "MC-2026-10", "PAPC-7781", "MG-03254",
}
# Unpaid at October 31. NPW-07658 (paid, but to the "new" account), CDL-06162 (26.67 discount not booked) and
# NPW-07662 (only on Northline's statement) are judgement calls, so they may be on the list or not.
EXPECTED_CLOSING = {
    "DS-08736", "CDL-06150", "HV-2231", "TN-06270", "AAH-05015", "AAH-05019", "AAH-05023", "AAH-CM-0412",
    "FVL-2210", "PPM-08667", "DS-08771", "BEL-03664", "LPH-07119",
}
EITHER_WAY = {"NPW-07658", "CDL-06162", "NPW-07662"}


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


def _text(finding) -> str:
    files = " ".join(source.file or "" for source in finding.sources)
    return " ".join([finding.title, finding.detail, finding.suggestion, files]).lower()


def _says(result, *words, any_of=(), rule=None, file=None, severity=None):
    """Findings that mention every one of ``words`` and at least one of ``any_of``, case ignored."""
    found = []
    for f in result.findings:
        text = _text(f)
        if rule and f.rule != rule or severity and f.severity != severity:
            continue
        if file and file.lower() not in text:
            continue
        if all(w.lower() in text for w in words) and (not any_of or any(w.lower() in text for w in any_of)):
            found.append(f)
    return found


def _raised(result, *words, **kwargs):
    found = _says(result, *words, **kwargs)
    assert found, f"nothing raised mentioning {words} {kwargs}; raised: {[f.title for f in result.findings]}"
    return found[0]


def _record(result, number):
    found = [r for r in result.payables.records if r.number == number]
    assert found, f"{number} is not in the invoice log"
    return found[0]


def _rows(account, description):
    return [row for row in account.rows if row.description == description]


def _category(result, code):
    return next((row for row in result.report.category_rows if row.code == code), None)


def _bank_only(result, description):
    return next(f for f in result.findings if f.rule == "bank_only" and description in f.title)


# =========================================================================== the first rehearsal


def test_october_is_built_on_september(october):
    assert october.month == "2026-10" and october.previous_month == "2026-09"
    assert october.clinic == "Lakeshore Clinic"


def test_files_are_classified_whatever_they_are_called(october):
    kinds = {row.name: row.kind for row in october.inventory}
    assert [name for name, kind in kinds.items() if kind == "ledger"] == ["GL_Oct2026.xlsx"]
    assert kinds["bank/Kestrel_Operating_Oct2026.pdf"] == kinds["bank/Kestrel_Payroll_Oct2026.pdf"] == "statement"
    assert kinds["Email_from_Dana_Nov2.pdf"] == "cover_note"
    for name in ("bills/IMG_5120.jpg", "bills/IMG_5203.jpg", "bills/scan0027.pdf", "bills/scan0031.pdf",
                 "bills/Facture_FVL-2210.pdf", "bills/Midwest_INV-77812.pdf", "bills/Locum_Chen_October.pdf",
                 "bills/Invoice_AAH-05015.pdf", "bills/FreshLinen_credit_note.pdf", "bills/Atlas_credit_AAH-CM-0412.pdf"):
        assert kinds.get(name) == "invoice", f"{name} read as {kinds.get(name)!r}"


def test_no_contracts_and_no_workbook_came_with_the_month(october):
    # Both come from the clinic's memory: the five contracts, and the layout Dana's report uses.
    assert len(october.contracts) == 5
    # MedWaste comes with this month's unsigned amendment added to it; the contract itself is still the remembered one.
    assert all("carried from an earlier month" in c.reading_note.lower() for c in october.contracts)
    assert [row.vendor for row in october.report.contract_rows][0] == "PawPrint Practice Software Ltd."
    assert [row.code for row in october.report.category_rows][:3] == ["5010", "5020", "5030"]


def test_opening_balances_roll_and_both_accounts_reconcile(october, figures):
    _, expected = figures
    operating, payroll = _account(october, "operating"), _account(october, "payroll")
    assert not [f for f in october.findings if f.rule == "opening_balance_differs"]
    assert operating.bank_closing == expected["operating_bank_closing"] == D("83583.13")
    assert operating.ledger_closing == expected["operating_ledger_closing"] == D("89358.78")
    assert operating.reconciled and payroll.reconciled
    assert payroll.bank_closing == D("24541.25")
    assert payroll.ledger_closing == D("23505.25")


def test_septembers_bank_items_booked_as_one_net_entry_are_settled(october):
    operating = _account(october, "operating")
    net = [m for m in operating.matches if m.kind == "carry_in"]
    assert len(net) == 1 and len(net[0].bank_ids) == 3 and len(net[0].ledger_ids) == 1
    assert not [line for line in operating.open_bank if line.carried_from]
    cleared = {memo.rule for memo in october.resolved}
    assert "bank_only" in cleared


def test_new_ledger_accounts_do_not_stop_the_run_or_enter_vendor_spend(october):
    assert not [f for f in october.findings if f.rule == "ledger_accounts"]
    outside = {line.label.split(":")[0] for line in october.report.bridge if line.kind == "info"}
    assert "6710 Bank charges" in outside and "6720 Merchant fees" in outside
    assert not [row for row in october.report.category_rows if row.code in {"6710", "6720", "4900", "2100", "2300"}]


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
    """Friday's payment and card deposit reach the bank on Monday Nov 2; cheque 1046, written on the 28th, is not cashed yet."""
    operating = _account(october, "operating")
    assert {D("-904.00"), D("7600.00"), D("-2850.00")} <= {line.amount for line in operating.open_ledger}
    in_transit = [f for f in october.findings if f.rule == "in_transit"]
    assert sorted(abs(f.amount) for f in in_transit) == [D("904.00"), D("2850.00"), D("7600.00")]


def test_late_paperwork_and_corrections_clear_septembers_open_items(october):
    arrived = _finding(october, "awaited_invoice_arrived", "QF Plumbing")
    assert arrived.severity == "info"
    booked = _finding(october, "correction_booked")
    assert booked.severity == "info"
    assert not [c for c in october.payables.corrections if "CDL" in c.description]   # September's is settled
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
    # Every difference between the ledger's payables and the documents is put down to a named item.
    assert payables.unexplained == D("0.00")
    credit = next(r for r in payables.records if r.number == "FLS-CN-0012")
    assert credit.total == D("-122.04") and credit.kind == "credit_note"
    paid = next(r for r in payables.records if r.number == "FLS-03580")
    assert paid.outstanding == D("0.00") and "FLS-CN-0012" in paid.payments[0].with_others
    linen = _category(october, "6340")
    assert linen.invoiced == D("216.00")                # FLS-03574 booked in October, two more of 108.00, less the credit of 108.00
    overdue = _finding(october, "invoice_overdue", "DS-08736")
    assert overdue.amount == D("367.76")


def test_the_closing_payables_list(october):
    closing = {item.number: item.total for item in october.payables.closing}
    assert set(closing) - EITHER_WAY == EXPECTED_CLOSING
    assert closing["AAH-CM-0412"] == D("-202.27")       # a credit not yet used is still on the list
    assert closing["AAH-05015"] == D("2706.52") and closing["AAH-05023"] == D("578.56")


def test_contract_vendors_in_the_second_month(october):
    rows = {row.vendor: row for row in october.report.contract_rows}
    pawprint = rows["PawPrint Practice Software Ltd."]
    assert (pawprint.contract_amount, pawprint.invoiced, pawprint.variance) == (D("1620.00"), D("1790.00"), D("170.00"))
    assert pawprint.running_variance == D("0.00")
    caught_up = _finding(october, "contract_caught_up", "PawPrint")
    assert caught_up.severity == "info"                 # the catch-up nets September's shortfall to nil

    medwaste = _finding(october, "above_contract", "MedWaste")
    assert medwaste.status == "Waiting" and medwaste.first_seen == "2026-09" and "rep said prices went up" in medwaste.note
    assert rows["MedWaste Solutions Canada"].running_variance == D("50.00")

    cleanslate = _finding(october, "above_contract", "CleanSlate")
    assert cleanslate.status == "To look at" and cleanslate.amount == D("85.00")
    assert "Consumables" in cleanslate.detail and "consumables" in cleanslate.detail.lower().split("the contract says")[-1]


def test_other_findings_planted_in_october(october):
    _finding(october, "late_fee", "Lakeshore Hydro")
    _finding(october, "new_vendor", "Northside HVAC")
    assert not [f for f in october.findings if f.rule in {"remittance_differs", "remittance_missing"}]
    assert october.payroll_deductions == D("25480.00")   # two regular runs and the bonus run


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

    report = openpyxl.load_workbook(str(written["report"])).active
    assert report["A1"].value.endswith("October 2026")
    # PawPrint's notice is due Nov 1, the day after month-end, and its letter names the renewal price. CleanSlate's
    # notice (Jan 29) is 90 days off: Dana's list mentions it, Marcus's report does not yet.
    renewals = [row for row in report.iter_rows(values_only=True) if row[0] == "PawPrint Practice Software Ltd."][0]
    assert renewals[1].date() == dt.date(2026, 11, 1)
    assert renewals[4].endswith("Their letter puts it up to 1,780.00 a month from Jan 1, 2027.")
    assert not any(row[0] == "CleanSlate Janitorial Services" and isinstance(row[1], dt.datetime)
                   for row in report.iter_rows(values_only=True))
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
    folder, expected = figures
    alone = run_month(folder, settings, remember=False)          # October with no September behind it
    operating = _account(alone, "operating")
    assert not operating.reconciled                              # it cannot know what was open at September 30
    finding = _finding(alone, "opening_balance_differs")
    assert finding.amount == D("-1918.33")
    entry = expected["entries"]["September bank charges and interest per reconciliation"]
    assert entry == "JE-4220" and entry in finding.detail and "last month's open items" in finding.detail
    # The run still completes: invoices are logged and the report is built.
    assert len(alone.payables.records) == len(EXPECTED_LOG) + 1 and alone.report.category_rows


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
    statement = next(path for path in files if path.name == "Kestrel_Operating_Oct2026.pdf")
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

    whole = next(s for s in _statements_of(figures) if s.file == "bank/Kestrel_Operating_Oct2026.pdf")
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


# =========================================================================== the harder month: what came in


def test_every_october_invoice_is_logged_once(october):
    """Two copies of the same file, a September bill sent again, and an empty download must not change the log."""
    records = october.payables.records
    numbers = Counter(r.number for r in records if r.number and "patel" not in r.vendor.lower())
    assert set(numbers) == EXPECTED_LOG, (
        f"missing {sorted(EXPECTED_LOG - set(numbers))}, unexpected {sorted(set(numbers) - EXPECTED_LOG)}")
    assert [n for n, count in numbers.items() if count > 1] == []
    assert len([r for r in records if "patel" in r.vendor.lower()]) == 1


def test_office_leftovers_are_ignored_without_a_word(october):
    """Thumbs.db, Excel's lock file and a Mac zip's ._ files are not documents and need nobody's attention."""
    leftovers = ("thumbs.db", "~$gl_oct2026.xlsx", ".ds_store", "__macosx", "._invoice_aah-05002", "._img_5120")
    for row in october.inventory:
        if any(word in row.name.lower() for word in leftovers):
            assert row.kind not in {"ledger", "statement", "invoice", "contract", "workbook"}, row
    for word in leftovers:
        assert not _says(october, word), f"a finding mentions {word}"
    assert len([row for row in october.inventory if row.kind == "ledger"]) == 1


def test_an_empty_invoice_file_is_reported_and_the_invoice_comes_from_the_ledger(october):
    _raised(october, file="Invoice_AAH-05023.pdf")
    record = _record(october, "AAH-05023")
    assert record.amounts_from == "ledger" and record.total == D("578.56")


def test_two_invoices_in_one_scan_are_both_logged(october):
    first, second = _record(october, "QS-09022"), _record(october, "QS-09031")
    assert (first.total, second.total) == (D("51.70"), D("86.16"))
    assert first.doc_file.endswith("scan0027.pdf") and second.doc_file.startswith("bills/scan0027.pdf")   # its page 2


def test_a_two_page_invoice_is_read_to_its_total(october):
    record = _record(october, "AAH-05015")
    assert (record.subtotal, record.hst, record.total) == (D("2395.15"), D("311.37"), D("2706.52"))


def test_a_bill_scanned_on_its_side_is_read(october):
    record = _record(october, "MG-03254")
    assert record.total == D("282.25") and record.doc_file.endswith("scan0031.pdf")


def test_a_small_contractors_photographed_invoice_is_read_and_its_missing_tax_number_raised(october):
    assert _record(october, "PAL-118").total == D("385.00")
    _raised(october, "PAL-118", any_of=("registration", "tax number", "hst number"))


def test_an_invoice_in_french_is_read_and_its_quebec_tax_questioned(october):
    """An Ontario clinic should be charged 13% HST. QST is not recoverable here, so only the 21.00 GST comes back."""
    record = _record(october, "FVL-2210")
    assert record.subtotal == D("420.00") and record.total == D("482.90")
    assert record.hst == D("21.00") and record.spend == D("461.90")
    _raised(october, "FVL-2210", any_of=("qst", "tvq", "quebec", "québec"))


def test_a_us_dollar_invoice_paid_by_wire_counts_in_canadian_dollars(october):
    record = _record(october, "INV-77812")
    assert record.spend == D("948.38")                  # what left the bank, at 1.3845
    _raised(october, "INV-77812", any_of=("usd", "us dollar", "foreign"))
    operating = _account(october, "operating")
    assert _rows(operating, "WIRE PAYMENT MIDWEST VETSURGICAL")[0].status == "Matched"
    # Its total line, "Total due (USD) US$685.00", is read as printed: not worked out, and not taken for a note.
    bill = next(doc for doc in october.documents if doc.number == "INV-77812")
    assert bill.currency == "USD" and bill.total == D("685.00")
    assert not [field for field in bill.computed if field.startswith("total")]
    assert not [f for f in october.findings if f.rule == "handwritten_note" and "INV-77812" in f.title]


def test_papers_that_are_not_invoices_are_not_spend(october):
    """A quote, a packing slip, a statement of account, a reminder and two letters arrive with the bills."""
    numbers = {r.number for r in october.payables.records}
    assert "Q-2240" not in numbers and "SO-118842" not in numbers
    assert [r.number for r in october.payables.records if r.vendor == "Northside HVAC Services"] == ["HV-2231"]
    assert sorted(r.number for r in october.payables.records if r.vendor == "Northline Pharma Wholesale") == ["NPW-07650", "NPW-07658"]
    assert [r.number for r in october.payables.records if r.vendor == "Desk & Supply Co."] == ["DS-08771"]
    for paper in ("Northside_HVAC_quote_Q-2240.pdf", "Atlas_packing_slip_AAH-05011.pdf", "Northline_statement_2026-10-31.pdf",
                  "DeskSupply_reminder.pdf", "Northline_banking_update.pdf", "PawPrint_renewal_notice_2027.pdf"):
        assert not _says(october, rule="invoice_not_in_ledger", file=paper), f"{paper} was taken for an unbooked invoice"


def test_a_bill_sent_again_from_september_is_not_counted_again(october):
    assert [r.number for r in october.payables.records if r.vendor == "TelNorth Communications"] == ["TN-06270"]
    assert not _says(october, "TN-06238", rule="invoice_not_in_ledger")


def test_next_months_rent_invoice_is_set_aside(october):
    reasons = {record.number: record.set_aside for record in october.payables.set_aside}
    assert "LPH-07131" in reasons and any(word in reasons["LPH-07131"].lower() for word in ("after this month", "november"))


def test_another_clinics_bank_statement_is_not_reconciled_here(october):
    assert sorted(a.bank_account for a in october.accounts) == ["100-4471-882", "100-4471-890"]
    _raised(october, "100-4471-917")


def test_the_first_day_of_november_does_not_change_october(october, figures):
    _, expected = figures
    operating = _account(october, "operating")
    assert operating.bank_closing == expected["operating_bank_closing"]
    assert not [row for row in operating.rows if row.date.month == 11]


def test_items_in_transit_are_seen_to_clear_in_november(october):
    """Dana added November 2 from the bank's website: the Atlas payment and Friday's card deposit both went through."""
    for amount in ("904.00", "7,600.00"):
        _raised(october, amount, rule="in_transit", any_of=("nov 2", "november 2", "2026-11-02"))


# =========================================================================== the harder month: the operating account


def test_operating_open_items_are_the_ones_a_controller_would_list(october):
    operating = _account(october, "operating")
    on_bank_only = Counter(line.amount for line in operating.open_bank)
    expected = Counter(D(x) for x in ("-1750.00", "-1356.00", "-42.50", "15.20", "-30.00", "-425.00", "-45.00",
                                      "1140.00", "2500.00", "-1284.60"))
    assert on_bank_only - Counter({D("-1625.60"): 1, D("-1536.00"): 1}) == expected
    in_ledger_only = Counter(line.amount for line in operating.open_ledger)
    expected = Counter(D(x) for x in ("-904.00", "7600.00", "-2850.00", "318.75"))
    assert in_ledger_only - Counter({D("-1265.60"): 1, D("-1563.00"): 1}) == expected


def test_cheques_clear_by_number_without_a_payee(october):
    row = _rows(_account(october, "operating"), "CHEQUE 1044")[0]
    assert row.status == "Matched" and row.ledger_amount == D("385.00")


def test_a_cheque_the_bank_cleared_for_the_wrong_amount_is_the_banks_error(october):
    """Cheque 1045 was written, and invoiced, for 1,265.60. The bank took 1,625.60. The ledger is right."""
    finding = _raised(october, "1045", "1,625.60", "1,265.60")
    assert "360.00" in _text(finding)
    assert finding.entry is None                         # nothing for Dana to book: the bank corrects its own error


def test_a_transposed_ledger_payment_is_caught(october):
    """The bank paid Atlas 1,536.00, the invoice amount; the ledger says 1,563.00."""
    finding = _raised(october, "1,563.00", "1,536.00")
    assert "27.00" in _text(finding)


def test_a_counter_deposit_missing_from_the_bank_is_not_called_in_transit(october):
    """Branch deposits post the same day. One made on the 27th that never arrived is missing, not in transit."""
    finding = _raised(october, "318.75", severity="action")
    assert finding.rule != "in_transit"


def test_a_counter_deposit_split_at_the_bank_is_matched_as_one(october):
    operating = _account(october, "operating")
    branch = next(row for row in _rows(operating, "BRANCH DEPOSIT") if row.deposit == D("312.35"))
    atm = _rows(operating, "ATM DEPOSIT")[0]
    assert branch.status == atm.status == "Matched" and branch.ledger_entries == atm.ledger_entries


def test_the_thanksgiving_settlement_is_matched_to_both_batches(october):
    row = next(row for row in _rows(_account(october, "operating"), "MERCHANT SETTLEMENT KMS") if row.deposit == D("21437.15"))
    assert row.status == "Matched" and len(row.ledger_entries) == 2


def test_a_bounced_client_cheque_goes_back_to_receivables(october):
    returned = _bank_only(october, "RETURNED ITEM NSF")
    receivable = [line for line in returned.entry.lines if "receivable" in line[0].lower() or "1200" in line[0]]
    assert receivable and receivable[0][1] == D("425.00")             # the client owes it again; it is not a cost
    fee = _bank_only(october, "NSF ITEM CHARGE")
    assert any("bank charges" in line[0].lower() for line in fee.entry.lines)


def test_an_unbooked_insurer_deposit_goes_to_receivables(october):
    pawsure = next(f for f in october.findings if f.rule == "bank_only" and "PAWSURE" in f.title and f.amount == D("1140.00"))
    assert any(("receivable" in line[0].lower() or "1200" in line[0]) and line[2] == D("1140.00") for line in pawsure.entry.lines)


def test_an_unexplained_deposit_is_not_guessed(october):
    unknown = next(f for f in october.findings if f.rule == "bank_only" and f.amount == D("2500.00"))
    if unknown.entry:
        credits = [line[0].lower() for line in unknown.entry.lines if line[2]]
        assert all("suspense" in name or "unidentified" in name for name in credits), credits


def test_a_payment_booked_against_the_wrong_bank_account_is_paired(october):
    """WSIB was paid from the operating account but booked against the payroll account: one reclass fixes both."""
    _raised(october, "1,284.60", "882", "890")


def test_the_hst_remittance_is_not_mistaken_for_payroll(october):
    operating = _account(october, "operating")
    assert _rows(operating, "RECEIVER GENERAL GST/HST PMT")[0].status == "Matched"
    assert not [f for f in october.findings if f.rule in {"remittance_differs", "remittance_missing"}]


def test_head_office_funding_and_sweep_are_matched(october):
    operating = _account(october, "operating")
    assert _rows(operating, "TRANSFER FROM 100-4471-801 HARBOURLINE GRP")[0].status == "Matched"
    assert _rows(operating, "TRANSFER TO 100-4471-801 HARBOURLINE GRP")[0].status == "Matched"


def test_an_interac_e_transfer_is_matched(october):
    assert _rows(_account(october, "operating"), "INTERAC E-TRANSFER RECEIVED SINGH M")[0].status == "Matched"


# =========================================================================== the harder month: the payroll account


def test_the_payroll_accounts_own_open_items(october):
    payroll = _account(october, "payroll")
    assert [line.amount for line in payroll.open_bank] == [D("-248.60")]          # the provider's fee, not booked
    assert [line.amount for line in payroll.open_ledger] == [D("-1284.60")]       # WSIB, paid from the other account


def test_a_returned_direct_deposit_and_its_resend_net_to_nothing(october):
    payroll = _account(october, "payroll")
    assert _rows(payroll, "PAYROLL DEPOSIT RETURNED")[0].status == "Matched"
    assert _rows(payroll, "EFT PAYMENT NGUYEN J")[0].status == "Matched"
    assert not _says(october, "1,184.62", severity="action")


def test_an_off_cycle_bonus_run_is_matched(october):
    payroll = _account(october, "payroll")
    bonus = next(row for row in _rows(payroll, "PAYROLL DIRECT DEPOSIT") if row.withdrawal == D("2780.00"))
    assert bonus.status == "Matched"
    assert _rows(_account(october, "operating"), "TRANSFER TO 100-4471-890")[-1].status == "Matched"


# =========================================================================== the harder month: payables


def test_an_invoice_entered_twice_and_reversed_is_counted_once(october):
    assert not _says(october, "CS-05318", any_of=("twice", "two entries"), severity="action")
    rows = {row.vendor: row for row in october.report.contract_rows}
    assert rows["CleanSlate Janitorial Services"].invoiced == D("1005.00")


def test_an_invoice_entered_twice_and_left_is_raised(october):
    _raised(october, "QS-09010", any_of=("twice", "two entries", "again"), severity="action")
    assert _category(october, "6350").invoiced == D("183.00")                    # counted once: 61.00 + 45.75 + 76.25


def test_an_early_payment_discount_taken_but_not_booked(october):
    _raised(october, "CDL-06162", any_of=("26.67", "discount"))


def test_an_invoice_paid_by_head_office_is_not_unpaid(october):
    assert _record(october, "VC-2026-1187").outstanding == D("0.00")
    assert "VC-2026-1187" not in {item.number for item in october.payables.closing}


def test_an_invoice_on_file_but_not_in_the_ledger(october):
    _raised(october, "AAH-05019", any_of=("ledger",), severity="action")


def test_an_invoice_in_the_ledger_with_no_document(october):
    _raised(october, "PAPC-7781", severity="action")


def test_a_september_invoice_first_booked_in_october_counts_in_october(october):
    record = _record(october, "FLS-03574")
    assert record.counts_this_month and not record.set_aside


def test_weekly_linen_invoices_of_the_same_amount_are_not_duplicates(october):
    for number in ("FLS-03574", "FLS-03580", "FLS-03588"):
        assert not _says(october, number, rule="likely_duplicate"), number


def test_an_invoice_billed_to_the_old_clinic_name_counts_and_is_noted(october):
    assert _record(october, "DS-08771").counts_this_month
    _raised(october, "DS-08771", any_of=("lakeshore animal hospital", "bill-to", "billed to"))


def test_hst_charged_at_the_wrong_rate_is_raised(october):
    _raised(october, "PPM-08667", any_of=("63.00", "58.50", "4.50", "14%"))


def test_a_pharmacy_invoice_booked_to_medical_supplies_is_raised(october):
    _raised(october, "NPW-07658", any_of=("5030", "pharmaceuticals"))


def test_a_capital_purchase_booked_to_supplies_is_raised(october):
    _raised(october, "VX-40118", any_of=("capital", "asset", "equipment"))


def test_a_year_billed_in_advance_is_raised(october):
    _raised(october, "VC-2026-1187", any_of=("12 months", "prepaid", "in advance", "2027"))


def test_an_expense_claim_counts_once_and_its_lost_receipt_is_raised(october):
    claim = [r for r in october.payables.records if "patel" in r.vendor.lower()]
    assert len(claim) == 1 and claim[0].spend == D("221.31")
    assert not [r for r in october.payables.records if r.vendor.startswith(("PaperPoint", "Harbour Wholesale"))]
    _raised(october, "receipt", any_of=("parking", "24.00"))


def test_a_month_end_accrual_is_not_an_invoice(october):
    assert [r.number for r in october.payables.records if r.vendor == "Lakeshore Hydro"] == ["LH-02540"]
    assert _category(october, "6210").invoiced == D("1772.28")                   # hydro 1,522.50 and gas 249.78; not the 1,500.00 accrual


def test_a_locum_vets_invoice_without_hst(october):
    record = _record(october, "MC-2026-10")
    assert record.total == record.spend == D("2850.00")
    assert _category(october, "5120").invoiced == D("2850.00")


def test_report_categories_a_controller_can_check_by_hand(october):
    assert _category(october, "5020").invoiced == D("3180.00")                   # CDL-06150 and CDL-06162, before the discount
    assert _category(october, "6220").invoiced == D("289.00")                    # September's bill sent again is not counted
    assert _category(october, "6500").invoiced == D("1650.00")                   # PPM-08650 and PPM-08667, before tax
    assert _category(october, "6600").invoiced == D("2386.80")                   # retail sales tax is a cost


# =========================================================================== the harder month: a vendor's banking details


def test_a_change_of_vendor_banking_details_is_raised(october):
    """A letter asking for payments to a new account is the classic payment fraud. Call the vendor on a known number."""
    _raised(october, "Northline", file="Northline_banking_update.pdf")


def test_a_payment_the_vendor_says_it_never_received_is_raised(october):
    """The ledger says NPW-07658 was paid on the 27th. Northline's own statement still shows it owing."""
    _raised(october, "NPW-07658", file="Northline_statement_2026-10-31.pdf")


def test_an_invoice_on_a_vendors_statement_that_never_arrived_is_asked_for(october):
    _raised(october, "NPW-07662")


# =========================================================================== the harder month: contracts


def test_a_lease_that_includes_maintenance_billed_for_a_service_call(october):
    brightline = {row.vendor: row for row in october.report.contract_rows}["Brightline Equipment Leasing"]
    assert brightline.invoiced == D("1415.00") and brightline.variance == D("275.00")
    _raised(october, "Brightline", any_of=("BEL-03664", "maintenance"))


def test_a_lease_that_includes_property_tax_billed_for_it(october):
    rent = {row.vendor: row for row in october.report.contract_rows}["Lakeshore Property Holdings"]
    assert rent.invoiced == D("8046.20") and rent.variance == D("1846.20")
    _raised(october, "LPH-07119")


def test_an_amendment_signed_by_the_vendor_only_is_not_applied(october):
    medwaste = {row.vendor: row for row in october.report.contract_rows}["MedWaste Solutions Canada"]
    assert medwaste.contract_amount == D("385.00") and medwaste.variance == D("25.00")
    _raised(october, "MedWaste", "amendment", any_of=("sign",))


def test_a_renewal_price_notice_is_raised(october):
    """PawPrint renews at 1,780.00 from January unless notice reached them by November 1, which passed during the close."""
    _raised(october, "PawPrint", "1,780")
