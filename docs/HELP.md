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
| 1 | **Add files** | Give the tool the month's folder. It processes the files in under a minute. |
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
where it is.

When you are done, press **Close the tool** at the bottom of the menu. Nothing needs to stay open.

### Asking the help assistant

The robot beside **Help**, at the bottom of the menu, opens a chat. Ask it how to do something, or
why the tool did something: *"How do I add an invoice that came late?"* It answers from this guide
and from the tool's own code.

![The help assistant, opened from the robot at the bottom of the menu](help_images/assistant.png)

- It is **off** until you turn it on, in its window or on **Set up**. It also stays off whenever the
  **AI reader** is switched off.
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
2. On **Add files**, press **Upload directories** and choose the folder. (*Upload files or a zip
   instead* and *Type the folder's location instead* do the same.)
3. Before anything is processed, the page says whose month the files are, from the ledger export,
   and whether it follows the last month processed. Press the button that names the month, such as
   **Process October 2026**.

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

The page shows one exception at a time:

- **The title** says what was found, with the amounts.
- **Suggested step** is what would usually settle it. It is only a suggestion: the tool never does it for you.
- **Source** names the documents and pages, and the document itself is shown on the right.
- **What happens next?** is where you decide: **Fix it**, **Waiting on someone** or **Accept as is**,
  each with an explanation in your own words (see the *Exceptions* tab).

Saving opens the next exception still to look at. **Previous** and **Next** move between them, and
the list of them all is underneath: click a row to open it. Notes *for information*, and any cover
email that came with the files, are at the bottom of the page, for reference only.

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

## Exceptions

### Fix it, Waiting on someone, or Accept as is

Every exception ends in one of three places. Each choice needs an explanation in your own words.

| Choice | Use it when | What happens |
|---|---|---|
| **Fix it** | A file would settle it (the missing invoice, the full statement, the ledger exported again), or a document itself is wrong. | The month is processed again with the file or the correction. The exception goes when the files no longer show it. |
| **Waiting on someone** | You have asked, and the answer or the paper is not in yet. | It comes back every month, with your explanation, until the files clear it. |
| **Accept as is** | It is right as it is, and no file will ever clear it. | It moves down the list, and your explanation prints with it on the report. |

![Waiting on someone, with Dana's explanation from her October 1 email](help_images/waiting.png)

### Nothing you write changes a figure

**Waiting on someone** and **Accept as is** record your decision. They book nothing, and they do not
carry out the suggested step. Only three things change a figure: adding a file, **Correct the
figures** on an invoice, and **Leave this document out of the month**. The last two each need a
reason, which prints on Marcus's report beside the figure it changed.

> [!EXAMPLE] MedWaste, September 2026
> MedWaste billed **410.00** against a contract price of **385.00**. The rep told Dana the price went
> up, but there is nothing in writing. Dana marked it **Waiting on someone**, explaining what the rep
> said. It still shows **25.00 above contract, in red**, on Marcus's report, with her explanation beside
> it, and it will until an amendment **signed by both parties** is in the contracts folder. That is
> on purpose: the report shows what the paperwork supports, and whether a price rise stands is
> Marcus's call too.

### What happens next month

- **Nothing drops off the list by itself.** An exception goes when the month's files clear it, or when
  you accept it. Otherwise it comes back next month, marked with the month it was first raised.
- **If the figures behind an exception change**, it goes back to *To look at*, showing what you had
  decided and when, so an old decision is never applied to a new amount.
- **When a file clears it**, the Exceptions page says which exceptions the new files cleared.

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

### A bank statement is missing a page

The tool reconciles what it has, checks that the ledger entries falling on the missing page add up to
the statement's totals, and raises an exception asking for the full statement.

1. Ask the bank for the full statement, and mark the exception **Waiting on someone** meanwhile.
2. When it comes: **Fix it**, then **Replace with the full statement**.

The incomplete statement stays on Marcus's report as an exception until then, so it never reads as a
clean reconciliation.

### The tool read an invoice wrong, or could not read it

Open the invoice on **Invoice log** (or the exception about it) and use **Correct the figures** (for one
it could not read at all, **Enter this invoice's figures**). Type the vendor, the number, the date, the
amount before tax, the HST or GST, any other tax and the total. They must add up, as any reading must.
The tool then uses your figures in place of its reading, and the correction and its reason print on
Marcus's report.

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

Open the contract on **Contracts and spend** (or the exception about it) and use **Record the price you
believe the contract carries**: the monthly price before tax, the date it applies from, and your
reason. It changes no figure: it is shown beside the price read from the paper, on the report and in
the workbook, so Marcus sees both. If the tool misread the contract, add a clearer copy as well.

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
can be put back the same way. Do not use it for an invoice that is right but read wrong: correct its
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
export. For a clinic's first month, include its contracts and its tracking workbook, and treat that
month as a trial: check it against your own close. If last month had open items, the opening balances
will differ, and the tool shows the difference and the entries that explain it.

### What the tool does not handle yet

These are flagged for you to deal with by hand: an invoice covering several clinics; a contract charge
for part of a month; a contract billed quarterly or yearly (it shows as not invoiced in between); two
invoices photocopied side by side on one page (correct one, add the other as its own file); and a vendor
that changes its name.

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
are saved: send that file to whoever supports the tool, and close the month the usual way meanwhile.

### The tool was closed before the files were finished

The computer restarted or was shut down while a month was being processed. Process the files again.

### An exception says the tool could not finish one of its checks

The month was completed without that check. Do that part by hand for the month, and send the details
to whoever supports the tool. If the check feeds Marcus's report, his report says so too.

### A month cannot be opened, or part of the memory could not be read

One of the tool's own files is damaged. The tool keeps a copy ending `.damaged` beside it in the
**Month-end close** folder and carries on without it. Add that month's files again to process it
afresh: your decisions are kept separately.

### The browser did not open, or I closed the tab

Start the tool again from **Month-end tool**. When it is already running, that only opens it in your
browser again.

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
