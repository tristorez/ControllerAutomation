"""Golden test: September's invoices, contracts and report. These are the answers we know to be right.

Everything here runs from saved readings: no API key, no network.
"""

from decimal import Decimal

import pytest

from monthend.outputs import write_outputs

D = Decimal


def _finding(result, rule, contains=""):
    matches = [f for f in result.findings if f.rule == rule and contains in f.title]
    assert matches, f"no {rule} finding containing {contains!r}"
    return matches[0]


def test_no_ai_call_is_made_and_saved_readings_are_used(september):
    assert september.ai_calls == 0
    assert september.ai_from_saved == 11          # six scanned or photographed invoices and five contracts


def test_scans_and_photos_have_two_agreeing_readings(september):
    images = [d for d in september.documents if d.reader != "text"]
    assert len(images) == 6
    assert all(d.reader.startswith("ocr:") and d.reader.endswith("+ai") for d in images)
    assert all(d.reading_note == "Two independent readings (local OCR and AI) agree." for d in images)
    assert all(not d.problems for d in september.documents)


def test_invoice_log_has_every_invoice_and_the_one_with_no_paperwork(september):
    records = september.payables.records
    assert len(records) == 33
    on_file = [r for r in records if r.doc_file]
    assert len(on_file) == 32
    plumbing = next(r for r in records if r.vendor == "QF Plumbing")
    assert plumbing.doc_file is None and plumbing.amounts_from == "ledger"
    assert plumbing.total == D("1440.75") and plumbing.spend == D("1275.00")
    _finding(september, "no_invoice_on_file", "QF Plumbing")


def test_total_hidden_by_a_sticky_note_is_worked_out_and_the_ledger_error_found(september):
    lab = next(r for r in september.payables.records if r.number == "CDL-06120")
    assert lab.subtotal == D("2110.50") and lab.hst == D("274.37") and lab.total == D("2384.87")
    assert any("worked out" in note for note in lab.notes)
    finding = _finding(september, "ledger_amount_differs", "CDL-06120")
    assert finding.amount == D("500.00")
    assert finding.entry.lines == [
        ("2000 Accounts payable", D("500.00"), D("0.00")),
        ("5020 Lab fees", D("0.00"), D("442.48")),
        ("1300 HST recoverable", D("0.00"), D("57.52")),
    ]
    note = _finding(september, "handwritten_note", "CDL-06120")
    assert "ok to pay" in note.detail and note.severity == "info"


def test_identical_linen_invoices_are_flagged_and_regular_repeats_are_not(september):
    duplicates = [f for f in september.findings if f.rule == "likely_duplicate"]
    assert len(duplicates) == 1
    assert "FLS-03561" in duplicates[0].title and "FLS-03567" in duplicates[0].title
    # Paws & Print (1,356.00 twice) and QuickShip (103.40 twice) repeat amounts legitimately.
    assert "Paws" not in duplicates[0].title and "QuickShip" not in duplicates[0].title


def test_payables_roll_forward_to_the_cent(september):
    payables = september.payables
    assert payables.opening_total == D("11948.89")
    assert payables.booked_total == D("47921.34")
    assert payables.paid_total == D("51529.04")
    assert payables.ledger_closing == D("8341.19")
    assert payables.documents_closing == D("7841.19")
    assert [(c.amount) for c in payables.corrections] == [D("500.00")]
    assert payables.unexplained == D("0.00")
    assert sorted(item.number for item in payables.closing) == [
        "AAH-04980", "CDL-06138", "DS-08736", "NPW-07636", "PPM-08638", "TN-06238"]
    assert len(payables.opening_paid) == 9          # every invoice unpaid at August 31 was paid in September


def test_one_payment_for_two_invoices_and_a_payment_that_names_no_invoice(september):
    records = {r.number: r for r in september.payables.records if r.number}
    assert records["AAH-04963"].payments[0].payment_entry == "JE-4155"
    assert records["AAH-04965"].payments[0].payment_entry == "JE-4155"
    assert records["AAH-04963"].payments[0].with_others == ["AAH-04965"]
    plumbing = next(r for r in september.payables.records if r.vendor == "QF Plumbing")
    assert plumbing.paid == D("1440.75") and plumbing.outstanding == D("0.00")


def test_paid_dates_come_from_the_bank_or_say_why_not(september):
    records = {r.number: r for r in september.payables.records if r.number}
    assert str(records["LPH-07077"].payments[0].bank_date) == "2026-09-01" and records["LPH-07077"].payments[0].how == "bank"
    # Paid on Sep 17, inside the missing statement page: confirmed in total only, so no bank date is claimed.
    assert records["AAH-04972"].payments[0].how == "total_only" and records["AAH-04972"].payments[0].bank_date is None


def test_contracts_are_read_from_the_contracts_not_the_workbook(september):
    rows = {row.vendor: row for row in september.report.contract_rows}
    expected = {
        "PawPrint Practice Software Ltd.": ("1620.00", "1450.00", "-170.00", "1638.50"),
        "MedWaste Solutions Canada": ("385.00", "410.00", "25.00", "463.30"),
        "Lakeshore Property Holdings": ("6200.00", "6200.00", "0.00", "7006.00"),
        "CleanSlate Janitorial Services": ("920.00", "920.00", "0.00", "1039.60"),
        "Brightline Equipment Leasing": ("1140.00", "1140.00", "0.00", "1288.20"),
    }
    assert list(rows) == list(expected)             # Dana's order
    for vendor, (contract, invoiced, variance, paid) in expected.items():
        row = rows[vendor]
        assert (row.contract_amount, row.invoiced, row.variance, row.paid) == (D(contract), D(invoiced), D(variance), D(paid)), vendor
    assert rows["Lakeshore Property Holdings"].term_label == "Lease Amending Agreement No. 1"
    assert rows["PawPrint Practice Software Ltd."].term_label == "Amendment No. 1"
    assert all(c.reader == "text+ai" and not c.problems for c in september.contracts)


def test_contract_findings(september):
    above = _finding(september, "above_contract", "MedWaste")
    assert above.for_marcus and above.amount == D("25.00") and "written amendment" in above.detail
    below = _finding(september, "below_contract", "PawPrint")
    assert below.for_marcus and below.amount == D("170.00")
    # The rent rise is covered by a signed amendment, so it is not an exception.
    assert not [f for f in september.findings if f.rule in {"above_contract", "below_contract"} and "Lakeshore" in f.title]
    stale = [f for f in september.findings if f.rule == "contract_tab_out_of_date"]
    assert {f.title.split(":")[0] for f in stale} == {"PawPrint Practice Software Ltd.", "Lakeshore Property Holdings"}
    notice = _finding(september, "contract_notice_date", "PawPrint")
    assert "Nov 1, 2026" in notice.title


def test_spend_by_category(september):
    rows = {row.code: row for row in september.report.category_rows}
    expected = {
        "5010": ("9587.70", 6), "5020": ("7787.25", 4), "5030": ("5962.90", 4), "6210": ("1861.76", 2),
        "6220": ("289.00", 1), "6300": ("1275.00", 0), "6340": ("216.00", 2), "6350": ("198.25", 3),
        "6360": ("670.68", 2), "6500": ("1885.00", 2), "6600": ("2386.80", 1),
    }
    assert list(rows) == list(expected)             # Dana's rows, in her order
    for code, (invoiced, count) in expected.items():
        assert (rows[code].invoiced, rows[code].count) == (D(invoiced), count), code
    assert rows["6300"].without_document == 1 and rows["6300"].largest_vendor == "QF Plumbing"
    # The insurance's unrecoverable tax and the ledger's 442.48 on CDL-06120 are the controller's: the invoice log
    # notes each against its invoice, so the report's rows for the operating partner do not.
    assert rows["6600"].note == "" and rows["5020"].note == ""


def test_bridge_from_ledger_to_report(september):
    report = september.report
    assert report.ledger_spend == D("42682.82")
    assert report.report_spend == D("42240.34")
    adjustments = [line for line in report.bridge if line.kind == "adjust"]
    assert [line.amount for line in adjustments] == [D("-442.48")]
    assert not [f for f in september.findings if f.rule == "bridge_does_not_tie"]
    # Payroll is expense, but not vendor spend: listed for information only.
    assert sum(line.amount for line in report.bridge if line.kind == "info") == D("77350.00")


def test_the_nine_exceptions(september):
    rules = sorted(f.rule for f in september.report.exceptions)
    assert rules == sorted([
        "above_contract", "below_contract", "statement_incomplete", "bank_only", "bank_only", "bank_only",
        "no_invoice_on_file", "ledger_amount_differs", "likely_duplicate",
    ])
    # What the operating partner cares about comes first, and anything above contract leads that.
    assert [f.rule for f in september.report.exceptions[:2]] == ["above_contract", "below_contract"]


def test_cover_email_is_kept_for_reference_only(september):
    assert len(september.cover_notes) == 1
    name, text = september.cover_notes[0]
    assert "Dana" in text and "MedWaste" in text
    # Her email says MedWaste is fine at 410. The tool still reports it above contract.
    _finding(september, "above_contract", "MedWaste")


@pytest.fixture(scope="module")
def outputs(september, tmp_path_factory):
    return write_outputs(september, tmp_path_factory.mktemp("outputs"))


def test_outputs_are_written(outputs):
    assert "errors" not in outputs
    assert outputs["workbook"].suffix == ".xlsx" and outputs["report"].suffix == ".xlsx" and outputs["result"].exists()
    assert not list(outputs["report"].parent.glob("*.pdf"))


def test_the_report_is_one_sheet_that_prints_on_one_page(outputs):
    import openpyxl

    book = openpyxl.load_workbook(str(outputs["report"]))
    assert book.sheetnames == ["Vendor spend report"]
    sheet = book.active
    assert sheet["A1"].value.endswith("vendor spend report, September 2026")
    assert sheet.page_setup.fitToWidth == 1 and sheet.page_setup.fitToHeight == 1 and sheet.sheet_properties.pageSetUpPr.fitToPage
    values = [cell.value for row in sheet.iter_rows() for cell in row if cell.value is not None]
    assert 42240.34 in values and -170 in values and "MedWaste Solutions Canada" in values


def test_workbook_keeps_danas_tabs_and_adds_ours(outputs):
    import openpyxl

    book = openpyxl.load_workbook(str(outputs["workbook"]))
    assert book.sheetnames == [
        "Contract vendors", "Invoice log", "Open payables Aug 31", "Open payables Sep 30", "Bank rec",
        "Vendor spend report", "Exceptions", "Entries to book", "Bridge", "Run notes",
    ]
    log = book["Invoice log"]
    assert [c.value for c in log[1]][:4] == ["Invoice date", "Vendor", "Invoice no.", "GL account"]
    assert log.max_row == 34                                   # heading plus 33 rows
    contract_tab = book["Contract vendors"]
    pawprint = next(row for row in contract_tab.iter_rows(min_row=2, values_only=True) if row[0].startswith("PawPrint"))
    assert pawprint[4] == "Y" and pawprint[5] == 1620          # the amendment Dana's tab did not have
    report = book["Vendor spend report"]
    assert report["A1"].value.endswith("September 2026")
    contracts = next(row[0].row for row in report.iter_rows(max_col=1) if row[0].value == "Contract vendor")
    assert report.cell(row=contracts + 1, column=4).value == -170 and report.cell(row=contracts + 2, column=4).value == 25
    # Values, not formulas: the figures must show in any viewer.
    assert not any(isinstance(c.value, str) and c.value.startswith("=") for row in report.iter_rows() for c in row)


def test_the_tool_can_read_its_own_workbook_next_month(outputs):
    import datetime as dt

    from monthend.readers.workbook import read_workbook

    again = read_workbook(outputs["workbook"], month_start=dt.date(2026, 10, 1))
    # Its report tab is next month's layout: the same title, contract vendors and categories, and nothing the
    # tool wrote for the reader (a renewal, the total, an exception) taken for one of them.
    assert again.layout.title.endswith("vendor spend report, September 2026")
    assert again.layout.contract_vendors == ["PawPrint Practice Software Ltd.", "MedWaste Solutions Canada",
                                             "Lakeshore Property Holdings", "CleanSlate Janitorial Services",
                                             "Brightline Equipment Leasing"]
    assert [category.code for category in again.layout.categories] == [
        "5010", "5020", "5030", "6210", "6220", "6300", "6340", "6350", "6360", "6500", "6600"]
    assert again.sheets["open_payables"] == "Open payables Sep 30"
    assert again.open_payables_as_of == dt.date(2026, 9, 30)
    assert sum(item.total for item in again.open_payables) == D("7841.19")
    assert [c.label for c in again.layout.categories][:2] == ["5010 Medical supplies", "5020 Lab fees"]
    assert len(again.contract_vendors) == 5 and again.contract_vendors[0].amended_amount == D("1620.00")
