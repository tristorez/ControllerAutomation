"""Builds a made-up October for the Lakeshore clinic, to rehearse the month after September.

Nothing here comes from the real October files (we have not seen them). It is a rehearsal
month built from September's patterns. It was written from what a controller (or the
interviewer) might put in a second month, not from what the tool handles today, so parts of
it are meant to be hard. Planted in it on purpose:

Carried from September
* last month's three bank-only items booked as ONE net ledger entry, to new ledger accounts;
* the correcting entry for the mis-keyed lab invoice; the plumber's invoice arriving a month late;
* a catch-up bill from PawPrint (1,620 plus September's 170); MedWaste still at 410;
* September's TelNorth bill sent again; a September linen invoice first booked in October.

The files themselves
* no contracts folder and no tracking workbook;
* a byte-for-byte copy of one invoice; an empty (zero-byte) invoice file; two invoices in one scan;
* a two-page invoice; a gas bill scanned on its side; two phone photos; an invoice in French;
* an invoice in US dollars; an expense claim with photographed receipts and one receipt lost;
* papers that are not invoices: a quote, a packing slip, a vendor's statement of account, a
  past-due reminder, a change-of-banking-details letter, a renewal price notice, and a contract
  amendment signed by the vendor only;
* another clinic's bank statement; a CSV of the first business day of November;
* next month's rent invoice, sent early; office leftovers (Thumbs.db, an Excel lock file, Mac zip files).

The operating account
* card settlements every business day, with cents; Thanksgiving Monday (Oct 12) the bank is
  closed, so one settlement on the 13th covers two of the ledger's batches; a settlement net of
  a chargeback;
* an automatic debit that clears before its ledger date; a bank error and its reversal;
* the same payment taken twice; cheques that show only their number; a cheque the bank cleared
  for the wrong amount; a ledger payment with two digits transposed; a cheque still outstanding;
* a counter deposit split in two at the bank; a counter deposit that never reached the bank;
* a client's cheque returned NSF, with the fee; an insurer's deposit and an unexplained deposit
  not booked; a wire to a US vendor and its fee; an Interac e-Transfer;
* an HST remittance to the Receiver General beside the payroll one;
* a WSIB payment taken from the operating account but booked against the payroll account;
* head office funding in and a sweep out; a payment and a deposit in transit over the Saturday month-end.

The payroll account
* an off-cycle bonus run; a direct deposit returned and sent again; the payroll provider's fee.

Payables and contracts
* an invoice entered twice and reversed; another entered twice and left; a credit note netted
  inside one payment; a credit note not yet used; an early-payment discount taken but not booked;
* an invoice in the folder not in the ledger; one in the ledger with no document; one paid by head office;
* an invoice billed to the clinic's name before the acquisition; HST charged at the wrong rate;
  Quebec sales tax charged to an Ontario clinic; no HST registration number; a capital item booked
  to supplies; a year's subscription billed up front; a pharmacy invoice booked to medical supplies;
  a locum vet's invoice with no HST; a month-end accrual journal;
* a vendor whose "new banking details" letter was acted on, whose own statement shows that payment
  never arrived, and which lists an invoice the clinic never received;
* a lease that includes maintenance, billed for a service call; a lease that includes property tax
  and common costs, billed for them; CleanSlate billing consumables its contract includes;
* an invoice unpaid past its due date; a late-payment charge; new vendors.

Run it directly to write the folder somewhere you can look at it:

    uv run python tests/make_october.py some/folder
"""

from __future__ import annotations

import datetime as dt
import shutil
import sys
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

D = Decimal
ENTITY = "Harbourline Veterinary Group Inc."
CLINIC_LINE = "Harbourline Veterinary, Lakeshore Clinic"
ADDRESS = "Unit 3, 400 Quayside Row, Port Ashby, ON L9Z 4T2"
RIVERSIDE_LINE = "Harbourline Veterinary, Riverside Clinic"
RIVERSIDE_ADDRESS = "12 Mill Street, Port Ashby, ON L9Z 1K8"
OPERATING, PAYROLL, RIVERSIDE = "100-4471-882", "100-4471-890", "100-4471-917"
SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"

ACCOUNTS = {
    "1000": "Operating bank account", "1010": "Payroll bank account", "1100": "Card settlements clearing",
    "1110": "Undeposited funds", "1200": "Accounts receivable", "1300": "HST recoverable",
    "1900": "Due from head office", "2000": "Accounts payable", "2100": "Accrued liabilities",
    "2200": "Source deductions payable", "2210": "Net wages payable", "2300": "HST payable",
    "4900": "Interest income", "5010": "Medical supplies", "5020": "Lab fees", "5030": "Pharmaceuticals",
    "5100": "Wages and salaries", "5110": "Employer payroll costs", "5120": "Locum fees", "6100": "Rent",
    "6210": "Utilities", "6220": "Telephone and internet", "6300": "Repairs and maintenance",
    "6320": "Waste disposal", "6330": "Cleaning", "6340": "Linen", "6350": "Courier", "6360": "Office supplies",
    "6370": "Staff amenities", "6380": "Travel and parking", "6410": "Software", "6420": "Equipment lease",
    "6500": "Marketing", "6600": "Insurance", "6710": "Bank charges", "6720": "Merchant fees",
}

FRENCH_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
                 "octobre", "novembre", "décembre"]


def day(n: int) -> dt.date:
    return dt.date(2026, 10, n)


def hst(amount: str) -> str:
    return str((D(amount) * D("0.13")).quantize(D("0.01"), ROUND_HALF_UP))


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
    tax_number: str = "70000 0000 RT0001"                     # "" when the invoice shows none
    layout: str = "invoice"                                   # invoice, boxed, utility, credit, french, us
    bill_to: list[str] = field(default_factory=lambda: [ENTITY, CLINIC_LINE, ADDRESS, "Attn: Dana Whitfield, Controller"])
    in_ledger: bool = True                                    # entered in accounts payable
    posted: dt.date | None = None                             # the ledger date, when it is not the invoice date
    document: bool = True                                     # False: in the ledger, but no file at all
    photo: bool = False                                       # a phone photo (JPEG)
    scan: str = ""                                            # an image-only PDF of this name; bills sharing it share the file
    rotate: int = 0                                           # how far the scan is turned, in degrees
    file: str = ""
    tax_lines: list[tuple[str, str]] = field(default_factory=list)   # when more than one tax is printed
    terms: str = "Net 30"
    account_number: str = "2980 5290 631"                     # utility bills only

    @property
    def subtotal(self) -> Decimal:
        return sum((D(line[3]) for line in self.lines), D("0.00"))

    @property
    def total(self) -> Decimal:
        return self.subtotal + D(self.tax)


ATLAS_ORDER = [
    ("Exam gloves, nitrile, small, case of 1,000", 2, "89.50"), ("Exam gloves, nitrile, medium, case of 1,000", 3, "89.50"),
    ("Exam gloves, nitrile, large, case of 1,000", 2, "89.50"), ("Gauze sponges 4x4, case", 3, "45.25"),
    ("Cotton-tipped applicators, 6 in, box of 1,000", 2, "18.40"), ("Syringes 1 ml, luer slip, box of 100", 4, "16.90"),
    ("Syringes 3 ml, luer lock, box of 100", 4, "19.75"), ("Syringes 6 ml, luer lock, box of 50", 3, "17.20"),
    ("Hypodermic needles 22g x 1 in, box of 100", 4, "9.85"), ("Hypodermic needles 25g x 5/8 in, box of 100", 3, "9.85"),
    ("IV catheter 20g, box of 50", 1, "96.75"), ("IV extension set, 30 in, box of 50", 1, "64.30"),
    ("Lactated Ringer's 1 L bag, case of 12", 4, "38.90"), ("Sodium chloride 0.9% 1 L bag, case of 12", 3, "36.60"),
    ("Administration set, 60 drops/ml, box of 50", 1, "88.20"), ("Elastic bandage 3 in, box of 12", 2, "21.45"),
    ("Cast padding 3 in, box of 12", 2, "17.80"), ("Surgical drapes, fenestrated, box of 50", 1, "73.60"),
    ("Surgical caps, box of 100", 1, "14.95"), ("Face masks, procedure, box of 50", 6, "8.40"),
    ("Suture 3-0 nylon, box of 12", 2, "52.10"), ("Suture 2-0 PDS, box of 12", 1, "118.40"),
    ("Scalpel blades no. 15, box of 100", 1, "41.30"), ("Sharps container 5 qt", 4, "11.25"),
    ("Exam table paper, 21 in, case of 12", 1, "54.90"), ("Chlorhexidine scrub 4%, 4 L", 2, "46.70"),
    ("Ultrasound gel, 5 L", 1, "22.80"), ("Thermometer probe covers, box of 1,000", 1, "27.40"),
    ("Specimen cups, 120 ml, case of 100", 1, "31.65"), ("Urinary catheter, 8 Fr, box of 10", 2, "28.90"),
]
ATLAS_LINES = [(name, qty, price, str(D(price) * qty)) for name, qty, price in ATLAS_ORDER]
ATLAS_SUBTOTAL = sum(D(line[3]) for line in ATLAS_LINES)

BILLS = [
    # ---- contract vendors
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
    Bill("Lakeshore Property Holdings", "LPH-07119", day(15), "6100",
         [("2025 realty tax and common area costs, Unit 3", 1, "1,846.20", "1846.20")],
         tax=hst("1846.20"), tax_number="76261 6619 RT0001", layout="boxed", file="LakeshoreProperty_LPH-07119.pdf"),
    Bill("Brightline Equipment Leasing", "BEL-03664", day(19), "6300",
         [("Service call: DR-400 detector recalibration, 2.5 hours at 110.00", None, None, "275.00")],
         tax=hst("275.00"), tax_number="76111 2093 RT0001", file="Invoice_BEL-03664.pdf"),

    # ---- other vendors
    Bill("Fresh Linen Service", "FLS-03574", dt.date(2026, 9, 30), "6340",
         [("Linen and scrub service, weekly delivery", 2, "54.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="boxed", posted=day(2), file="FreshLinen_FLS-03574.pdf"),
    Bill("Harbour Insurance Brokers", "HIB-07720", day(2), "6600",
         [("Commercial property and liability, monthly instalment", 1, "2,210.00", "2210.00")],
         tax_label="Ontario RST 8%", tax="176.80", tax_number="78991 2208 RT0001", layout="boxed",
         file="HarbourInsurance_HIB-07720.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05002", day(5), "5010",
         [("Exam gloves, nitrile, case of 1,000", 8, "89.50", "716.00"), ("Gauze sponges 4x4, case", 4, "45.25", "181.00"),
          ("Scalpel blades no. 10, box of 100", 1, "41.30", "41.30"), ("Bandage wrap 4 in, case of 36", 1, "61.70", "61.70")],
         tax="130.00", tax_number="74473 6946 RT0001", file="Invoice_AAH-05002.pdf"),
    Bill("Midwest VetSurgical Supply LLC", "INV-77812", day(6), "5010",
         [("Surgical instrument set, spay pack, stainless", 2, "245.00", "490.00"),
          ("Needle holder, Mayo-Hegar 6 in", 3, "50.00", "150.00"),
          ("Shipping and handling, UPS to Canada", None, None, "45.00")],
         tax_label="Sales tax (export)", tax_number="", layout="us", in_ledger=False,
         terms="Wire transfer before shipment",
         bill_to=[ENTITY, CLINIC_LINE, ADDRESS, "Canada"], file="Midwest_INV-77812.pdf"),
    Bill("Paws & Print Marketing", "PPM-08650", day(6), "6500",
         [("Search ads management, October", 1, "1,200.00", "1200.00")],
         tax="156.00", tax_number="71509 5868 RT0001", layout="boxed", file="PawsAndPrint_PPM-08650.pdf"),
    Bill("Fresh Linen Service", "FLS-03580", day(7), "6340",
         [("Linen and scrub service, weekly delivery", 2, "54.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="boxed", file="FreshLinen_FLS-03580.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05009", day(7), "5010",
         [("Surgical gowns, sterile, case of 30", 3, "142.60", "427.80"), ("Isoflurane vaporizer service kit", 1, "389.99", "389.99"),
          ("Endotracheal tubes, assorted, box of 10", 5, "108.30", "541.50")],
         tax=hst("1359.29"), tax_number="74473 6946 RT0001", file="Invoice_AAH-05009.pdf"),
    Bill("Northline Pharma Wholesale", "NPW-07650", day(8), "5030",
         [("Carprofen 75 mg, 60 chewables", 6, "97.25", "583.50"), ("Isoflurane, 250 ml", 5, "118.00", "590.00"),
          ("Cephalexin 500 mg, bottle of 100", 5, "46.80", "234.00"), ("Rabies vaccine, 10 dose vial", 1, "92.50", "92.50")],
         tax="195.00", tax_number="85111 5484 RT0001", file="Invoice_NPW-07650.pdf"),
    Bill("Fresh Linen Service", "FLS-CN-0012", day(9), "6340",
         [("Credit for invoice FLS-03567, billed twice in September", 1, "108.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="credit", file="FreshLinen_credit_note.pdf"),
    Bill("Lakeview Glass & Door", "LGD-5521", day(9), "6300",
         [("Replace cracked entrance glass panel, supply and install", 1, "1,120.00", "1120.00")],
         tax=hst("1120.00"), tax_number="80144 7319 RT0001", layout="boxed", file="LakeviewGlass_LGD-5521.pdf"),
    Bill("QuickShip Courier", "QS-09010", day(12), "6350",
         [("Courier, lab samples to the reference lab, per shipment", 4, "15.25", "61.00")],
         tax="7.93", tax_number="80481 8839 RT0001", layout="boxed", file="QuickShip_QS-09010.pdf"),
    Bill("Clearwater Diagnostics Lab", "CDL-06150", day(13), "5020",
         [("Chemistry panel 17", 20, "54.00", "1080.00"), ("CBC with differential", 16, "28.50", "456.00"),
          ("Heartworm antigen", 8, "38.00", "304.00"), ("Fecal flotation", 5, "32.00", "160.00")],
         tax="260.00", tax_number="78270 8138 RT0001", photo=True, file="IMG_5120.jpg"),
    Bill("Desk & Supply Co.", "DS-08771", day(13), "6360",
         [("Copy paper, letter, case of 10 reams", 2, "54.90", "109.80"), ("Toner cartridge, reception printer", 1, "102.60", "102.60")],
         tax=hst("212.40"), tax_number="71302 5710 RT0001", layout="boxed",
         bill_to=["Lakeshore Animal Hospital", "Unit 3, 400 Quayside Row", "Port Ashby, ON L9Z 4T2"], file="DeskSupply_DS-08771.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05011", day(14), "5010",
         [("IV catheter 22g, box of 50", 6, "96.75", "580.50"), ("Isopropyl alcohol 70%, 4 L", 5, "22.60", "113.00"),
          ("Suture 3-0 PDS, box of 12", 0, None, "106.50")],
         tax="104.00", tax_number="74473 6946 RT0001", file="Invoice_AAH-05011.pdf"),
    Bill("Lakeshore Hydro", "LH-02540", day(14), "6210",
         [("Electricity, 11,550 kWh at $0.1212", None, None, "1400.00"), ("Delivery and regulatory charges", None, None, "100.00"),
          ("Late payment charge", None, None, "22.50")],
         tax_label="HST (13%)", tax="197.93", tax_number="75457 5471 RT0001", layout="utility",
         bill_to=[ENTITY, ADDRESS], file="LakeshoreHydro_bill_2026-10.pdf"),
    Bill("Vetronix Equipment Canada", "VX-40118", day(14), "5010",
         [("Tabletop autoclave, model VX-23, 23 litre", 1, "7,450.00", "7450.00"),
          ("Delivery, installation and validation run", 1, "500.00", "500.00")],
         tax=hst("7950.00"), tax_number="83301 6624 RT0001", file="Invoice_VX-40118.pdf"),
    Bill("Port Ashby Locksmith", "PAL-118", day(15), "6300",
         [("Rekey rear door and drug cabinet locks, 6 keys cut", None, None, "340.71")],
         tax=hst("340.71"), tax_number="", photo=True, file="IMG_5203.jpg",
         bill_to=["Harbourline Vet, Lakeshore", "400 Quayside Row Unit 3"]),
    Bill("Port Ashby Pest Control", "PAPC-7781", day(15), "6300",
         [("Monthly pest control service, October", None, None, "165.00")],
         tax=hst("165.00"), document=False),
    Bill("Metro Gas Distribution", "MG-03254", day(16), "6210",
         [("Natural gas, 548 m3 at $0.4120, September usage", None, None, "225.78"), ("Monthly customer charge", None, None, "24.00")],
         tax_label="HST (13%)", tax=hst("249.78"), tax_number="82838 7758 RT0001", layout="utility",
         bill_to=[ENTITY, ADDRESS], account_number="2544 7773 598", scan="scan0031.pdf", rotate=90),
    Bill("Northline Pharma Wholesale", "NPW-07658", day(19), "5010",          # pharmaceuticals, booked to medical supplies
         [("Meloxicam oral suspension 1.5 mg/ml, 100 ml", 4, "38.40", "153.60"), ("Maropitant 10 mg/ml, 20 ml", 3, "142.75", "428.25"),
          ("Amoxicillin-clavulanate 250 mg, 100 tablets", 5, "71.37", "356.85"), ("Buprenorphine 0.3 mg/ml, 10 ml", 2, "180.01", "360.02")],
         tax=hst("1298.72"), tax_number="85111 5484 RT0001", file="Invoice_NPW-07658.pdf"),
    Bill("QuickShip Courier", "QS-09022", day(19), "6350",
         [("Courier, lab samples to the reference lab, per shipment", 3, "15.25", "45.75")],
         tax=hst("45.75"), tax_number="80481 8839 RT0001", layout="boxed", scan="scan0027.pdf"),
    Bill("Fournitures Vétérinaires Laurier inc.", "FVL-2210", day(20), "5010",
         [("Seringues 3 ml, luer lock, boîte de 100", 10, "19,50", "195.00"),
          ("Aiguilles hypodermiques 22g, boîte de 100", 10, "9,75", "97.50"),
          ("Pansements adhésifs 7,5 cm, boîte de 12", 6, "21,25", "127.50")],
         tax_label="TPS et TVQ", tax="62.90", tax_number="TPS 76540 2281 RT0001 / TVQ 1224098817 TQ0001", layout="french",
         tax_lines=[("TPS (5 %)", "21.00"), ("TVQ (9,975 %)", "41.90")],
         bill_to=[ENTITY, "Clinique vétérinaire Lakeshore", ADDRESS], file="Facture_FVL-2210.pdf"),
    Bill("Fresh Linen Service", "FLS-03588", day(21), "6340",
         [("Linen and scrub service, weekly delivery", 2, "54.00", "108.00")],
         tax="14.04", tax_number="78557 2481 RT0001", layout="boxed", file="FreshLinen_FLS-03588.pdf"),
    Bill("TelNorth Communications", "TN-06270", day(21), "6220",
         [("Business phone and internet, October", None, None, "289.00")],
         tax_label="HST (13%)", tax="37.57", tax_number="71151 1725 RT0001", layout="utility",
         bill_to=[ENTITY, ADDRESS], account_number="3834 6954 682", file="TelNorth_bill_2026-10.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05015", day(21), "5010", ATLAS_LINES,
         tax=hst(str(ATLAS_SUBTOTAL)), tax_number="74473 6946 RT0001", file="Invoice_AAH-05015.pdf"),
    Bill("Northside HVAC Services", "HV-2231", day(20), "6300",
         [("Furnace inspection and filter change", 1, "640.00", "640.00")],
         tax="83.20", tax_number="81234 5678 RT0001", layout="boxed", file="Northside_HVAC_HV-2231.pdf"),
    Bill("Clearwater Diagnostics Lab", "CDL-06162", day(22), "5020",
         [("Chemistry panel 17", 12, "54.00", "648.00"), ("CBC with differential", 10, "28.50", "285.00"),
          ("Urinalysis, complete", 5, "49.40", "247.00")],
         tax=hst("1180.00"), tax_number="78270 8138 RT0001", terms="2% 10 days, net 30", file="Invoice_CDL-06162.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-CM-0412", day(23), "5010",
         [("Return of 2 cases exam gloves, nitrile, under RMA 5531", 2, "89.50", "179.00")],
         tax=hst("179.00"), tax_number="74473 6946 RT0001", layout="credit", file="Atlas_credit_AAH-CM-0412.pdf"),
    Bill("QuickShip Courier", "QS-09031", day(26), "6350",
         [("Courier, lab samples to the reference lab, per shipment", 5, "15.25", "76.25")],
         tax=hst("76.25"), tax_number="80481 8839 RT0001", layout="boxed", scan="scan0027.pdf"),
    Bill("VetCompendium Online", "VC-2026-1187", day(26), "6410",
         [("Annual subscription, Nov 1, 2026 to Oct 31, 2027", 1, "1,188.00", "1188.00")],
         tax=hst("1188.00"), tax_number="79012 4410 RT0001", terms="Due on receipt", file="VetCompendium_VC-2026-1187.pdf"),
    Bill("Dr. Michelle Chen, DVM", "MC-2026-10", day(26), "5120",
         [("Locum veterinary services, Oct 17 and 18", 2, "950.00", "1900.00"),
          ("Locum veterinary services, Oct 24", 1, "950.00", "950.00")],
         tax_label="GST/HST: not registered", tax_number="", file="Locum_Chen_October.pdf",
         bill_to=[ENTITY, CLINIC_LINE, ADDRESS]),
    Bill("Paws & Print Marketing", "PPM-08667", day(27), "6500",
         [("Flyers, fall vaccine clinic, 2,500 printed and delivered", 1, "450.00", "450.00")],
         tax="63.00", tax_number="71509 5868 RT0001", layout="boxed", file="PawsAndPrint_PPM-08667.pdf"),   # 14%, not 13%
    Bill("Atlas Animal Health Distribution", "AAH-05023", day(27), "5010",       # the file came through empty
         [("Exam gloves, nitrile, case of 1,000", 4, "89.50", "358.00"), ("Gauze sponges 4x4, case", 2, "45.25", "90.50"),
          ("Scalpel blades no. 10, box of 100", 1, "63.50", "63.50")],
         tax=hst("512.00"), tax_number="74473 6946 RT0001", file="Invoice_AAH-05023.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05019", day(29), "5010",
         [("Isoflurane vaporizer O-ring kit", 2, "84.00", "168.00"), ("Pulse oximeter clip sensor", 2, "246.00", "492.00"),
          ("Blood pressure cuff set, veterinary", 1, "240.00", "240.00")],
         tax=hst("900.00"), tax_number="74473 6946 RT0001", in_ledger=False, file="Invoice_AAH-05019.pdf"),

    # ---- in the folder but not October's
    Bill("QF Plumbing", "QF-1182", dt.date(2026, 9, 9), "6300",
         [("Emergency drain repair, treatment room 2", 1, "1,275.00", "1275.00")],
         tax="165.75", tax_number="79555 0101 RT0001", layout="boxed", in_ledger=False, file="QF_Plumbing_QF-1182.pdf"),
    Bill("Atlas Animal Health Distribution", "AAH-05007", day(9), "5010",
         [("Exam gloves, nitrile, case of 1,000", 5, "89.50", "447.50"), ("Scalpel blades no. 10, box of 100", 1, "52.50", "52.50")],
         tax="65.00", tax_number="74473 6946 RT0001", in_ledger=False,
         bill_to=[ENTITY, RIVERSIDE_LINE, RIVERSIDE_ADDRESS, "Attn: Accounts"],
         file="Invoice_AAH-05007.pdf"),
    Bill("QuickShip Courier", "QS-08970", dt.date(2026, 8, 20), "6350",
         [("Courier, lab samples to the reference lab, per shipment", 3, "15.25", "45.75")],
         tax="5.95", tax_number="80481 8839 RT0001", layout="boxed", in_ledger=False, file="QuickShip_QS-08970.pdf"),
    Bill("Lakeshore Property Holdings", "LPH-07131", dt.date(2026, 11, 1), "6100",
         [("Base rent, Unit 3, 400 Quayside Row, November 2026", 1, "6,200.00", "6200.00")],
         tax="806.00", tax_number="76261 6619 RT0001", layout="boxed", in_ledger=False, file="LakeshoreProperty_LPH-07131.pdf"),
]


def bill(number: str) -> Bill:
    return next(b for b in BILLS if b.number == number)


# --------------------------------------------------------------------------- ledger and bank


@dataclass
class Entry:
    date: dt.date
    source: str
    payee: str
    memo: str
    legs: list[tuple[str, str, str]]          # (account, debit, credit)
    tag: str = ""                             # lets another entry's memo name this one's number
    number: str = ""


def _ledger_entries() -> list[Entry]:
    entries: list[Entry] = []

    def add(date, source, payee, memo, legs, tag=""):
        legs = [(account, debit, credit) for account, debit, credit in legs if D(debit or "0") or D(credit or "0")]
        entries.append(Entry(date, source, payee, memo, legs, tag))

    def invoice(b: Bill, date: dt.date | None = None, tag: str = "") -> None:
        when = date or b.posted or b.date
        if b.layout == "credit":
            add(when, "AP", b.vendor, f"Credit note {b.number}", [
                ("2000", str(b.total), ""), (b.account, "", str(b.subtotal)), ("1300", "", b.tax)], tag)
        elif "RST" in b.tax_label:
            add(when, "AP", b.vendor, f"Invoice {b.number}", [
                (b.account, str(b.total), ""), ("2000", "", str(b.total))], tag)
        else:
            add(when, "AP", b.vendor, f"Invoice {b.number}", [
                (b.account, str(b.subtotal), ""), ("1300", b.tax, ""), ("2000", "", str(b.total))], tag)

    def pay(n: int, payee: str, amount: str, memo: str) -> None:
        add(day(n), "PMT", payee, memo, [("2000", amount, ""), ("1000", "", amount)])

    def deposit(date: dt.date, payer: str, memo: str, amount: str, clearing: str = "1100") -> None:
        add(date, "DEP", payer, memo, [("1000", amount, ""), (clearing, "", amount)])

    for b in BILLS:
        if b.in_ledger:
            invoice(b, tag="first-cleanslate" if b.number == "CS-05318" else "")
    invoice(bill("CS-05318"), day(2), tag="second-cleanslate")             # entered twice ...
    add(day(5), "GJ", "CleanSlate Janitorial Services", "Reverse {second-cleanslate}: invoice CS-05318 entered twice", [
        ("2000", "1135.65", ""), ("6330", "", "1005.00"), ("1300", "", "130.65")])  # ... and reversed
    invoice(bill("QS-09010"), day(13))                                     # entered twice, not reversed

    pay(1, "Lakeshore Property Holdings", "7006.00", "EFT, invoice LPH-07102")
    pay(5, "MedWaste Solutions Canada", "463.30", "EFT, invoice MW-05083")
    pay(5, "Northline Pharma Wholesale", "2221.02", "EFT, invoice NPW-07636")
    pay(6, "Atlas Animal Health Distribution", "2330.51", "EFT, invoice AAH-04980")
    pay(6, "PawPrint Practice Software Ltd.", "2022.70", "EFT, invoice PP-03120")
    pay(7, "TelNorth Communications", "326.57", "Pre-authorized debit, invoice TN-06238")
    pay(8, "Brightline Equipment Leasing", "1288.20", "EFT, invoice BEL-03651")
    pay(8, "CleanSlate Janitorial Services", "1135.65", "EFT, invoice CS-05318")
    pay(9, "Paws & Print Marketing", "774.05", "EFT, invoice PPM-08638")
    pay(9, "Fresh Linen Service", "122.04", "EFT, invoice FLS-03574")
    pay(13, "Paws & Print Marketing", "1356.00", "EFT, invoice PPM-08650")
    pay(13, "Lakeview Glass & Door", "1265.60", "Cheque 1045, invoice LGD-5521")      # the bank clears it at 1,625.60
    pay(14, "Clearwater Diagnostics Lab", "1821.28", "EFT, invoice CDL-06138")
    pay(14, "Harbour Insurance Brokers", "2386.80", "EFT, invoice HIB-07720")
    pay(15, "Atlas Animal Health Distribution", "1130.00", "EFT, invoice AAH-05002")
    pay(16, "Northline Pharma Wholesale", "1695.00", "EFT, invoice NPW-07650")
    pay(16, "Port Ashby Locksmith", "385.00", "Cheque 1044, invoice PAL-118")
    pay(20, "QuickShip Courier", "68.93", "EFT, invoice QS-09010")
    pay(21, "Atlas Animal Health Distribution", "1563.00", "EFT, invoice AAH-05009")      # the bank paid 1,536.00
    pay(22, "Lakeshore Hydro", "1720.43", "EFT, invoice LH-02540")
    pay(23, "Fresh Linen Service", "122.04", "EFT, invoices FLS-03580 and FLS-03588 less credit FLS-CN-0012")
    pay(26, "Vetronix Equipment Canada", "8983.50", "EFT, invoice VX-40118")
    pay(26, "Port Ashby Pest Control", "186.45", "Pre-authorized debit, invoice PAPC-7781")
    pay(27, "Northline Pharma Wholesale", "1467.55", "EFT, invoice NPW-07658")
    pay(28, "Metro Gas Distribution", "282.25", "Pre-authorized debit, bill MG-03254")
    pay(28, "Dr. Michelle Chen, DVM", "2850.00", "Cheque 1046, locum invoice MC-2026-10")   # outstanding at month-end
    pay(29, "QuickShip Courier", "137.86", "EFT, invoices QS-09022 and QS-09031")
    pay(29, "Clearwater Diagnostics Lab", "1306.73", "EFT, invoice CDL-06162")             # 2% discount taken, not booked
    pay(30, "Atlas Animal Health Distribution", "904.00", "EFT, invoice AAH-05011")          # in transit at month-end

    # Paid without going through payables.
    add(day(9), "PMT", "Midwest VetSurgical Supply LLC", "Wire, invoice INV-77812, USD 685.00 at 1.3845", [
        ("5010", "948.38", ""), ("1000", "", "948.38")])
    add(day(19), "PMT", "Dr. A. Patel (employee)", "Expense claim, October: office supplies, staff room, parking", [
        ("6360", "74.99", ""), ("6370", "122.32", ""), ("6380", "24.00", ""), ("1300", "13.86", ""), ("1000", "", "235.17")])
    add(day(28), "GJ", "VetCompendium Online", "Invoice VC-2026-1187 paid by head office", [
        ("2000", "1342.44", ""), ("1900", "", "1342.44")])

    # Journals with a source code September's export did not have.
    add(day(2), "GJ", "Kestrel Commercial Bank", "September bank charges and interest per reconciliation", [
        ("6710", "42.50", ""), ("6720", "1894.27", ""), ("4900", "", "18.44"), ("1000", "", "1918.33")])
    add(day(2), "GJ", "Clearwater Diagnostics Lab", "Correct invoice CDL-06120 to the invoice amount", [
        ("2000", "500.00", ""), ("5020", "", "442.48"), ("1300", "", "57.52")])
    add(day(31), "GJ", "Lakeshore Hydro", "Accrue October electricity, bill not yet received", [
        ("6210", "1500.00", ""), ("2100", "", "1500.00")])

    for n, amount in SETTLEMENTS:
        if n == 13:
            deposit(day(10), "Kestrel Merchant Services", "Card settlement, Saturday batch", "7236.40")
            deposit(day(13), "Kestrel Merchant Services", "Card settlement", str(D(amount) - D("7236.40")))
        elif n == 15:
            deposit(day(15), "Kestrel Merchant Services", "Card settlement", "5000.00")
            add(day(15), "DEP", "Kestrel Merchant Services", "Chargeback, card settlement", [("1100", "120.00", ""), ("1000", "", "120.00")])
        else:
            deposit(day(n), "Kestrel Merchant Services", "Card settlement", amount)
    deposit(day(30), "Kestrel Merchant Services", "Card settlement", "7600.00")             # reaches the bank Nov 2
    for n, amount in ((2, "640.00"), (9, "512.35"), (16, "705.10"), (23, "488.90"), (27, "318.75")):
        deposit(day(n), "Counter deposit", "Cash and cheques", amount, clearing="1110")    # the 27th never reaches the bank
    deposit(day(7), "Pawsure Pet Insurance", "Claim 88560, Rosie (Bell)", "1800.00", clearing="1200")
    deposit(day(7), "Pawsure Pet Insurance", "Claim 88571, Otis (Haddad)", "1200.00", clearing="1200")
    deposit(day(21), "Pawsure Pet Insurance", "Claim 88602, Coco (Lindqvist)", "950.00", clearing="1200")
    deposit(day(22), "M. Singh (client)", "Account payment by Interac e-Transfer", "260.00", clearing="1200")
    add(day(20), "PMT", "T. Okafor (client)", "Refund, cancelled appointment", [("1200", "85.00", ""), ("1000", "", "85.00")])

    for n, amount in ((8, "38600.00"), (22, "39100.00"), (29, "3000.00")):
        add(day(n), "TRF", "Transfer to payroll account", "Payroll funding", [("1010", amount, ""), ("1000", "", amount)])
    add(day(23), "TRF", "Harbourline Veterinary Group, head office", "Funding for the autoclave purchase", [
        ("1000", "10000.00", ""), ("1900", "", "10000.00")])
    add(day(27), "TRF", "Harbourline Veterinary Group, head office", "Cash sweep to group concentration account", [
        ("1900", "15000.00", ""), ("1000", "", "15000.00")])
    add(day(29), "PMT", "Receiver General", "GST/HST return, quarter ended September 30", [
        ("2300", "9846.30", ""), ("1000", "", "9846.30")])

    add(day(8), "PAY", "Payroll service", "Payroll journal, pay date Oct 9", [
        ("5100", "36000.00", ""), ("5110", "2600.00", ""), ("2210", "", "26700.00"), ("2200", "", "11900.00")])
    add(day(9), "PAY", "Payroll service", "Net pay by direct deposit", [("2210", "26700.00", ""), ("1010", "", "26700.00")])
    add(day(15), "PAY", "Receiver General", "Source deductions for September", [("2200", "23855.61", ""), ("1010", "", "23855.61")])
    add(day(22), "PAY", "Payroll service", "Payroll journal, pay date Oct 23", [
        ("5100", "36500.00", ""), ("5110", "2600.00", ""), ("2210", "", "27000.00"), ("2200", "", "12100.00")])
    add(day(23), "PAY", "Payroll service", "Net pay by direct deposit", [("2210", "27000.00", ""), ("1010", "", "27000.00")])
    add(day(27), "PAY", "WSIB", "WSIB premium, October", [("5110", "1284.60", ""), ("1010", "", "1284.60")])  # paid from 1000
    add(day(29), "PAY", "Payroll service", "Payroll journal, bonus run, pay date Oct 30", [
        ("5100", "4000.00", ""), ("5110", "260.00", ""), ("2210", "", "2780.00"), ("2200", "", "1480.00")])
    add(day(30), "PAY", "Payroll service", "Net pay by direct deposit, bonus run", [("2210", "2780.00", ""), ("1010", "", "2780.00")])

    entries.sort(key=lambda e: e.date)
    numbers = {}
    for index, entry in enumerate(entries):
        entry.number = f"JE-{4210 + index}"
        if entry.tag:
            numbers[entry.tag] = entry.number
        debits = sum(D(debit or "0") for _, debit, _ in entry.legs)
        credits = sum(D(credit or "0") for _, _, credit in entry.legs)
        assert debits == credits, f"{entry.memo} does not balance: {debits} against {credits}"
    for entry in entries:
        for tag, number in numbers.items():
            entry.memo = entry.memo.replace("{" + tag + "}", number)
    return entries


# Card settlements on the operating statement, one per business day. Thanksgiving Monday (Oct 12)
# is a bank holiday, so the 13th carries the Saturday batch too; the 15th is net of a chargeback.
SETTLEMENTS: list[tuple[int, str]] = [
    (1, "8214.66"), (2, "6402.18"), (5, "13388.41"), (6, "7015.27"), (7, "6550.92"), (8, "7118.04"), (9, "6890.33"),
    (13, "21437.15"), (14, "7342.88"), (15, "4880.00"), (16, "6725.19"), (19, "12306.57"), (20, "6118.42"),
    (21, "7204.36"), (22, "7811.09"), (23, "6633.70"), (26, "13092.85"), (27, "6940.12"), (28, "7377.64"), (29, "8405.26"),
]

# (day, description, signed amount: negative is a withdrawal)
OPERATING_LINES: list[tuple[int, str, str]] = [
    (1, "EFT PAYMENT LAKESHORE PROPERTY HOLDI", "-7006.00"),
    (2, "PRE-AUTHORIZED DEBIT TELNORTH COMMUNICATIO", "-326.57"), (2, "BRANCH DEPOSIT", "640.00"),
    (5, "EFT PAYMENT MEDWASTE SOLUTIONS CANAD", "-463.30"), (5, "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-2221.02"),
    (6, "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-2330.51"), (6, "EFT PAYMENT PAWPRINT PRACTICE SOFTWA", "-2022.70"),
    (7, "EFT DEPOSIT PAWSURE PET INS", "3000.00"),
    (8, "EFT PAYMENT BRIGHTLINE EQUIPMENT LEA", "-1288.20"), (8, "EFT PAYMENT CLEANSLATE JANITORIAL SE", "-1135.65"),
    (8, "TRANSFER TO 100-4471-890", "-38600.00"),
    (9, "EFT PAYMENT PAWS & PRINT MARKETING", "-774.05"), (9, "EFT PAYMENT FRESH LINEN SERVICE", "-122.04"),
    (9, "BRANCH DEPOSIT", "312.35"), (9, "ATM DEPOSIT", "200.00"),                               # one counter deposit, in two
    (9, "WIRE PAYMENT MIDWEST VETSURGICAL", "-948.38"), (9, "OUTGOING WIRE FEE", "-30.00"),
    (13, "EFT PAYMENT PAWS & PRINT MARKETING", "-1356.00"),
    (14, "EFT PAYMENT PAWS & PRINT MARKETING", "-1356.00"),                                   # paid twice
    (14, "EFT PAYMENT CLEARWATER DIAGNOSTICS L", "-1821.28"), (14, "EFT PAYMENT HARBOUR INSURANCE BROKER", "-2386.80"),
    (15, "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-1130.00"),
    (16, "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-1695.00"), (16, "BRANCH DEPOSIT", "705.10"),
    (19, "DEBIT ADJUSTMENT", "-250.00"), (19, "EFT PAYMENT PATEL A", "-235.17"),
    (20, "DEBIT ADJUSTMENT REVERSAL", "250.00"), (20, "EFT PAYMENT QUICKSHIP COURIER", "-68.93"),
    (20, "EFT REFUND OKAFOR T", "-85.00"), (20, "CHEQUE 1045", "-1625.60"),                     # written for 1,265.60
    (20, "RETURNED ITEM NSF", "-425.00"), (20, "NSF ITEM CHARGE", "-45.00"),
    (21, "EFT DEPOSIT PAWSURE PET INS", "950.00"), (21, "CHEQUE 1044", "-385.00"),
    (21, "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-1536.00"),                                 # booked as 1,563.00
    (22, "EFT PAYMENT LAKESHORE HYDRO", "-1720.43"), (22, "TRANSFER TO 100-4471-890", "-39100.00"),
    (22, "INTERAC E-TRANSFER RECEIVED SINGH M", "260.00"),
    (23, "EFT PAYMENT FRESH LINEN SERVICE", "-122.04"), (23, "BRANCH DEPOSIT", "488.90"),
    (23, "TRANSFER FROM 100-4471-801 HARBOURLINE GRP", "10000.00"),
    (26, "DEPOSIT", "2500.00"),                                                                # nobody knows what this is
    (26, "EFT PAYMENT VETRONIX EQUIPMENT CA", "-8983.50"), (26, "PRE-AUTHORIZED DEBIT PORT ASHBY PEST", "-186.45"),
    (27, "TRANSFER TO 100-4471-801 HARBOURLINE GRP", "-15000.00"),
    (27, "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-1467.55"), (27, "WSIB PREMIUM PAYMENT", "-1284.60"),
    (28, "EFT DEPOSIT PAWSURE PET INS", "1140.00"), (28, "PRE-AUTHORIZED DEBIT METRO GAS DISTRIB", "-282.25"),
    (29, "EFT PAYMENT QUICKSHIP COURIER", "-137.86"), (29, "EFT PAYMENT CLEARWATER DIAGNOSTICS L", "-1306.73"),
    (29, "RECEIVER GENERAL GST/HST PMT", "-9846.30"), (29, "TRANSFER TO 100-4471-890", "-3000.00"),
    (30, "MONTHLY ACCOUNT FEE", "-42.50"), (30, "INTEREST CREDIT", "15.20"), (30, "MERCHANT SERVICES FEES", "-1750.00"),
]
OPERATING_LINES = sorted(OPERATING_LINES + [(n, "MERCHANT SETTLEMENT KMS", amount) for n, amount in SETTLEMENTS],
                         key=lambda line: line[0])

PAYROLL_LINES: list[tuple[int, str, str]] = [
    (8, "TRANSFER FROM 100-4471-882", "38600.00"), (9, "PAYROLL DIRECT DEPOSIT", "-26700.00"),
    (13, "PAYROLL DEPOSIT RETURNED", "1184.62"), (14, "EFT PAYMENT NGUYEN J", "-1184.62"),
    (15, "RECEIVER GENERAL PAYROLL DED", "-23855.61"), (22, "TRANSFER FROM 100-4471-882", "39100.00"),
    (23, "PAYROLL DIRECT DEPOSIT", "-27000.00"), (23, "PINECREST PAYROLL SVC FEES", "-248.60"),
    (29, "TRANSFER FROM 100-4471-882", "3000.00"), (30, "PAYROLL DIRECT DEPOSIT", "-2780.00"),
]
RIVERSIDE_LINES: list[tuple[int, str, str]] = [
    (1, "EFT PAYMENT MILL STREET PROPERTIES", "-5400.00"), (1, "MERCHANT SETTLEMENT KMS", "5112.40"),
    (2, "MERCHANT SETTLEMENT KMS", "4388.15"), (5, "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-1874.22"),
    (5, "MERCHANT SETTLEMENT KMS", "9020.66"), (8, "TRANSFER TO 100-4471-921", "-27400.00"),
    (9, "BRANCH DEPOSIT", "418.00"), (13, "MERCHANT SETTLEMENT KMS", "13310.08"),
    (16, "EFT PAYMENT NORTHLINE PHARMA WHOLESA", "-1206.90"), (19, "MERCHANT SETTLEMENT KMS", "8805.31"),
    (22, "TRANSFER TO 100-4471-921", "-27900.00"), (26, "MERCHANT SETTLEMENT KMS", "9654.20"),
    (30, "MONTHLY ACCOUNT FEE", "-42.50"), (30, "MERCHANT SERVICES FEES", "-1102.35"),
]
# First business day of November on the operating account, from the bank's website.
NOVEMBER_LINES: list[tuple[dt.date, str, str]] = [
    (dt.date(2026, 11, 2), "EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "-904.00"),
    (dt.date(2026, 11, 2), "MERCHANT SETTLEMENT KMS", "7600.00"),
    (dt.date(2026, 11, 2), "MERCHANT SETTLEMENT KMS", "3118.40"),
    (dt.date(2026, 11, 2), "EFT PAYMENT LAKESHORE PROPERTY HOLDI", "-7006.00"),
]
OPENING = {"1000": D("49084.28"), "1010": D("24425.46")}
BANK_OPENING = {OPERATING: D("47165.95"), PAYROLL: D("24425.46"), RIVERSIDE: D("38210.77")}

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
6. Northline changed banks. Their letter is in the folder. I updated their details and paid NPW-07658 on the 27th.
7. MedWaste finally sent the amendment for the 410. It's in the folder too.
8. A client cheque from R. Haddad (425.00) bounced on the 20th. I haven't booked it yet.
9. Head office paid our VetCompendium renewal, so there's no payment from our account for it.
10. The landlord's tax and common area bill: I've asked them about it and haven't paid it.
11. Dr. Patel's expense claim is in there. She lost the parking receipt.
12. I added the first day of November from the bank's website so you can see Friday's items went through.
13. November's rent invoice came early, so I put it in as well.

Thanks,
Dana"""


# --------------------------------------------------------------------------- writing the files


def _money(value) -> str:
    return f"{abs(D(str(value))):,.2f}"


def _money_fr(value) -> str:
    return f"{abs(D(str(value))):,.2f}".replace(",", " ").replace(".", ",")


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
    for entry in entries:
        for account, debit, credit in entry.legs:
            sheet.append([dt.datetime.combine(entry.date, dt.time()), entry.number, entry.source, account, ACCOUNTS[account],
                          entry.payee, entry.memo, float(debit) if debit else None, float(credit) if credit else None])
    legend = book.create_sheet("Source codes")
    for row in (["Source", "Meaning"], ["AP", "Purchase invoice entered"], ["PMT", "Payment from the operating account"],
                ["DEP", "Deposit to the operating account"], ["TRF", "Transfer between accounts"], ["PAY", "Payroll"],
                ["GJ", "General journal"]):
        legend.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(str(path))
    return entries


def write_statement(path: Path, label: str, account: str, lines: list[tuple[int, str, str]],
                    address: str = ADDRESS, per_page: int = 22) -> Decimal:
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
        pdf.drawString(46, y, address)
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
            assert balance >= 0, f"{label} account overdrawn on Oct {n}"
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


def write_activity_csv(path: Path, opening: Decimal) -> None:
    """The bank website's download of recent activity: one row per transaction, newest balance last."""
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    balance = opening
    with path.open("w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(["Account Number", "Transaction Date", "Description", "Withdrawals", "Deposits", "Balance"])
        for date, description, amount in NOVEMBER_LINES:
            value = D(amount)
            balance += value
            out.writerow([OPERATING, date.strftime("%m/%d/%Y"), description,
                          f"{-value:.2f}" if value < 0 else "", f"{value:.2f}" if value > 0 else "", f"{balance:.2f}"])


def _long_date(date: dt.date, french: bool = False) -> str:
    if french:
        return f"{date.day} {FRENCH_MONTHS[date.month - 1]} {date.year}"
    return f"{date:%B} {date.day}, {date.year}"


def write_bill(path: Path, b: Bill) -> None:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=letter)
    if b.layout == "utility":
        _utility_bill(pdf, b)
    elif b.layout == "boxed":
        _boxed_bill(pdf, b)
    else:
        _standard_bill(pdf, b)
    pdf.save()


def _utility_bill(pdf, b: Bill) -> None:
    due = b.date + dt.timedelta(days=30)
    y = 730
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(60, y, b.vendor)
    pdf.setFont("Helvetica", 10)
    y -= 26
    pdf.drawString(60, y, "Your bill")
    y -= 20
    pdf.drawString(60, y, f"Account number: {b.account_number}")
    pdf.drawString(330, y, "Service address")
    y -= 14
    pdf.drawString(60, y, f"Bill number: {b.number}")
    pdf.drawString(330, y, b.bill_to[0])
    y -= 14
    pdf.drawString(60, y, f"Billing date: {b.date.isoformat()}")
    pdf.drawString(330, y, b.bill_to[1])
    y -= 14
    pdf.drawString(60, y, f"Pay by: {due.isoformat()}")
    y -= 26
    pdf.drawString(60, y, "Charges this period")
    for description, _, _, amount in b.lines:
        y -= 16
        pdf.drawString(60, y, description)
        pdf.drawRightString(540, y, _money(amount))
    y -= 18
    pdf.drawString(60, y, "Current charges")
    pdf.drawRightString(540, y, _money(b.subtotal))
    y -= 14
    pdf.drawString(60, y, f"{b.tax_label}, reg. {b.tax_number}")
    pdf.drawRightString(540, y, _money(b.tax))
    y -= 16
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(60, y, "Total amount due")
    pdf.drawRightString(540, y, f"${_money(b.total)}")
    pdf.setFont("Helvetica", 8)
    pdf.drawString(60, 80, "Pre-authorized and EFT payments are accepted. Late payments are charged 1.5% a month.")
    pdf.showPage()


def _boxed_bill(pdf, b: Bill) -> None:
    due = b.date + dt.timedelta(days=30)
    y = 730
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(60, y, b.vendor)
    pdf.setFont("Helvetica", 10)
    y -= 16
    pdf.drawString(60, y, f"GST/HST no. {b.tax_number}")
    y -= 30
    pdf.drawString(60, y, f"Invoice # {b.number}")
    pdf.drawString(330, y, "Customer")
    rows = [(f"Date {b.date:%b} {b.date.day}, {b.date.year}", b.bill_to[0]),
            (f"Terms Net 30, due {due:%b} {due.day}, {due.year}", ", ".join(b.bill_to[1:2]) + ","),
            ("", b.bill_to[2] if len(b.bill_to) > 2 else "")]
    for left, right in rows:
        y -= 15
        pdf.drawString(60, y, left)
        pdf.drawString(330, y, right)
    y = _table(pdf, y - 34, ("Item", "Qty", "Rate", "Line total"), b.lines)
    labels = ("Net amount", f"Tax ({b.tax_label})" if "HST" in b.tax_label else b.tax_label, "Balance due")
    _totals(pdf, y, b, labels)
    _footer(pdf, ["Please pay by EFT to the account on file and quote the invoice number. Terms: net 30 days.",
                  "All amounts are in Canadian dollars."])
    pdf.showPage()


def _standard_bill(pdf, b: Bill, per_page: int = 22) -> None:
    french, us, credit = b.layout == "french", b.layout == "us", b.layout == "credit"
    if french:
        title, to_label, number_label = "FACTURE", "Facturer à", "Numéro de facture"
        headers = ("Description", "Qté", "Prix unitaire", "Montant")
        labels = ("Sous-total", "", "Total à payer")
        footer = ["Payable par virement électronique. Modalités : net 30 jours.", "Tous les montants sont en dollars canadiens."]
    elif us:
        title, to_label, number_label = "INVOICE", "Sold to", "Invoice No."
        headers = ("Item", "Qty", "Unit price", "Amount")
        labels = ("Subtotal", b.tax_label, "Total due (USD)")
        footer = ["All amounts are in US dollars. Wire to: First Lakes Bank, Columbus OH, ABA 044000037, acct 6620194418.",
                  "Midwest VetSurgical Supply LLC, 2210 Industrial Pkwy, Columbus, OH 43219, USA."]
    else:
        title = "CREDIT NOTE" if credit else "INVOICE"
        to_label, number_label = "Bill to", "Credit note number" if credit else "Invoice number"
        headers = ("Description", "Qty", "Unit price", "Amount")
        labels = ("Subtotal", b.tax_label, "Total credit" if credit else "Total due")
        footer = ["Please pay by EFT to the account on file and quote the invoice number. "
                  f"Terms: {b.terms.lower() if b.terms != 'Net 30' else 'net 30 days'}.",
                  "All amounts are in Canadian dollars."]
    due = b.date + dt.timedelta(days=30)
    if french:
        rows = [f"{number_label} : {b.number}", f"Date de facture : {_long_date(b.date, True)}",
                f"Échéance : {_long_date(due, True)}", b.tax_number]
    elif us:
        rows = [f"{number_label}: {b.number}", f"Invoice Date: {_long_date(b.date)}", f"Terms: {b.terms}",
                "Customer No.: HVG-0211"]
    else:
        rows = [f"{number_label}: {b.number}", f"Invoice date: {_long_date(b.date)}",
                f"Due date: {_long_date(due)}" if b.terms in ("Net 30", "2% 10 days, net 30") else f"Terms: {b.terms}"]
        if b.terms not in ("Net 30", "Due on receipt"):
            rows.append(f"Terms: {b.terms}")
        if b.tax_number:
            rows.append(f"HST registration: {b.tax_number}")
    pages = [b.lines[i:i + per_page] for i in range(0, len(b.lines), per_page)]
    for index, chunk in enumerate(pages, 1):
        y = 730
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawString(60, y, b.vendor)
        if len(pages) > 1:
            pdf.setFont("Helvetica", 9)
            pdf.drawRightString(540, y, f"Page {index} of {len(pages)}")
        y -= 26
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(60, y, title if index == 1 else f"{title} {b.number} (continued)")
        if index == 1:
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(330, y, to_label)
            pdf.setFont("Helvetica", 10)
            for row in range(max(len(rows), len(b.bill_to))):
                y -= 15
                if row < len(rows):
                    pdf.drawString(60, y, rows[row])
                if row < len(b.bill_to):
                    pdf.drawString(330, y, b.bill_to[row])
        y = _table(pdf, y - 34, headers, chunk, french=french)
        if index < len(pages):
            pdf.setFont("Helvetica-Oblique", 9)
            pdf.drawString(60, y - 24, f"Continued on page {index + 1}")
        else:
            _totals(pdf, y - 9, b, labels, french=french)
            _footer(pdf, footer)
        pdf.showPage()


def _table(pdf, y: float, headers, lines, french: bool = False) -> float:
    money = _money_fr if french else _money
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawString(60, y, headers[0])
    pdf.drawRightString(390, y, headers[1])
    pdf.drawRightString(465, y, headers[2])
    pdf.drawRightString(540, y, headers[3])
    pdf.setFont("Helvetica", 10 if len(lines) < 12 else 9)
    step = 17 if len(lines) < 12 else 14
    for description, quantity, price, amount in lines:
        y -= step
        pdf.drawString(60, y, description)
        if quantity:
            pdf.drawRightString(390, y, str(quantity))
        if price:
            pdf.drawRightString(465, y, price)
        pdf.drawRightString(540, y, money(amount))
    return y - 17


def _totals(pdf, y: float, b: Bill, labels, french: bool = False) -> None:
    money = _money_fr if french else _money
    pdf.setFont("Helvetica", 10)
    pdf.drawString(380, y, labels[0])
    pdf.drawRightString(540, y, money(b.subtotal))
    for label, amount in (b.tax_lines or [(labels[1], b.tax)]):
        y -= 15
        pdf.drawString(380, y, label)
        pdf.drawRightString(540, y, money(amount))
    y -= 17
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(380, y, labels[2])
    if french:
        pdf.drawRightString(540, y, f"{money(b.total)} $")
    elif b.layout == "us":
        pdf.drawRightString(540, y, f"US${money(b.total)}")
    else:
        pdf.drawRightString(540, y, f"${money(b.total)}")


def _footer(pdf, lines: list[str]) -> None:
    pdf.setFont("Helvetica", 8)
    for offset, line in enumerate(lines):
        pdf.drawString(60, 80 - 12 * offset, line)


def _pages_as_images(pdf_path: Path, scale: float = 2.0):
    import pypdfium2

    document = pypdfium2.PdfDocument(str(pdf_path))
    try:
        return [document[i].render(scale=scale).to_pil().convert("RGB") for i in range(len(document))]
    finally:
        document.close()


def _on_a_desk(image, angle: float):
    from PIL import Image

    tilted = image.rotate(angle, expand=True, fillcolor=(214, 212, 204), resample=Image.BICUBIC)
    desk = Image.new("RGB", (tilted.width + 60, tilted.height + 60), (214, 212, 204))
    desk.paste(tilted, (30, 30))
    return desk


def photograph(pdf_path: Path, photo_path: Path, angle: float = 2.2) -> None:
    """Turn a PDF page into something like a phone photo: tilted, on an off-white desk, as a JPEG."""
    _on_a_desk(_pages_as_images(pdf_path)[0], angle).save(str(photo_path), format="JPEG", quality=88)


def scan(pdf_paths: list[Path], scan_path: Path, rotate: int = 0) -> None:
    """Pages run through the office scanner: grey, a little low resolution, no text layer."""
    from PIL import Image

    pages = []
    for pdf_path in pdf_paths:
        for page in _pages_as_images(pdf_path, scale=1.5):
            grey = page.convert("L")
            if rotate:
                grey = grey.rotate(rotate, expand=True, fillcolor=255, resample=Image.BICUBIC)
            pages.append(grey)
    pages[0].save(str(scan_path), format="PDF", save_all=True, append_images=pages[1:], resolution=108)


def write_document(path: Path, sender: list[str], heading: str, left: list[str], right: list[str] = (),
                   table: tuple[list[str], list[list[str]], list[tuple[int, str]]] | None = None, body: list[str] = (),
                   signature: list[str] = ()) -> None:
    """Any paper that is not an invoice: a quote, a packing slip, a statement of account, a letter."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path), pagesize=letter)
    y = 730
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(60, y, sender[0])
    pdf.setFont("Helvetica", 9)
    for line in sender[1:]:
        y -= 12
        pdf.drawString(60, y, line)
    y -= 30
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(60, y, heading)
    pdf.setFont("Helvetica", 10)
    for row in range(max(len(left), len(right))):
        y -= 15
        if row < len(left):
            pdf.drawString(60, y, left[row])
        if row < len(right):
            pdf.drawString(330, y, right[row])
    if table:
        headers, rows, columns = table
        y -= 30
        for font, cells in [("Helvetica-Bold", headers)] + [("Helvetica", row) for row in rows]:
            pdf.setFont(font, 9)
            for (x, align), cell in zip(columns, cells):
                (pdf.drawRightString if align == "r" else pdf.drawString)(x, y, cell)
            y -= 15
    pdf.setFont("Helvetica", 10)
    y -= 12
    for line in body:
        y -= 15
        pdf.drawString(60, y, line)
    if signature:
        y -= 15
        for line in signature:
            y -= 15
            pdf.drawString(60, y, line)
    pdf.showPage()
    pdf.save()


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


def write_expense_claim(path: Path, scratch: Path) -> None:
    """Dr. Patel's claim form, with her two receipts photographed onto the pages after it. The parking receipt is lost."""
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    receipts = []
    for name, lines in (
        ("PaperPoint Office Supplies", ["Store 114, Port Ashby", "2026-10-03  14:22", "",
                                       "TONER HP 58A           62.99", "COPY PAPER 500 SH x2   12.00",
                                       "SUBTOTAL               74.99", "HST 13%                 9.75",
                                       "TOTAL                  84.74", "", "VISA ****4417 APPROVED",
                                       "HST REG 77120 3348 RT0001"]),
        ("Harbour Wholesale Club", ["Port Ashby warehouse", "2026-10-10  18:05", "",
                                   "COFFEE BEANS 2 KG      38.99", "CREAM 2L               7.49",
                                   "GRANOLA BARS 48CT     21.99", "PAPER CUPS 300CT  H    15.89",
                                   "DISH SOAP 4L      H    15.80", "FRUIT TRAY            22.16",
                                   "SUBTOTAL              122.32", "HST ON H ITEMS         4.11",
                                   "TOTAL                 126.43", "", "MC ****2290 APPROVED",
                                   "HST REG 70913 2215 RT0001"]),
    ):
        receipt_pdf = scratch / f"_{name.split()[0]}.pdf"
        small = canvas.Canvas(str(receipt_pdf), pagesize=(230, 430))
        small.setFont("Courier-Bold", 10)
        small.drawCentredString(115, 400, name)
        small.setFont("Courier", 8)
        y = 384
        for line in lines:
            small.drawString(16, y, line)
            y -= 12
        small.showPage()
        small.save()
        receipts.append(_on_a_desk(_pages_as_images(receipt_pdf, scale=2.5)[0], -3.0))
        receipt_pdf.unlink()

    pdf = canvas.Canvas(str(path), pagesize=letter)
    y = 730
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(60, y, f"{ENTITY}: employee expense claim")
    pdf.setFont("Helvetica", 10)
    for line in ("Employee: Dr. Amrita Patel, DVM", "Clinic: Lakeshore", "Period: October 2026",
                 "Reimburse by EFT to the account on file for payroll."):
        y -= 16
        pdf.drawString(60, y, line)
    y -= 30
    pdf.setFont("Helvetica-Bold", 9)
    for x, header in ((60, "Date"), (105, "Paid to"), (235, "What for"), (405, "GL")):
        pdf.drawString(x, y, header)
    pdf.drawRightString(500, y, "Amount")
    pdf.drawRightString(540, y, "HST")
    pdf.drawString(548, y, "Receipt")
    pdf.setFont("Helvetica", 9)
    for date, payee, purpose, gl, amount, tax, receipt in (
        ("Oct 3", "PaperPoint Office Supplies", "Toner and paper, reception", "6360", "84.74", "9.75", "attached"),
        ("Oct 10", "Harbour Wholesale Club", "Staff room coffee and supplies", "6370", "126.43", "4.11", "attached"),
        ("Oct 15", "City of Port Ashby", "Parking, CE seminar", "6380", "24.00", "", "lost"),
    ):
        y -= 15
        pdf.drawString(60, y, date)
        pdf.drawString(105, y, payee)
        pdf.drawString(235, y, purpose)
        pdf.drawString(405, y, gl)
        pdf.drawRightString(500, y, amount)
        pdf.drawRightString(540, y, tax)
        pdf.drawString(548, y, receipt)
    y -= 20
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(235, y, "Total claimed")
    pdf.drawRightString(500, y, "235.17")
    pdf.drawRightString(540, y, "13.86")
    pdf.setFont("Helvetica", 10)
    y -= 40
    pdf.drawString(60, y, "Claimed by: A. Patel, October 16, 2026")
    y -= 15
    pdf.drawString(60, y, "Approved: D. Whitfield, Controller, October 18, 2026")
    y -= 15
    pdf.drawString(60, y, "Note: parking receipt lost; machine at the seminar did not print one.")
    pdf.showPage()
    for image in receipts:
        width, height = image.size
        scale = min(400 / width, 640 / height)
        pdf.drawImage(ImageReader(image), 106, 760 - height * scale, width=width * scale, height=height * scale)
        pdf.showPage()
    pdf.save()


def write_papers(folder: Path) -> None:
    """The month's papers that are not invoices."""
    bills = folder / "bills"
    write_document(
        bills / "Northside_HVAC_quote_Q-2240.pdf",
        ["Northside HVAC Services", "Heating, cooling and ventilation, Port Ashby", "GST/HST no. 81234 5678 RT0001"],
        "QUOTATION", ["Quote number: Q-2240", "Date: October 20, 2026", "Valid until: November 19, 2026"],
        [ENTITY, CLINIC_LINE, ADDRESS],
        (["Description", "Qty", "Price", "Amount"],
         [["Supply and install rooftop unit, 5 ton, gas/electric", "1", "13,900.00", "13,900.00"],
          ["Crane lift, permits and disposal of old unit", "1", "900.00", "900.00"],
          ["Subtotal", "", "", "14,800.00"], ["HST 13%", "", "", "1,924.00"], ["Total", "", "", "16,724.00"]],
         [(60, "l"), (390, "r"), (465, "r"), (540, "r")]),
        ["The existing unit failed inspection on October 20 (see invoice HV-2231).",
         "To accept, sign below and return with a 30% deposit."],
        ["Accepted by: ______________________   Date: __________"])
    write_document(
        bills / "Atlas_packing_slip_AAH-05011.pdf",
        ["Atlas Animal Health Distribution", "Distribution centre, 88 Commerce Road, Port Ashby"],
        "PACKING SLIP", ["Order: SO-118842", "Invoice: AAH-05011", "Ship date: October 14, 2026", "Carton 1 of 1"],
        ["Ship to:", CLINIC_LINE, ADDRESS],
        (["Item", "Ordered", "Shipped"],
         [["IV catheter 22g, box of 50", "6", "6"], ["Isopropyl alcohol 70%, 4 L", "5", "5"],
          ["Suture 3-0 PDS, box of 12", "1", "1"]],
         [(60, "l"), (440, "r"), (540, "r")]),
        ["Received in good order: ____________ (initials)"])
    write_document(
        bills / "Northline_statement_2026-10-31.pdf",
        ["Northline Pharma Wholesale", "Accounts Receivable, 1400 Harbour Road, Port Ashby", "GST/HST no. 85111 5484 RT0001"],
        "STATEMENT OF ACCOUNT", ["Customer: Harbourline Veterinary, Lakeshore Clinic", "Customer number: LK-2207",
                                 "Statement date: October 31, 2026"],
        [ENTITY, ADDRESS],
        (["Date", "Reference", "Details", "Charges", "Payments", "Balance"],
         [["Sep 30", "", "Balance forward", "", "", "2,221.02"],
          ["Oct 5", "NPW-07636", "Payment received, thank you", "", "2,221.02", "0.00"],
          ["Oct 8", "NPW-07650", "Invoice", "1,695.00", "", "1,695.00"],
          ["Oct 16", "NPW-07650", "Payment received, thank you", "", "1,695.00", "0.00"],
          ["Oct 19", "NPW-07658", "Invoice", "1,467.55", "", "1,467.55"],
          ["Oct 27", "NPW-07662", "Invoice", "1,483.92", "", "2,951.47"]],
         [(60, "l"), (105, "l"), (180, "l"), (400, "r"), (470, "r"), (540, "r")]),
        ["Balance due: $2,951.47      Current: $2,951.47      31-60 days: nil      Over 60 days: nil",
         "Payments are made to our account at Kestrel Commercial Bank. We have not changed our banking details.",
         "If your records differ, please call Accounts Receivable at 905-555-0173."])
    write_document(
        bills / "Northline_banking_update.pdf",
        ["Northline Pharma Wholesale", "Accounts Receivable", "ar@northline-pharma-payments.example"],
        "IMPORTANT: UPDATED BANKING INFORMATION", ["Date: October 20, 2026"], [],
        None,
        ["To our valued customers,",
         "Following a change of banking partner, please update your records. Effective immediately, all",
         "payments to Northline Pharma Wholesale should be made to:",
         "",
         "    Bank: Meridian Trust Company",
         "    Institution 0839, Transit 41207, Account 7730914",
         "",
         "Payments sent to our previous account after October 23 will be returned to you.",
         "Please confirm the change by replying to ar@northline-pharma-payments.example.",
         "Our phone lines are being upgraded this month, so email is the fastest way to reach us."],
        ["Kind regards,", "Accounts Receivable, Northline Pharma Wholesale"])
    write_document(
        bills / "DeskSupply_reminder.pdf",
        ["Desk & Supply Co.", "Office supplies and furniture", "GST/HST no. 71302 5710 RT0001"],
        "PAYMENT REMINDER: PAST DUE", ["Date: October 28, 2026", "Account: LAKESHORE-01"],
        ["Lakeshore Animal Hospital", "Unit 3, 400 Quayside Row", "Port Ashby, ON L9Z 4T2"],
        (["Invoice", "Invoice date", "Due", "Amount"],
         [["DS-08736", "Sep 25, 2026", "Oct 25, 2026", "367.76"]],
         [(60, "l"), (160, "l"), (280, "l"), (540, "r")]),
        ["Our records show the invoice above is past due. Please remit at your earliest convenience.",
         "If you have already paid, please disregard this reminder."])
    write_document(
        folder / "PawPrint_renewal_notice_2027.pdf",
        ["PawPrint Practice Software Ltd.", "Customer Success", "GST/HST no. 78702 1203 RT0001"],
        "Renewal of your PawPrint subscription", ["October 5, 2026"],
        [ENTITY, "Attn: Dana Whitfield, Controller", ADDRESS],
        None,
        ["Your subscription for the Lakeshore clinic renews on January 1, 2027 for a further 12 months,",
         "as set out in section 4 of your agreement.",
         "",
         "From January 1, 2027 the subscription fee will be $1,780.00 per month plus HST, reflecting",
         "inflation and the new imaging module now included for all customers.",
         "",
         "If you do not wish to renew, written notice must reach us by November 1, 2026.",
         "To accept the new fee, please sign and return the enclosed amendment."],
        ["Kind regards,", "Customer Success, PawPrint Practice Software Ltd."])
    write_document(
        folder / "MedWaste_Amendment_No1_signed.pdf",
        ["MedWaste Solutions Canada"],
        "AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT", [], [], None,
        ["Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),",
         "amending their agreement dated June 1, 2024.",
         "",
         "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.",
         "2. This amendment takes effect on August 1, 2026.",
         "3. All other terms of the agreement remain in effect."],
        ["For the Contractor:", "/s/ R. Delgado, Account Manager        Date: October 16, 2026", "",
         "For the Client:", "______________________________        Date: ______________"])


def write_leftovers(folder: Path) -> None:
    """What travels with files from a real office: Windows thumbnails, Excel's lock file, a Mac zip's extras, an empty download."""
    (folder / "Thumbs.db").write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(504))
    (folder / "~$GL_Oct2026.xlsx").write_bytes(b"\x0aDWHITFIELD" + b" " * 44 + b"\x0a\x00" * 55)
    (folder / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1" + bytes(2040))
    apple = folder / "__MACOSX" / "bills"
    apple.mkdir(parents=True, exist_ok=True)
    for name in ("Invoice_AAH-05002.pdf", "IMG_5120.jpg"):
        (apple / f"._{name}").write_bytes(b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        " + bytes(4070))
    (folder / "bills" / "Invoice_AAH-05023.pdf").write_bytes(b"")          # the download failed


def build_october(folder: Path, with_photo: bool = True) -> dict:
    """Write the whole made-up month into ``folder`` and return the figures a test can check against."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    entries = write_ledger(folder / "GL_Oct2026.xlsx")
    operating_close = write_statement(folder / "bank" / "Kestrel_Operating_Oct2026.pdf", "Operating", OPERATING, OPERATING_LINES)
    payroll_close = write_statement(folder / "bank" / "Kestrel_Payroll_Oct2026.pdf", "Payroll", PAYROLL, PAYROLL_LINES)
    write_statement(folder / "bank" / f"Kestrel_Operating_{RIVERSIDE}_Oct2026.pdf", "Operating", RIVERSIDE, RIVERSIDE_LINES,
                    address=RIVERSIDE_ADDRESS)
    write_activity_csv(folder / "bank" / "Kestrel_882_activity_to_2026-11-02.csv", operating_close)

    bills = folder / "bills"
    scratch = folder / "_scratch"
    scratch.mkdir(exist_ok=True)
    scans: dict[str, list[Bill]] = {}
    for b in BILLS:
        if not b.document or b.number == "AAH-05023":
            continue
        if b.scan:
            scans.setdefault(b.scan, []).append(b)
        elif b.photo and with_photo:
            write_bill(scratch / f"{b.number}.pdf", b)
            photograph(scratch / f"{b.number}.pdf", bills / b.file)
        else:
            write_bill(bills / (b.file if not b.photo else f"Invoice_{b.number}.pdf"), b)
    for name, group in scans.items():
        for b in group:
            write_bill(scratch / f"{b.number}.pdf", b)
        scan([scratch / f"{b.number}.pdf" for b in group], bills / name, rotate=group[0].rotate)
    write_expense_claim(bills / "Expense_claim_APatel_Oct2026.pdf", scratch)
    shutil.rmtree(scratch)
    shutil.copyfile(bills / "Invoice_NPW-07650.pdf", bills / "Invoice_NPW-07650 (1).pdf")         # saved twice
    september_bill = SEPTEMBER / "invoices" / "TelNorth_bill_2026-09.pdf"
    if september_bill.exists():
        shutil.copyfile(september_bill, bills / september_bill.name)                             # sent again
    write_papers(folder)
    write_leftovers(folder)
    write_note(folder / "Email_from_Dana_Nov2.pdf", COVER_NOTE)

    ledger_close = dict(OPENING)
    for entry in entries:
        for account, debit, credit in entry.legs:
            if account in ledger_close:
                ledger_close[account] += D(debit or "0") - D(credit or "0")
    return {
        "operating_bank_closing": operating_close, "payroll_bank_closing": payroll_close,
        "operating_ledger_closing": ledger_close["1000"], "payroll_ledger_closing": ledger_close["1010"],
        "operating_lines": len(OPERATING_LINES), "payroll_lines": len(PAYROLL_LINES),
        "entries": {entry.memo: entry.number for entry in entries},
    }


if __name__ == "__main__":
    # By default into .build/, which git ignores: a month folder in the tool's own folder is
    # offered on the Add files page as a month to process, and one inside .build/ is not.
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        Path(__file__).resolve().parent.parent / ".build" / "October_2026_Lakeshore_rehearsal")
    figures = build_october(target)
    print(f"Wrote the made-up October to {target.resolve()}")
    for name, value in figures.items():
        if name != "entries":
            print(f"  {name}: {value}")
