"""The web app: screens for running a month and working through its results.

Screens only. Everything that reads a file, matches a line or records a decision happens in
``monthend.service``, the same functions the command line uses. A hosted version would put
those functions behind a web address and keep these screens (or replace them) unchanged.

Run it with ``Start.command`` (Mac) or ``Start.cmd`` (Windows), or:

    uv run streamlit run app/ui.py
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `monthend` is found however this is started

from monthend import __version__, service  # noqa: E402
from monthend.dates import month_label  # noqa: E402
from monthend.intake import KIND_LABELS  # noqa: E402
from monthend.models import SourceRef  # noqa: E402
from monthend.money import fmt  # noqa: E402
from monthend.outputs import previews  # noqa: E402
from monthend.results import MonthResult  # noqa: E402
from monthend.settings import get_settings  # noqa: E402

WAITING = {"New", "Changed", "Review due"}          # not yet looked at by the controller


# --------------------------------------------------------------------------- shared pieces


def settings():
    return get_settings()


def user() -> str:
    return (st.session_state.get("user") or service.current_user()).strip()


def number(value) -> float | None:
    """A Decimal as a float, for display in a table only. Figures are never calculated here."""
    return None if value is None else float(value)


def stat(column, label: str, value, help: str | None = None) -> None:
    """A figure with its label, in a box. Wraps rather than cutting off on a narrow screen."""
    with column.container(border=True):
        st.caption(label, help=help)
        st.markdown(f"**{value}**")


def money_column(label: str, help: str | None = None):
    return st.column_config.NumberColumn(label, format="accounting", help=help)


@st.cache_resource(max_entries=12, show_spinner=False)
def _load(workspace: str, clinic_key: str, month: str, stamp: int) -> MonthResult | None:
    return service.load_result(get_settings(workspace=workspace), clinic_key, month)


def load(clinic_key: str, month: str) -> MonthResult | None:
    path = settings().workspace / "clinics" / clinic_key / "months" / month / "result.json"
    stamp = path.stat().st_mtime_ns if path.exists() else 0
    return _load(str(settings().workspace), clinic_key, month, stamp)


def current() -> MonthResult | None:
    choice = st.session_state.get("month_choice")
    return load(*choice) if choice else None


def need_month() -> MonthResult | None:
    result = current()
    if result is None:
        st.info("No month has been run yet. Start on the **Run a month** page.")
    return result


@st.cache_data(max_entries=64, show_spinner=False)
def _page_png(path: str, stamp: int, page: int) -> bytes | None:
    image = previews.page_image(Path(path), page)
    return previews.png_bytes(image) if image is not None else None


def show_source(result: MonthResult, refs, key: str) -> None:
    """The source document for a row, beside it."""
    files: list[tuple[str, int | None]] = []
    for ref in refs:
        if ref.file and ref.file not in [name for name, _ in files]:
            files.append((ref.file, ref.page))
    if not files:
        st.caption("There is no document to show for this row.")
        return
    name, page = files[0]
    if len(files) > 1:
        name = st.radio("Document", [name for name, _ in files], horizontal=True, key=f"doc-{key}")
        page = dict(files)[name]
    path = service.source_path(settings(), result, name)
    if path is None:
        st.caption(f"{name} is no longer where it was read from, so it cannot be shown.")
        return
    if not previews.can_preview(path):
        st.caption(f"{name} is not a document that can be shown here.")
        return
    pages = previews.page_count(path)
    shown = min(page or 1, max(pages, 1))
    if pages > 1:
        shown = st.number_input("Page", 1, pages, value=shown, key=f"page-{key}-{name}")
    data = _page_png(str(path), path.stat().st_mtime_ns, int(shown))
    if data is None:
        st.caption(f"{name} could not be shown.")
    else:
        st.image(data, caption=f"{name}, page {shown}" if pages > 1 else name, width="stretch")


def update_month(result: MonthResult, done: str) -> None:
    """Run the month again from the same files so the change shows in its figures and outputs."""
    try:
        with st.spinner("Updating the month..."):
            service.rerun(settings(), result)
        st.session_state["saved"] = done
    except FileNotFoundError as error:
        st.session_state["notice"] = f"{done} It will show the next time the month is run. {error}"
    st.rerun()


def exclusion_controls(result: MonthResult, file: str, key: str) -> None:
    """Leave a document out of the month (the one action that changes a figure), or put it back."""
    excluded = service.excluded_files(settings(), result)
    if file in excluded:
        st.warning(f"This document is left out of the month. Reason: {excluded[file]}")
        if st.button("Put it back", key=f"include-{key}"):
            service.include_document(settings(), result, file, user=user())
            update_month(result, "The document is back in the month.")
        return
    with st.expander("Leave this document out of the month"):
        st.caption("Use this for a document that should not count: a true duplicate, or one sent by mistake. "
                   "It is the one thing here that changes a figure. The reason prints on the report.")
        with st.form(f"exclude-{key}"):
            reason = st.text_input("Reason")
            if st.form_submit_button("Leave it out and update the month"):
                try:
                    service.exclude_document(settings(), result, file, reason, user=user())
                except ValueError as error:
                    st.error(str(error))
                else:
                    update_month(result, "The document has been left out.")


def downloads(result: MonthResult, key: str) -> None:
    names = service.output_names(result)
    left, right = st.columns(2)
    workbook = service.month_output(settings(), result, "workbook")
    report = service.month_output(settings(), result, "report")
    if workbook:
        left.download_button("Workbook (Excel)", workbook, file_name=names["workbook"], help="Download the completed workbook.",
                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             on_click="ignore", key=f"wb-{key}", width="stretch")
    if report:
        right.download_button("Report (PDF)", report, file_name=names["report"], help="Download the one-page report.",
                              mime="application/pdf", on_click="ignore", key=f"pdf-{key}", width="stretch")
    if not workbook and not report:
        st.caption("Run the month again to produce its workbook and report.")


def heading(result: MonthResult, title: str) -> None:
    st.title(title)
    st.caption(f"{result.entity}, {result.clinic}: {result.month_label}")
    notice = st.session_state.pop("notice", None)
    if notice:
        st.warning(notice)
    saved = st.session_state.pop("saved", None)
    if saved:
        st.success(saved)


# --------------------------------------------------------------------------- Run a month


def run_page() -> None:
    if st.session_state.pop("just_ran", None):
        st.switch_page(PAGES["summary"])
    st.title("Run a month")
    run_id = st.session_state.get("run")
    if run_id:
        follow_run(run_id)
        return

    config = settings()
    st.write("Give it the month's files as they arrive: the ledger export, the bank statements, the invoices, and "
             "anything else in the folder. Files are recognised by what is in them, not by their names or folders. "
             "The only one it cannot do without is the ledger export.")
    if not config.api_key_present:
        st.warning("No AI key is set, so scanned invoices, photos and contracts will get a local reading only, and the results "
                   "will say which ones. Add the key on the **Set up** page.")

    how = st.segmented_control("Where are the files?", ["Upload a folder", "Upload files or a zip", "A folder on this computer"],
                               default="Upload a folder", key="how")
    source: Path | None = None
    uploads = []
    if how == "A folder on this computer":
        typed = st.text_input("Folder or zip file", placeholder="e.g. C:\\Close\\October_2026_Lakeshore",
                              help="Paste the full path of the month's folder, or of a zip of it.").strip().strip('"')
        if typed:
            source = Path(typed).expanduser()
            if not source.exists():
                st.error(f"Nothing was found at {source}.")
                source = None
    elif how == "Upload a folder":
        uploads = st.file_uploader("The month's folder", accept_multiple_files="directory", key="upload-folder")
    else:
        uploads = st.file_uploader("The month's files, or one zip of them", accept_multiple_files=True, key="upload-files")

    with st.expander("Options"):
        use_ai = st.checkbox("Read scanned invoices, photos and contracts with AI as well as locally (recommended)",
                             value=config.api_key_present, disabled=not config.api_key_present)
        refresh = st.checkbox("Read every file again, ignoring saved readings", value=False,
                              help="Only needed if a file was replaced by a different one with the same content.")

    ready = source is not None or bool(uploads)
    if st.button("Run the month", type="primary", disabled=not ready):
        chosen = dataclasses.replace(config, use_ai=use_ai and config.api_key_present)
        if source is None:
            run_id, source = service.stash_uploads(config, [(item.name, item.getvalue()) for item in uploads])
            service.start_run(chosen, source, run_id=run_id, refresh=refresh)
        else:
            run_id = service.start_run(chosen, source, refresh=refresh)
        st.session_state["run"] = run_id
        st.rerun()

    months = service.list_months(config)
    if not months:
        st.info("Nothing has been run on this computer yet. If you are picking up from an earlier close, run that "
                "month first, so that this one can carry forward from it. September 2026 for Lakeshore is in the "
                "`September_2026_Lakeshore` folder beside the tool.")
    if months:
        st.divider()
        st.caption("Already run: " + "; ".join(
            f"{m.clinic_key.replace('-', ' ').title()} {m.month}" + (" (needs running again)" if m.stale else "") for m in months[:12]))


def forget_run(run_id: str) -> None:
    """Stop following a run, so the Run a month page is free for the next one (also after a browser refresh)."""
    st.session_state.pop("run", None)
    st.session_state.setdefault("finished_runs", set()).add(run_id)
    if "run" in st.query_params:
        del st.query_params["run"]


@st.fragment(run_every=1.0)
def follow_run(run_id: str) -> None:
    """Follow a run from its folder. A refresh or a second tab just reads the same folder again."""
    status = service.get_status(settings(), run_id)
    if status is None:
        st.warning("That run is not on this computer.")
        if st.button("Start another"):
            forget_run(run_id)
            st.rerun()
        return
    if status.state == "running":
        started = dt.datetime.strptime(status.started, "%Y-%m-%d %H:%M:%S") if status.started else dt.datetime.now()
        elapsed = int((dt.datetime.now() - started).total_seconds())
        fraction = status.done / status.total if status.total > 1 else 0.0
        counts = f" ({status.done} of {status.total})" if status.total > 1 else ""
        st.progress(min(max(fraction, 0.0), 1.0), text=f"{status.stage}{counts}")
        st.caption(f"Running for {elapsed} seconds. A first run of a month reads every document, which takes up to a "
                   "minute or two; after that it takes seconds. This page can be refreshed or closed without stopping it.")
        return
    if status.state == "failed":
        st.error(f"The run stopped: {status.error}")
        st.caption("Nothing was changed. If the ledger export was missing, add it and run again.")
        if st.button("Start again"):
            forget_run(run_id)
            st.rerun()
        return
    # The month picker in the sidebar is already drawn in this pass, so the new month is handed
    # to the next pass, which sets the picker before drawing it.
    st.session_state["month_wanted"] = (status.clinic_key, status.month)
    st.session_state["just_ran"] = run_id
    forget_run(run_id)
    st.rerun()


# --------------------------------------------------------------------------- Summary


def summary_page() -> None:
    result = need_month()
    if result is None:
        return
    heading(result, "Summary")
    config = settings()
    if service.is_stale(config, result):
        st.warning("An earlier month has been run again since this one, so what it carried forward may have changed.")
        if st.button("Run this month again"):
            update_month(result, "The month has been brought up to date.")

    exceptions = result.report.exceptions
    waiting = [f for f in exceptions if f.status in WAITING]
    reconciled = sum(1 for account in result.accounts if account.reconciled)
    above = sum((f.amount for f in exceptions if f.rule == "above_contract" and f.amount), start=0)
    a, b, c, d = st.columns(4)
    stat(a, "Bank accounts reconciled", f"{reconciled} of {len(result.accounts)}")
    stat(b, "Invoices logged", len(result.payables.records))
    stat(c, "Exceptions not yet looked at", f"{len(waiting)} of {len(exceptions)}")
    stat(d, "Billed above contract", fmt(above) if above else "0.00",
         help="This month's invoices from contract vendors, over the contract price in force, with no signed amendment.")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("What needs you first")
        if not waiting:
            st.success("Every exception has been looked at.")
        for finding in waiting[:6]:
            with st.container(border=True):
                st.markdown(f"**{exceptions.index(finding) + 1}. {finding.title}**")
                if finding.suggestion:
                    st.caption(f"What to do: {finding.suggestion}")
        if len(waiting) > 6:
            st.caption(f"And {len(waiting) - 6} more on the Exceptions page.")
        if result.resolved:
            st.subheader(f"Gone since {_month_name(result.previous_month)}")
            for memo in result.resolved:
                st.markdown(f"- {memo.title}")
    with right:
        st.subheader("Download")
        downloads(result, "summary")
        st.subheader("About this run")
        built_on = f"Built on {_month_name(result.previous_month)}." if result.previous_month else \
            "The first month run for this clinic: nothing is carried forward."
        ai = "No AI reading was needed."
        if result.ai_calls or result.ai_from_saved:
            cost = f", about ${result.ai_cost:.2f}" if result.ai_cost else ""
            ai = f"AI readings: {result.ai_calls} new{cost}; {result.ai_from_saved} reused from saved readings."
        st.markdown(f"Run {result.run_at:%b %d, %Y at %H:%M}, in {result.seconds} seconds. {built_on}  \n{ai}")
        for note in result.ai_notes:
            st.caption(note)

    for name, text in result.cover_notes:
        with st.expander(f"Cover note that came with the files: {name}"):
            st.caption("Shown for reference only. Nothing in it changes a figure: record what it tells you as a note "
                       "on the exception it explains.")
            st.text(text)
    with st.expander(f"Files read ({len(result.inventory)})"):
        st.dataframe([{"File": row.name, "Recognised as": KIND_LABELS.get(row.kind, row.kind), "Read by": row.read_by,
                       "Note": row.note} for row in result.inventory], hide_index=True, width="stretch")
        if result.skipped_files:
            st.caption("Skipped system files: " + ", ".join(result.skipped_files))


def _month_name(key: str) -> str:
    try:
        return month_label(dt.date.fromisoformat(key + "-01"))
    except ValueError:
        return key


# --------------------------------------------------------------------------- Exceptions


def exceptions_page() -> None:
    result = need_month()
    if result is None:
        return
    heading(result, "Exceptions")
    listed = list(result.report.exceptions) + list(result.report.notes)
    actions = len(result.report.exceptions)
    view = st.segmented_control("Show", ["Not yet looked at", "All exceptions", "For information"],
                                default="All exceptions", key="exceptions-view") or "All exceptions"
    if view == "Not yet looked at":
        shown = [f for f in listed[:actions] if f.status in WAITING]
    elif view == "For information":
        shown = listed[actions:]
    else:
        shown = listed[:actions]
    if not shown:
        st.success("Nothing here.")
        return

    # After a save the list is re-sorted (looked-at items move down), so the row just saved is found again by what it is.
    version = st.session_state.get("exceptions-version", 0)
    focus = st.session_state.get("exceptions-focus")
    first = next((index for index, f in enumerate(shown) if f.identity == focus), 0)
    table = st.dataframe(
        [{"No.": listed.index(f) + 1, "Status": f.status, "Exception": f.title, "Amount": number(f.amount),
          "First raised": f.first_seen, "Your note": f.note} for f in shown],
        hide_index=True, width="stretch", height=min(38 * len(shown) + 40, 330), on_select="rerun",
        selection_mode="single-row-required", key=f"exceptions-table-{view}-{version}",
        selection_default={"selection": {"rows": [first]}},
        column_config={"Amount": money_column("Amount"), "Exception": st.column_config.TextColumn(width="large"),
                       "No.": st.column_config.NumberColumn(width="small")},
    )
    rows = table.selection.rows if table and table.selection else []
    finding = shown[rows[0]] if rows and rows[0] < len(shown) else shown[first]
    left, right = st.columns([3, 2])
    with left:
        st.markdown(f"#### {listed.index(finding) + 1}. {finding.title}")
        if finding.detail:
            st.write(finding.detail)
        if finding.suggestion:
            st.markdown(f"**What to do:** {finding.suggestion}")
        if finding.entry:
            st.caption(f"Suggested entry, dated {finding.entry.date:%b %d, %Y}: {finding.entry.memo}")
            st.dataframe([{"Account": name, "Debit": number(debit) or None, "Credit": number(credit) or None}
                          for name, debit, credit in finding.entry.lines], hide_index=True,
                         column_config={"Debit": money_column("Debit"), "Credit": money_column("Credit")})
        if finding.sources:
            st.caption("Source: " + finding.source_text())

        with st.form(f"decide-{finding.identity}"):
            st.markdown("**Your decision** (remembered from month to month)")
            options = service.ALLOWED_STATUSES
            status = st.selectbox("Status", options, index=options.index(finding.status) if finding.status in options else 0,
                                  help="Open: seen, still to fix. Accepted: known and agreed; it stays visible. "
                                       "Disputed: being argued with the vendor. Resolved: dealt with outside the tool.")
            note = st.text_area("Your note (it prints beside the exception)", value=finding.note)
            if st.form_submit_button("Save and update the month", type="primary"):
                service.save_review(settings(), result, finding.identity, status, note, user=user())
                st.session_state["exceptions-focus"] = finding.identity
                st.session_state["exceptions-version"] = version + 1
                update_month(result, f"Saved as {status}: {finding.title}")
    with right:
        show_source(result, finding.sources, key=finding.identity)
        document = next((ref.file for ref in finding.sources
                         if ref.file and any(doc.file == ref.file for doc in result.documents)), None)
        if document:
            exclusion_controls(result, document, key=f"x-{finding.identity}")


# --------------------------------------------------------------------------- Bank reconciliation


def bank_page() -> None:
    result = need_month()
    if result is None:
        return
    heading(result, "Bank reconciliation")
    if not result.accounts:
        st.warning("No bank account was reconciled this month. See the Exceptions page for why.")
        return
    for tab, account in zip(st.tabs([account.title for account in result.accounts]), result.accounts):
        with tab:
            confirmed = sum(1 for row in account.rows if row.status == "Confirmed in total")
            a, b, c, d = st.columns(4)
            stat(a, "Bank lines", account.bank_line_count)
            stat(b, "Matched to the ledger", account.matched_count)
            stat(c, "On the bank only", len(account.open_bank))
            stat(d, "In the ledger only", len(account.open_ledger) + confirmed,
                 help="Includes entries that fall on a missing statement page and are confirmed in total only.")
            if account.reconciled:
                st.success(f"Reconciled. Statement {account.statement_file}, read by {account.reader}; "
                           f"ledger account {account.ledger_account} {account.ledger_account_name}.")
            else:
                st.error(f"Not reconciled: a difference of {fmt(account.difference, '?')} is unexplained. "
                         f"Statement {account.statement_file}.")
            st.markdown("**Proof**")
            proof = [("Balance per ledger", account.ledger_closing)]
            proof += [(f"On the bank, not in the ledger: {line.description} ({line.date:%b %d})", line.amount)
                      for line in account.open_bank]
            proof += [("Adjusted ledger balance", account.adjusted_ledger), ("Balance per bank statement", account.bank_closing)]
            proof += [(f"In the ledger, not on the bank: {line.entry} {line.payee} ({line.date:%b %d})", line.amount)
                      for line in account.open_ledger]
            proof += [("Adjusted bank balance", account.adjusted_bank), ("Difference", account.difference)]
            st.dataframe([{"Line": label, "Amount": number(amount)} for label, amount in proof], hide_index=True,
                         width="stretch", height=38 * len(proof) + 40,
                         column_config={"Amount": money_column("Amount"), "Line": st.column_config.TextColumn(width="large")})

            every = st.toggle("Show every row", value=False, key=f"all-{account.bank_account}")
            rows = account.rows if every else [row for row in account.rows if row.status != "Matched" or row.reason]
            st.markdown("**Every bank line and ledger entry**" if every else "**Rows needing a look, and matches with a note**")
            st.dataframe(
                [{"Side": row.side, "Date": row.date, "Description": row.description,
                  "Withdrawal": number(row.withdrawal) or None, "Deposit": number(row.deposit) or None,
                  "Ledger entry": ", ".join(row.ledger_entries), "Status": row.status, "Why": row.reason,
                  "Page": row.page} for row in rows],
                hide_index=True, width="stretch",
                column_config={"Withdrawal": money_column("Withdrawal"), "Deposit": money_column("Deposit"),
                               "Date": st.column_config.DateColumn(format="MMM D"),
                               "Why": st.column_config.TextColumn(width="large")},
            )


# --------------------------------------------------------------------------- Invoices


def invoices_page() -> None:
    result = need_month()
    if result is None:
        return
    heading(result, "Invoice log")
    payables = result.payables
    records = list(payables.records) + list(payables.set_aside)
    if not records:
        st.info("No invoices were found this month.")
        return
    a, b, c, d = st.columns(4)
    stat(a, "Invoices logged", len(payables.records))
    stat(b, "Set aside, not counted", len(payables.set_aside))
    stat(c, "Unpaid at month-end", fmt(payables.documents_closing))
    stat(d, "Unexplained in payables", fmt(payables.unexplained),
         help="Opening unpaid invoices, plus invoices entered, less payments, should equal the closing list.")

    table = st.dataframe(
        [{"Vendor": r.vendor, "Invoice no.": r.number, "Date": r.date, "Account": ", ".join(r.gl_accounts),
          "Before tax": number(r.subtotal), "HST": number(r.hst) or None, "Other tax": number(r.other_tax) or None,
          "Total": number(r.total), "Paid": number(r.paid) or None, "Still owed": number(r.outstanding) or None,
          "Counted": "No: " + r.set_aside if r.set_aside else "Yes",
          "Amounts from": "the invoice" if r.amounts_from == "document" else "the ledger (no invoice on file)",
          "Read by": r.reader} for r in records],
        hide_index=True, width="stretch", height=330, on_select="rerun", selection_mode="single-row-required",
        key="invoice-table",
        column_config={name: money_column(name) for name in ("Before tax", "HST", "Other tax", "Total", "Paid", "Still owed")}
        | {"Date": st.column_config.DateColumn(format="MMM D, YYYY")},
    )
    rows = table.selection.rows if table and table.selection else []
    record = records[rows[0]] if rows and rows[0] < len(records) else records[0]
    left, right = st.columns([3, 2])
    with left:
        st.markdown(f"#### {record.vendor} {record.number}".strip())
        if record.set_aside:
            st.warning(f"Not counted this month: {record.set_aside}")
        if record.lines:
            st.dataframe([{"Description": line.description, "Quantity": number(line.quantity), "Unit price": number(line.unit_price),
                           "Amount": number(line.amount)} for line in record.lines], hide_index=True, width="stretch",
                         column_config={"Unit price": money_column("Unit price"), "Amount": money_column("Amount")})
        facts = []
        if record.posting_entry:
            facts.append(f"Entered in the ledger as {record.posting_entry}"
                         + (f" on {record.posting_date:%b %d}" if record.posting_date else "") + ".")
        for payment in record.payments:
            when = payment.bank_date or payment.ledger_date
            facts.append(f"Paid {fmt(payment.amount)} by {payment.payment_entry}"
                         + (f", on the bank {when:%b %d}" if payment.bank_date else f", ledger date {when:%b %d}" if when else "") + ".")
        if record.is_contract and record.contract_amount is not None:
            facts.append(f"Contract price in force: {fmt(record.contract_amount)}"
                         + (f"; difference {fmt(record.contract_variance)}." if record.contract_variance else "; no difference."))
        for fact in facts + list(record.notes):
            st.markdown(f"- {fact}")
    with right:
        show_source(result, record.sources(), key=record.key)
        if record.doc_file:
            exclusion_controls(result, record.doc_file, key=f"inv-{record.key}")


# --------------------------------------------------------------------------- Contracts and report


def report_page() -> None:
    result = need_month()
    if result is None:
        return
    heading(result, "Contracts and the vendor spend report")
    report = result.report
    downloads(result, "report")

    st.subheader("Contract vendors")
    st.dataframe(
        [{"Vendor": row.vendor, "Term in force": row.term_label, "Per contract": number(row.contract_amount),
          "Invoiced": number(row.invoiced), "Difference": number(row.variance),
          "Running difference": number(row.running_variance), "Months tracked": row.months_tracked,
          "Invoices": ", ".join(row.invoice_numbers), "Note": row.note, "Covers": row.covers} for row in report.contract_rows],
        hide_index=True, width="stretch",
        column_config={name: money_column(name) for name in ("Per contract", "Invoiced", "Difference")}
        | {"Running difference": money_column("Running difference", help="Invoiced less contract price, added up over every "
                                              "month tracked. A catch-up bill brings an earlier shortfall back to nil.")},
    )
    left, right = st.columns(2)
    with left:
        st.subheader("Other spend by category")
        st.dataframe(
            [{"Category": row.label, "Before HST": number(row.invoiced), "Invoices": row.count,
              "Largest vendor": row.largest_vendor} for row in report.category_rows],
            hide_index=True, width="stretch", height=38 * len(report.category_rows) + 40,
            column_config={"Before HST": money_column("Before HST")})
    with right:
        st.subheader("How the report ties to the ledger")
        st.dataframe([{"Line": line.label, "Amount": number(line.amount), "Note": line.note} for line in report.bridge],
                     hide_index=True, width="stretch", column_config={"Amount": money_column("Amount")})
        contracts = [c for c in result.contracts if c.file]
        if contracts:
            with st.expander("The contracts on file"):
                vendor = st.selectbox("Contract", [c.vendor for c in contracts], key="contract-choice")
                chosen = next(c for c in contracts if c.vendor == vendor)
                st.caption(chosen.reading_note or "")
                show_source(result, [SourceRef(kind="file", file=chosen.file)], key=f"contract-{chosen.vendor}")

    st.subheader("The one-page report, as it prints")
    data = service.month_output(settings(), result, "report")
    image = previews.page_image(data, 1, width=2000) if data else None
    if image is None:
        st.caption("Run the month again to produce the report.")
    else:
        st.image(previews.png_bytes(image), width="stretch")


# --------------------------------------------------------------------------- Set up


def setup_page() -> None:
    st.title("Set up")
    config = settings()
    st.caption(f"Month-end tool, version {__version__}")
    st.dataframe([{"Check": check.label, "Result": check.value,
                   "Status": "ok" if check.ok else ("needs attention" if check.needed else "not needed")}
                  for check in service.environment(config)], hide_index=True, width="stretch")
    st.subheader("AI key")
    st.write("Scanned and photographed invoices, and contracts, are read twice: once on this computer and once by an AI "
             "model, and the two readings are compared. (A scanned bank statement is read once and checked line by line "
             "against its own running balance.) The AI reading needs a key from Anthropic. Without one the tool still "
             "runs, and marks those documents as read once.")
    with st.form("key"):
        key = st.text_input("Anthropic API key", type="password", placeholder="sk-ant-...")
        if st.form_submit_button("Save the key on this computer"):
            try:
                path = service.save_api_key(key)
            except ValueError as error:
                st.error(str(error))
            else:
                st.success(f"Saved to {path}. It stays on this computer and is never written to a workbook or a report.")
    st.subheader("Where things are kept")
    st.markdown(
        f"- **The tool's memory:** `{config.workspace}`. Last month's close, your decisions and notes, and saved readings "
        "of documents. Back this folder up; it is what lets next month pick up where this one ended.\n"
        "- **Each run:** a folder of its own under `runs` in the same place, holding the files as given and what was produced.\n"
        "- **Your own files are never changed.** The workbook the tool fills in is a copy.")


# --------------------------------------------------------------------------- the app


PAGES: dict[str, st.Page] = {}


def main() -> None:
    st.set_page_config(page_title="Month-end close", layout="wide")
    st.html("<style>.block-container{padding:2.2rem 2rem 3rem 2rem;max-width:100%} h1{font-size:1.9rem !important}</style>")
    PAGES.update({
        "run": st.Page(run_page, title="Run a month", default=True),
        "summary": st.Page(summary_page, title="Summary", url_path="summary"),
        "exceptions": st.Page(exceptions_page, title="Exceptions", url_path="exceptions"),
        "bank": st.Page(bank_page, title="Bank reconciliation", url_path="bank"),
        "invoices": st.Page(invoices_page, title="Invoice log", url_path="invoices"),
        "report": st.Page(report_page, title="Contracts and report", url_path="report"),
        "setup": st.Page(setup_page, title="Set up", url_path="setup"),
    })
    page = st.navigation(list(PAGES.values()))

    # What survives a browser refresh: the month being looked at and the run being followed.
    params = st.query_params
    if "run" not in st.session_state and params.get("run") \
            and params["run"] not in st.session_state.get("finished_runs", set()):
        st.session_state["run"] = params["run"]
    months = service.list_months(settings())
    choices = [(m.clinic_key, m.month) for m in months]
    if "month_wanted" in st.session_state:
        st.session_state["month_choice"] = st.session_state.pop("month_wanted")
    if "month_choice" not in st.session_state and (params.get("clinic"), params.get("month")) in choices:
        st.session_state["month_choice"] = (params["clinic"], params["month"])
    if st.session_state.get("month_choice") not in choices:
        st.session_state.pop("month_choice", None)

    with st.sidebar:
        if choices:
            stale = {(m.clinic_key, m.month) for m in months if m.stale}
            st.selectbox("Month", choices, key="month_choice",
                         format_func=lambda c: f"{c[0].replace('-', ' ').title()}, {_month_name(c[1])}"
                                               + (" (needs running again)" if c in stale else ""))
        st.text_input("Your name", value=service.current_user(), key="user",
                      help="Recorded with every decision and note you save.")
    chosen = st.session_state.get("month_choice")
    wanted = {"clinic": chosen[0], "month": chosen[1]} if chosen else {}
    if st.session_state.get("run"):
        wanted["run"] = st.session_state["run"]
    for name in ("clinic", "month", "run"):
        if name in wanted and params.get(name) != wanted[name]:
            params[name] = wanted[name]
        elif name not in wanted and name in params:
            del params[name]
    page.run()


if __name__ == "__main__":
    main()
