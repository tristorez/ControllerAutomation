# How the tool decides

The rules the tool follows where the files or the brief left a choice, in detail, for anyone working on
the tool. Most began as an assumption about Lakeshore's files. `ASSUMPTIONS.md` is the short list of what
was assumed for Lakeshore's September, and what Dana and Marcus answered; it is the one sent to the client.

## About the numbers on the report

1. **"Before HST" means the total less HST that comes back.** Recoverable HST is left out;
   tax that is a real cost stays in. So insurance shows 2,386.80, which includes 176.80 of
   Ontario retail sales tax. This matches how the ledger books it.
2. **An invoice counts in the month the ledger booked it.** If it is not in the ledger yet, it
   counts in the month of its invoice date. The Metro Gas bill dated September 16 for August
   usage is September spend.
3. **The price in force comes from the signed contract and its amendments**, read from the
   contract files. Dana's "Contract vendors" tab is compared with them, not used in their
   place. That tab was missing both amendments. The contracts folder is taken as complete:
   the tool cannot know about an agreement nobody filed, such as a discount a vendor is not
   applying. **Dana answered** that as far as she knows the folder is complete, and that
   MedWaste's increase is the only change she knows of that is not in writing.
4. **A verbal agreement is not a contract change.** MedWaste's contract says the price changes
   only by a signed written amendment. So 410 against 385 stays on the report as 25.00 above
   contract, with Dana's explanation beside it, until a signed amendment is in the contracts
   folder. The report calls it a price rise without a signed amendment, in red, and gives
   what it adds up to over a year (300.00) if it continues. **Dana answered** that there is
   nothing in writing: the rep told her the price went up from September. Only an amendment
   signed by both parties would change it (see 15); a letter or email from MedWaste would not
   by itself.

## About individual items

5. **The three bank-only items** (account fee, interest, merchant fees) are suggested as
   entries with plain account names, because September's ledger export has no bank charges
   or interest account to copy. Once the ledger has such accounts (after Dana books them),
   later suggestions use the clinic's own account numbers.

## About the bank reconciliation

6. **The 65,000 sweep to head office** is matched to its ledger entry like any transfer. The
   head office account itself is outside this clinic's reconciliation.
7. **The scanned payroll statement** is read by OCR and proven by its own running balance and
   totals. It is sent for an AI reading only if that proof fails, which in September it did
   not; scanned invoices and contracts always are.

## About reading the files

8. **The AI reading stays on for these test files.** The tool reads every file on the computer
   first. It also sends these to an AI service (Anthropic) for a second reading: every
   contract, scanned and photographed invoices, a typed invoice the computer cannot read
   cleanly, and a scanned bank statement whose own reading does not add up. That is about 25
   cents a clinic a month, under Anthropic's commercial terms, which do not allow training on
   what is sent. **Marcus answered** that "these are made up, so send what you need. Tell me
   on the call what you'd do with real ones." For real documents the choice stays his, made
   on the call: send them, or keep everything on Dana's computer (the "AI reader" switch on
   the Set up page). The fund's own rules on AI providers would decide it. Nothing real goes
   through it until then.

## About carrying one month into the next

9. **October continues from September.** The tool expects next month's ledger to open at
   this month's closing balances and starts from what was open: six unpaid invoices, three
   bank items not yet booked, the 500.00 lab correction and the plumbing invoice it is
   waiting for. If the opening balances do not roll, it says so and shows the difference.
10. **Dana's email is not read by the tool.** It is shown beside the results for reference.
    The two things in her October 1 email that bear on an exception (the MedWaste rep's
    price rise, the plumbing invoice to follow) were recorded by hand as her notes on those
    exceptions. Her point about the insurer's claim paid as one deposit against two ledger
    entries, needed no note: the tool matched 4,180.00 to 2,100.00 and 2,080.00 by itself.
11. **A price rise without paperwork is always flagged to Marcus.** Whether a price rise
    stands is his question as much as Dana's, and the cost plan is his. So a price above
    contract with no signed amendment is named as such on every line that shows it, in red in
    the contract table, with what it adds up to over a year. It stays at the top of the
    exception list whatever Dana records about it, Waiting on someone or Accepted as is, with
    her explanation beside it, until a signed amendment is in the contracts folder. Nothing she
    records moves it down the list or out of red in the table.
12. **Contract differences lead the exception list**, above bank and ledger items, because
    the report's reader asked about anything above contract. A bill below contract is listed
    too, after any above it, in amber: it usually means a catch-up bill is coming.
13. **A catch-up bill is not an overcharge.** Amounts are tracked by the month they are for,
    so 1,620.00 plus September's 170.00 in one later invoice nets to nil against the
    contract and is reported for information. On the report it is not red and is not counted
    among the vendors above contract; its note says it is a catch-up.
14. **A clinic's first month may not reconcile by itself.** If last month's reconciliation
    had open items, the tool has nothing to carry them from. It shows the opening difference
    and points at the entries that would explain it. From the second month it carries open
    items itself. September at Lakeshore had none, because August was fully reconciled.
15. **A price change counts only when both parties have signed it.** All five contracts say
    their price changes only by a signed amendment. An amendment that is unsigned, or signed
    by one side only, is not applied: the price in force stays where it was, and the
    amendment is raised every month until a signed copy is in the folder. A signed one
    applies from its own date, even if that is earlier than the month it arrives in, and
    the earlier months are restated. One limit: the AI reader is asked for signed
    amendments only, so on a computer with no text recognition of its own, an unsigned
    amendment that is a scan is not seen at all. The price stays where it was either way.
16. **A price Dana records changes no figure.** The controller can record the price she believes
    a contract carries, from a date, with her reason; it is shown beside the price read from the
    paper on file, on Marcus's report and in the workbook, and changes no figure, because the
    tool cannot tell a contract it read wrong from a price agreed by phone, and only a paper
    signed by both parties changes the price in force.
17. **A late invoice is matched to an earlier entry only when something ties it there.** When
    the plumbing invoice arrives it is matched to September's entry, and not counted again,
    if it is dated before the month it arrives in or if it names the day of the job. The
    same amount is not enough by itself: rent, cleaning and the lease are the same amount
    every month. An invoice dated in the month it arrives, with nothing on it about the
    earlier job, is counted in that month, the tool points out that the amount is the same,
    and Dana decides. If a late invoice has also been entered in the ledger again, the tool
    says the cost is now in two months.
18. **Marcus's report is an Excel sheet in his own layout, and his items are all on it.** It is
    the layout from Dana's workbook: contract vendors against their contracts, the rest of the
    spend by category, then the controller's exceptions, each with Dana's note. Dana's workbook
    carries the same sheet as its report tab. Above it are the renewals to decide: a fixed-term
    contract that renews unless notice is given is listed once the last day for notice is 60
    days away, with a vendor's letter about the renewal price beside it. Dana's exception list
    mentions the notice date from 90 days, so she sees it a month before Marcus. A contract with
    no fixed term, or one that simply ends, has no renewal to list. A document Dana leaves out is
    listed for information with her reason, and the reason is also printed beside the figure it
    changed.

## Added after a harder rehearsal October

19. **HST is 13%, as in Ontario.** Tax above 13% of an invoice's subtotal is raised. Tax below
    it is not, because some lines are exempt.
20. **A bill that covers several months is raised, not spread.** A year's subscription booked
    in one month is counted in the month the ledger booked it, as every invoice is, and Dana
    is told to treat it as prepaid. The tool never posts the spreading entry itself.
21. **A statement belongs to this clinic only if its activity is in this ledger.** One whose
    amounts are almost all missing from the ledger's bank accounts is another clinic's (or
    another account's) and is left out, whatever its name or account type.
22. **A vendor's letter is not a contract.** A new price announced by letter is raised every
    month it is in the folder, and is applied only when an amendment signed by both parties is.
23. **An employee's expense claim is spend, not a vendor invoice.** It is logged once, against
    the payment to the employee, with the claimant as the payee. An item with no receipt is
    raised: it cannot be supported, and no HST can be claimed on it.
24. **A French amount has exactly two decimals after its comma.** "420,00" is 420.00. A form
    that is neither English nor French, such as "1,234,56", is not read as an amount at all:
    the tool flags it rather than guess.

## About the cost plan

25. **The report has no plan column for now.** There is no cost plan in the files. The report
    checks the contract vendors against their contracts and groups the rest of the spend by
    category, as Dana's layout does. **Marcus answered**: "Contract vendors against their
    contracts, and the rest grouped by category, is what I need for now." If he later sends the
    plan, or its key categories and targets, each clinic's report can show actual spend against
    plan.

## Currencies, and invoices sent as Word or Excel files

26. **An invoice's currency is read from a code or sign printed with its amounts or its total**
    (USD, US$, €, £, CHF…), or from a line such as "All amounts in US dollars". A bare "$" is
    the default currency. A currency named only elsewhere on the page, or a vendor address in
    the United States on a bill whose amounts carry only "$", does not change it: it is read as
    the default currency, with a note to check.
27. **A foreign-currency invoice whose ledger entry has the same figure as the invoice is
    flagged:** the entry looks unconverted.
28. **European amounts (1.234,56) and Swiss amounts (1'234.56) are read,** with or without a
    sign attached (€1.234,56). Item 24 still holds: "1,234,56" is not read as an amount.
29. **Invoices and contracts sent as Word (.docx) or Excel (.xlsx) files are read like typed
    PDFs,** but only when the file itself says it is one: a heading such as Invoice or Credit
    note, with an invoice number or a total due. Never because of the folder it is in: a
    spreadsheet that lists several invoices, a payroll register, a price list, a purchase order or
    a cost plan is not used, and never sent to the AI reader. A scan pasted into a Word file is
    read by OCR. Older formats (.doc, .xls, .rtf, .odt, Pages, Numbers) are listed as not used,
    asking for a .docx, .xlsx or PDF copy. A bank statement made in Word or Excel is not used:
    statements come from the bank's PDF.
