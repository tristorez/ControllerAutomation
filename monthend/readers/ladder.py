"""The reading ladder: who reads each document, and how far the reading is trusted.

1. Text PDFs are read exactly by the pattern reader. If any required field is missing or the
   arithmetic fails, the AI reads the document instead.
2. Scans and photos are read by local OCR, and by the AI as an independent second reading
   whenever a key is present. Where the two agree the reading is accepted; where they
   differ the difference is reported.
3. Contracts are read by the AI and, separately, by a plain pattern reader for their price
   terms. The two must agree on amounts and dates.

With the AI reader switched off in settings, no AI reading is used at all, not even one saved
on an earlier run: each document stands on its local reading, marked as a single reading.

AI calls run in parallel, a few at a time, and the whole stage has a time limit. Whatever
has not come back by then is skipped and the local reading stands, marked as a single
reading. Every AI answer is saved under the file's hash, so a file is paid for once and a
re-run gives the same answer in seconds.
"""

from __future__ import annotations

import datetime as dt
import queue
import threading
import time
from dataclasses import dataclass, field

from ..cache import ReadingCache
from ..intake import Inventory, Item
from ..models import Contract, Finding, InvoiceDoc, SourceRef
from ..settings import Settings
from ..text import file_name
from . import office
from .ai import PROMPT_VERSION, AIReader
from .contract_text import read_contract_text
from .invoice_text import read_invoice, split_invoices


@dataclass
class Readings:
    documents: list[InvoiceDoc] = field(default_factory=list)
    contracts: list[Contract] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    ai_calls: int = 0
    ai_from_cache: int = 0
    ai_cost: float | None = None
    ai_seconds: float = 0.0
    ai_failures: list[str] = field(default_factory=list)
    single_readings: list[str] = field(default_factory=list)   # image documents with no second reading
    read_alone: list[str] = field(default_factory=list)        # scans read once on purpose: an AI key would not change it


def read_documents(inventory: Inventory, settings: Settings, cache: ReadingCache, customer: str = "",
                   progress=None, month: tuple[dt.date, dt.date] | None = None) -> Readings:
    out = Readings()
    reader = AIReader(settings)
    invoice_items = inventory.of("invoice")
    contract_items = inventory.of("contract")

    # ---- 1. local readings (fast, free)
    local: dict[str, InvoiceDoc | None] = {}
    more: dict[str, list[InvoiceDoc]] = {}     # the second and later invoices in a file that holds several
    for item in invoice_items:
        try:
            groups = split_invoices(item.pages) if item.pages else []
            local[item.name] = read_invoice(groups[0], item.name, item.read_by, sha=item.sha,
                                            home=settings.currency, month=month) if groups else None
            for group in groups[1:]:
                first = group[0].number
                more.setdefault(item.name, []).append(
                    read_invoice(group, f"{item.name}#p{first}", item.read_by, sha=f"{item.sha}#p{first}",
                                 home=settings.currency, month=month))
        except Exception:
            local[item.name] = None
    local_contracts: dict[str, Contract | None] = {}
    for item in contract_items:
        try:
            local_contracts[item.name] = read_contract_text(item.pages, item.name, sha=item.sha, customer_hint=customer,
                                                            reader=item.read_by) if item.pages else None
        except Exception:
            local_contracts[item.name] = None

    # ---- 2. which documents get an AI reading
    wanted: list[tuple[str, Item]] = []
    read_here: set[str] = set()       # left to the local reading on purpose, not for want of an AI reading
    for item in invoice_items:
        try:
            ask = ask_ai_about(local[item.name], image_only=item.read_by != "text", several=item.name in more)
        except Exception:
            ask = "yes"            # in doubt, a second reading
        if ask == "yes":
            wanted.append(("invoice", item))
        elif ask == "never":
            read_here.add(item.name)
    wanted += [("contract", item) for item in contract_items]

    ai_invoices: dict[str, InvoiceDoc] = {}
    ai_contracts: dict[str, Contract] = {}
    to_call: list[tuple[str, Item]] = []
    same_file: dict[tuple[str, str], list[Item]] = {}     # the same bytes under another name: one call serves them all
    for kind, item in wanted:
        if not settings.ai_enabled:
            break                  # switched off: no AI reading at all, saved or new
        saved = cache.get(item.sha, _ai_key(kind, settings), PROMPT_VERSION) if item.sha else None
        try:
            kept = ((InvoiceDoc if kind == "invoice" else Contract).model_validate(saved).model_copy(update={"file": item.name})
                    if saved is not None else None)
        except ValueError:          # a saved reading of another shape (damaged, or an older version's): read again
            kept = None
        if kept is not None:
            out.ai_from_cache += 1
            if kind == "invoice":
                ai_invoices[item.name] = kept
            else:
                ai_contracts[item.name] = kept
        elif item.sha and (kind, item.sha) in same_file:
            same_file[(kind, item.sha)].append(item)
        else:
            if item.sha:
                same_file[(kind, item.sha)] = []
            to_call.append((kind, item))

    # ---- 3. AI readings, a few at a time, inside a time limit
    if to_call and reader.enabled:
        answers: queue.Queue = queue.Queue()

        def job(kind: str, item: Item):
            try:
                turns = [page.turned for page in item.pages]
                if kind == "invoice":
                    reading = reader.read_invoice(item.path, item.name, item.sha, turns=turns, text=_typed_text(item))
                else:
                    # A typed contract goes as its exact text. One with any scanned page goes as
                    # pictures of every page, so a signed amendment scanned onto the end is seen.
                    typed = [p.text() for p in item.pages] if item.read_by == "text" else []
                    reading = reader.read_contract(item.path, item.name, typed, item.sha, turns=turns)
            except Exception:
                reading = None
            answers.put((kind, item, reading))

        # One daemon thread per document; the reader's own gate lets only a few call at once.
        # Daemon threads, not a thread pool: Python waits for a pool's threads before it exits,
        # so a call still running when the time is up would hold the finished run open.
        for kind, item in to_call:
            threading.Thread(target=job, args=(kind, item), daemon=True, name=f"ai-reading:{item.name}").start()
        deadline = time.time() + settings.ai_stage_seconds
        pending = len(to_call)
        while pending and time.time() < deadline:
            try:
                kind, item, reading = answers.get(timeout=max(0.05, min(1.0, deadline - time.time())))
            except queue.Empty:
                continue
            pending -= 1
            if reading is not None:
                if item.sha:
                    cache.put(item.sha, _ai_key(kind, settings), PROMPT_VERSION, reading.model_dump(mode="json"))
                for target in [item] + same_file.get((kind, item.sha), []):
                    own = reading if target is item else reading.model_copy(update={"file": target.name}, deep=True)
                    if kind == "invoice":
                        ai_invoices[target.name] = own
                    else:
                        ai_contracts[target.name] = own
            if progress:
                progress("Second reading by AI", len(to_call) - pending, len(to_call), "")
        reader.cancel()   # start nothing more; anything still running is left to finish unused
        if pending:
            reader.failures.append(
                f"{pending} document(s) were not read by the AI within the time limit; the local reading was used."
            )

    out.ai_calls, out.ai_cost, out.ai_seconds = reader.calls, reader.cost, round(reader.seconds, 1)
    out.ai_failures = reader.failures

    # ---- 4. settle each document
    switched_off = "" if settings.ai_enabled else " The AI reader is switched off in settings."
    for item in invoice_items:
        image_only = item.read_by != "text"
        fault = ""
        try:
            document = settle_invoice(local[item.name], ai_invoices.get(item.name), image_only,
                                      ai_switched_off=not settings.ai_enabled)
        except Exception as error:      # one document the tool trips on is that document unread, not the month stopped
            document, fault = None, f" The tool failed on it ({type(error).__name__}: {str(error)[:160]})."
        if document is None:
            out.findings.append(Finding(
                rule="document_unreadable", family="inputs", scope="document",
                identity=f"document_unreadable:{item.sha[:16] or item.name}",
                title=f"{file_name(item.name)} could not be read",
                detail=(BOTH_SWITCHED_OFF if not settings.ai_enabled and not settings.ocr_enabled and not item.pages else
                        (item.note or "Neither the local reader nor the AI produced a reading.") + switched_off) + fault,
                suggestion=("Enter its figures with Correct the figures, beside the document, or add a clearer copy to "
                            "the folder."),
                sources=[SourceRef(kind="file", file=item.name)],
            ))
            continue
        if image_only and item.name not in ai_invoices:
            # Read once either way. A file of several invoices, or a scanned expense claim form, is
            # read here on purpose, so an AI key would not give it a second reading; a claim whose
            # form is typed was read from its typed form.
            if item.name in more or (item.name in read_here and not item.read_by.startswith("text")):
                out.read_alone.append(item.name)
            elif item.name not in read_here:
                out.single_readings.append(item.name)
        if document.kind == "expense_claim":
            document.reading_note = ("The claim form was read on this computer; the receipts behind it are its "
                                     "evidence, not more spending.")
        one_of = f"One of {len(more[item.name]) + 1} invoices in {item.name}, read on its own." if item.name in more else ""
        if one_of:
            _add_note(document, one_of)
        out.documents.append(document)
        for extra in more.get(item.name, []):
            try:
                settled = settle_invoice(extra, None, image_only, ai_switched_off=not settings.ai_enabled)
            except Exception:
                settled = None
            if settled is not None:
                _add_note(settled, one_of)
                out.documents.append(settled)

    for item in contract_items:
        try:
            contract = settle_contract(local_contracts[item.name], ai_contracts.get(item.name))
        except Exception:
            contract = None
        if contract is not None and item.read_by == "text+scan" and item.name not in ai_contracts:
            contract.problems = list(contract.problems) + [
                "Part of this file is a scan that could not be read on this computer, and there was no AI reading"
                + (" (the AI reader is switched off in settings)" if not settings.ai_enabled else "")
                + ". An amendment on a scanned page would be missed."
            ]
        if contract is not None and item.name not in ai_contracts and not settings.ai_enabled:
            contract.reading_note = "Read by the pattern reader only; the AI reader is switched off in settings."
        if contract is not None and item.name not in ai_contracts:
            # An amendment on a scan taken as signed on the date it states: say so where the reading is described.
            taken = [term.note for term in contract.terms if term.signed_on is not None and term.note]
            if taken:
                contract.reading_note = " ".join([contract.reading_note, *taken]).strip()
        if contract is None:
            out.findings.append(Finding(
                rule="contract_unreadable", family="inputs", scope="document",
                identity=f"contract_unreadable:{item.sha[:16] or item.name}",
                title=f"The contract {file_name(item.name)} could not be read",
                suggestion="Check the file opens; the contract tab in the workbook will be used for this vendor.",
                sources=[SourceRef(kind="file", file=item.name)],
            ))
            continue
        out.contracts.append(contract)
    return out


def _ai_key(kind: str, settings: Settings) -> str:
    """Where an AI reading is kept. An invoice's reading depends on the Default currency (a bare "$" is that currency),
    so one made under another is not used; under CAD the key is what it always was."""
    if kind == "invoice" and settings.currency != "CAD":
        return f"ai-{kind}-{settings.model}-{settings.currency}"
    return f"ai-{kind}-{settings.model}"


def _typed_text(item: Item) -> str:
    """A typed Word or Excel file's words for the AI reader, cells separated by " | "; "" for any other file."""
    if item.read_by != "text" or item.path.suffix.lower() not in office.SUFFIXES:
        return ""
    try:
        return office.read(item.path).text
    except office.NotReadable:
        return ""


BOTH_SWITCHED_OFF = ("A scan or photo. Text recognition on this computer and the AI reader are both switched off in "
                     "settings, so it was not read.")


# --------------------------------------------------------------------------- settling two readings


def _add_note(document: InvoiceDoc, note: str) -> None:
    document.reading_note = (document.reading_note + " " if document.reading_note else "") + note


def ask_ai_about(reading: InvoiceDoc | None, image_only: bool, several: bool) -> str:
    """Whether a document goes to the AI reader: "yes"; "no" (its local reading needs nothing more);
    or "never" (it is read here on purpose, so it is not one that missed a second reading).

    A file holding several invoices is never sent whole: an AI reading would run its invoices
    together, so each is read on its own. Nor is an expense claim: its form is what is read,
    the receipts behind it are its evidence, and the AI reader has no expense claims, so its
    reading would replace the claim and its list of missing receipts. A typed paper whose
    heading says it is not a bill (a statement of account, a reminder, a quote, a receipt, a
    letter) is not sent either: the invoice checks that would send it do not apply to it, and
    the AI reading would take its place.
    """
    if several or (reading is not None and reading.kind == "expense_claim"):
        return "never"
    if reading is not None and not image_only and reading.kind not in {"invoice", "credit_note"}:
        return "no"
    return "yes" if image_only or reading is None or reading.problems else "no"


def settle_invoice(local: InvoiceDoc | None, ai: InvoiceDoc | None, image_only: bool,
                   ai_switched_off: bool = False) -> InvoiceDoc | None:
    """Choose between, or combine, the local reading and the AI reading of one document."""
    if ai is None:
        if local is None:
            return None
        why = "the AI reader is switched off in settings" if ai_switched_off else "there was no AI reading"
        if local.reader == "text+scan":
            local.reading_note = f"Its typed pages were read; its scanned pages were not, and {why}."
        elif image_only:
            local.reading_note = ("Read once, by local OCR; " + (f"{why}." if ai_switched_off else "there was no second reading."))
        return local
    if local is None:
        ai.reading_note = "Read by AI; the local reader could not read this file."
        return ai

    # A text PDF only reaches the AI when its pattern reading failed, so the AI reading replaces it.
    if not image_only:
        ai.reader = "ai"
        ai.reading_note = "The pattern reader could not read this layout fully; read by AI."
        return ai

    ai.reader = f"{local.reader}+ai"
    if local.problems and not ai.problems:
        ai.reading_note = "The local OCR reading failed its checks; the AI reading passed and was used."
        return ai
    if ai.problems and not local.problems:
        local.annotations = ai.annotations or local.annotations
        local.reader = f"{local.reader}+ai"
        local.reading_note = "The AI reading failed its checks; the local OCR reading passed and was used."
        return local

    differences = []
    from ..reconcile.payables import norm_number   # local import: avoids a cycle at module load

    if norm_number(local.number) != norm_number(ai.number):
        differences.append(f"invoice number (OCR {local.number or 'none'}, AI {ai.number or 'none'})")
    if local.date != ai.date:
        differences.append(f"date (OCR {local.date}, AI {ai.date})")
    if local.currency != ai.currency:
        differences.append(f"currency (OCR {local.currency}, AI {ai.currency})")
    elif local.currency_note and not ai.currency_note:
        ai.currency_note = local.currency_note     # what the page suggested about its currency stands
    for label, left, right in (("subtotal", local.subtotal, ai.subtotal), ("total", local.total, ai.total),
                               ("tax", local.tax_total, ai.tax_total)):
        if left != right:
            differences.append(f"{label} (OCR {left}, AI {right})")
    if [l.amount for l in local.lines] != [l.amount for l in ai.lines]:
        differences.append("line amounts")

    ai.annotations = ai.annotations or local.annotations     # the AI's description of handwriting is the fuller one
    if differences:
        ai.problems = list(ai.problems) + ["The two readings disagree on: " + "; ".join(differences) + "."]
        ai.reading_note = "Two readings were taken and they differ; check this document by eye."
    else:
        ai.reading_note = "Two independent readings (local OCR and AI) agree."
    return ai


def settle_contract(local: Contract | None, ai: Contract | None) -> Contract | None:
    if ai is None:
        if local is not None:
            local.reading_note = "Read by the pattern reader only; there was no AI reading."
        return local
    if local is None:
        ai.reading_note = "Read by AI."
        return ai
    local_terms = sorted((term.amount, term.effective) for term in local.terms)
    ai_terms = sorted((term.amount, term.effective) for term in ai.terms)
    ai.reader = "text+ai"
    if local_terms == ai_terms:
        ai.reading_note = "Two independent readings agree on the price terms."
        # Page numbers and signing dates come most reliably from the text itself.
        by_key = {(t.amount, t.effective): t for t in local.terms}
        for term in ai.terms:
            twin = by_key.get((term.amount, term.effective))
            if twin:
                term.page = twin.page or term.page
                term.signed_on = term.signed_on or twin.signed_on
        ai.initial_term_months = ai.initial_term_months or local.initial_term_months
        ai.renewal_months = ai.renewal_months or local.renewal_months
        ai.notice_days = ai.notice_days or local.notice_days
    else:
        # The AI reader lists signed amendments only. A price change the plain reader found on the
        # page and the AI left out is, nearly always, an amendment nobody (or one side) has signed.
        listed = set(ai_terms)
        left_out = [term for term in local.terms if (term.amount, term.effective) not in listed
                    and not term.is_original and term.signed_on is None]
        explained = set(ai_terms) | {(term.amount, term.effective) for term in left_out}
        if left_out and set(local_terms) == explained:
            # That accounts for every difference between the two readings: they are not at odds.
            about_signing = next((problem.removeprefix("Could not be read: ").rstrip(".") + "."
                                  for problem in ai.problems if "sign" in problem.lower()), "")
            ai.unsigned = [term.model_copy(update={"note": about_signing}) for term in left_out]
            ai.problems = [problem for problem in ai.problems if "sign" not in problem.lower()]
            ai.reading_note = ("Two readings were taken. " + ", ".join(term.label for term in left_out)
                               + " is on the page but is not listed by the AI reader as signed, so it is held back.")
            return ai

        def show(terms):
            return ", ".join(f"{amount:,.2f} from {effective}" for amount, effective in terms) or "nothing"
        ai.problems = list(ai.problems) + [
            f"The two readings of this contract disagree on its price terms: the pattern reader found {show(local_terms)}; "
            f"the AI found {show(ai_terms)}."
        ]
        ai.reading_note = "Two readings were taken and they differ; check this contract by eye."
    return ai
