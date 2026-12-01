"""What the tool knows about a clinic's books: which ledger accounts play which role, and
what it has learned about the clinic's vendors and wording.

Nothing here is written by hand. Roles are detected from the ledger export the first time a
clinic is run, saved, and checked on every later run. Only the control accounts are
required (bank, payables, recoverable tax). New accounts appearing in a later month are
normal and never stop a run.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from .currency import DEFAULT as DEFAULT_CURRENCY
from .models import Ledger
from .names import plain, vendor_key
from .readers.workbook import ContractVendorRow, ReportLayout

_PAYABLES = re.compile(r"accounts?\s+payable|trade\s+payables?|^a/?p\b|vendors?\s+payable|creditors", re.IGNORECASE)
_TAX = re.compile(
    r"(hst|gst|qst|vat|sales tax|input tax).*(recoverable|receivable|paid on purchases|input|itc)|\bitc\b|input tax credits?",
    re.IGNORECASE,
)
_GENERIC_CLINIC_WORDS = {"CLINIC", "HOSPITAL", "VETERINARY", "VET", "ANIMAL", "THE", "CENTRE", "CENTER", "PRACTICE"}


class VendorInfo(BaseModel):
    name: str
    # month -> "5010 Medical supplies" -> times used. Kept by month so that running a month
    # again replaces what that month taught, and never counts it twice.
    usage: dict[str, dict[str, int]] = Field(default_factory=dict)
    tax_number: str = ""
    first_seen: str = ""                                      # month key

    def accounts(self, before: str | None = None) -> dict[str, int]:
        """Times each ledger account has been used for this vendor, over the months before ``before`` (or all)."""
        counts: dict[str, int] = {}
        for month, used in self.usage.items():
            if before is None or month < before:
                for label, times in used.items():
                    counts[label] = counts.get(label, 0) + times
        return counts

    def usual_account(self, before: str | None = None) -> str:
        counts = self.accounts(before)
        return max(counts, key=counts.get) if counts else ""


class Profile(BaseModel):
    entity: str = ""
    clinic: str = ""
    currency: str = DEFAULT_CURRENCY     # the ledger's currency: the Default currency setting, set on every run
    bank_accounts: dict[str, str] = Field(default_factory=dict)      # ledger account -> name
    payables_account: str | None = None
    tax_accounts: list[str] = Field(default_factory=list)
    statement_accounts: dict[str, str] = Field(default_factory=dict)  # bank account number -> ledger account
    aliases: dict[str, str] = Field(default_factory=dict)             # bank wording -> ledger payee
    vendors: dict[str, VendorInfo] = Field(default_factory=dict)      # vendor key -> what we know
    address_markers: list[str] = Field(default_factory=list)          # postal codes and street names seen for this clinic
    chart: dict[str, str] = Field(default_factory=dict)               # every ledger account seen in any month -> its name
    # The controller's own report layout and contract list, remembered from the last workbook seen,
    # so a month that arrives without a workbook still produces her report in her order.
    layout: ReportLayout = Field(default_factory=ReportLayout)
    contract_tab: list[ContractVendorRow] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    def clinic_words(self) -> set[str]:
        """The words that identify this clinic in a bill-to block: 'LAKESHORE' for 'Lakeshore Clinic'."""
        return {word for word in plain(self.clinic).split() if word not in _GENERIC_CLINIC_WORDS}

    def vendor(self, name: str) -> VendorInfo | None:
        return self.vendors.get(vendor_key(name))


def build_profile(ledger: Ledger, remembered: Profile | None = None) -> Profile:
    """Detect the account roles in this export and merge them with what earlier months established."""
    profile = remembered.model_copy(deep=True) if remembered else Profile()
    profile.problems = []
    profile.entity = ledger.entity or profile.entity
    profile.clinic = ledger.clinic or profile.clinic
    profile.chart.update(ledger.account_names)

    # Bank accounts: those the export gives opening balances for. Only if it gives none, fall back
    # to accounts named as a bank account (and never "Bank charges", which is an expense).
    for account in ledger.opening_balances:
        profile.bank_accounts[account] = ledger.account_names.get(account, profile.bank_accounts.get(account, ""))
    if not profile.bank_accounts:
        for account, name in ledger.account_names.items():
            if re.search(r"\bbank account\b|\bchequing\b|\bchecking\b|\bsavings account\b", name, re.IGNORECASE):
                profile.bank_accounts[account] = name

    payables = [account for account, name in ledger.account_names.items() if _PAYABLES.search(name)]
    if payables:
        busiest = max(payables, key=lambda account: len(ledger.on_account(account)))
        if profile.payables_account and profile.payables_account != busiest and profile.payables_account not in ledger.account_names:
            profile.problems.append(
                f"Payables used to be account {profile.payables_account}; this export uses {busiest}. I used {busiest}."
            )
        profile.payables_account = busiest
    elif profile.payables_account is None:
        profile.problems.append(
            "No accounts payable account was found in the ledger export, so invoices cannot be tied to ledger entries."
        )

    taxes = [account for account, name in ledger.account_names.items() if _TAX.search(name)]
    for account in taxes:
        if account not in profile.tax_accounts:
            profile.tax_accounts.append(account)
    if not profile.tax_accounts:
        profile.problems.append(
            "No recoverable sales tax account was found in the ledger export; tax on invoices is treated as part of their cost."
        )
    if not profile.bank_accounts:
        profile.problems.append("No bank account was found in the ledger export, so the bank reconciliation cannot run.")
    return profile


def account_label(ledger: Ledger, account: str) -> str:
    """'5010 Medical supplies' - the way Dana's workbook names accounts."""
    return f"{account} {ledger.account_names.get(account, '')}".strip()
