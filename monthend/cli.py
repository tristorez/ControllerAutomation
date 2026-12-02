"""Command line front door: ``monthend preflight``, ``monthend run``, ``monthend doctor``.

The web app is the everyday way in. This is the plain route that always works, and the
fallback if a browser misbehaves.
"""

from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path

from . import __version__
from .cache import ReadingCache
from .engine import NoLedgerError
from .intake import KIND_LABELS, CannotOpenFiles, take_inventory
from .models import ACCEPTED, EARLIER_WORDS, TO_LOOK_AT, WAITING, status_label, status_now
from .money import fmt
from .results import MonthResult
from .settings import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="monthend", description="Month-end close for a clinic.")
    parser.add_argument("--version", action="version", version=f"monthend {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=Path, default=None,
                        help="Where the tool keeps its memory. Defaults to the Month-end close folder in Documents.")

    preflight = commands.add_parser("preflight", parents=[common], help="List what is in a month's folder, without running anything.")
    preflight.add_argument("folder", type=Path)

    run = commands.add_parser("run", parents=[common], help="Run a month: reconcile, log invoices, check contracts, build the report.")
    run.add_argument("folder", type=Path, help="The month's folder or zip.")
    run.add_argument("--no-ai", action="store_true",
                     help="Switch the AI reader off for this run: no document is sent to the AI service, and no saved "
                          "AI reading is used. (MONTHEND_USE_AI=0 in .env switches it off for every run.)")
    run.add_argument("--no-ocr", action="store_true",
                     help="Switch local OCR off for this run: scans and photos are not read on this computer. "
                          "(MONTHEND_USE_OCR=0 in .env switches it off for every run.)")
    run.add_argument("--refresh", action="store_true", help="Read every file again instead of using saved readings.")
    run.add_argument("--all", action="store_true", help="Print every reconciliation row, not only the exceptions.")
    run.add_argument("--open", action="store_true", help="Open the workbook and the report when the run finishes.")

    commands.add_parser("doctor", parents=[common], help="Check that this computer is ready to run a month.")

    which = argparse.ArgumentParser(add_help=False)          # the month a note or an exclusion is for
    which.add_argument("--clinic", default="",
                       help="The clinic, as `monthend status` prints it or as its memory folder is named. Defaults to "
                            "the month processed last.")
    which.add_argument("--month", default="", help="The month, as 2026-09. Defaults to the month processed last.")

    note = commands.add_parser("note", parents=[common, which],
                               help="Record that an exception is Waiting or Accepted, with the controller's explanation.")
    note.add_argument("exception", help="Its number in the month's list, or a few words from its title.")
    note.add_argument("--status", choices=[WAITING, ACCEPTED, *(w for w, now in EARLIER_WORDS.items() if now != TO_LOOK_AT)],
                      default=WAITING, metavar="{Waiting,Accepted}",
                      help="Waiting: the fix is not in yet; it comes back every month with the explanation. Accepted: it "
                           "stands as it is; it moves down the list. Neither changes a figure. (Open and Disputed, from "
                           "earlier versions, are taken as Waiting; Resolved as Accepted.)")
    note.add_argument("--note", required=True, help="The controller's explanation, in her words. It prints with the exception.")
    note.add_argument("--by", default="", help="Who is recording it (defaults to the signed-in user).")

    exclude = commands.add_parser("exclude", parents=[common, which],
                                  help="Leave a document out of the month, with a reason that prints on the report.")
    exclude.add_argument("file", help="The document's file name.")
    exclude.add_argument("--reason", default="", help="Why it is excluded. Required unless --undo.")
    exclude.add_argument("--undo", action="store_true", help="Put an excluded document back.")

    commands.add_parser("status", parents=[common], help="Show the clinics and months that have been run, and what is open.")

    commands.add_parser("app", parents=[common], help="Run the web app in this window, for working on it (Ctrl+C stops it).")
    commands.add_parser("start", help="Start the web app the way the Start files do: in the background, one copy only, "
                                      "and open it in the browser.")
    commands.add_parser("stop", help="Close the web app started by start or by a Start file.")

    show = commands.add_parser("show", parents=[common], help="Show how one file reads: the text found in it and the fields taken from it.")
    show.add_argument("file", type=Path)
    show.add_argument("--refresh", action="store_true", help="Read the file again instead of using a saved reading.")
    show.add_argument("--month", default=None, help="The month the file belongs to, as 2026-09: it settles a date such as "
                                                    "03/09/2026 that the invoice itself does not.")

    args = parser.parse_args(argv)
    if args.command == "preflight":
        return _preflight(args)
    if args.command == "run":
        return _run(args)
    if args.command == "doctor":
        return _doctor(args)
    if args.command == "show":
        return _show(args)
    if args.command == "note":
        return _note(args)
    if args.command == "exclude":
        return _exclude(args)
    if args.command == "status":
        return _status(args)
    if args.command == "app":
        return _app(args)
    if args.command in ("start", "stop"):
        from . import launcher

        return launcher.main([args.command])
    return 2


# --------------------------------------------------------------------------- commands


def _progress(stage: str, done: int, total: int, detail: str) -> None:
    if total > 1:
        if sys.stdout.isatty():
            print(f"\r  {stage}: {done}/{total}   ", end="", flush=True)
            if done == total:
                print()
        elif done == total:
            print(f"  {stage}: {total}", flush=True)
    elif stage and stage != "Done":
        print(f"  {stage}...", flush=True)


def _not_a_month(path: Path) -> str:
    """Why ``path`` cannot be a month's files, in a sentence; "" when it is a folder or a zip."""
    if path.is_dir() or (path.is_file() and path.suffix.lower() == ".zip"):
        return ""
    if path.exists():
        return f"{path} is a single file: give the folder that holds the month's files, or a zip of it."
    return f"There is no folder or zip at {path}: check the path and try again."


def _preflight(args) -> int:
    import tempfile

    problem = _not_a_month(args.folder)
    if problem:
        print(f"Cannot list this month's files. {problem}", file=sys.stderr)
        return 1
    settings = get_settings(workspace=args.workspace)
    cache = ReadingCache(settings.workspace / "readings")
    # A zip is unpacked into a folder of its own that is removed afterwards. A fixed folder would
    # still hold the last zip's files, and two months looked at in a row would be listed as one.
    with tempfile.TemporaryDirectory(prefix="monthend-preflight-") as staging:
        try:
            inventory = take_inventory(args.folder, cache, staging=Path(staging), progress=_progress,
                                       use_ocr=settings.ocr_enabled)
        except CannotOpenFiles as error:
            print(f"Cannot list this month's files. {error}", file=sys.stderr)
            return 1
        print(f"\nFiles in {args.folder}:\n")
        for kind, label in KIND_LABELS.items():
            items = inventory.of(kind)
            if not items:
                continue
            print(f"{label} ({len(items)})")
            for item in items:
                how = f"  [{item.read_by}]" if item.read_by else ""
                note = f"  - {item.note}" if item.note else ""
                print(f"    {item.name}{how}{note}")
        if inventory.skipped:
            print(f"\nSkipped system files: {len(inventory.skipped)}")
    return 0


def _run(args) -> int:
    from .service import run_now

    problem = _not_a_month(args.folder)
    if problem:
        print(f"Cannot run this month. {problem}", file=sys.stderr)
        return 1
    settings = get_settings(workspace=args.workspace, ai_enabled=False if args.no_ai else None,
                            ocr_enabled=False if args.no_ocr else None)
    try:
        result, written = run_now(settings, args.folder, refresh=args.refresh, progress=_progress)
    except (NoLedgerError, CannotOpenFiles) as error:
        print(f"\nCannot run this month: {error}", file=sys.stderr)
        return 1
    print_result(result, show_all=args.all)

    if "workbook" in written or "report" in written:
        folder = next(iter(written.values())).parent
        print(f"\nOutputs in {folder}:")
        for name in ("workbook", "report", "result"):
            if name in written:
                print(f"  {written[name].name}")
    if "errors" in written:
        print("\n" + written["errors"].read_text(encoding="utf-8"), file=sys.stderr)
    if args.open:
        for name in ("report", "workbook"):
            if name in written:
                _open_file(written[name])
    return 1 if "errors" in written else 0      # an output that could not be written is not a finished month


def _chosen(settings, args):
    """The month a note or an exclusion is for: the one ``--clinic`` and ``--month`` name, else the month processed last.

    Nothing is recorded unless exactly one month fits: several are listed to choose from, and none is said.
    """
    from .service import latest_result, list_months, load_result

    if not args.clinic and not args.month:
        result = latest_result(settings)
        if result is None:
            print("No month has been run yet. Run one first: monthend run <folder>", file=sys.stderr)
        return result
    clinic = args.clinic.strip().casefold()
    fits = []
    for item in list_months(settings):
        if args.month and item.month != args.month.strip():
            continue
        result = load_result(settings, item.clinic_key, item.month)
        if result is None:
            continue
        if clinic and clinic not in {item.clinic_key.casefold(), (result.clinic or result.entity).casefold()}:
            continue
        fits.append((item, result))
    asked = " ".join(f"{option} {value}" for option, value in (("--clinic", args.clinic), ("--month", args.month)) if value)
    if len(fits) == 1:
        return fits[0][1]
    if not fits:
        print(f"No month processed fits {asked}, so nothing was recorded. `monthend status` lists the clinics and months "
              "processed.", file=sys.stderr)
        return None
    print(f"{len(fits)} months processed fit {asked}, so nothing was recorded. Name one with both options:", file=sys.stderr)
    for item, result in fits:
        print(f"  {result.clinic or result.entity}, {result.month_label}   (--clinic {item.clinic_key} --month {item.month})",
              file=sys.stderr)
    return None


def _note(args) -> int:
    from .service import save_review

    settings = get_settings(workspace=args.workspace)
    result = _chosen(settings, args)
    if result is None:
        return 1
    listed = result.report.exceptions + result.report.notes
    wanted = args.exception.strip()
    if wanted.isdigit() and 1 <= int(wanted) <= len(listed):
        matches = [listed[int(wanted) - 1]]
    else:
        matches = [f for f in listed if wanted.lower() in f.title.lower() or wanted == f.identity]
    if len(matches) != 1:
        print(f"{len(matches)} exceptions match '{wanted}' in {result.clinic}, {result.month_label}. "
              "Use the number from the list, or more of the title.", file=sys.stderr)
        for finding in matches[:8]:
            print(f"  {listed.index(finding) + 1}. {finding.title}", file=sys.stderr)
        return 1
    finding = matches[0]
    if status_now(args.status) != args.status:
        print(f"{args.status} is now called {status_now(args.status)}; recorded as {status_now(args.status)}.", file=sys.stderr)
    try:
        decision = save_review(settings, result, finding.identity, args.status, args.note, user=args.by)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Recorded for {result.clinic}, {result.month_label}:\n  {finding.title}\n  Status: {status_label(decision.status)}"
          f"\n  Explanation: {decision.note}")
    print("Run the month again to see it on the report.")
    return 0


def _exclude(args) -> int:
    from .service import exclude_document, include_document

    settings = get_settings(workspace=args.workspace)
    result = _chosen(settings, args)
    if result is None:
        return 1
    try:
        if args.undo:
            include_document(settings, result, args.file)
            print(f"{args.file} is no longer excluded from {result.clinic}, {result.month_label}. Run the month again.")
        else:
            decision = exclude_document(settings, result, args.file, args.reason)
            print(f"Excluded from {result.clinic}, {result.month_label}: {decision.title}\n  Reason: {decision.note}")
            print("Run the month again: it will be left out, and the report will say so.")
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


def _status(args) -> int:
    from .service import list_months, load_result

    settings = get_settings(workspace=args.workspace)
    months = list_months(settings)
    if not months:
        print("No month has been run yet.")
        return 0
    print(f"Workspace: {settings.workspace}\n")
    for item in months:
        result = load_result(settings, item.clinic_key, item.month)
        if result is None:
            continue
        waiting = [f for f in result.report.exceptions if f.status == TO_LOOK_AT]
        print(f"{result.clinic}, {result.month_label}"
              + ("   ** needs running again: an earlier month has changed **" if item.stale else ""))
        print(f"  run {result.run_at:%Y-%m-%d %H:%M}; built on {result.previous_month or 'no earlier month'}")
        print(f"  exceptions: {len(result.report.exceptions)} ({len(waiting)} to look at); "
              f"unpaid invoices at month-end: {fmt(result.payables.documents_closing)}")
        print(f"  bank accounts reconciled: {result.reconciled_count} of {result.bank_accounts_count}")
    return 0


def _show(args) -> int:
    """Print what the local readers make of one file. The first thing to look at when a reading seems wrong."""
    from .cache import file_hash
    from .intake import classify_text, read_words
    from .readers.invoice_text import read_invoice
    from .readers.statement import read_statement

    import datetime as dt

    from .dates import month_bounds

    settings = get_settings(workspace=args.workspace)
    path = args.file
    if not path.exists():
        print(f"No such file: {path}", file=sys.stderr)
        return 1
    try:
        month = month_bounds(dt.date.fromisoformat(f"{args.month}-01")) if args.month else None
    except ValueError:
        print(f"The month should be written as year and month, such as 2026-09, not {args.month}.", file=sys.stderr)
        return 1
    cache = ReadingCache(settings.workspace / "readings", refresh=args.refresh)
    read_by, pages, problem = read_words(path, file_hash(path), cache, use_ocr=settings.ocr_enabled)
    text = "\n".join(page.text() for page in pages)
    kind, why = classify_text(text)
    print(f"{path.name}: read by {read_by or 'nothing'}; looks like: {KIND_LABELS.get(kind, kind)}" + (f" ({why})" if why else ""))
    if problem:
        print(f"Problem: {problem}")
    for page in pages:
        print(f"\n--- page {page.number}, as read ---")
        for line in page.lines():
            print("  " + line)
    if kind == "statement":
        statement = read_statement(pages, path.name, read_by)
        print(f"\n--- as a bank statement ---\n  {statement.bank} | {statement.label} {statement.account} | "
              f"{statement.period_start} to {statement.period_end}")
        print(f"  opening {fmt(statement.opening, '?')}  closing {fmt(statement.closing, '?')}  "
              f"stated withdrawals {fmt(statement.stated_withdrawals, '?')}  stated deposits {fmt(statement.stated_deposits, '?')}  "
              f"stated items {statement.stated_count}")
        print(f"  lines read {len(statement.lines)}: withdrawals {fmt(statement.withdrawals)}  deposits {fmt(statement.deposits)}  "
              f"gaps {len(statement.gaps)}  pages {statement.pages_seen} of {statement.pages_expected}")
        for line in statement.lines:
            print(f"    {line.date:%b %d}  {line.description[:40]:40}  {fmt(line.withdrawal) if line.withdrawal else '':>12}  "
                  f"{fmt(line.deposit) if line.deposit else '':>12}  {fmt(line.balance, ''):>12}")
        for note in statement.problems:
            print(f"  note: {note}")
    elif kind == "invoice":
        doc = read_invoice(pages, path.name, read_by, home=settings.currency, month=month)
        print(f"\n--- as an invoice ---\n  {doc.vendor} | {doc.number} | dated {doc.date} | due {doc.due_date} | {doc.currency}")
        print(f"  bill to: {doc.bill_to}")
        for line in doc.lines:
            print(f"    {line.description[:48]:48}  {line.quantity or '':>6}  {fmt(line.unit_price, ''):>10}  {fmt(line.amount, ''):>11}")
        taxes = "; ".join(f"{tax.label} {fmt(tax.amount, '?')}" for tax in doc.taxes)
        print(f"  subtotal {fmt(doc.subtotal, '?')}  tax {taxes or 'none'}  total {fmt(doc.total, '?')}")
        for note in doc.computed + doc.annotations + doc.problems:
            print(f"  note: {note}")
    return 0


def _app(args) -> int:
    """Run the web app in this window, for working on it. The Start files run it in the background (``monthend start``)."""
    import os
    import subprocess

    from .settings import PROJECT_ROOT

    environment = dict(os.environ)
    if args.workspace:
        environment["MONTHEND_WORKSPACE"] = str(Path(args.workspace).resolve())
    try:
        return subprocess.call([sys.executable, "-m", "streamlit", "run", str(PROJECT_ROOT / "app" / "ui.py")],
                               cwd=str(PROJECT_ROOT), env=environment)
    except KeyboardInterrupt:
        return 0


def _open_file(path: Path) -> None:
    """Open a file with whatever the computer uses for it (Excel, a PDF viewer)."""
    import os
    import subprocess

    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))                       # noqa: S606 - opening our own output
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except OSError:
        pass


def _doctor(args) -> int:
    from .service import environment

    settings = get_settings(workspace=args.workspace)
    checks = environment(settings)
    print(f"monthend {__version__}\n")
    for check in checks:
        mark = "ok " if check.ok else ("!! " if check.needed else "-- ")
        print(f"  {mark} {check.label}: {check.value}")
    blocked = [check for check in checks if check.needed and not check.ok and not check.optional]
    print("\n  " + ("Ready to run a month." if not blocked else "Not ready: " + "; ".join(c.label for c in blocked)))
    return 0 if not blocked else 1


# --------------------------------------------------------------------------- printing


def _table(rows: list[list[str]], right: set[int] = frozenset()) -> str:
    if not rows:
        return ""
    widths = [max(len(str(row[i])) for row in rows) for i in range(len(rows[0]))]
    lines = []
    for row in rows:
        cells = [str(cell).rjust(widths[i]) if i in right else str(cell).ljust(widths[i]) for i, cell in enumerate(row)]
        lines.append("  " + "  ".join(cells).rstrip())
    return "\n".join(lines)


def print_result(result: MonthResult, show_all: bool = False) -> None:
    print(f"\n{result.entity}, {result.clinic}: {result.month_label}")
    print(f"Ledger: {result.ledger_file}   (run took {result.seconds}s)")
    kinds = collections.Counter(row.kind for row in result.inventory)
    print("Files: " + ", ".join(f"{count} {KIND_LABELS.get(kind, kind).lower()}" for kind, count in kinds.items()))

    for account in result.accounts:
        print(f"\n{'=' * 78}\nBANK RECONCILIATION: {account.title}  (ledger account {account.ledger_account} {account.ledger_account_name})")
        print(f"Statement: {account.statement_file}  [read by {account.reader}]")
        confirmed = sum(1 for row in account.rows if row.status == "Confirmed in total")
        print(f"Bank lines: {account.bank_line_count}   matched: {account.matched_count}   "
              f"bank-only: {len(account.open_bank)}   ledger-only: {len(account.open_ledger)}"
              + (f"   confirmed in total only: {confirmed}" if confirmed else ""))

        print("\n  Proof")
        proof = [
            ["Balance per ledger", fmt(account.ledger_closing, "?")],
            *[[f"  add/less on bank, not in ledger: {l.description} ({l.date:%b %d})", fmt(l.amount)] for l in account.open_bank],
            ["Adjusted ledger balance", fmt(account.adjusted_ledger, "?")],
            ["Balance per bank statement", fmt(account.bank_closing, "?")],
            *[[f"  add/less in ledger, not on bank: {l.entry} {l.payee} ({l.date:%b %d})", fmt(l.amount)] for l in account.open_ledger],
            ["Adjusted bank balance", fmt(account.adjusted_bank, "?")],
            ["Difference", fmt(account.difference, "?") + ("   RECONCILED" if account.reconciled else "   NOT RECONCILED")],
        ]
        print(_table(proof, right={1}))

        rows = account.rows if show_all else [r for r in account.rows if r.status != "Matched" or r.reason]
        if rows:
            print("\n  " + ("All rows" if show_all else "Rows needing a look, and matches with a note"))
            table = [["Side", "Date", "Description", "Withdrawal", "Deposit", "Ledger", "Status", "Reason"]]
            for r in rows:
                table.append([
                    r.side, f"{r.date:%b %d}", r.description[:40], fmt(r.withdrawal) if r.withdrawal else "",
                    fmt(r.deposit) if r.deposit else "", ", ".join(r.ledger_entries)[:22], r.status, r.reason[:110],
                ])
            print(_table(table, right={3, 4}))

    # Same order and numbering as the workbook's Exceptions tab, so `monthend note 3` means the same row.
    actions = result.report.exceptions or result.action_findings
    notes = result.report.notes or [f for f in result.findings if f.severity == "info"]
    waiting = sum(1 for f in actions if f.status == TO_LOOK_AT)
    print(f"\n{'=' * 78}\nEXCEPTIONS FOR THE CONTROLLER: {len(actions)}, of which {waiting} to look at"
          f"   (plus {len(notes)} for information)")
    if result.previous_month:
        print(f"Built on {result.previous_month}. " + (f"{len(result.resolved)} of last month's exceptions have gone away."
                                                       if result.resolved else ""))
    if result.stale_months:
        print("Needs running again because this month changed: " + ", ".join(result.stale_months))
    print()
    for number, finding in enumerate(actions, 1):
        standing = "" if finding.status == TO_LOOK_AT else f"  [{status_label(finding.status)}" + (
            f" since {finding.first_seen}" if finding.first_seen and finding.first_seen != result.month else "") + "]"
        print(f"{number:>3}. {finding.title}{standing}")
        if finding.back_because:
            print(f"     {finding.back_because}")
        if finding.note:
            print(f"     Controller's explanation: {finding.note}")
        if finding.detail:
            print(f"     {finding.detail}")
        if finding.suggestion:
            print(f"     Suggested step: {finding.suggestion}")
        if finding.entry:
            for account_name, debit, credit in finding.entry.lines:
                side = f"Dr {fmt(debit)}" if debit else f"    Cr {fmt(credit)}"
                print(f"       {side:<18} {account_name}")
        if finding.sources:
            print(f"     Source: {finding.source_text()}")
    for number, finding in enumerate(notes, len(actions) + 1):
        print(f"{number:>3}. (for information) {finding.title}")
    for memo in result.resolved:
        print(f"     (gone since {result.previous_month}) {memo.title}")


if __name__ == "__main__":
    raise SystemExit(main())
