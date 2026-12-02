# Help

How the month-end tool works, how to close a month with it, and what to do when the files are not
straightforward. The examples are from Lakeshore's September 2026. Search for a word below, or ask
the help assistant: the robot beside **Help** at the bottom of the menu.

## Start here

### What the tool does

You give it the month's files. It does the three month-end jobs:

1. **Reconciles the bank accounts to the ledger**, line by line, to the cent.
2. **Logs every vendor invoice**, and checks the contract vendors against their contracts.
3. **Fills in your tracking workbook and Marcus's vendor spend report**, both Excel files.

Then it gives you a short list of the things it could not settle by itself: the **exceptions**.
Those are yours. It never posts anything to the ledger and never changes your files: the workbook
it fills in is a copy.

![The Exceptions page, with the three steps across the top and the menu on the left](help_images/overview.png)

### The three steps

Every month is closed in the same three steps, shown across the top of each page. The step you are
on is dark blue, and a finished step has a green tick.

| Step | Page | What you do there |
|---|---|---|
| 1 | **Add files** | Give the tool the month's folder. It processes the files in a minute or two. |
| 2 | **Exceptions** | Decide what happens to each exception, one at a time. |
| 3 | **Review and send** | Check that nothing is left, then download the report and the workbook. |

**Bank reconciliation**, **Invoice log** and **Contracts and spend**, under *Look closer* in the
menu, show the detail behind every figure. **Set up** holds this computer's settings.

### The words it uses

| Word | Meaning |
|---|---|
| **Exception** | Something in the files the tool could not settle by itself: a price above contract, a missing invoice, an entry on the bank but not in the ledger. |
| **To look at** | An exception nobody has decided about yet. |
| **Waiting on someone** | You have looked, and the fix is not in yet: an invoice to follow, a vendor checking. |
| **Accepted as is** | It is right as it is, and no file will ever clear it. |
| **Fix it** | Give the tool the file that settles an exception, or put a document right. |
| **For information** | A note that needs no decision, at the bottom of the Exceptions page. |
| **Read once / read twice** | A scan or photo is read on this computer and again by the AI reader, and the two readings are compared. *Read once* means only one reading was possible. |

### Where your work is kept

Everything is saved as you go, in a folder called **Month-end close** in your Documents: each
month's close, your decisions and explanations, and a copy of every file you gave the tool. **Back
that folder up.** It is what lets next month start where this one ended. **Set up** shows exactly
where it is, and *Where things are kept, and backing up*, under **Setting up**, has the detail.

When you are done, press **Close the tool** at the bottom of the menu. Nothing needs to stay open.

### New on this computer?

Two things come first, and both are under **Setting up**: paste the AI key on **Set up**, and process
September once, so that October has September's close to build on. If you brought your **Month-end
close** folder from another computer, only the key is needed (see *How do I move to a new computer?*
in **Questions**).

### Asking the help assistant

The robot beside **Help**, at the bottom of the menu, opens a chat. Ask it how to do something, or
why the tool did something: *"How do I add an invoice that came late?"* It answers from this guide
and from the tool's own code.

![The help assistant, opened from the robot at the bottom of the menu](help_images/assistant.png)

- It is **on** to begin with. To switch it off, use **Help assistant** on **Set up**: then nothing is
  sent. It is also off whenever the **AI reader** is switched off, or no AI key is saved.
- What you type is sent to Anthropic's AI service, with the tool's own guides and code. **Nothing
  from your months, their files or your settings is sent.** It cannot see your figures, and it
  cannot change anything.
- It uses at most **$1.00 of AI a day** on each computer, then stops until the next day.

## Closing a month

### 1. Add the month's files

![The Add files page: the month in hand, and where to give the next month's folder](help_images/add_files.png)

1. **Put the month's files in one folder**: the ledger export, the bank statements, the invoices,
   and anything else that came in. Subfolders are fine, and so is a zip. File names do not matter:
   the tool looks inside each file to see what it is.
2. On **Add files**, which says which month is next, press **Upload directories** and choose the
   folder from wherever it is: the tool keeps its own copy. (*Upload files or a zip instead* and
   *Type the folder's location instead* do the same.)
3. Before anything is processed, the page says whose month the files are, from the ledger export,
   and whether it follows the last month processed, or warns that no ledger export is there. Press
   the button that names the month, such as **Process October 2026**.

The first time a month is processed takes up to a minute or two. Processing the same files again
takes seconds. When it is done, the tool opens **Exceptions**.

> [!NOTE] What has to be in the folder
> Only the **ledger export** is essential: without it nothing can be checked. **Contracts** and your
> **tracking workbook** only need to be there when they have changed, because the tool remembers
> them from last time.

> [!TIP]
> If the last month still has exceptions to look at, **Add files** offers to **Continue** with it
> first. Finish it before adding the next month: each month carries the last one's decisions forward.

### 2. Work through the exceptions

![One exception: what was found, the suggested step, the document beside it, and What happens next](help_images/exception.png)

When the files are processed, the tool opens **Exceptions** with a line saying how it went: accounts
reconciled, invoices logged, last month's exceptions cleared. The page shows one exception at a time:

- **The title** says what was found, with the amounts.
- **Suggested step** is what would usually settle it. It is only a suggestion: the tool never does it for you.
- **Suggested entry**, when there is one, is the entry that would put the books right. Book it in the
  accounting system if you agree: the tool never posts anything itself.
- **Source** names the documents and pages, and the document itself is shown on the right.
- **What happens next?** is where you decide: **Fix it**, **Waiting on someone** or **Accept as is**,
  each with an explanation in your own words (see the *Exceptions* tab).

Saving opens the next exception still to look at. **Previous** and **Next** move between them, and
the list of them all is underneath: click a row to open it. Notes *for information*, and any cover
email that came with the files (as a PDF, a text file or a saved .eml), are at the bottom of the page,
for reference only: nothing in them changes a figure.

### 3. Review and send

![Review and send: the checks before you send, and the two downloads](help_images/review.png)

**Before you send** checks three things: the bank accounts reconciled, no exception is left to look
at, and the month is up to date. Underneath is **the report** exactly as Marcus will see it.

- **Report (Excel)** is the vendor spend report for Marcus: one sheet in his layout. The contracts
  with a renewal to decide in the next 60 days are on top, then the contract vendors against their
  contracts, the rest of the spend by category, and your exceptions with your explanations.
- **Workbook (Excel)** is your tracking workbook, filled in, with added tabs for the exceptions, the
  entries to book and how the report ties to the ledger.

Send the report to Marcus. Every number on it names its source.

A month processed before the report became an Excel sheet has a **Make the report** button that
processes it again.

## Exceptions

### Fix it, Waiting on someone, or Accept as is

Every exception ends in one of three places. Each choice needs an explanation in your own words.

| Choice | Use it when | What happens |
|---|---|---|
| **Fix it** | A file would settle it (the missing invoice, the full statement, the ledger exported again), or a document itself is wrong. | The month is processed again with the file or the correction. The exception goes when the files no longer show it. |
| **Waiting on someone** | You have asked, and the answer or the paper is not in yet. | It comes back every month, with your explanation, until the files clear it. |
| **Accept as is** | It is right as it is, and no file will ever clear it. | It moves down the list, and your explanation prints with it on the report. |

![Waiting on someone, with Dana's explanation from her October 1 email](help_images/waiting.png)

### To look at, Waiting on someone, Accepted as is

Each exception shows where it stands, with the same word on the page, in the workbook and on the
report:

| Where it is | What it means | What happens after that |
|---|---|---|
| **To look at** | Nothing has been done about it yet. | It stays here, month after month, until you choose Fix it, Waiting on someone or Accept as is. |
| **Waiting on someone** | You have looked, and the fix is not in yet: an invoice to follow, the vendor checking. | It comes back every month, with your explanation, until the files clear it. |
| **Accepted as is** | It is right as it is, and no file will ever clear it, such as two deliveries the vendor confirmed were both real. | It moves down the list, and your explanation prints with it. A price above contract stays at the top of the exceptions on Marcus's report all the same: whether a price rise stands is his call too, and only an amendment signed by both parties clears it. |

### Nothing you write changes a figure

**Waiting on someone** and **Accept as is** record your decision. They book nothing, and they do not
carry out the suggested step. Only three things change a figure: adding a file, **Correct the
figures** on an invoice, and **Leave this document out of the month**. The last two each need a
reason, which prints on Marcus's report beside the figure it changed, and each can be taken back the
same way.

> [!EXAMPLE] MedWaste, September 2026
> MedWaste billed **410.00** against a contract price of **385.00**. The rep told Dana the price went
> up, but there is nothing in writing. Dana marked it **Waiting on someone**, explaining what the rep
> said. It still shows **25.00 above contract, in red**, on Marcus's report, with her explanation beside
> it, and it will until an amendment **signed by both parties** is in the contracts folder. That is
> on purpose: the report shows what the paperwork supports, and whether a price rise stands is
> Marcus's call too.

### What happens next month

- **Nothing drops off the list by itself.** An exception goes when the month's files clear it, or when
  you accept it. Otherwise it comes back next month, marked with the month it was first raised, and an
  item nobody has dealt with is still *To look at*.
- **If the figures behind an exception change**, it goes back to *To look at*, showing what you had
  decided and when, with your explanation kept, so an old decision is never applied to a new amount.
- **When a file clears it**, the Exceptions page says which exceptions the new files cleared.
- **Decisions saved by an earlier version are kept.** Open and Disputed read as Waiting on
  someone, and Resolved as Accepted as is. Nothing in the saved record is rewritten.

### Writing a good explanation

Write it for someone who was not there: Marcus reading the report, or you in three months.

| Instead of | Write |
|---|---|
| *Checking.* | *Asked Fresh Linen on Oct 2 whether both deliveries were real; they will reply by Oct 9.* |
| *OK.* | *The vendor confirmed two separate deliveries on Sep 16 and 17 (their email of Oct 3).* |
| *Price increase.* | *The rep says the price rose to 410 from September. Asked for a signed amendment on Oct 2.* |

Say **who**, **what** and **when**. For *Waiting on someone*, say when you expect it.

## Harder cases
<!-- one at a time -->

### An invoice arrived after the month was processed

You do not need to add the month's files again.

1. Open the exception about it on **Exceptions** and choose **Fix it**: for a missing invoice it offers
   **Add the invoice**.
2. Upload the invoice, write where it came from, and press **Add the invoice**.

The month is processed again in seconds, and your decisions are kept. An invoice that arrives even
months later is matched to the ledger entry it belongs to, and not counted twice, when its date or
its wording places it with that earlier job.

> [!EXAMPLE] QF Plumbing, September 2026
> The ledger has 1,440.75 for an emergency drain repair, with no invoice on file. Dana marked it
> **Waiting on someone**. When the invoice comes, **Fix it** then **Add the invoice** clears it.

![Fix it on the QF Plumbing exception: Add the invoice](help_images/fix_add_file.png)

### Any other file that came late, or a better copy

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

### A bank statement is missing a page

The tool reconciles what it has, checks that the ledger entries falling on the missing page add up to
the statement's totals, and raises an exception asking for the full statement.

1. Ask the bank for the full statement, and mark the exception **Waiting on someone** meanwhile.
2. When it comes: **Fix it**, then **Replace with the full statement**.

The incomplete statement stays on Marcus's report as an exception until then, so it never reads as a
clean reconciliation.

### The tool read an invoice wrong, or could not read it

If the tool read an invoice wrong, or could not read it at all (a scan too faint, a photo at an
angle), open it on **Invoice log** (or the exception about it) and use **Correct the figures** (for one
it could not read at all, **Enter this invoice's figures**). Type the vendor, the number, the date, the
amount before tax, the HST or GST, any other tax and the total. They must add up, as any reading must.
The tool then uses your figures in place of its reading: it matches the invoice to the ledger and to
its payment as usual. The correction and its reason print on Marcus's report, and it can be taken back
the same way.

> [!TIP]
> If a clearer copy of the invoice has come, add it instead: **Add or replace a file** on **Add files**.

### Two invoices look the same

The tool counts both and flags them, because it cannot know whether there were two deliveries.

1. Ask the vendor whether both are valid.
2. If they are, **Accept as is**, saying who confirmed it and when.
3. If one was billed twice, **Fix it** and leave that copy out with **Leave ... out of the month**: each
   copy has its own button, named, so you choose which goes. If the duplicate was already entered in
   the ledger, the tool suggests the entry to reverse it. Ask the vendor for a credit if it was paid.

![Fix it on the Fresh Linen exception: each copy can be left out on its own](help_images/fix_duplicate.png)

### A vendor billed above the contract price

Only an amendment **signed by both parties** changes a contract's price. A phone call, an email or a
letter from the vendor does not.

- If the vendor says the price went up, ask for the signed amendment and mark the exception **Waiting
  on someone**. When it comes, **Fix it**, then **Add the signed amendment**: the new price applies from
  the amendment's own date, and earlier months it covers are restated.
- If the vendor billed in error, ask for a credit.

Either way, a price above contract stays at the top of the exceptions on Marcus's report, in red,
whatever you record about it, until the signed paper is on file.

### A vendor billed below the contract price

Usually a catch-up bill is coming: the vendor has not yet applied a price change. The tool tracks
amounts by the month they are for, so when the catch-up comes, it nets to nil against the contract.

> [!EXAMPLE] PawPrint, September 2026
> Amendment No. 1 raised the price to 1,620.00 from September 1, but PawPrint billed the old 1,450.00.
> The suggested step is an accrual of 170.00. Book it if you agree, and mark it **Waiting on someone**
> until the catch-up invoice comes.

### You believe a contract's price is different from what the tool read

If the tool read a contract's price wrong, or a price was agreed with the vendor, open the contract on
**Contracts and spend** (or the exception about it) and use **Record the price you believe the contract
carries**: the monthly price before tax, the date it applies from, and your reason.

It changes no figure. The contract row, the count above contract and the exceptions still measure
against the price read from the paper on file; your price and reason are shown beside it, on Marcus's
report and in the workbook, so he sees both. The tool cannot tell a contract it read wrong from a price
agreed by phone, so it never chooses between them.

The price in force changes only with a paper signed by both parties: add it to the month's files (the
exception offers **Add the signed amendment**). Once the paper on file carries your price, your record
no longer shows on the report, and the tool says it can be taken back. If the tool misread the
contract, add a clearer copy as well.

### The tool suggests entries to book

Bank items the ledger does not have yet (account fees, interest, merchant fees) and corrections such
as an invoice entered with the wrong amount come with a suggested entry.

1. Book them in the accounting system. The tool never posts anything itself.
2. Export the ledger again, and on the exception use **Fix it**, then **Add the updated ledger export**.
   The new export takes the place of the old one, and the exceptions it settles go.

> [!EXAMPLE] Clearwater Diagnostics, September 2026
> Invoice CDL-06120 totals 2,384.87, but the ledger has 2,884.87: 500.00 too high. Its total was under a
> sticky note; the tool worked it out from the lines. Book the 500.00 correction, then add the updated
> ledger export.

### A document should not count at all

A true duplicate, something sent by mistake, or a file that is not what the tool took it for (a price
list read as a contract): **Fix it**, then **Leave this document out of the month**, with your reason. It
can be put back the same way. If an invoice left out is already in the ledger, the tool suggests the
entry to reverse it, so do not use this for an invoice that is right but was read wrong: correct its
figures instead.

### Undoing a file you added

Every file you add or replace is recorded, with who did it, when and your explanation. **Undo the last of
these**, on **Add files**, goes back to the files as they were before. The tool never overwrites the
month's files.

### An earlier month changed, and the next one says *needs updating*

If you process an earlier month again and its results change, the months after it are marked *needs
updating* in the **Month you are working on** list, because they were built on the old version. Open
each one in order, and press **Update this month** on its Exceptions page.

### An invoice in another currency

The tool reads the currency printed with the amounts (USD, US$, €, £), counts the invoice at what the
ledger paid for it in Canadian dollars, and flags it. A ledger entry with the invoice's own figure is
raised, because it looks unconverted. The tool does not look up exchange rates. The **Default currency**
(CAD unless changed) is on **Set up**.

### Invoices sent as Word or Excel files

A .docx or .xlsx invoice is read like a typed PDF when the file itself says it is an invoice (a heading
such as *Invoice* or *Credit note*, with an invoice number or a total due). Older formats (.doc, .xls)
and email files (.msg) are listed as not used: save the attachment as a PDF, .docx or .xlsx.

### Starting another clinic

Process its files the same way: the tool keeps a separate memory for each clinic, named in the ledger
export. For a clinic's first month, include its contracts and its tracking workbook. Treat that first
month as a trial and check the results against your own close: the tool has so far seen Lakeshore's
files only.

One thing to expect in a first month: if last month's reconciliation had open items (bank charges not
yet booked, a payment that had not reached the bank), the bank and ledger opening balances will differ
and the tool has no earlier month to explain it. It shows the difference and points at the entries that
account for it. From the second month on it carries open items forward by itself.

### What the tool does not handle yet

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

## Problem files

What the tool does by itself when something in the month's files is missing, wrong or unusual. Whatever
it cannot settle becomes an exception for you. To find a case quickly, search for a word in the box
above.

### The ledger export and the month's folder

| What happened | What the tool does |
|---|---|
| No ledger export | Stops and says so. Nothing else can be checked without it. |
| The ledger export does not give an account's opening balance | Takes last month's closing balance for it, and says so. In a clinic's first month there is none to take: it says which line to add to the export. |
| A spreadsheet that cannot be opened | Lists it as not used and says so. If it was the ledger export, the message when processing stops names it. |
| A zip inside the month's folder that is damaged or protected with a password | Lists it (or the files in it that are protected) as not used, says why, and does everything else. |
| The month's files arrive as a zip with a password | **Add files** says so before anything is processed: unzip it yourself and give the folder. |
| A working paper kept as a spreadsheet or Word file (an aged payables list, a payroll register, a price list, a purchase order, a cost plan) | Not used, with the reason, wherever it is in the folder. It is never counted as spend and never sent to the AI reader. If it is really a bill, save it as a PDF into the invoices folder. |
| The workbook is open in Excel | Saves the new copy under a slightly different name. |

### Bank statements and the bank reconciliation

| What happened | What the tool does |
|---|---|
| A bank statement is missing | Skips that account, says so, and does everything else. The missing statement is among the exceptions on Marcus's report, so it never reads as a clean bank reconciliation. |
| A statement is missing a page | Reconciles what it has, checks that the ledger entries on the missing page add up to the statement's totals, and asks for the full statement. |
| The same statement is in the folder twice | Uses the more complete copy once and names the one it left out. |
| A statement for a different month is in the folder | Sets it aside and says which month it belongs to. To replace an incomplete statement from an earlier month, add the full one to that month's files and run that month again. |
| Another clinic's bank statement is in the folder | Leaves it out of this clinic's reconciliation (almost none of its transactions are in this ledger) and says so. |
| A bank statement that will not add up, typed or scanned | Asks the AI reader for a second reading, and uses it only if it passes the same proof as any reading: every line follows the running balance, and the lines add up to the statement's totals. Otherwise it says what does not add up. |
| An item in the ledger has not reached the bank by month-end | Calls it timing only when it is: a cheque not yet cashed, or a payment or deposit too close to month-end for that payee's usual speed. A counter deposit days old and still missing is raised. |
| A cheque the bank cleared for a different amount | Pairs it with its ledger entry by the cheque number, says whether the digits look swapped, and tells you what to check. Nothing is suggested for booking. |
| A payment taken from one bank account but booked against the other | Raises it once, with the entry that moves it to the right account. |
| A payment returned and sent again (a payroll deposit, say) | Pairs the two; nothing to book. |
| The bank's download of the first days of next month (CSV) | Uses it to say which items in transit went through. |

### Invoices and payments

| What happened | What the tool does |
|---|---|
| An invoice is in the ledger but not in the folder | Logs it from the ledger entry and asks for the invoice. When it arrives, even months later, it is matched to that entry and not counted twice, provided its date or its wording places it with the earlier job. If it has also been entered in the ledger again, the tool says so, because the cost is then in two months. An invoice dated later that only has the same amount is counted in its own month, and the tool points out the coincidence for you to decide. |
| An invoice is in the folder but not in the ledger | Logs it, counts it, and tells you it has not been entered. |
| A bill was paid straight from the bank, not through accounts payable | Ties the invoice to that entry, counts it, and keeps it off the unpaid list. |
| A payment's memo names no invoice | Matches it to the vendor's invoice of that amount, or to the invoices and credit notes that add up to it; failing that, to the oldest unpaid first, and says which it did. |
| An invoice for another clinic, or dated before this month | Sets it aside, does not count it, and tells you. |
| The same invoice twice | The exact same file is counted once. Two invoices that look alike are both counted and flagged for you to check. |
| An invoice entered in the ledger twice | Counts it once, keeps it off the unpaid list a second time, and suggests the reversing entry. If you have already reversed it, says so and counts neither entry. |
| Several invoices scanned into one file | Reads each one on its own. |
| An invoice in another currency | Reads the currency from the codes or signs printed with its amounts (USD, US$, €, £, CHF), and euro amounts such as 1.234,56. Uses the Canadian dollar amount the ledger paid, when the entry names the invoice, and says so. A ledger entry with the invoice's own figure is raised: it looks unconverted. |
| A bill in plain "$" from a vendor in the United States | Reads it as Canadian dollars (the default currency) and raises a note to check which dollar it was billed in. |
| An invoice sent as a Word or Excel file | Reads it like a typed PDF, and shows it beside its figures, when the file itself says it is an invoice (a heading such as Invoice or Credit note, with an invoice number or a total due). A scan pasted into a Word file is read by text recognition. An old .doc or .xls file is listed as not used, asking for a .docx, .xlsx or PDF copy. |
| An invoice in French | Reads it (Facture, Sous-total, TPS and TVQ, amounts like 1 234,56). Quebec sales tax charged to the clinic is raised, and only the GST is counted as recoverable. |
| An employee's expense claim | Logs it once, tied to its payment, and raises any item with no receipt. The receipts behind the form are not counted again. |
| A vendor's statement of account | Compares it with the books: an invoice the clinic never received, or a payment the vendor says it never got, is raised. |
| A letter announcing new bank details or a new price | Raises it. Bank details are to be confirmed by phone; a price changes only with an amendment signed by both parties. |
| A packing slip, a quote or a payment reminder | Not logged as an invoice; a reminder is raised for you to check. |

### Contracts and amendments

| What happened | What the tool does |
|---|---|
| A signed amendment arrives as a file of its own | Adds it to the contract it amends, whether that contract is in this month's folder or remembered from an earlier one, and applies the new price from the amendment's date. A back-dated amendment restates the earlier months it covers. |
| A scanned page inside a typed PDF (a signed amendment scanned onto the end of a contract) | Reads that page by OCR and the typed pages exactly, and gives the AI reader pictures of every page, so the scanned page is seen. |
| An amendment that is not signed by both parties (a draft, or signed by one side only) | Does not apply it. The price stays where it was, and the amendment is raised every month, with the reason, until a signed copy is in the folder. |

### Scans, photos and the two readers

| What happened | What the tool does |
|---|---|
| A scan or photo it cannot read reliably | Uses the AI reading, compares the two, and flags any disagreement. It never guesses an amount. If the figures are wrong, enter them with **Correct the figures** (**Enter this invoice's figures** for one it could not read at all). |
| A total it cannot read (a stamp or a note over it) | Works it out from the line items and says it did. |
| A page scanned sideways or upside down, or a photo that is tilted | Turns or straightens it before reading it, and shows the AI reader the page the right way up. |
| A "searchable PDF" from the office scanner | Reads the scan itself. The text the scanner recognised is not taken as typed text, so it gets the same second reading as any scan. |
| Several pages scanned into one TIFF file | Reads every page. |
| No AI key, or no internet | Runs with the local reading only and marks those documents as read once. |
| The AI reader or text recognition switched off on Set up | Does not use it at all, and says on each document that it was switched off. |

## Looking closer

### Bank reconciliation

![Bank reconciliation: one tab per account, the counts, and the proof](help_images/bank.png)

One tab per bank account. The boxes count the statement's lines, those matched to the ledger, those on
the bank only and those in the ledger only. **Proof** walks from the ledger balance to the bank balance:
the difference must be 0.00. Underneath are the rows that need a look; **Show every row** shows them all.

### Invoice log

![Invoice log: every invoice of the month, with its source document](help_images/invoice_log.png)

Every invoice of the month, with what was paid and what is still owed. **Show** narrows the list (still
owed, not counted, contract vendors) and **Find** looks up a vendor or an invoice number. Click a row to
see the invoice beside its lines, its ledger entry and its payment, and to **Correct the figures** if
it was read wrong.

### Contracts and spend

![Contracts and spend: each contract vendor against its contract, and the rest of the spend by category](help_images/contracts.png)

What Marcus's report is built from: each contract vendor against the price in force (*Running
difference* adds it up over the months), the rest of the spend by category, and how the report's total
ties to the ledger. **The contracts on file**, further down, shows each contract's prices and the dates
they apply from, beside the contract itself, and is where to record the price you believe it carries.

### Every figure names its source

Wherever a figure comes from a document, the page, the workbook and the report name the file and the
page, or the ledger entry. If a number looks wrong, click its row to see the document.

## Questions
<!-- one at a time -->

### Does the tool change my files, or post to the ledger?

No. It works on its own copy of the files you give it, and the workbook it fills in is a copy. It
suggests entries; you book them.

### I explained MedWaste's price rise. Why is it still red on the report?

Because only an amendment signed by both parties changes a contract's price. Your explanation prints
beside it, so Marcus sees what the rep said, but the report shows what the paperwork supports until the
signed paper is in the contracts folder.

### Can I process a month again?

Yes, as often as you like. Each time replaces that month's results; your decisions and explanations are
kept. If an earlier month's results change, the later months say *needs updating*.

### What happens to my decisions when a month is processed again?

They are kept. An exception whose figures changed goes back to *To look at*, showing what you had
decided, so you can check it still holds.

### What is sent to the AI service?

Two things can use AI, and each has its own switch on **Set up**. Both send to Anthropic.

**The AI reader** sends a document for a second reading in these cases only:

- a scan or photo of an invoice, or of another paper from a vendor (a reminder, a quote, a receipt);
- every contract, typed or scanned;
- a typed invoice (a PDF, Word or Excel file) whose own reading has a problem, such as a total it
  cannot read or figures that do not add up;
- a bank statement, typed or scanned, whose own reading does not add up.

It never sends the ledger export, your tracking workbook, a covering email or note, a file holding
several invoices, or a file the tool does not use (a working paper kept as a spreadsheet or Word file,
a bank statement made in Word or Excel). An employee's expense claim, and a typed paper that is not a
bill (a statement of account, a reminder, a quote or a receipt), stay on this computer once the tool has
read them as such.

**The help assistant** sends only what you type in its window, with the tool's own guides and code.

With the **AI reader** off, nothing is sent at all, and the help assistant is off too.

### Can I use the tool without AI?

Yes. Switch off the **AI reader** on **Set up**. Scans and photos are then read once, on this computer,
and say so. With **Text recognition (OCR)** off as well, every scan and photo is listed for you to enter
by hand; typed PDFs and spreadsheets are still read exactly.

### What does the AI cost?

The AI reader costs about 25 cents for a month like Lakeshore's September; saved readings are reused, so
processing the same files again costs nothing. The help assistant uses at most $1.00 a day on each
computer.

### How do I move to a new computer?

Copy the **Month-end close** folder from your Documents into Documents on the new computer, install the
tool there, and paste the AI key on **Set up**. The tool carries on where it left off.

### Why does the first month for a new clinic not reconcile?

If the previous month had open items (bank charges not yet booked, a payment that had not reached the
bank), the tool has no earlier month to carry them from. It shows the difference and points at the
entries that explain it. From the second month on it carries open items itself.

### What does *Read once* mean beside an invoice?

That only one reading of a scan or photo was possible: no AI key, the AI reader switched off, or no
internet. Check its figures against the document beside it.

## If something goes wrong
<!-- one at a time -->

### Processing stopped

The message says why. The usual cause is that the ledger export was not among the files: add it and
process again. If it says the tool itself went wrong, it names where it stopped and where the details
are saved: send that file to whoever supports the tool. Processing the same files again will stop in
the same place, so close that month the usual way in the meantime.

### The tool was closed before the files were finished

The computer restarted or was shut down while a month was being processed. Process the files again.

### An exception says the tool could not finish one of its checks

The month was completed without that check, and the rest is as usual. Do that part by hand for the
month, and send the details to whoever supports the tool. If the check feeds Marcus's report, his
report says so too.

A document or a contract the tool trips on is set aside the same way, with an
exception of its own: an invoice set aside still counts through its ledger entry, and
entering its figures with **Correct the figures** usually lets the tool take it in.

### A month cannot be opened, or part of the memory could not be read

One of the tool's own files is damaged. The tool keeps a copy ending `.damaged` beside it in the
**Month-end close** folder and carries on without it. Add that month's files again to process it
afresh: your decisions are kept separately.

### Review and send says the workbook or the report could not be brought up to date

The
message says why, and the download is the copy made before (with its time), or there is
none. This is a fault in the tool: send the message to whoever supports it.

### The browser did not open, or I closed the tab

Start the tool again from **Month-end tool**. When it is already running, that only opens it in your
browser again.

### The tool will not start

It says why, and what to do, in the window (or, started from
the Month-end tool app on a Mac, in a message): connect to the internet; ask IT to allow
pypi.org, files.pythonhosted.org and github.com; free up disk space; allow the tool in
Windows Security, or the Documents folder in the Mac's Privacy & Security settings. A tool
whose own files were damaged (by antivirus, say) is repaired by itself. If the message
asks for a file, it names it: the logs are in this computer's own folder for the tool (see *Where things are kept, and backing up* under **Setting up**), under `logs`,
and the Set up page shows where.

### The tool says text recognition could not be installed

The tool runs, and typed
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

### A number looks wrong

Click its row to see the document. If an invoice was read wrong, use **Correct the figures**. If a
contract was, record the price you believe it carries and add a clearer copy. Either way, tell whoever
supports the tool which file it was, so the reading can be improved.

### The workbook is open in Excel

The tool saves the new copy under a slightly different name. Close the old one when you can.

## Good habits

### Every month

- **Process the files as soon as they are in**, even if some are missing. The tool tells you what is
  missing, and the late files can be added on their own afterwards.
- **Give it the files as they came.** Do not merge or edit them: the tool reads what is inside, and
  file names do not matter.
- **Work through every exception before you send.** **Review and send** checks that none is left.
- **Finish a month before adding the next one.** Each month starts from the last one's close and
  decisions.
- **Book the suggested entries, then add the updated ledger export**, so the month shows the books as
  they now stand.

### Decisions

- **Prefer Fix it.** Most exceptions are cleared by a file, not by a decision.
- **Use Waiting on someone, not Accept as is, for anything a paper will settle**: a missing invoice, a
  full statement, a signed amendment.
- **Never accept a price rise without a signed amendment.** Record what the vendor said, mark it
  Waiting, and ask for the paper.
- **Say who, what and when** in every explanation. Marcus reads them.

### Keeping it safe

- **Back up the Month-end close folder** in your Documents. It holds everything.
- **Keep the AI key to this computer.** Paste it on **Set up**; it is never written to a workbook or a
  report.
- **Treat a new clinic's first month as a trial**, and check it against your own close.

## Setting up

What is done once on each computer, and where the tool keeps things.

### Installing the tool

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
     unzipped folder is no longer needed and can be deleted.
   - The tool installs for you only, in your own folders, so it needs no administrator. If
     your computer blocks it all the same, your IT team needs to allow it.
3. Your browser opens on the tool. Go to **Set up** and paste the AI key you were given (see
   *The AI key, how files are read, and the currency*, below).

### What the computer needs

A Mac needs macOS 13 or later, on Apple Silicon or Intel, and macOS 14 or later for the
tool's own text recognition (see *The tool says text recognition could not be installed* under
**If something goes wrong**). Windows needs Windows 10 or later, 64-bit. On an older system the
tool says so, and what to do.

### Installing a newer version

Unzip it and double-click its Start file the same way: it replaces the old one, and your
months and notes stay as they are. A copy older than the one installed never replaces it: the
window says *This copy is older than the tool already installed; start it from Month-end tool.*

### The AI key, how files are read, and the currency

All three are on **Set up**.

- **The AI key.** Paste the AI key you were given. It lets the AI reader take a second reading of
  some of the month's documents: which ones is under *What is sent to the AI service?* in
  **Questions**. The help assistant needs it too. It is saved on your computer only.
- Under **How files are read** are two switches, both on to begin with:
  the **AI reader** and **Text recognition (OCR)**, the reading of scans and photos on this
  computer. Either can be switched off, and stays off on this computer until you switch it
  on again. With the AI reader off, no document is sent to the AI service. With both off,
  typed PDFs and spreadsheets are still read, but every scan and photo is listed for you to
  enter by hand.
- Under **Currency** is the **Default currency**, CAD to begin with: the currency your ledger
  is kept in. Leave it unless the clinic keeps its books in another currency.
- Under **Help assistant** is the help assistant's own switch, on to begin with (see *Asking the
  help assistant* under **Start here**).

### The first time: process September once

A tool that has never been used starts with no memory. (If you brought your **Month-end close**
folder from another computer, it has its memory already: skip this.) October
builds on September's close (the six unpaid invoices, the three bank items not yet
booked, the lab correction, the plumbing invoice still to come), so September has to be
processed here first.

1. The tool opens on **Add files**, which says Lakeshore Clinic's
   September 2026 files are already here: press **Process September 2026**. It takes under a
   minute, then opens September's **Exceptions**, with Dana's October 1 email at the bottom of
   the page.
2. Mark MedWaste, QF Plumbing and the incomplete operating statement **Waiting on
   someone**, with the explanations below: under **What happens next?**, choose **Waiting on
   someone**, write the explanation and save.

| Exception | Explanation to write |
|---|---|
| MedWaste, billed above its contract price | Dana (Oct 1 email): the rep told her in the summer that pickup prices went up and she agreed. Dana (reply to questions): the new price applies from September, and there is nothing in writing. |
| QF Plumbing, no invoice on file | Dana (Oct 1 email): an emergency on the 9th, paid the same day. Dana (reply to questions): not found yet; she will send it when she does. |
| The operating account's statement is incomplete | Dana (reply to questions): the bank cannot provide page 3 before the deadline. When the full statement comes, it takes the place of this copy. |

The workbook and report sent with the tool already carry these notes. You do
this once. From then on each month builds on the one before.

### Starting and closing the tool

The tool runs in the background: no window needs to stay open. When you are done, press
**Close the tool** at the bottom of the menu on the left. Your work is saved as you go. Starting
the tool while it is already open only shows it in your browser again.

### Where things are kept, and backing up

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

### The same thing from the command line

For anyone who prefers typing, and has uv installed. Open a terminal in the folder that holds the
tool's code (**Tool files** in the unzipped download, or the unzipped **Source code**):

```
uv run --extra ocr monthend doctor                  check this computer is ready
uv run --extra ocr monthend preflight <folder>      list what is in a folder, without running
uv run --extra ocr monthend run <folder or zip>     run a month (add --no-ai or --no-ocr to switch a reader off for that run)
uv run --extra ocr monthend status                  the months run so far and what is to look at
uv run --extra ocr monthend note 3 --status Accepted --note "The vendor confirmed both deliveries."
uv run --extra ocr monthend exclude <file> --reason "Sent twice by the vendor."
uv run --extra ocr monthend show <file>             see how one document reads
```

The notes in September's workbook and report were put in this way, from Dana's October 1 email
and her replies to the questions put to her. In the app the same is done on the **Exceptions** page,
under **What happens next?** (see *The first time: process September once*, above):

```
monthend note "MedWaste" --status Waiting --note "Dana (Oct 1 email): the rep told her in the summer that pickup prices went up and she agreed. Dana (reply to questions): the new price applies from September, and there is nothing in writing."
monthend note "QF Plumbing" --status Waiting --note "Dana (Oct 1 email): an emergency on the 9th, paid the same day. Dana (reply to questions): not found yet; she will send it when she does."
monthend note "statement is incomplete" --status Waiting --note "Dana (reply to questions): the bank cannot provide page 3 before the deadline. When the full statement comes, it takes the place of this copy."
```
