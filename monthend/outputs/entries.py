"""Journal entries the tool suggests. Dana books them herself: the tool never posts to the ledger."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from pydantic import BaseModel

from ..models import Finding


class EntryRow(BaseModel):
    number: int                  # groups the lines of one entry
    date: dt.date
    memo: str
    account: str
    debit: Decimal
    credit: Decimal
    why: str                     # the exception this entry settles
    source: str


def suggested_entries(findings: list[Finding]) -> list[EntryRow]:
    rows: list[EntryRow] = []
    number = 0
    for finding in findings:
        if finding.entry is None:
            continue
        number += 1
        for account, debit, credit in finding.entry.lines:
            rows.append(EntryRow(
                number=number, date=finding.entry.date, memo=finding.entry.memo, account=account,
                debit=debit, credit=credit, why=finding.title, source=finding.source_text(),
            ))
    return rows
