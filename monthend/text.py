"""Text that can go wherever the tool writes it: a workbook cell, the report, the memory.

A spreadsheet file cannot hold the control characters below space (other than tab and line
break), and one of them in one cell loses the whole workbook. They arrive more often than it
seems: a line break typed with Shift+Enter in Word or Outlook is a vertical tab when pasted,
and a PDF with an unusual font can give stray ones in its text.
"""

from __future__ import annotations

import re

_BREAKS = re.compile(r"[\x0b\x0c]")                   # vertical tab, form feed: line breaks as Word and Outlook paste them
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f]")        # the rest, which mean nothing in a cell or on a page


def printable(text: str) -> str:
    """``text`` with line breaks as line breaks and the other control characters taken out."""
    if not text:
        return text
    return _CONTROL.sub("", _BREAKS.sub("\n", text))
