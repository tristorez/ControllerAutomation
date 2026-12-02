# Running the month-end tool

For Dana. This is everything you need to run a month without anyone's help.

## What it does

You give it the month's files. It reconciles the bank accounts to the ledger, logs every
vendor invoice, checks the contract vendors against their contracts, and fills in your
tracking workbook and Marcus's report. Then it gives you a short list of the things
it could not settle by itself. Those are yours.

It does not post anything to the ledger, and it never changes your files. The workbook it
fills in is a copy.

## Setting it up, once

1. **Unzip it.** The tool comes as **Month-end tool for Windows.zip** or **Month-end tool for
   Mac.zip**. On Windows, right-click the zip and choose **Extract All** (opening the zip is
   not enough: the tool says so if you try). A Mac unzips it when you double-click it. Inside
   are **Start month-end tool**, **Read me first** and a **Tool files** folder you do not need
   to open.
2. Double-click **Start month-end tool**.
   - Windows may show "Windows protected your PC". Choose **More info**, then **Run anyway**.
   - A Mac may say it could not check the file for malicious software, or that it is from an
     unidentified developer. Choose **Done** (or **OK**). Then open **System Settings**, go to
     **Privacy & Security**, scroll down to the line about `Start month-end tool`, choose
     **Open Anyway** and confirm with your password. You only do this once. (On macOS 14
     and earlier, right-clicking the file and choosing **Open** also works.)
   - The first start installs the tool for you on this computer. It downloads what it needs
     (about 250 MB), which takes a few minutes, and the window shows how it is going. There
     is nothing to answer. A Mac may ask whether Terminal may open the folder you unzipped
     the tool into: choose **Allow** (or **OK**). It may also ask whether the tool may use
     your Documents folder, where it keeps its memory: choose **Allow**.
   - From then on, start the tool from **Month-end tool**: an icon on your desktop and in the
     Start menu on Windows, an app in Launchpad and your Applications folder on a Mac. The
     unzipped folder is no longer needed and can be deleted. To install a newer version,
     unzip it and double-click its Start file the same way: it replaces the old one, and your
     months and notes stay as they are.
   - A Mac needs macOS 13 or later, on Apple Silicon or Intel, and macOS 14 or later for the
     tool's own text recognition (see "If something goes wrong"). Windows needs Windows 10 or
     later, 64-bit. On an older system the tool says so, and what to do.
   - The tool installs for you only, in your own folders, so it needs no administrator. If
     your computer blocks it all the same, your IT team needs to allow it.
3. Your browser opens on the tool. Go to **Set up** and paste the AI key you were given.
   The key lets the tool take a second reading of scanned and photographed invoices and of
   contracts, and read a scanned bank statement again if the first reading does not add up.
   It is saved on your computer only.

   Under **How files are read** on the same page are two switches, both on to begin with:
   the **AI reader** and **Text recognition (OCR)**, the reading of scans and photos on this
   computer. Either can be switched off, and stays off on this computer until you switch it
   on again. With the AI reader off, no document is sent to the AI service. With both off,
   typed PDFs and spreadsheets are still read, but every scan and photo is listed for you to
   enter by hand.

   Under **Currency** is the **Default currency**, CAD to begin with: the currency your ledger
   is kept in. Leave it unless the clinic keeps its books in another currency.

4. **Process September once.** The tool on your computer starts with no memory. October
   builds on September's close (the six unpaid invoices, the three bank items not yet
   booked, the lab correction, the plumbing invoice still to come), so September has to be
   processed here first. The tool opens on **Add files**, which says Lakeshore Clinic's
   September 2026 files are already here: press **Process September 2026**. It takes under a
   minute, then opens September's **Exceptions**, with your October 1 email at the bottom of
   the page. Mark MedWaste, QF Plumbing and the incomplete operating statement **Waiting on
   someone**, with your notes from that email and from your answers to my questions as the
   explanations: under **What happens next?**, choose **Waiting on someone**, write the
   explanation and save. The workbook and report I sent already carry these notes. You do
   this once. From then on each month builds on the one before.

The tool runs in the background: no window needs to stay open. When you are done, press
**Close the tool** at the bottom of the menu on the left. Your work is saved as you go. Starting
the tool while it is already open only shows it in your browser again.

## Each month

1. **Put the month's files in one folder.** The ledger export, the two bank statements, the
   invoices, and anything else that came in. Subfolders are fine. So is a zip. File names do
   not matter: the tool looks inside each file to see what it is.
   - The **ledger export** is the one file it cannot do without.
   - **Contracts** and your **tracking workbook** only need to be there when they have
     changed. The tool remembers them from last time.
2. **Start the tool.** It opens on **Add files**, which says which month is next. Upload the
   folder from wherever it is: the tool keeps its own copy. (Typing where the folder is
   works too.) Before anything is processed, the page says whose month the files are, from
   the ledger export, and whether it follows the last month processed, or warns that no
   ledger export is there. Press the button that names the month, such as **Process October
   2026**. The first time a month is processed takes up to a minute or two; processing the
   same files again takes seconds.
3. **Work through the exceptions.** When the files are processed, the tool opens
   **Exceptions** with a line saying how it went: accounts reconciled, invoices logged, last
   month's exceptions cleared. It shows one exception at a time: what was found, a suggested
   step, any entry to book, and the source document beside it. Under **What happens next?**
   choose **Fix it**, **Waiting on someone** or **Accept as is**, write your explanation,
   and save; the next one to look at opens. **Previous** and **Next** move between them,
   and the list of them all is underneath: click a row to open it. Notes for information
   and a cover email that came with the files (as a PDF, a text file or a saved .eml) are
   at the bottom of the page, for reference only: nothing in them changes a figure.
4. **Review and send.** This page checks that the accounts reconciled and that no exception
   is left to look at. It shows the report as Marcus will see it, and has the report and the
   completed workbook to download, both Excel files. Send the report to Marcus. It is one
   sheet in his layout: the contracts with a renewal to decide in the next 60 days on top,
   then the contract vendors against their contracts, the rest of the spend by category, and
   your exceptions with your explanations beside them. A month processed before the report
   became an Excel sheet has a **Make the report** button that processes it again.

Bank reconciliation, Invoice log and Contracts and spend, further down the menu, are for
looking closer.

### What happens to an exception

Every exception is in one of three places, shown with the same word on the page, in the
workbook and on the report:

| Where it is | What it means | What happens after that |
|---|---|---|
| **To look at** | Nothing has been done about it yet. | It stays here, month after month, until you choose one of the three below. |
| **Waiting on someone** | You have looked, and the fix is not in yet: an invoice to follow, the vendor checking. | It comes back every month, with your explanation, until the files clear it. |
| **Accepted as is** | It is right as it is, and no file will ever clear it, such as two deliveries the vendor confirmed were both real. | It moves down the list, and your explanation prints with it. A price above contract stays at the top of the exceptions on Marcus's report all the same: whether a price rise stands is his call too, and only an amendment signed by both parties clears it. |

The three things you can do, each with an explanation in your own words:

- **Fix it.** Give the tool the file that settles it: the missing invoice, the full
  statement, the ledger exported again once the entries are booked (see *Adding a file that
  came late* below). Or put a document right: leave it out, or correct the figures read from
  it (see the next section). The month is processed again, and the exception goes when the
  files no longer show it.
- **Waiting on someone.** Say who or what, and when you expect it.
- **Accept as is.** Say why it is right as it is.

Things to know:

- **Nothing you write changes a figure.** Waiting on someone and Accepted as is record your
  decision; they book nothing and do not carry out the suggested step, which is only a
  suggestion. If you agreed a price with a vendor by phone, say so in the explanation: the
  item still shows as above contract, in red on Marcus's report, until a signed amendment is
  in the contracts folder. That is on purpose: the report shows what the paperwork supports.
- **Nothing drops off the list by itself.** An item goes when the month's files clear it, or
  when you accept it. Otherwise it comes back next month, marked with the month it was first
  raised, and an item nobody has dealt with is still *To look at*.
- **If the figures behind an item change,** it goes back to *To look at*, saying what you had
  decided and when, with your explanation kept, so an old decision is never applied to a new
  amount.
- **Decisions saved by an earlier version are kept.** Open and Disputed read as Waiting on
  someone, and Resolved as Accepted as is. Nothing in the saved record is rewritten.

### Putting right what the tool read, or leaving a document out

Waiting on someone, Accepted as is and your explanations never change a figure. Adding a file does (see the
next section), and so do the two things below, both under **Fix it** on an exception. Each needs a reason, which prints on Marcus's report beside the
figure it changed, and each can be taken back the same way.

- **Correct the figures.** If the tool read an invoice wrong, or could not read it at all (a
  scan too faint, a photo at an angle), open it on the **Exceptions** or **Invoice log** page
  and use **Correct the figures** (or **Enter this invoice's figures** for one it could not
  read). Type the vendor, number, date, the amount before tax, the HST or GST, any other tax,
  and the total. They must add up, as any reading must. The tool then uses your figures in
  place of its reading: it matches the invoice to the ledger and to its payment as usual. If
  a clearer copy of the invoice has come, add it instead (see the next section).
- **Leave this document out of the month.** If a document should not count (a true duplicate,
  something sent by mistake, or a file that is not what the tool took it for, such as a price
  list read as a contract), use **Leave this document out of the month**. If an invoice left
  out is already in the ledger, the tool suggests the entry to reverse it, so do not use this
  for an invoice that is right but was read wrong: correct its figures instead. On an
  exception about two documents, such as a likely duplicate, each has its own **Leave ...
  out of the month**, named, so you choose which copy goes.

**Recording the price you believe a contract carries** changes no figure. If the tool read a
contract's price wrong, or a price was agreed with the vendor, open the contract on
**Contracts and spend** (or the exception about it) and use **Record the price you believe
the contract carries**: the monthly price before tax, the date it applies from, and your
reason. The contract row, the count above contract and the exceptions still measure against
the price read from the paper on file; your price and reason are shown beside it, on Marcus's
report and in the workbook, so he sees both. The tool cannot tell a contract it read wrong
from a price agreed by phone, so it never chooses between them. The price in force changes
only with a paper signed by both parties: add it to the month's files (the exception offers
**Add the signed amendment**). Once the paper on file carries your price, your record no
longer shows on the report, and the tool says it can be taken back.

### Adding a file that came late, or a better copy

Most exceptions are cleared by evidence, not by a decision. When the missing invoice arrives,
the bank sends the full statement, or you have booked the entries the tool suggested, give
the tool that one file. You do not need to add the month's files again.

- **On the exception:** an item a file would clear opens on **Fix it**, with the file it
  needs: **Add the invoice**, **Replace with the full statement**, **Add the updated ledger
  export**, and so on, and a box for your explanation, which is kept with the file. For the ledger, book the entries in the accounting system first, then
  export the ledger again; the new export takes the place of the old one.
- **On Add files:** **Add or replace a file in** the month in hand takes any file, and asks
  whether it takes the place of one already there.

The month is processed again in seconds. Your decisions, explanations and documents left out
are kept, and the Exceptions page says which exceptions the file cleared. The tool keeps the
month's files as they were: nothing is overwritten. A file put in place of another is
recorded, with who did it, when and your explanation, on the workbook's Run notes tab, and **Undo the last of
these** on Add files goes back to the files before it. A file that is already in the month is
refused, and the same invoice saved again under another name is counted once.

## What it does when something is wrong with the files

| What happened | What the tool does |
|---|---|
| No ledger export | Stops and says so. Nothing else can be checked without it. |
| A bank statement is missing | Skips that account, says so, and does everything else. The missing statement is among the exceptions on Marcus's report, so it never reads as a clean bank reconciliation. |
| A statement is missing a page | Reconciles what it has, checks that the ledger entries on the missing page add up to the statement's totals, and asks for the full statement. |
| The same statement is in the folder twice | Uses the more complete copy once and names the one it left out. |
| A statement for a different month is in the folder | Sets it aside and says which month it belongs to. To replace an incomplete statement from an earlier month, add the full one to that month's files and run that month again. |
| An invoice is in the ledger but not in the folder | Logs it from the ledger entry and asks for the invoice. When it arrives, even months later, it is matched to that entry and not counted twice, provided its date or its wording places it with the earlier job. If it has also been entered in the ledger again, the tool says so, because the cost is then in two months. An invoice dated later that only has the same amount is counted in its own month, and the tool points out the coincidence for you to decide. |
| A bill was paid straight from the bank, not through accounts payable | Ties the invoice to that entry, counts it, and keeps it off the unpaid list. |
| A payment's memo names no invoice | Matches it to the vendor's invoice of that amount, or to the invoices and credit notes that add up to it; failing that, to the oldest unpaid first, and says which it did. |
| An invoice is in the folder but not in the ledger | Logs it, counts it, and tells you it has not been entered. |
| An invoice for another clinic, or dated before this month | Sets it aside, does not count it, and tells you. |
| The same invoice twice | The exact same file is counted once. Two invoices that look alike are both counted and flagged for you to check. |
| A total it cannot read (a stamp or a note over it) | Works it out from the line items and says it did. |
| A scan or photo it cannot read reliably | Uses the AI reading, compares the two, and flags any disagreement. It never guesses an amount. If the figures are wrong, or it could not read the file at all, enter them with **Correct the figures**. |
| A zip inside the month's folder that is damaged or protected with a password | Lists it (or the files in it that are protected) as not used, says why, and does everything else. |
| The month's files arrive as a zip with a password | **Add files** says so before anything is processed: unzip it yourself and give the folder. |
| A spreadsheet that cannot be opened | Lists it as not used and says so. If it was the ledger export, the message when processing stops names it. |
| The ledger export does not give an account's opening balance | Takes last month's closing balance for it, and says so. In a clinic's first month there is none to take: it says which line to add to the export. |
| A scanned page inside a typed PDF (a signed amendment scanned onto the end of a contract) | Reads that page by OCR and the typed pages exactly, and gives the AI reader pictures of every page, so the scanned page is seen. |
| A signed amendment arrives as a file of its own | Adds it to the contract it amends, whether that contract is in this month's folder or remembered from an earlier one, and applies the new price from the amendment's date. A back-dated amendment restates the earlier months it covers. |
| An amendment that is not signed by both parties (a draft, or signed by one side only) | Does not apply it. The price stays where it was, and the amendment is raised every month, with the reason, until a signed copy is in the folder. |
| A page scanned sideways or upside down, or a photo that is tilted | Turns or straightens it before reading it, and shows the AI reader the page the right way up. |
| A "searchable PDF" from the office scanner | Reads the scan itself. The text the scanner recognised is not taken as typed text, so it gets the same second reading as any scan. |
| Several pages scanned into one TIFF file | Reads every page. |
| A scanned bank statement that will not add up | Asks the AI reader for a second reading, and uses it only if it passes the same proof as any reading: every line follows the running balance, and the lines add up to the statement's totals. Otherwise it says what does not add up. |
| No AI key, or no internet | Runs with the local reading only and marks those documents as read once. |
| The AI reader or text recognition switched off on Set up | Does not use it at all, and says on each document that it was switched off. |
| Another clinic's bank statement is in the folder | Leaves it out of this clinic's reconciliation (almost none of its transactions are in this ledger) and says so. |
| An item in the ledger has not reached the bank by month-end | Calls it timing only when it is: a cheque not yet cashed, or a payment or deposit too close to month-end for that payee's usual speed. A counter deposit days old and still missing is raised. |
| A cheque the bank cleared for a different amount | Pairs it with its ledger entry by the cheque number, says whether the digits look swapped, and tells you what to check. Nothing is suggested for booking. |
| A payment taken from one bank account but booked against the other | Raises it once, with the entry that moves it to the right account. |
| A payment returned and sent again (a payroll deposit, say) | Pairs the two; nothing to book. |
| The bank's download of the first days of next month (CSV) | Uses it to say which items in transit went through. |
| An invoice entered in the ledger twice | Counts it once, keeps it off the unpaid list a second time, and suggests the reversing entry. If you have already reversed it, says so and counts neither entry. |
| An invoice in another currency | Reads the currency from the codes or signs printed with its amounts (USD, US$, €, £, CHF), and euro amounts such as 1.234,56. Uses the Canadian dollar amount the ledger paid, when the entry names the invoice, and says so. A ledger entry with the invoice's own figure is raised: it looks unconverted. |
| A bill in plain "$" from a vendor in the United States | Reads it as Canadian dollars (the default currency) and raises a note to check which dollar it was billed in. |
| An invoice sent as a Word or Excel file | Reads it like a typed PDF, and shows it beside its figures, when the file itself says it is an invoice (a heading such as Invoice or Credit note, with an invoice number or a total due). A scan pasted into a Word file is read by text recognition. An old .doc or .xls file is listed as not used, asking for a .docx, .xlsx or PDF copy. |
| A working paper kept as a spreadsheet or Word file (an aged payables list, a payroll register, a price list, a purchase order, a cost plan) | Not used, with the reason, wherever it is in the folder. It is never counted as spend and never sent to the AI reader. If it is really a bill, save it as a PDF into the invoices folder. |
| An invoice in French | Reads it (Facture, Sous-total, TPS and TVQ, amounts like 1 234,56). Quebec sales tax charged to the clinic is raised, and only the GST is counted as recoverable. |
| Several invoices scanned into one file | Reads each one on its own. |
| An employee's expense claim | Logs it once, tied to its payment, and raises any item with no receipt. The receipts behind the form are not counted again. |
| A vendor's statement of account | Compares it with the books: an invoice the clinic never received, or a payment the vendor says it never got, is raised. |
| A letter announcing new bank details or a new price | Raises it. Bank details are to be confirmed by phone; a price changes only with an amendment signed by both parties. |
| A packing slip, a quote or a payment reminder | Not logged as an invoice; a reminder is raised for you to check. |
| The workbook is open in Excel | Saves the new copy under a slightly different name. |

## Processing a month again

You can process any month as often as you like. Each time replaces that month's results;
your decisions and explanations are kept.

If you process an **earlier** month again and its results change, the months after it are
marked *needs updating* in the list of months, because they were built on the old version.
Open each one, in order, and press **Update this month**.

## Another clinic

Run its files the same way. The tool keeps a separate memory for each clinic, named in the
ledger export. For a clinic's first month, include its contracts and its tracking workbook.
Treat that first month as a trial and check the results against your own close: the tool has
so far seen Lakeshore's files only.

One thing to expect in a first month: if last month's reconciliation had open items (bank
charges not yet booked, a payment that had not reached the bank), the bank and ledger opening
balances will differ and the tool has no earlier month to explain it. It shows the
difference and points at the entries that account for it. From the second month on it
carries open items forward by itself.

## Where things are kept, and backing up

Everything the tool remembers is in a folder called **Month-end close** in your Documents:
last month's close for each clinic, your decisions and explanations, saved readings of documents,
and a folder for each time a month was processed (under `runs`), holding the tool's own copy
of the files you gave it and what was produced. It is the same folder whichever copy of the
tool you start, so the tool's own folder can be moved, replaced by a newer version or deleted
without losing anything. The AI key is kept apart from it, on this computer only.

**Back up the Month-end close folder.** If you move to a new computer, copy it into Documents
there and the tool carries on where it left off. The Set up page shows exactly where it is,
and where the key is.

The tool itself, its Python and its logs are in this computer's own folder for the tool
(`%LOCALAPPDATA%\MonthEndTool` on Windows, `~/Library/Application Support/MonthEndTool` on a
Mac), never in Documents. Starting the tool puts them back if they are missing, so they need no
backing up.

Earlier versions kept the memory in a `workspace` folder inside the tool's folder, and the key
in a `.env` file beside it. The first time this version starts it copies both across, and
leaves a note in the old `workspace` folder saying where the memory went.

## If something goes wrong

- **The browser did not open, or the tab was closed.** Start the tool again from **Month-end
  tool**. When it is already running, that only opens it in your browser.
- **"Processing stopped".** The message says why. The usual cause is that the ledger export
  was not among the files. If it says the tool itself went wrong, it also says where it
  stopped and where the full details are saved: send that file to whoever supports the tool.
  Processing the same files again will stop in the same place, so close that month the usual
  way in the meantime.
- **"The tool was closed before these files were finished".** The tool stopped while a month
  was being processed: the computer restarted or was shut down, say. Process the files again.
- **An exception says the tool could not finish one of its checks.** The month was completed
  without that check, and the rest is as usual. If the check feeds Marcus's report, his report says
  so too. Do that part by hand for the month, and send the details to whoever supports the
  tool. A document or a contract the tool trips on is set aside the same way, with an
  exception of its own: an invoice set aside still counts through its ledger entry, and
  entering its figures with **Correct the figures** usually lets the tool take it in.
- **Review and send says the workbook or the report could not be brought up to date.** The
  message says why, and the download is the copy made before (with its time), or there is
  none. This is a fault in the tool: send the message to whoever supports it.
- **A month cannot be opened, or an exception says part of the tool's memory could not be
  read.** One of the tool's own files is damaged. The tool keeps a copy of it, ending
  `.damaged`, beside it in the **Month-end close** folder, and carries on without it. Add that
  month's files again to process it afresh; your decisions and explanations are kept separately.
- **The tool says text recognition could not be installed.** The tool runs, and typed
  PDFs and spreadsheets are read as usual. Scans and photos (the payroll bank statement is
  one) are then left to the AI reader alone, with nothing to check its reading of an invoice
  against, and only when they sit in a folder named for what they are: invoices, contracts
  or bank statements. To get the built-in reading back:
  - *On a Mac*, the Mac is on macOS 13. Update it to macOS 14 or later (System Settings,
    General, Software Update), or have Tesseract installed (`brew install tesseract`).
  - *On Windows*, the download was blocked or did not finish: start the tool again on an
    open connection. Or the tool says it needs the **Visual C++ Redistributable**, a free
    Microsoft component that IT can install. Or have Tesseract for Windows installed (the
    UB Mannheim installer, in its usual place under Program Files).

  Then start the tool again. The Set up page shows which text recognition is in use.
- **The tool will not start.** It says why, and what to do, in the window (or, started from
  the Month-end tool app on a Mac, in a message): connect to the internet; ask IT to allow
  pypi.org, files.pythonhosted.org and github.com; free up disk space; allow the tool in
  Windows Security, or the Documents folder in the Mac's Privacy & Security settings. A tool
  whose own files were damaged (by antivirus, say) is repaired by itself. If the message
  asks for a file, it names it: the logs are in the tool's own folder above, under `logs`,
  and the Set up page shows where.
- **A number looks wrong.** Every figure names its source. Click the row to see the
  document. If an invoice's reading is wrong, put it right with **Correct the figures**. If a
  contract's is, record the price you believe it carries (it shows beside the price read), and
  add the signed paper if you have a clearer copy. Either way, tell whoever supports the tool
  which file it was, so the reading can be improved.

## The same thing from the command line

For anyone who prefers typing. Open a terminal in the tool's folder:

```
uv run --extra ocr monthend doctor                  check this computer is ready
uv run --extra ocr monthend preflight <folder>      list what is in a folder, without running
uv run --extra ocr monthend run <folder or zip>     run a month (add --no-ai or --no-ocr to switch a reader off for that run)
uv run --extra ocr monthend status                  the months run so far and what is to look at
uv run --extra ocr monthend note 3 --status Accepted --note "The vendor confirmed both deliveries."
uv run --extra ocr monthend exclude <file> --reason "Sent twice by the vendor."
uv run --extra ocr monthend show <file>             see how one document reads
```

The notes in September's workbook and report were put in this way, from your October 1 email
and your answers to my questions. In the app the same is done on the **Exceptions** page,
under **What happens next?** (step 4 of "Setting it up, once"):

```
monthend note "MedWaste" --status Waiting --note "Dana (Oct 1 email): the rep told her in the summer that pickup prices went up and she agreed. Dana (reply to questions): the new price applies from September, and there is nothing in writing."
monthend note "QF Plumbing" --status Waiting --note "Dana (Oct 1 email): an emergency on the 9th, paid the same day. Dana (reply to questions): not found yet; she will send it when she does."
monthend note "statement is incomplete" --status Waiting --note "Dana (reply to questions): the bank cannot provide page 3 before the deadline. When the full statement comes, it takes the place of this copy."
```

## What it does not handle yet

These are flagged for you to deal with by hand, not worked out by the tool:

- an invoice that covers more than one clinic;
- a contract charge for part of a month;
- exchange rates: an invoice in another currency is counted at what the ledger paid for it,
  and one not yet in the ledger is raised for you to enter the amount paid;
- invoices that arrive as email files (.msg) or older Word and Excel files (.doc, .xls): save
  the attachment, or save it as .docx, .xlsx or PDF;
- two invoices on one page (photocopied side by side): the page is read as one document, and
  flagged because its figures do not add up. (Several invoices scanned into one file, each on
  its own pages, are read one by one.) Correct the figures for one and add the other as a
  file of its own;
- a contract billed quarterly or yearly: contracts are priced per month, so it shows as not
  invoiced in the months between bills and as above contract in the month it is billed;
- a vendor that changes its name.

Bank statements from a bank other than Kestrel will be read if they have a date, a
description, withdrawal and deposit columns and a running balance. The tool checks every
line against the running balance, so a layout it cannot follow shows up as a statement that
does not add up, not as wrong numbers.
