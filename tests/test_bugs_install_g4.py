"""Group 4: the Windows start file prints paths so that any folder name survives being shown."""

import re
from pathlib import Path

import monthend

# The start file of the tool under test: beside the monthend package being imported, not beside this test.
START_CMD = Path(monthend.__file__).resolve().parent.parent / "Start month-end tool.cmd"


def test_every_path_the_windows_start_file_shows_is_in_quotes():
    """A profile folder with an ampersand (C:\\Users\\Tom & Ann) ends a bare echo at the "&" and runs the rest as a
    command: Dana would see an error line where the path to send should be. Every echo that prints a variable quotes it."""
    text = START_CMD.read_bytes().decode("ascii")
    assert "\r\n" in text and "\n" not in text.replace("\r\n", ""), "the .cmd must keep CRLF line endings"
    bare = []
    for number, line in enumerate(text.split("\r\n"), 1):
        stripped = line.strip()
        if not stripped.lower().startswith("echo ") or "%" not in stripped:
            continue
        # Each %VAR% printed must sit inside a quoted span.
        quoted = "".join(re.findall(r'"[^"]*"', stripped))
        for name in re.findall(r"%[A-Za-z_]+%", stripped):
            if name not in quoted:
                bare.append(f"line {number}: {stripped}")
    assert not bare, bare
