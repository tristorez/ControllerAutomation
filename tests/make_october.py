"""Builds a made-up October for the Lakeshore clinic, to rehearse the month after September.

Nothing here comes from the real October files (we have not seen them). It is a rehearsal
month built from September's patterns, with the situations a second month brings planted
in it on purpose:

* last month's three bank-only items booked as ONE net ledger entry, to new ledger accounts;
* the correcting entry for the mis-keyed lab invoice;
* the plumber's invoice arriving a month late;
* a catch-up bill from PawPrint (1,620 plus September's 170);
* MedWaste still at 410; CleanSlate billing consumables its contract says are included;
* a credit note netted inside one payment for two invoices;
* a card settlement net of a chargeback; a bank error and its reversal; a duplicate payment;
* an automatic debit that clears before its ledger date;
* a payment and a deposit still in transit over the Saturday month-end;
* an invoice for another clinic, and one dated August;
* an invoice left unpaid past its due date; a late-payment charge; a new vendor;
* one invoice as a tilted phone photo;
* and no contracts folder and no tracking workbook at all.

Run it directly to write the folder somewhere you can look at it:

    uv run python tests/make_october.py some/folder
"""

from __future__ import annotations

import datetime as dt
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

D = Decimal
ENTITY = "Harbourline Veterinary Group Inc."
CLINIC_LINE = "Harbourline Veterinary, Lakeshore Clinic"
ADDRESS = "Unit 3, 400 Quayside Row, Port Ashby, ON L9Z 4T2"
OPERATING, PAYROLL = "100-4471-882", "100-4471-890"

ACCOUNTS = {
    "1000": "Operating bank account", "1010": "Payroll bank account", "1100": "Card settlements clearing",
    "1110": "Undeposited funds", "1200": "Accounts receivable", "1300": "HST recoverable",
    "1900": "Due from head office", "2000": "Accounts payable", "2200": "Source deductions payable",
    "2210": "Net wages payable", "4900": "Interest income", "5010": "Medical supplies", "5020": "Lab fees",
    "5030": "Pharmaceuticals", "5100": "Wages and salaries", "5110": "Employer payroll costs", "6100": "Rent",
    "6210": "Utilities", "6220": "Telephone and internet", "6300": "Repairs and maintenance",
    "6320": "Waste disposal", "6330": "Cleaning", "6340": "Linen", "6350": "Courier", "6410": "Software",
    "6420": "Equipment lease", "6500": "Marketing", "6600": "Insurance", "6710": "Bank charges",
    "6720": "Merchant fees",
}


def day(n: int) -> dt.date:
    return dt.date(2026, 10, n)


# --------------------------------------------------------------------------- the month's invoices


@dataclass
class Bill:
    vendor: str
    number: str
    date: dt.date
    account: str
    lines: list[tuple[str, int | None, str | None, str]]     # (description, quantity, unit price, amount)
    tax_label: str = "HST 13%"
    tax: str = "0.00"
    tax_number: str = "70000 0000 RT0001"
    layout: str = "invoice"                                   # invoice, boxed, utility, credit
    bill_to: list[str] = field(default_factory=lambda: [ENTITY, CLINIC_LINE, ADDRESS, "Attn: Dana Whitfield, Controller"])
    in_ledger: bool = True
    photo: bool = False
    file: str = ""

    @property
    def subtotal(self) -> Decimal:
        return sum((D(line[3]) for line in self.lines), D("0.00"))

    @property
    def total(self) -> Decimal:
        return self.subtotal + D(self.tax)


BILLS = [
    Bill("Brightline Equipment Leasing", "BEL-03651", day(1), "6420",
         [("Lease of digital radiography unit and dental station, October 2026", 1, "1,140.00", "1140.00")],
         tax="148.20", tax_number="76111 2093 RT0001", file="Invoice_BEL-03651.pdf"),
    Bill("CleanSlate Janitorial Services", "CS-05318", day(1), "6330",
         [("Nightly cleaning, 5 nights a week, October 2026", 1, "920.00", "920.00"),
          ("Consumables and cleaning supplies", 1, "85.00", "85.00")],
         tax="130.65", tax_number="78659 6583 RT0001", layout="boxed", file="CleanSlate_CS-05318.pdf"),
    Bill("Lakeshore Property Holdings", "LPH-07102", day(1), "6100",
         [("Base rent, Unit 3, 400 Quayside Row, October 2026", 1, "6,200.00", "6200.00")],
         tax="806.00", tax_number="76261 6619 RT0001", layout="boxed", file="LakeshoreProperty_LPH-07102.pdf"),
    Bill("MedWaste Solutions Canada", "MW-05083", day(1), "6320",
         [("Biohazard and sharps collection, weekly, October 2026", 1, "410.00", "410.00")],
         tax="53.30", tax_number="87349 6361 RT0001", layout="boxed", file="MedWaste_MW-05083.pdf"),
    Bill("PawPrint Practice Software Ltd.", "PP-03120", day(1), "6410",
         [("Practice management software, Lakeshore clinic, October 2026", 1, "1,620.00", "1620.00"),
          ("Fee adjustment under Amendment No. 1 for the previous month", 1, "170.00", "170.00")],
         tax="232.70", tax_number="78702 1203 RT0001", file="Invoice_PP-03120.pdf"),
    Bill("Harbour Insurance Brokers", "HIB-07720", day(2), "6600",
         [("Commercial property and liability, monthly instalment", 1, "2,210.00", "2210.00")],
         tax_label="Ontario RST 8%", tax="176.80", tax_number="78991 2208 RT0001", layout="boxed",
         file="HarbourInsurance_HIB-07720.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05002", day(5), "5010",
         [("Exam gloves, nitrile, case of 1,000", 8, "89.50", "716.00"), ("Gauze sponges 4x4, case", 4, "45.25", "181.00"),
          ("Scalpel blades no. 10, box of 100", 1, "41.30", "41.30"), ("Bandage wrap 4 in, case of 36", 1, "61.70", "61.70")],
         tax="130.00", tax_number="74473 6946 RT0001", file="Invoice_AAH-05002.pdf"),
    Bill("Paws & Print Marketing", "PPM-08650", day(6), "6500",
         [("Search ads management, October", 1, "1,200.00", "1200.00")],
         tax="156.00", tax_number="71509 5868 RT0001", layout="boxed", file="PawsAndPrint_PPM-08650.pdf"),
    Bill("Fresh Linen Service", "FLS-03580", day(7), "6340",
         [("Linen and scrub service, weekly delivery", 2, "54.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="boxed", file="FreshLinen_FLS-03580.pdf"),
    Bill("Northline Pharma Wholesale", "NPW-07650", day(8), "5030",
         [("Carprofen 75 mg, 60 chewables", 6, "97.25", "583.50"), ("Isoflurane, 250 ml", 5, "118.00", "590.00"),
          ("Cephalexin 500 mg, bottle of 100", 5, "46.80", "234.00"), ("Rabies vaccine, 10 dose vial", 1, "92.50", "92.50")],
         tax="195.00", tax_number="85111 5484 RT0001", file="Invoice_NPW-07650.pdf"),
    Bill("Fresh Linen Service", "FLS-CN-0012", day(9), "6340",
         [("Credit for invoice FLS-03567, billed twice in September", 1, "108.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="credit", file="FreshLinen_credit_note.pdf"),
    Bill("QuickShip Courier", "QS-09010", day(12), "6350",
         [("Courier, lab samples to the reference lab, per shipment", 4, "15.25", "61.00")],
         tax="7.93", tax_number="80481 8839 RT0001", layout="boxed", file="QuickShip_QS-09010.pdf"),
    Bill("Clearwater Diagnostics Lab", "CDL-06150", day(13), "5020",
         [("Chemistry panel 17", 20, "54.00", "1080.00"), ("CBC with differential", 16, "28.50", "456.00"),
          ("Heartworm antigen", 8, "38.00", "304.00"), ("Fecal flotation", 5, "32.00", "160.00")],
         tax="260.00", tax_number="78270 8138 RT0001", photo=True, file="IMG_5120.jpg"),
    Bill("Atlas Animal Health Distribution", "AAH-05011", day(14), "5010",
         [("IV catheter 22g, box of 50", 6, "96.75", "580.50"), ("Isopropyl alcohol 70%, 4 L", 5, "22.60", "113.00"),
          ("Suture 3-0 PDS, box of 12", 0, None, "106.50")],
         tax="104.00", tax_number="74473 6946 RT0001", file="Invoice_AAH-05011.pdf"),
    Bill("Lakeshore Hydro", "LH-02540", day(14), "6210",
         [("Electricity, 11,550 kWh at $0.1212", None, None, "1400.00"), ("Delivery and regulatory charges", None, None, "100.00"),
          ("Late payment charge", None, None, "22.50")],
         tax_label="HST (13%)", tax="197.93", tax_number="75457 5471 RT0001", layout="utility",
         bill_to=[ENTITY, ADDRESS], file="LakeshoreHydro_bill_2026-10.pdf"),
    Bill("Northside HVAC Services", "HV-2231", day(20), "6300",
         [("Furnace inspection and filter change", 1, "640.00", "640.00")],
         tax="83.20", tax_number="81234 5678 RT0001", layout="boxed", file="Northside_HVAC_HV-2231.pdf"),
    Bill("Fresh Linen Service", "FLS-03588", day(21), "6340",
         [("Linen and scrub service, weekly delivery", 2, "54.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="boxed", file="FreshLinen_FLS-03588.pdf"),
    Bill("TelNorth Communications", "TN-06270", day(21), "6220",
         [("Business phone and internet, October", None, None, "289.00")],
         tax_label="HST (13%)", tax="37.57", tax_number="71151 1725 RT0001", layout="utility",
         bill_to=[ENTITY, ADDRESS], file="TelNorth_bill_2026-10.pdf"),
    # ---- in the folder but not October's
    Bill("QF Plumbing", "QF-1182", dt.date(2026, 9, 9), "6300",
         [("Emergency drain repair, treatment room 2", 1, "1,275.00", "1275.00")],
         tax="165.75", tax_number="79555 0101 RT0001", layout="boxed", in_ledger=False, file="QF_Plumbing_QF-1182.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05007", day(9), "5010",
         [("Exam gloves, nitrile, case of 1,000", 5, "89.50", "447.50"), ("Scalpel blades no. 10, box of 100", 1, "52.50", "52.50")],
         tax="65.00", tax_number="74473 6946 RT0001", in_ledger=False,
         bill_to=[ENTITY, "Harbourline Veterinary, Riverside Clinic", "12 Mill Street, Port Ashby, ON L9Z 1K8", "Attn: Accounts"],
         file="Invoice_AAH-05007.pdf"),
    Bill("QuickShip Courier", "QS-08970", dt.date(2026, 8, 20), "6350",
         [("Courier, lab samples to the reference lab, per shipment", 3, "15.25", "45.75")],
         tax="5.95", tax_number="80481 8839 RT0001", layout="boxed", in_ledger=False, file="QuickShip_QS-08970.pdf"),
]


# --------------------------------------------------------------------------- ledger and bank


@dataclass
class Entry:
    date: dt.date
    source: str
    payee: str
    memo: str
    legs: list[tuple[str, str, str]]          # (account, debit, credit)


def _ledger_entries() -> list[Entry]:
    entries: list[Entry] = []

    def invoice(bill: Bill) -> None:
        if bill.layout == "credit":
            entries.append(Entry(bill.date, "AP", bill.vendor, f"Credit note {bill.number}", [
                ("2000", str(bill.total), ""), (bill.account, "", str(bill.subtotal)), ("1300", "", bill.tax)]))
        elif "RST" in bill.tax_label:
            entries.append(Entry(bill.date, "AP", bill.vendor, f"Invoice {bill.number}", [
                (bill.account, str(bill.total), ""), ("2000", "", str(bill.total))]))
        else:
            entries.append(Entry(bill.date, "AP", bill.vendor, f"Invoice {bill.number}", [
                (bill.account, str(bill.subtotal), ""), ("1300", bill.tax, ""), ("2000", "", str(bill.total))]))

    def pay(n: int, payee: str, amount: str, memo: str) -> None:
        entries.append(Entry(day(n), "PMT", payee, memo, [("2000", amount, ""), ("1000", "", amount)]))

    def deposit(n: int, payer: str, memo: str, amount: str, clearing: str = "1100") -> None:
        entries.append(Entry(day(n), "DEP", payer, memo, [("1000", amount, ""), (clearing, "", amount)]))

    for bill in BILLS:
        if bill.in_ledger:
            invoice(bill)

    pay(1, "Lakeshore Property Holdings", "7006.00", "EFT, invoice LPH-07102")
    pay(5, "MedWaste Solutions Canada", "463.30", "EFT, invoice MW-05083")
    pay(5, "Northline Pharma Wholesale", "2221.02", "EFT, invoice NPW-07636")
    pay(6, "Atlas Animal Health Distribution", "2330.51", "EFT, invoice AAH-04980")
    pay(6, "PawPrint Practice Software Ltd.", "2022.70", "EFT, invoice PP-03120")
    pay(7, "TelNorth Communications", "326.57", "Pre-authorized debit, invoice TN-06238")
    pay(8, "Brightline Equipment Leasing", "1288.20", "EFT, invoice BEL-03651")
    pay(8, "CleanSlate Janitorial Services", "1135.65", "EFT, invoice CS-05318")
    pay(9, "Paws & Print Marketing", "774.05", "EFT, invoice PPM-08638")
    pay(13, "Paws & Print Marketing", "1356.00", "EFT, invoice PPM-08650")
    pay(14, "Clearwater Diagnostics Lab", "1821.28", "EFT, invoice CDL-06138")
    pay(14, "Harbour Insurance Brokers", "2386.80", "EFT, invoice HIB-07720")
    pay(15, "Atlas Animal Health Distribution", "1130.00", "EFT, invoice AAH-05002")
    pay(16, "Northline Pharma Wholesale", "1695.00", "EFT, invoice NPW-07650")
    pay(20, "QuickShip Courier", "68.93", "EFT, invoice QS-09010")
    pay(22, "Lakeshore Hydro", "1720.43", "EFT, invoice LH-02540")
    pay(23, "Fresh Linen Service", "122.04", "EFT, invoices FLS-03580 and FLS-03588 less credit FLS-CN-0012")
    pay(30, "Atlas Animal Health Distribution", "904.00", "EFT, invoice AAH-05011")          # in transit at month-end

    # Journals with a source code September's export did not have.
    entries.append(Entry(day(2), "GJ", "Kestrel Commercial Bank", "September bank charges and interest per reconciliation", [
        ("6710", "42.50", ""), ("6720", "1894.27", ""), ("4900", "", "18.44"), ("1000", "", "1918.33")]))
    entries.append(Entry(day(2), "GJ", "Clearwater Diagnostics Lab", "Correct invoice CDL-06120 to the invoice amount", [
        ("2000", "500.00", ""), ("5020", "", "442.48"), ("1300", "", "57.52")]))

    for n, amount in ((1, "8200.00"), (5, "13400.00"), (8, "7100.00"), (13, "14900.00"), (15, "5000.00"), (19, "12300.00"),
                      (22, "7800.00"), (26, "13100.00"), (29, "8400.00"), (30, "7600.00")):
        deposit(n, "Kestrel Merchant Services", "Card settlement", amount)
    entries.append(Entry(day(15), "DEP", "Kestrel Merchant Services", "Chargeback, card settlement", [
        ("1100", "120.00", ""), ("1000", "", "120.00")]))
    for n, amount in ((2, "640.00"), (9, "512.35"), (16, "705.10"), (23, "488.90")):
        deposit(n, "Counter deposit", "Cash and cheques", amount, clearing="1110")
    deposit(7, "Pawsure Pet Insurance", "Claim 88560, Rosie (Bell)", "1800.00", clearing="1200")
    deposit(7, "Pawsure Pet Insurance", "Claim 88571, Otis (Haddad)", "1200.00", clearing="1200")
    deposit(21, "Pawsure Pet Insurance", "Claim 88602, Coco (Lindqvist)", "950.00", clearing="1200")
    entries.append(Entry(day(20), "PMT", "T. Okafor (client)", "Refund, cancelled appointment", [
        ("1200", "85.00", ""), ("1000", "", "85.00")]))

    for n, amount in ((8, "38600.00"), (22, "39100.00")):
        entries.append(Entry(day(n), "TRF", "Transfer to payroll account", "Payroll funding", [
            ("1010", amount, ""), ("1000", "", amount)]))
    entries.append(Entry(day(27), "TRF", "Harbourline Veterinary Group, head office", "Cash sweep to group concentration account", [
        ("1900", "15000.00", ""), ("1000", "", "15000.00")]))

    entries.append(Entry(day(8), "PAY", "Payroll service", "Payroll journal, pay date Oct 9", [
        ("5100", "36000.00", ""), ("5110", "2600.00", ""), ("2210", "", "26700.00"), ("2200", "", "11900.00")]))
    entries.append(Entry(day(9), "PAY", "Payroll service", "Net pay by direct deposit", [
        ("2210", "26700.00", ""), ("1010", "", "26700.00")]))
    entries.append(Entry(day(15), "PAY", "Receiver General", "Source deductions for September", [
        ("2200", "23855.61", ""), ("1010", "", "23855.61")]))
    entries.append(Entry(day(22), "PAY", "Payroll service", "Payroll journal, pay date Oct 23", [
        ("5100", "36500.00", ""), ("5110", "2600.00", ""), ("2210", "", "27000.00"), ("2200", "", "12100.00")]))
    entries.append(Entry(day(23), "PAY", "Payroll service", "Net pay by direct deposit", [
        ("2210", "27000.00", ""), ("1010", "", "27000.00")]))

    entries.sort(key=lambda e: e.date)
    return entries


# (day, description, signed amount: negative is a withdrawal)
OPERATING_LINES: list[tuple[int, str, str]] = [
    (1, "EFT PAYMENT LAKESHORE PROPERTY HOLDI", "-7006.00"), (1, "MERCHANT SETTLEMENT KMS", "8200.00"),
    (2, "PRE-AUTHORIZED DEBIT TELNORTH COMMUNICATIO", "-326.57"), (2, "BRANCH DEPOSIT", "640.00"),
    (5, "EFT PAYMENT MEDWASTE SOLUTIONS CANAD", "-463.30"), (5, "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-2221.02"),
    (5, "MERCHANT SETTLEMENT KMS", "13400.00"),
    (6, "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-2330.51"), (6, "EFT PAYMENT PAWPRINT PRACTICE SOFTWA", "-2022.70"),
    (7, "EFT DEPOSIT PAWSURE PET INS", "3000.00"),
    (8, "EFT PAYMENT BRIGHTLINE EQUIPMENT LEA", "-1288.20"), (8, "EFT PAYMENT CLEANSLATE JANITORIAL SE", "-1135.65"),
    (8, "MERCHANT SETTLEMENT KMS", "7100.00"), (8, "TRANSFER TO 100-4471-890", "-38600.00"),
    (9, "EFT PAYMENT PAWS & PRINT MARKETING", "-774.05"), (9, "BRANCH DEPOSIT", "512.35"),
    (13, "EFT PAYMENT PAWS & PRINT MARKETING", "-1356.00"), (13, "MERCHANT SETTLEMENT KMS", "14900.00"),
    (14, "EFT PAYMENT PAWS & PRINT MARKETING", "-1356.00"),                                   # paid twice
    (14, "EFT PAYMENT CLEARWATER DIAGNOSTICS L", "-1821.28"), (14, "EFT PAYMENT HARBOUR INSURANCE BROKER", "-2386.80"),
    (15, "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-1130.00"), (15, "MERCHANT SETTLEMENT KMS", "4880.00"),   # net of a 120.00 chargeback
    (16, "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-1695.00"), (16, "BRANCH DEPOSIT", "705.10"),
    (19, "MERCHANT SETTLEMENT KMS", "12300.00"), (19, "DEBIT ADJUSTMENT", "-250.00"),
    (20, "DEBIT ADJUSTMENT REVERSAL", "250.00"), (20, "EFT PAYMENT QUICKSHIP COURIER", "-68.93"),
    (20, "EFT REFUND OKAFOR T", "-85.00"),
    (21, "EFT DEPOSIT PAWSURE PET INS", "950.00"),
    (22, "EFT PAYMENT LAKESHORE HYDRO", "-1720.43"), (22, "MERCHANT SETTLEMENT KMS", "7800.00"),
    (22, "TRANSFER TO 100-4471-890", "-39100.00"),
    (23, "EFT PAYMENT FRESH LINEN SERVICE", "-122.04"), (23, "BRANCH DEPOSIT", "488.90"),
    (26, "MERCHANT SETTLEMENT KMS", "13100.00"),
    (27, "TRANSFER TO 100-4471-801 HARBOURLINE GRP", "-15000.00"),
    (29, "MERCHANT SETTLEMENT KMS", "8400.00"),
    (30, "MONTHLY ACCOUNT FEE", "-42.50"), (30, "INTEREST CREDIT", "15.20"), (30, "MERCHANT SERVICES FEES", "-1750.00"),
]
PAYROLL_LINES: list[tuple[int, str, str]] = [
    (8, "TRANSFER FROM 100-4471-882", "38600.00"), (9, "PAYROLL DIRECT DEPOSIT", "-26700.00"),
    (15, "RECEIVER GENERAL PAYROLL DED", "-23855.61"), (22, "TRANSFER FROM 100-4471-882", "39100.00"),
    (23, "PAYROLL DIRECT DEPOSIT", "-27000.00"),
]
OPENING = {"1000": D("49084.28"), "1010": D("24425.46")}
BANK_OPENING = {OPERATING: D("47165.95"), PAYROLL: D("24425.46")}

COVER_NOTE = """From: Dana Whitfield <dwhitfield@harbourlinevet.example>
To: AI Implementation Lead, Alderpoint Capital Partners
Cc: Marcus Lee <mlee@alderpointcp.example>
Date: Monday, November 2, 2026 8:05 AM
Subject: October close for the Lakeshore clinic

Hi,

October's files are attached. I have not sent the contracts or my workbook again because nothing changed.

A few notes so you don't chase them:

1. I booked September's bank charges and interest on October 2 as one entry.
2. I corrected the Clearwater invoice from September with a journal on the same day.
3. The plumber's invoice finally turned up. It is in the folder.
4. Fresh Linen sent a credit note for the invoice they billed twice.
5. PawPrint billed the new rate this month, plus September's difference.

Thanks,
Dana"""


# --------------------------------------------------------------------------- writing the files


def _money(value) -> str:
    return f"{abs(D(str(value))):,.2f}"


def write_ledger(path: Path) -> list[Entry]:
    import openpyxl

    entries = _ledger_entries()
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "GL detail"
    sheet.append(["Ledgerline Accounting: general ledger detail"])
    sheet.append([f"{ENTITY}, {CLINIC_LINE}"])
    sheet.append(["Cash, payables and payroll activity for October 1 to October 31, 2026. Sales are posted in the practice "
                  "system and are not part of this export. Exported November 2, 2026 at 7:40 AM by DWHITFIELD."])
    sheet.append([f"Opening balances at October 1: account 1000 Operating bank account {_money(OPENING['1000'])}; "
                  f"account 1010 Payroll bank account {_money(OPENING['1010'])}."])
    sheet.append(["Date", "Entry", "Source", "Account", "Account name", "Payee / payer", "Memo", "Debit", "Credit"])
    number = 4210
    for entry in entries:
        for account, debit, credit in entry.legs:
            sheet.append([dt.datetime.combine(entry.date, dt.time()), f"JE-{number}", entry.source, account, ACCOUNTS[account],
                          entry.payee, entry.memo, float(debit) if debit else None, float(credit) if credit else None])
        number += 1
    legend = book.create_sheet("Source codes")
    for row in (["Source", "Meaning"], ["AP", "Purchase invoice entered"], ["PMT", "Payment from the operating account"],
                ["DEP", "Deposit to the operating account"], ["TRF", "Transfer between accounts"], ["PAY", "Payroll"],
                ["GJ", "General journal"]):
        legend.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(str(path))
    return entries


def write_statement(path: Path, label: str, account: str, lines: list[tuple[int, str, str]], per_page: int = 26) -> Decimal:
    """A text PDF in the bank's layout. Returns the closing balance."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=letter)
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[]]
    balance = BANK_OPENING[account]
    withdrawals = deposits = D("0.00")
    for index, chunk in enumerate(pages, 1):
        y = 740
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(46, y, "Kestrel Commercial Bank")
        pdf.setFont("Helvetica", 10)
        pdf.drawString(360, y, "Business Account Statement")
        y -= 24
        pdf.drawString(46, y, ENTITY)
        pdf.drawString(330, y, f"{label} account {account}")
        y -= 14
        pdf.drawString(46, y, ADDRESS)
        pdf.drawString(330, y, "Statement period: October 1 to October 31, 2026")
        y -= 14
        pdf.drawString(330, y, f"Page {index} of {len(pages)}")
        y -= 22
        if index == 1:
            pdf.drawString(46, y, "Opening balance")
            pdf.drawRightString(566, y, f"${_money(balance)}")
            y -= 18
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(46, y, "Date")
        pdf.drawString(100, y, "Description")
        pdf.drawRightString(400, y, "Withdrawals")
        pdf.drawRightString(480, y, "Deposits")
        pdf.drawRightString(566, y, "Balance")
        pdf.setFont("Helvetica", 9)
        for n, description, amount in chunk:
            y -= 16
            value = D(amount)
            balance += value
            pdf.drawString(46, y, f"Oct {n:02d}")
            pdf.drawString(100, y, description)
            if value < 0:
                withdrawals += -value
                pdf.drawRightString(400, y, _money(value))
            else:
                deposits += value
                pdf.drawRightString(480, y, _money(value))
            pdf.drawRightString(566, y, _money(balance))
        if index == len(pages):
            y -= 22
            pdf.drawString(46, y, "Closing balance")
            pdf.drawRightString(566, y, f"${_money(balance)}")
            y -= 16
            pdf.drawString(46, y, f"Total withdrawals: ${_money(withdrawals)}")
            pdf.drawString(220, y, f"Total deposits: ${_money(deposits)}")
            pdf.drawString(380, y, f"Number of items: {len(lines)}")
        pdf.setFont("Helvetica", 7)
        pdf.drawString(46, 40, "Questions about this statement? Call 1-800-555-0144. Kestrel Commercial Bank is a fictional bank created for an exercise.")
        pdf.showPage()
    pdf.save()
    return balance


def write_bill(path: Path, bill: Bill) -> None:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=letter)
    due = bill.date + dt.timedelta(days=30)
    long_date = f"{bill.date:%B} {bill.date.day}, {bill.date.year}"
    y = 730
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(60, y, bill.vendor)

    if bill.layout == "utility":
        pdf.setFont("Helvetica", 10)
        y -= 26
        pdf.drawString(60, y, "Your bill")
        y -= 20
        pdf.drawString(60, y, "Account number: 2980 5290 631")
        pdf.drawString(330, y, "Service address")
        y -= 14
        pdf.drawString(60, y, f"Bill number: {bill.number}")
        pdf.drawString(330, y, bill.bill_to[0])
        y -= 14
        pdf.drawString(60, y, f"Billing date: {bill.date.isoformat()}")
        pdf.drawString(330, y, bill.bill_to[1])
        y -= 14
        pdf.drawString(60, y, f"Pay by: {due.isoformat()}")
        y -= 26
        pdf.drawString(60, y, "Charges this period")
        for description, _, _, amount in bill.lines:
            y -= 16
            pdf.drawString(60, y, description)
            pdf.drawRightString(540, y, _money(amount))
        y -= 18
        pdf.drawString(60, y, "Current charges")
        pdf.drawRightString(540, y, _money(bill.subtotal))
        y -= 14
        pdf.drawString(60, y, f"{bill.tax_label}, reg. {bill.tax_number}")
        pdf.drawRightString(540, y, _money(bill.tax))
        y -= 16
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(60, y, "Total amount due")
        pdf.drawRightString(540, y, f"${_money(bill.total)}")
        pdf.setFont("Helvetica", 8)
        pdf.drawString(60, 80, "Pre-authorized and EFT payments are accepted. Late payments are charged 1.5% a month.")
        pdf.showPage()
        pdf.save()
        return

    credit = bill.layout == "credit"
    pdf.setFont("Helvetica", 10)
    if bill.layout == "boxed":
        y -= 16
        pdf.drawString(60, y, f"GST/HST no. {bill.tax_number}")
        y -= 30
        pdf.drawString(60, y, f"Invoice # {bill.number}")
        pdf.drawString(330, y, "Customer")
        rows = [(f"Date {bill.date:%b} {bill.date.day}, {bill.date.year}", bill.bill_to[0]),
                (f"Terms Net 30, due {due:%b} {due.day}, {due.year}", ", ".join(bill.bill_to[1:2]) + ","),
                ("", bill.bill_to[2] if len(bill.bill_to) > 2 else "")]
        headers = ("Item", "Qty", "Rate", "Line total")
        labels = ("Net amount", f"Tax ({bill.tax_label})" if "HST" in bill.tax_label else bill.tax_label, "Balance due")
    else:
        y -= 26
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(60, y, "CREDIT NOTE" if credit else "INVOICE")
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(330, y, "Bill to")
        pdf.setFont("Helvetica", 10)
        number_label = "Credit note number" if credit else "Invoice number"
        rows = [(f"{number_label}: {bill.number}", bill.bill_to[0]),
                (f"Invoice date: {long_date}", bill.bill_to[1]),
                (f"Due date: {due:%B} {due.day}, {due.year}", bill.bill_to[2] if len(bill.bill_to) > 2 else ""),
                (f"HST registration: {bill.tax_number}", bill.bill_to[3] if len(bill.bill_to) > 3 else "")]
        headers = ("Description", "Qty", "Unit price", "Amount")
        labels = ("Subtotal", bill.tax_label, "Total credit" if credit else "Total due")
    for left, right in rows:
        y -= 15
        pdf.drawString(60, y, left)
        pdf.drawString(330, y, right)
    y -= 34
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawString(60, y, headers[0])
    pdf.drawRightString(390, y, headers[1])
    pdf.drawRightString(465, y, headers[2])
    pdf.drawRightString(540, y, headers[3])
    pdf.setFont("Helvetica", 10)
    for description, quantity, price, amount in bill.lines:
        y -= 17
        pdf.drawString(60, y, description)
        if quantity:
            pdf.drawRightString(390, y, str(quantity))
        if price:
            pdf.drawRightString(465, y, price)
        pdf.drawRightString(540, y, _money(amount))
    y -= 26
    pdf.drawString(380, y, labels[0])
    pdf.drawRightString(540, y, _money(bill.subtotal))
    y -= 15
    pdf.drawString(380, y, labels[1])
    pdf.drawRightString(540, y, _money(bill.tax))
    y -= 17
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(380, y, labels[2])
    pdf.drawRightString(540, y, f"${_money(bill.total)}")
    pdf.setFont("Helvetica", 8)
    pdf.drawString(60, 80, "Please pay by EFT to the account on file and quote the invoice number. Terms: net 30 days.")
    pdf.drawString(60, 68, "All amounts are in Canadian dollars.")
    pdf.showPage()
    pdf.save()


def photograph(pdf_path: Path, photo_path: Path) -> None:
    """Turn a PDF page into something like a phone photo: tilted, on an off-white desk, as a JPEG."""
    import pypdfium2
    from PIL import Image

    document = pypdfium2.PdfDocument(str(pdf_path))
    try:
        page = document[0].render(scale=2.0).to_pil().convert("RGB")
    finally:
        document.close()
    tilted = page.rotate(2.2, expand=True, fillcolor=(214, 212, 204), resample=Image.BICUBIC)
    desk = Image.new("RGB", (tilted.width + 60, tilted.height + 60), (214, 212, 204))
    desk.paste(tilted, (30, 30))
    desk.save(str(photo_path), format="JPEG", quality=88)


def write_note(path: Path, text: str) -> None:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    pdf = canvas.Canvas(str(path), pagesize=letter)
    pdf.setFont("Helvetica", 10)
    y = 740
    for line in text.splitlines():
        pdf.drawString(60, y, line)
        y -= 15
    pdf.showPage()
    pdf.save()


def build_october(folder: Path, with_photo: bool = True) -> dict:
    """Write the whole made-up month into ``folder`` and return the figures a test can check against."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    entries = write_ledger(folder / "GL_Oct2026.xlsx")
    operating_close = write_statement(folder / "bank" / "Kestrel_Operating_Oct2026.pdf", "Operating", OPERATING, OPERATING_LINES)
    payroll_close = write_statement(folder / "bank" / "Kestrel_Payroll_Oct2026.pdf", "Payroll", PAYROLL, PAYROLL_LINES)
    for bill in BILLS:
        if bill.photo and with_photo:
            scratch = folder / "bills" / "_scratch.pdf"
            write_bill(scratch, bill)
            photograph(scratch, folder / "bills" / bill.file)
            scratch.unlink()
        else:
            name = bill.file if not bill.photo else f"Invoice_{bill.number}.pdf"
            write_bill(folder / "bills" / name, bill)
    write_note(folder / "Email_from_Dana_Nov2.pdf", COVER_NOTE)

    ledger_close = dict(OPENING)
    for entry in entries:
        for account, debit, credit in entry.legs:
            if account in ledger_close:
                ledger_close[account] += D(debit or "0") - D(credit or "0")
    return {
        "operating_bank_closing": operating_close, "payroll_bank_closing": payroll_close,
        "operating_ledger_closing": ledger_close["1000"], "payroll_ledger_closing": ledger_close["1010"],
        "operating_lines": len(OPERATING_LINES),
    }


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "October_2026_Lakeshore_rehearsal")
    figures = build_october(target)
    print(f"Wrote the made-up October to {target}")
    for name, value in figures.items():
        print(f"  {name}: {value}")
