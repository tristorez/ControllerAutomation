"""Which exceptions a file can clear, and which file.

Most exceptions are cleared by evidence, not by a status. Three kinds of file do it:

- ``add``: a document that is missing (the invoice, the signed amendment, the statement).
- ``replace``: a better copy of a document already in the month (the full statement, a clearer
  scan, the corrected invoice). The old one is left out of the new run and the change is recorded.
- ``ledger``: the ledger export again, once the entry is booked in the accounting system. It
  replaces the month's ledger export.

An exception with no entry here is settled by a decision with an explanation: Waiting (the fix is
not in yet) or Accepted (it stands as it is). A decision never changes a figure, so for the ones
here Waiting only records what is still to come.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Finding


@dataclass(frozen=True)
class Fix:
    kind: str       # "add", "replace" or "ledger"
    label: str      # on the button: "Add the invoice"
    what: str       # in a sentence: "the invoice"


_INVOICE = Fix("add", "Add the invoice", "the invoice")
_CLEARER = Fix("replace", "Replace with a clearer copy", "a clearer copy")
_CORRECTED = Fix("replace", "Replace with the corrected invoice", "the corrected invoice")
_LEDGER = Fix("ledger", "Add the updated ledger export", "the updated ledger export")

# Only what a file is shown to clear (tests/test_add_documents.py, CASES). Left out on purpose, so a
# decision settles them: a price below contract and a bill covering several months (a booking does
# not change the invoice they are read from); a bank amount that differs (the bank may be the one
# that is wrong); and readings that are only doubtful.
FIXES: dict[str, Fix] = {
    # A document that is missing.
    "no_invoice_on_file": _INVOICE,
    "contract_no_invoice": _INVOICE,
    "statement_shows_unknown_invoice": _INVOICE,
    "payables_reduced_without_document": Fix("add", "Add the credit note", "the credit note"),
    "ledger_account_without_statement": Fix("add", "Add the bank statement", "the bank statement"),
    "contract_not_on_file": Fix("add", "Add the contract", "the signed contract"),
    "above_contract": Fix("add", "Add the signed amendment", "an amendment signed by both parties"),
    # A better copy of a document already in the month.
    "amendment_not_signed": Fix("replace", "Replace with the copy signed by both", "a copy signed by both parties"),
    "statement_incomplete": Fix("replace", "Replace with the full statement", "the full statement"),
    "statement_wrong_month": Fix("replace", "Replace with this month's statement", "this month's statement"),
    "document_unreadable": _CLEARER,
    "contract_unreadable": _CLEARER,
    "quebec_tax_charged": _CORRECTED,
    "tax_overcharged": _CORRECTED,
    "billed_to_other_name": _CORRECTED,
    # Fixed in the books: booked in the accounting system, then the ledger exported again.
    "bank_only": _LEDGER,
    "bank_item_still_unbooked": _LEDGER,
    "ledger_amount_differs": _LEDGER,
    "entered_twice": _LEDGER,
    "invoice_not_in_ledger": _LEDGER,
    "booked_to_other_account": _LEDGER,
}


def fix_for(finding: Finding) -> Fix | None:
    """The file that would clear this exception, if a file can. An earlier month's item is fixed in its own month."""
    return FIXES.get(finding.rule)


def file_to_replace(finding: Finding, fix: Fix, ledger_file: str, names: set[str]) -> str:
    """Which of the month's files a fix puts something in place of: the ledger export, the exception's own
    document, or nothing ("") for a document that is only added. (A file that holds other invoices too is never
    put in place of whole: see ``holds_several``.)"""
    if fix.kind == "ledger":
        return ledger_file
    if fix.kind == "replace":
        return next((ref.file for ref in finding.sources if ref.file and ref.file in names), "")
    return ""


def holds_several(file: str, documents) -> bool:
    """True when the month reads more than one invoice from ``file`` (among ``documents``, the later ones are named
    "file#p<page>"). A corrected invoice put in place of such a file would take the others out of the month with it,
    so the corrected copy is added and only the invoice it corrects is left out, with the controller's explanation."""
    return any(name.startswith(f"{file}#p") for name in documents)
