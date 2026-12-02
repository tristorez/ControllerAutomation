# Month-end tool for Harbourline Veterinary Group

A tool that does a clinic controller's three month-end jobs, every month, from the files as
they arrive:

1. **Reconcile the bank accounts to the general ledger.**
2. **Log every vendor invoice** and check the contract vendors against their contracts.
3. **Build the vendor spend report** for the fund's operating partner: one Excel sheet, in his layout.

It was built on the Lakeshore clinic's September 2026 files and is meant to be run by the
controller, without us, on any month and any of the six clinics.

## What it produced for September

In [`deliverables/September_2026_Lakeshore/`](deliverables/September_2026_Lakeshore):

| File | What it is |
|---|---|
| `Vendor_Spend_Report_Lakeshore_2026-09.xlsx` | The report for Marcus: one sheet in his layout. Contracts with a renewal to decide in the next 60 days on top, then the contract vendors against their contracts, the rest of the spend by category, and the controller's exceptions with her notes. Every number names its source. |
| `Tracking_Workbook_Lakeshore_2026-09.xlsx` | Dana's own workbook, filled in: contract vendors, invoice log, unpaid invoices, bank reconciliation and the same report as Marcus's, plus four added tabs (Exceptions, Entries to book, Bridge, Run notes). |
| `Cover_note_to_Marcus.md` | One page on what the close shows and what needs fixing. |

What it found:

| | |
|---|---|
| Operating account | 53 of 73 statement lines present; 50 matched; 3 on the bank only (fee, interest, merchant fees). Ledger 49,084.28, adjusted 47,165.95, bank 47,165.95. **Page 3 of 4 is missing**; the 20 ledger entries that fall on it are confirmed in total. |
| Payroll account | A scanned statement. 5 of 5 lines matched, 24,425.46 on both sides. |
| Invoices | 32 logged from documents (26 text PDFs, 2 scans and 4 phone photos), plus one ledger entry with no invoice on file. |
| Contracts | PawPrint billed 170.00 **below** an amendment that took effect September 1. MedWaste billed 25.00 **above** contract with no signed amendment. Dana's own contract sheet was missing both amendments. |
| Errors | One invoice entered 500.00 too high (its total was under a sticky note; the tool worked it out from the lines). Two identical linen invoices a day apart, both paid. |
| Vendor spend | 42,240.34 before HST, tied to the ledger's 42,682.82 by the one keying error. |
| Payables | 11,948.89 + 47,921.34 invoiced - 51,529.04 paid = 8,341.19, which is six unpaid invoices (7,841.19) plus the 500.00 keying error. |

## Running it

It runs on Windows 10 and later (64-bit), and on Macs with macOS 14 or later, Apple Silicon or
Intel. On macOS 13 it starts without the built-in OCR, so scans and photos need Tesseract or are
left to the AI reader alone; macOS 12 and older cannot run it.

**What is sent to the client: one folder, by link.** `uv run --no-sync python tools/package.py`
writes `Harbourline month-end handover/` at the top of the repository, and the same as a zip
(over 50 MB, so it travels by link): a one-page *Read me first* as a PDF (made from
`docs/READ_ME_FIRST.md` at that commit, and refused, naming the line, if any part of it cannot be
rendered), September's
results copied as committed from `deliverables/` without the cover note, the two zips below,
and the source zip. The guide for the person closing the month is not a file in that folder: it
is the tool's own **Help** page (`docs/HELP.md`), from installing the tool to closing each month.

**The assumptions: on main only.** [`docs/ASSUMPTIONS.md`](docs/ASSUMPTIONS.md) and, made from it,
[`Assumptions.pdf`](Assumptions.pdf) at the top of the repository are kept on main (and so on GitHub)
only: the build leaves both out of everything it makes, the handover folder and every zip in it
(the user's decision of 2026-12-02). In a copy of the tool from those zips they are not there, and
the tests that read them stand aside. After changing `docs/ASSUMPTIONS.md`, remake the PDF from the
top of the repository with `uv run --no-sync python tools/mdpdf.py docs/ASSUMPTIONS.md Assumptions.pdf`
and commit both: a test fails, naming that command, while the two read differently.

**For the person closing the month: one zip per system.** The same run writes `Month-end tool
for Mac.zip` and `Month-end tool for Windows.zip`, and the source zip
`ControllerAutomation_handover.zip`, into a hidden `.build/` folder beside the handover (`--out DIR`
puts everything in DIR instead). Each system zip holds one file to double-click,
**Start month-end tool**, a short read-me, and everything else in `Tool files`, including a
pinned copy of [uv](https://docs.astral.sh/uv/) checked against its published SHA-256. There is
nothing to install by hand and no question to answer. The first start installs the tool for that
user (`monthend/launcher.py`): the tool's copy and its Python go in the computer's own folder for
it (`%LOCALAPPDATA%\MonthEndTool`, `~/Library/Application Support/MonthEndTool`), and a
**Month-end tool** icon (Windows) or app (Mac) starts it after that, in the background, one copy
at a time, opening the browser. Every missing piece (no internet, a network filter or proxy, an
old system, too little disk, a folder it may not write to, a damaged install, Microsoft's
Visual C++ runtime for the OCR) is said in one sentence that says what to do; a damaged install
is repaired by itself. **Close the tool**, in the app's menu, stops it.

**From a copy of this repository**, with uv installed: double-click `Start month-end tool.command`
(Mac) or `Start month-end tool.cmd` (Windows), which run the tool from here, or, in the
foreground for working on it:

```
uv run --extra ocr monthend app
```

**The command line.** The same engine, for anyone who prefers it:

```
uv run --extra ocr monthend doctor                         # is this computer ready?
uv run --extra ocr monthend run September_2026_Lakeshore   # run a month (a folder or a zip)
uv run --extra ocr monthend note "MedWaste" --status Waiting --note "Rep advised the increase; no amendment yet."
uv run --extra ocr monthend status                         # months run so far, and what is to look at
```

A first run of September takes about 20 seconds and makes 11 AI calls (about 25 cents). After
that the readings are saved and a run takes about a second.

**Run September before October.** A new computer has no memory yet: the tool keeps it in a
`Month-end close` folder in Documents (or where `MONTHEND_WORKSPACE` or `--workspace` says),
not in the repository. October builds on September's close, so on a new computer
run `September_2026_Lakeshore` once first. The tool's Help (`docs/HELP.md`, under *Setting up*) has
the three notes to record after it.

**The AI key.** Scanned and photographed invoices, and contracts, get a second reading from an AI model.
A scanned bank statement gets one only if its own figures do not prove the first.
Paste an Anthropic API key on the app's Set up page, which saves it in this computer's settings
folder for the tool, or put it in a `.env` file in the tool's folder, as `.env.example` shows.
That settings folder is read first: once a key has been saved there (the Set up page, or the first
start, which copies a `.env` across), change the key on the Set up page, not in the `.env`. Without a key the tool still runs, and marks those documents as read once.

**Switching the machine reading off.** Both readers that use machine-learning models can be
switched off on the Set up page, and stay off on that computer until switched on again: the
AI reader (nothing is sent to the AI service, and no AI reading saved earlier is used) and
text recognition on the computer (OCR). Typed PDFs and spreadsheets are always read exactly.
With both off, every scan and photo is listed for the controller to enter by hand. The same
switches are `MONTHEND_USE_AI=0` and `MONTHEND_USE_OCR=0` in a settings file, or `--no-ai`
and `--no-ocr` for one run on the command line.

**The default currency.** The Set up page has a Default currency, CAD unless changed (the
setting `MONTHEND_CURRENCY`). It is the currency the ledger is kept in, and the one an invoice
is taken to be in when it names none: a bare "$" is that currency. An invoice billed in another
currency (a code or sign printed with its amounts or total: USD, US$, €, £) is read as printed,
counted at what the ledger paid for it, and flagged; one whose ledger entry has the invoice's
own figure is flagged as unconverted. A currency named only elsewhere on the page, or a vendor
address in the United States on a bill in plain "$", is a note to check, not a decision.

**Word and Excel files.** An invoice or contract sent as a Word file (.docx) or a spreadsheet
(.xlsx) is read like a typed PDF: its words are laid out as on a page and read by the same
readers, and the AI reader, when it is needed, is given its words. A scan pasted into a Word
file is read by OCR. A Word or Excel file counts as a bill only when its own content says so (a
heading such as Invoice or Credit note, with an invoice number or a total due), never because of
the folder it is in: an aged payables list, a payroll register, a price list, a purchase order or
a cost plan kept in the month's folder is not used, and is never offered to the AI reader. Older formats (.doc, .xls, .rtf, .odt, Pages, Numbers) are listed as not
used, with a request for a .docx, .xlsx or PDF copy. Nothing extra is installed for this.

## How it works

```
the month's files ─► intake ─► readers ─► self-checks ─► linking ─► rules ─► outputs
 (folder or zip)    (sorted by  (exact,    (sums and      (bank ↔    (find-   (workbook, report,
                     content)   OCR, AI)   balances)      ledger ↔   ings)    entries, JSON)
                                                          invoices ↔
                                                          contracts)
                                   ▲                                   │
                                   └──────── the clinic's memory ◄─────┘
              (last month's close, the controller's decisions, vendors, contracts, layout)
```

- **Nothing about Lakeshore or September is written into the code.** The clinic, the month,
  the bank accounts, the ledger accounts, the vendors, the contract prices and the report
  layout are all read from the files. Files are recognised by what is in them, not by their
  names or folders.
- **Reading is done in the cheapest way that can be proven right.** Spreadsheets and text
  PDFs are read exactly. Scanned and photographed invoices are read on the computer (OCR)
  and then a second time by an AI model, and the two readings are compared. Contracts are
  read both ways too. A scanned bank statement is read on the computer and proven line by
  line by its own running balance and totals; only if it cannot be made to add up is it
  read by AI, and that reading is held to the same proof. A PDF with typed pages and scanned
  ones (a signed amendment scanned onto the end of a contract) is read page by page. A page
  scanned sideways or upside down is turned the right way up before it is read, and the AI
  reader is shown it that way too. A scanner's "searchable PDF" is read as the scan it is:
  the text its scanner recognised is not taken as typed text. Every reading has to pass its
  own arithmetic: lines add up to the subtotal, tax to the total.
- **AI reads; it never calculates or matches.** All matching, totals and comparisons are
  ordinary code working in exact cents.
- **Each month is built on the last.** The tool keeps, per clinic, what was open at the end
  of the month and what the controller decided. The next month starts from there and says
  what has been cleared.
- **The controller's knowledge goes in a register, not in the code.** Every exception is to
  look at until she fixes it with a file, or marks it Waiting or Accepted with her
  explanation. An explanation never changes a number. The two actions that do
  (leaving a document out, and entering an invoice's figures in place of the tool's reading)
  each need a reason, which prints on the report. She can also record the price she believes
  a contract carries: it is shown beside the price read, with her reason, and changes no
  figure, because only a paper signed by both parties changes a contract's price.
- **It keeps going.** The only thing that stops a run is having no ledger export. A missing
  statement page, a stray invoice for another clinic, a contract that is not in the folder,
  a damaged or password-protected zip, or a file it cannot read becomes an exception on the
  list, and anything the tool could not read can be entered by hand in the tool.
- **A fault in the tool is kept small.** A check that fails is skipped, and the list (and
  Marcus's report, if the check feeds it) says it did not run. A document or contract the tool
  fails on is set aside with an exception and the month is made without it. Only if no single
  item is to blame does the run stop, naming the step and saving the details, because the
  report would otherwise show wrong figures. A damaged file in the tool's memory is kept aside
  and the month goes on without it; an output that cannot be written is said on Review and
  send, with the time of the copy still offered.

## What is in the repository

| Path | |
|---|---|
| `monthend/` | The engine. `engine.py` runs a month; `service.py` is the layer every screen and command calls. |
| `monthend/readers/` | Ledger, workbook, statement, invoice and contract readers; OCR; the AI reader; the ladder that chooses between them. |
| `monthend/reconcile/` | Bank matching, payables, contracts, the report and its bridge to the ledger. |
| `monthend/rules/` | Checks on invoices and payroll. |
| `monthend/memory.py` | What is remembered between months, behind one storage interface. |
| `monthend/outputs/` | The workbook, Marcus's report sheet, the page previews. |
| `app/ui.py` | The web app's screens. |
| `tools/` | `package.py` builds the zips and the handover folder; `mdpdf.py` turns the documents sent into PDFs, or refuses. |
| `tests/` | More than 160 tests. September is the golden month; `make_october.py` builds a second month with the situations a second month brings; `test_review_fixes.py` holds the cases two outside reviews turned up; `test_no_hard_stops.py` the ways a gap in the tool could stop the month's work. |
| `docs/` | [`HELP.md`](docs/HELP.md), the guide for Dana, shown in the app as its Help page with the pictures in `help_images/`; [`ASSUMPTIONS.md`](docs/ASSUMPTIONS.md), the short list of assumptions, on main only (see above), and [`RULES.md`](docs/RULES.md), the rules behind it in detail; [`READ_ME_FIRST.md`](docs/READ_ME_FIRST.md), the first page of the handover folder; [`HOSTING.md`](docs/HOSTING.md), a plan for later. |
| `September_2026_Lakeshore/` | The month's files, as received. |

## Tests

```
uv run --extra ocr pytest
```

`.github/workflows/tests.yml` runs the tests on Windows and on macOS when it is started by hand on
GitHub (not on every push; it last passed on both systems at commit 773babf). They need
no key and no network: the AI readings of September's scans are saved with the tests. The
same run then builds that system's zip, unzips it into a folder named `Dana's month-end (é)`
(on a Mac, with every file marked as downloaded), and starts the tool from it the way a
controller would: the first start installs it and it answers; a second start shows the same
tool rather than a second one; the shortcuts exist; the installed copy starts with no internet;
and on Windows, the Start file run from inside the zip says to unzip first.
`tests/test_launcher.py` covers the rest of starting it: two starts at once, a newer version
while an older one is open or processing a month, uv's own messages for each failure (taken
from runs made to fail) and what the person is told, a damaged install, and the zips' contents.
GitHub's Mac runner is Apple Silicon. Intel Macs get older builds of two packages
(cryptography and onnxruntime, through `required-environments` in `pyproject.toml`); the
tests and the Mac launcher were run on that build under Rosetta on 30 November 2026.

Besides September's known answers, they cover a made-up October run against September's
memory: last month's bank items booked as one net entry, the lab correction, the plumbing
invoice arriving late, a catch-up bill, a credit note inside a combined payment, a card
settlement net of a chargeback, a bank error and its reversal, a duplicate payment, items in
transit over a weekend month-end, an invoice for another clinic, and a month that arrives
with no contracts and no workbook at all.

A further set covers single cases: a PDF that is partly typed and partly scanned, a scan with
a blank page, a utility bill priced to a fraction of a cent, a bank statement scan that will
not add up, a signed amendment sent as a file of its own and one nobody has signed, an invoice
that turns up a month after it was paid (and one entered a second time), a bill paid straight
from the bank, a payment whose memo names no invoice, and a covering email saved as text.
`test_ocr.py` covers scans as they really arrive: turned sideways or upside down, a photo
sloping a few degrees, a searchable PDF whose scanner misread the invoice number, a
multi-page TIFF, a picture on a transparent background, and a vendor name that lost a space
in text recognition. `test_switches.py` checks that each reader, switched off, is not used.
`test_office_files.py` writes every typed September invoice out as a Word file and as a
spreadsheet and checks each reads as its PDF does, along with what Word keeps but does not print
(tracked deletions, hidden text, a field's code), a scan pasted into Word, formulas never worked
out and the formats the tool does not read. `test_currency.py` covers bills in US dollars, euros
and pounds, a Canadian bill whose footer mentions US dollars, a US vendor billing in plain "$",
a US-dollar bill booked in the ledger at its own figure, and the Default currency setting.

## What it does not do yet

- On Windows it has been run only by the automated runs (the tests, and the Windows zip's
  Start file itself), not on Dana's own computer. The Windows double-click, its security
  prompt, Controlled folder access and a PC without the Visual C++ runtime have not been seen
  on a real desktop.
- It has seen one clinic, one bank's statement layout and one ledger export format. The
  first month for each new clinic should be treated as a pilot.
- An invoice that covers several clinics, a part-month contract charge, and invoices sent as
  email files (.msg) are flagged for the controller rather than handled. An invoice in another
  currency is counted at what the ledger paid; the tool does not look up exchange rates.
- It never posts to the ledger. It suggests entries; the controller books them.
