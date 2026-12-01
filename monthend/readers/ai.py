"""The AI reader: Claude transcribes what code cannot read reliably.

It is used for three things only: a second reading of every scan and photo (which is also
how handwriting and sticky notes are seen), contracts (legal prose), and any document whose
pattern reading failed its own checks. It is asked to transcribe, never to calculate, and
everything it returns goes through the same arithmetic checks as any other reading.

A call that times out, is rate-limited past its retries, or is declined simply returns
nothing: the caller carries on with the local reading and marks it a single reading.
"""

from __future__ import annotations

import base64
import io
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..dates import parse_date
from ..models import Contract, ContractTerm, InvoiceDoc, InvoiceLine, TaxLine
from ..money import parse_money
from ..settings import Settings
from . import ocr
from .invoice_text import complete_from_lines

PROMPT_VERSION = "3"

# Retries: a busy service (rate limit, overload, a server error) is asked again up to four
# times, waiting longer each time (or as long as the service asks); a timeout or a dropped
# connection is tried once more. Waiting ends early when the reading stage runs out of time.
BUSY_RETRIES = 4
TIMEOUT_RETRIES = 1
FIRST_PAUSE_SECONDS = 2.0
LONGEST_PAUSE_SECONDS = 30.0

# The largest image side sent. The API reference gives 2576 pixels for the current Opus line and
# advises leaving documents at full size below that, so only larger photos are scaled down.
MAX_IMAGE_SIDE = 2576

# List prices per million tokens (input, output), used only to show what a run cost.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.00, 40.00),
}


# --------------------------------------------------------------------------- what the model is asked to return


class _Line(BaseModel):
    description: str
    quantity: str | None
    unit_price: str | None
    amount: str | None


class _Tax(BaseModel):
    label: str
    rate_percent: str | None
    amount: str | None


class _Invoice(BaseModel):
    document_type: Literal["invoice", "credit_note", "statement_of_account", "reminder", "quote", "receipt", "other"]
    vendor_name: str | None
    vendor_tax_number: str | None
    invoice_number: str | None
    invoice_date: str | None
    due_date: str | None
    bill_to: str | None
    currency: str | None
    line_items: list[_Line]
    subtotal: str | None
    taxes: list[_Tax]
    total: str | None
    previous_balance: str | None
    service_period: str | None
    handwriting_and_stamps: list[str]
    not_legible: list[str]


class _Amendment(BaseModel):
    label: str
    new_monthly_amount: str
    effective_date: str
    signed_date: str | None
    page: int | None


class _Contract(BaseModel):
    vendor_name: str
    customer_name: str | None
    covers: str
    base_monthly_amount: str | None
    base_effective_date: str | None
    amendments: list[_Amendment]
    price_change_rule: str | None
    requires_written_amendment: bool | None
    included_at_no_extra_charge: list[str]
    invoice_timing: str | None
    initial_term_months: int | None
    renewal_term_months: int | None
    notice_days: int | None
    not_legible: list[str]


_INVOICE_PROMPT = """Transcribe this vendor document into the fields requested.

Rules:
- Copy what is printed. Do not calculate, infer or correct anything. If a value is covered, cut off or illegible, return null for it and name it in not_legible.
- Amounts: digits exactly as printed, without the currency sign (for example 1,248.00). For a credit note give amounts as printed; do not add minus signs.
- Dates: YYYY-MM-DD.
- bill_to: the full customer or service-address block, lines joined with commas.
- taxes: one entry per tax line printed, with its label as printed (for example "HST 13%"), even if its amount is hidden.
- service_period: the month or period the charges cover, if the document says (for example "September 2026"); otherwise null.
- handwriting_and_stamps: anything handwritten, stamped or stuck onto the page, transcribed, with a few words on where it sits and what it covers. Empty if there is none."""

_CONTRACT_PROMPT = """Read this vendor contract, including any amendment that follows it, and fill in the fields requested.

Rules:
- Copy amounts and dates as written. Do not calculate anything.
- Amounts: the monthly price before tax, digits as written (for example 1,450.00). Dates: YYYY-MM-DD.
- base_monthly_amount and base_effective_date: from the original agreement.
- amendments: one entry for each signed amendment that changes the price, with its name as written (for example "Amendment No. 1"), the new monthly amount, the date the new amount applies from, the date it was signed, and the page it is on.
- price_change_rule: one sentence, in the contract's own words, on how the price may be changed.
- requires_written_amendment: true if the price can change only by a written or signed amendment.
- included_at_no_extra_charge: each thing the vendor must provide within the stated price (maintenance, consumables, containers, taxes and common costs, and so on), a few words each.
- invoice_timing: when the vendor invoices and when payment is due, in a few words.
- initial_term_months, renewal_term_months, notice_days: as numbers, or null if not stated.
- If part of the document cannot be read, say which part in not_legible."""


# --------------------------------------------------------------------------- the reader


class AIReader:
    """Holds the client, limits how many calls run at once, and keeps count of what was spent."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = settings.model
        self.enabled = settings.use_ai
        self._client = None
        self._gate = threading.BoundedSemaphore(max(1, settings.max_ai_parallel))
        self._lock = threading.Lock()
        self._stop = threading.Event()       # set when the reading stage's time is up
        self.calls = 0
        self.failures: list[str] = []
        self.input_tokens = 0
        self.output_tokens = 0
        self.seconds = 0.0

    @property
    def cost(self) -> float | None:
        """Dollars spent this run at list prices, or None for a model whose price is not listed here."""
        prices = PRICES.get(self.model)
        if prices is None:
            return None
        return round(self.input_tokens / 1e6 * prices[0] + self.output_tokens / 1e6 * prices[1], 4)

    def cancel(self) -> None:
        """The reading stage's time is up: start no more calls, and stop waiting to retry.
        A call already on its way is left to finish on its own; its answer is not used."""
        self._stop.set()

    def _get_client(self):
        if self._client is None:
            import anthropic

            # Retries are handled in _ask (see BUSY_RETRIES), so they can stop when the stage's
            # time is up. A single call is capped so one slow document cannot hold up the month.
            self._client = anthropic.Anthropic(max_retries=0, timeout=self.settings.ai_timeout_seconds)
        return self._client

    def _ask(self, content: list[dict], shape: type[BaseModel], what: str):
        """One structured request. Returns the parsed object, or None if the service did not give one."""
        if not self.enabled or self._stop.is_set():
            return None
        import anthropic

        started = time.time()
        busy_left, timeouts_left, pause = BUSY_RETRIES, TIMEOUT_RETRIES, FIRST_PAUSE_SECONDS
        while True:
            try:
                with self._gate:
                    if self._stop.is_set() or not self.enabled:
                        return None
                    response = self._get_client().messages.parse(
                        model=self.model,
                        max_tokens=8000,
                        messages=[{"role": "user", "content": content}],
                        output_format=shape,
                        output_config={"effort": "low"},   # transcription, not reasoning: low effort halves the wait
                    )
                break
            except anthropic.AuthenticationError:
                self._fail(f"{what}: the AI key was not accepted.")
                self.enabled = False     # no point trying the rest
                return None
            except (anthropic.RateLimitError, anthropic.InternalServerError) as error:
                if busy_left == 0:
                    self._fail(f"{what}: the AI service was still busy ({error.status_code}) after {BUSY_RETRIES} retries.")
                    return None
                busy_left -= 1
                wait = min(_retry_after(error) or pause, LONGEST_PAUSE_SECONDS)
                pause = min(pause * 2, LONGEST_PAUSE_SECONDS)
                if self._stop.wait(wait):
                    return None          # the stage's time ran out while waiting
            except anthropic.APIStatusError as error:
                self._fail(f"{what}: the AI service returned an error ({error.status_code}).")
                return None
            except anthropic.APIConnectionError:      # includes a timeout
                if timeouts_left == 0:
                    self._fail(f"{what}: the AI service could not be reached in time.")
                    return None
                timeouts_left -= 1
            except Exception as error:   # a malformed answer must not stop the month
                self._fail(f"{what}: the AI answer could not be used ({type(error).__name__}).")
                return None
        with self._lock:
            self.calls += 1
            self.seconds += time.time() - started
            self.input_tokens += getattr(response.usage, "input_tokens", 0) or 0
            self.output_tokens += getattr(response.usage, "output_tokens", 0) or 0
        if response.stop_reason == "refusal":
            self._fail(f"{what}: the AI service declined to read this document.")
            return None
        return getattr(response, "parsed_output", None)

    def _fail(self, message: str) -> None:
        with self._lock:
            self.failures.append(message)

    # ---- documents

    def read_invoice(self, path: Path, name: str, sha: str = "") -> InvoiceDoc | None:
        parsed = self._ask(_picture_blocks(path) + [{"type": "text", "text": _INVOICE_PROMPT}], _Invoice, name)
        if parsed is None:
            return None
        return invoice_from_ai(parsed.model_dump(), name, sha)

    def read_contract(self, path: Path, name: str, page_texts: list[str], sha: str = "") -> Contract | None:
        if any(text.strip() for text in page_texts):
            body = "\n\n".join(f"--- page {number} ---\n{text}" for number, text in enumerate(page_texts, 1))
            content = [{"type": "text", "text": f"{_CONTRACT_PROMPT}\n\nThe contract:\n\n{body}"}]
        else:
            content = _picture_blocks(path) + [{"type": "text", "text": _CONTRACT_PROMPT}]
        parsed = self._ask(content, _Contract, name)
        if parsed is None:
            return None
        return contract_from_ai(parsed.model_dump(), name, sha)


def _retry_after(error) -> float | None:
    """The wait, in seconds, a busy service asked for in its Retry-After header, if any."""
    try:
        value = error.response.headers.get("retry-after")
        return max(0.0, float(value)) if value is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- pictures


def _picture_blocks(path: Path) -> list[dict]:
    """The file as image blocks: one per PDF page, or the photo itself, scaled down only if it is very large."""
    blocks = []
    for image in ocr.page_images(path):
        longest = max(image.size)
        if longest > MAX_IMAGE_SIDE:
            ratio = MAX_IMAGE_SIDE / longest
            image = image.resize((round(image.width * ratio), round(image.height * ratio)))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=92)
        blocks.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg",
                       "data": base64.standard_b64encode(buffer.getvalue()).decode("ascii")},
        })
    return blocks


# --------------------------------------------------------------------------- turning answers into the engine's shapes


def _tax_kind(label: str) -> str:
    lowered = (label or "").lower()
    for name in ("hst", "gst", "pst", "qst", "rst"):
        if name in lowered.replace("/", " ").split() or f"{name} " in lowered or lowered.startswith(name):
            return name.upper()
    if "tvq" in lowered:
        return "QST"
    if "tps" in lowered:
        return "GST"
    return "other"


def invoice_from_ai(data: dict, name: str, sha: str = "") -> InvoiceDoc:
    """Convert the model's answer to an ``InvoiceDoc`` and run the same completion and checks as any reading."""
    from .invoice_text import _negate, _service_month, check_invoice

    doc = InvoiceDoc(file=name, sha=sha, reader="ai", kind=data.get("document_type") or "invoice")
    doc.vendor = (data.get("vendor_name") or "").strip()
    doc.vendor_tax_number = (data.get("vendor_tax_number") or "").strip()
    doc.number = (data.get("invoice_number") or "").strip().upper()
    doc.date = parse_date(data.get("invoice_date"))
    doc.due_date = parse_date(data.get("due_date"))
    doc.bill_to = (data.get("bill_to") or "").strip()
    currency = (data.get("currency") or "CAD").upper()
    doc.currency = "USD" if "US" in currency else ("CAD" if "CA" in currency or currency in {"$", ""} else currency[:3])
    for line in data.get("line_items") or []:
        quantity = parse_money(line.get("quantity")) if line.get("quantity") else None
        doc.lines.append(InvoiceLine(
            description=(line.get("description") or "").strip(), quantity=quantity,
            unit_price=parse_money(line.get("unit_price")), amount=parse_money(line.get("amount")),
        ))
    doc.subtotal = parse_money(data.get("subtotal"))
    for tax in data.get("taxes") or []:
        rate = parse_money(tax.get("rate_percent").replace("%", "")) if tax.get("rate_percent") else None
        amount = parse_money(tax.get("amount"))
        if amount is None and rate is None:
            continue     # a line that only says "HST exempt"
        doc.taxes.append(TaxLine(label=(tax.get("label") or "").strip(), kind=_tax_kind(tax.get("label") or ""),
                                 rate=rate, amount=amount))
    doc.total = parse_money(data.get("total"))
    previous = data.get("previous_balance")
    if previous:
        doc.previous_balance = parse_money(previous) if parse_money(previous) is not None else None
    doc.annotations = [note.strip() for note in data.get("handwriting_and_stamps") or [] if note and note.strip()]
    doc.service_month = _service_month(data.get("service_period") or "", doc.date)
    for line in doc.lines:
        if doc.service_month is None:
            doc.service_month = _service_month(line.description, doc.date)
    if doc.kind == "credit_note":
        _negate(doc)
    complete_from_lines(doc)
    doc.problems = check_invoice(doc)
    return doc


def contract_from_ai(data: dict, name: str, sha: str = "") -> Contract:
    contract = Contract(file=name, sha=sha, reader="ai")
    contract.vendor = (data.get("vendor_name") or "").strip()
    contract.customer = (data.get("customer_name") or "").strip()
    contract.covers = (data.get("covers") or "").strip()
    base_amount = parse_money(data.get("base_monthly_amount"))
    base_date = parse_date(data.get("base_effective_date"))
    if base_amount is not None and base_date is not None:
        contract.terms.append(ContractTerm(amount=base_amount, effective=base_date, label="Original agreement", page=1))
    else:
        contract.problems.append("The original monthly amount or its start date could not be read.")
    for amendment in data.get("amendments") or []:
        amount = parse_money(amendment.get("new_monthly_amount"))
        effective = parse_date(amendment.get("effective_date"))
        if amount is None or effective is None:
            contract.problems.append(f"{amendment.get('label') or 'An amendment'} could not be read fully.")
            continue
        contract.terms.append(ContractTerm(
            amount=amount, effective=effective, label=(amendment.get("label") or "Amendment").strip(),
            signed_on=parse_date(amendment.get("signed_date")), page=amendment.get("page"),
        ))
    contract.change_rule = (data.get("price_change_rule") or "").strip()
    contract.needs_written_amendment = bool(data.get("requires_written_amendment"))
    contract.included_items = [item.strip() for item in data.get("included_at_no_extra_charge") or [] if item and item.strip()]
    contract.invoice_timing = (data.get("invoice_timing") or "").strip()
    contract.initial_term_months = data.get("initial_term_months")
    contract.renewal_months = data.get("renewal_term_months")
    contract.notice_days = data.get("notice_days")
    for part in data.get("not_legible") or []:
        contract.problems.append(f"Could not be read: {part}.")
    return contract
