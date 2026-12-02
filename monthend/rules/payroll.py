"""Checks on payroll: what was held back from wages last month should be what is sent to the government this month.

The payroll accounts are recognised by their names in the ledger export, not by number.
"""

from __future__ import annotations

import re
from decimal import Decimal

from ..models import Finding, Ledger, SourceRef
from ..money import ZERO, fmt
from ..profile import Profile

_DEDUCTIONS = re.compile(r"source deductions|payroll (?:tax|deductions?|remittance)|deductions payable|withholding", re.IGNORECASE)


def payroll_findings(ledger: Ledger, profile: Profile, last_month_deductions: Decimal | None,
                     last_month: str = "") -> tuple[list[Finding], Decimal | None]:
    """Returns the findings and this month's deductions held back (to check next month's remittance against)."""
    accounts = {account for account, name in ledger.account_names.items() if _DEDUCTIONS.search(name)}
    if not accounts:
        return [], None

    held_back = ZERO
    remitted = ZERO
    remittances: list[str] = []
    for entry, lines in ledger.by_entry().items():
        on_deductions = [line for line in lines if line.account in accounts]
        if not on_deductions:
            continue
        net_credit = sum((line.credit - line.debit for line in on_deductions), ZERO)
        bank_legs = [line for line in lines if line.account in profile.bank_accounts]
        paid_from_bank = bool(bank_legs)
        money_in = sum((line.debit - line.credit for line in bank_legs), ZERO) > 0
        if net_credit > 0 and not money_in:
            # A payroll run: deductions taken from wages, whether net pay goes through a wages-payable
            # account or straight out of the bank in the same entry. Money coming in is a refund instead.
            held_back += net_credit
        elif net_credit < 0 and paid_from_bank:
            remitted += -net_credit           # sent to the government
            remittances.append(entry)

    findings: list[Finding] = []
    if last_month_deductions is not None and last_month_deductions > 0:
        if not remittances:
            findings.append(Finding(
                rule="remittance_missing", family="payroll", scope="month",
                identity=f"remittance_missing:{ledger.period_end}",
                facts={"due": str(last_month_deductions)}, amount=last_month_deductions,
                title=f"No remittance of {last_month or 'last month'}'s source deductions ({fmt(last_month_deductions)}) is in the ledger",
                detail="Deductions held back from wages are normally sent to the government by the 15th of the next month.",
                suggestion="Check the remittance was made; late remittances carry penalties.",
            ))
        elif remitted != last_month_deductions:
            findings.append(Finding(
                rule="remittance_differs", family="payroll", scope="month",
                identity=f"remittance_differs:{ledger.period_end}",
                facts={"remitted": str(remitted), "held_back": str(last_month_deductions)},
                amount=abs(remitted - last_month_deductions),
                title=(f"Source deductions remitted ({fmt(remitted)}) differ from what was held back in "
                       f"{last_month or 'last month'} ({fmt(last_month_deductions)})"),
                detail=f"Difference {fmt(abs(remitted - last_month_deductions))}. Ledger entr{'y' if len(remittances) == 1 else 'ies'}: "
                       + ", ".join(remittances) + ".",
                suggestion="Check the remittance against last month's payroll reports.",
                sources=[SourceRef(kind="ledger", locator=entry) for entry in remittances],
            ))
    return findings, held_back
