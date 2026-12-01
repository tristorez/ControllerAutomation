# Hosting the tool for all six clinics

Today the tool runs on the controller's own computer. That is the right place to start: no
client data leaves her machine except the documents sent for an AI reading, and there is
nothing to administer. It stops being the right place when more than one person needs the
results, when her computer will not let her install software, or when the fund wants one
view across clinics.

This note says what changes when it is hosted, and what was done now to keep that cheap.

## What stays the same

The engine. `monthend.engine.run_month` takes a set of files and returns one result. Nothing
in it knows whether it was called from a terminal, from the local web app or from a server.
The rules, the matching, the readers and the outputs do not change.

## What changes around it

| Today, on one computer | Hosted |
|---|---|
| Files are uploaded in the browser or read from a local folder | The same upload, plus intake from a shared folder or a mailbox that vendors and the bank send to |
| Memory is a folder (`workspace/clinics/...`) | A database for snapshots and decisions, and file storage for documents and outputs |
| One user, named by her computer login | Single sign-on. Each person sees the clinics they are allowed to see |
| A run is a background thread | A job queue with workers, so several clinics can run at once and a run survives a restart |
| The AI key is in a local `.env` file | A secrets manager. Nobody types or sees the key |
| The decisions log is a file | An audit table: who changed what, when, from what to what |
| One clinic at a time | A roll-up across clinics for the operating partner, built from each month's `result.json` |
| Streamlit on `127.0.0.1` | The same screens behind sign-on for six clinics; for many companies, screens rebuilt on a web API |

## What was done now so that this is a small job

1. **The engine imports nothing from the screens.** `app/ui.py` calls `monthend.service` and
   nothing else. A web API would expose the same functions.
2. **All remembered state goes through one interface.** `monthend.memory.Store` has six
   methods (read, write, append, list). `LocalStore` implements them with files. A database
   or cloud storage version is one new class.
3. **Settings come from the environment.** The workspace location, the model, the key and
   the limits are environment variables, with a local `.env` file as a convenience.
4. **Every call that changes something takes a user.** Statuses, notes and exclusions record
   who made them. The local app passes the computer login; a hosted one passes the signed-in
   user.
5. **Results and decisions are plain JSON with stable identifiers.** An exception is
   identified by what it is about (the vendor and invoice, the bank line), never by a file
   name, so a decision made in the local tool means the same thing after a move to a
   database.
6. **A run owns a folder and reports progress to it.** The page only holds the run's
   identifier. That is already the shape of a job queue.

## A sensible order

1. **One container, six clinics.** The current app behind the fund's sign-on, with the
   workspace on a persistent disk and the key in a secret. This is days of work, not weeks,
   and it removes the need to install anything on a controller's computer.
2. **Storage and audit.** Move memory to a database and documents to file storage; add
   per-clinic permissions.
3. **Intake and roll-up.** A mailbox or shared folder per clinic that feeds the month, and a
   page for Marcus that shows all six clinics from their results.
4. **Only if it grows past a handful of companies:** a job queue and screens built on an API.

## Decisions the fund has to make first

- **Where documents may go.** Scanned and photographed invoices, and contracts, are sent to an AI service for a
  second reading, as is a scanned bank statement whose first reading does not add up. For real client documents the fund should agree which provider and region,
  how long data is kept, and that it is not used for training. The tool works without the AI
  reading, at the cost of every scan being marked as read once.
- **Who may see what.** A controller sees her clinics; the operating partner sees all; who
  may change a status or leave a document out.
- **How long to keep it.** Source documents, results and the decisions log.

## Cost

The AI reading is the only running cost that scales with volume. September at Lakeshore was
11 readings for about 25 cents: five contracts (read once, then only when a contract file
changes) and six scanned or photographed invoices. Text PDFs and spreadsheets cost nothing.
Six clinics at that rate is a few dollars a month. The model is one setting
(`MONTHEND_MODEL`); a cheaper one can be tried against September's saved answers before
anyone relies on it.
