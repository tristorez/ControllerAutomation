"""What is sent to the client: the handover folder, and the PDFs made from the Markdown documents.

The documents are edited by everyone, so the PDF maker is tested the way it will be broken: a
construct it does not know, a character its fonts cannot show, a table row with a cell too many.
Each must stop the build and name the line. And nothing may go missing quietly: every heading,
paragraph, list item, table cell and line of code is looked for in the PDF it made.
"""

from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import mdpdf  # noqa: E402
import package  # noqa: E402
from test_launcher import fake_uv  # noqa: E402

# The assumptions are kept on main only (the user's decision, 2026-12-02): the copy of the tool that is sent, its
# source zip included, has neither docs/ASSUMPTIONS.md nor Assumptions.pdf, so the tests that read them stand aside.
on_main_only = pytest.mark.skipif(not (REPO / "docs" / "ASSUMPTIONS.md").is_file(),
                                  reason="the assumptions are on main, and not in the copy of the tool that is sent")
DOCUMENTS = ([name for name, _ in package.HANDOVER_DOCUMENTS]
             + [pytest.param(name, marks=on_main_only) for name, _ in package.PDF_ON_MAIN])


def _about_assumptions(names) -> list[str]:
    return [name for name in names if "assumptions" in name.lower()]


@pytest.mark.parametrize("document", DOCUMENTS)
def test_each_document_sent_is_rendered_whole(document, tmp_path):
    text = (REPO / document).read_text(encoding="utf-8")
    target = tmp_path / "out.pdf"
    mdpdf.make_pdf(text, document, target)            # stops if anything is not understood or not found
    expected = mdpdf.render(text, document, target)
    blocks = mdpdf.parse(text, document)
    headings = [b for b in blocks if b.kind == "heading"]
    assert sum(1 for _, kind, _ in expected if kind == "text") >= len(headings)


EVERYTHING = """# Title

A paragraph with **bold**, *italic*, `code`, and a [link](https://example.com).
It runs over two lines.

## Lists

1. **First.** Its text runs on
   to a second line.

   A second paragraph in the first item.

   - A bullet inside it.
   - Another, with `code`.
2. Second.

- Top bullet
  - Nested bullet

| Vendor | Amount | Note |
|---|---:|---|
| PawPrint Practice Software | 1,620.00 | A long note that wraps over several lines in its narrow column, beside a short one. |
| MedWaste | 410.00 | Above contract. |

```
monthend note "MedWaste" --status Open --note "A line of code far longer than the page is wide, which has to be wrapped to fit."
```
"""


def test_every_kind_of_block_is_rendered_and_found(tmp_path):
    target = tmp_path / "all.pdf"
    mdpdf.make_pdf(EVERYTHING, "all.md", target)
    import pdfplumber

    with pdfplumber.open(str(target)) as pdf:
        text = " ".join(page.extract_text() for page in pdf.pages)
    for words in ("A second paragraph in the first item.", "A bullet inside it.", "Nested bullet", "Above contract.",
                  "PawPrint Practice Software", "1,620.00"):
        assert words in text, words


@pytest.mark.parametrize("markdown,says", [
    ("> A quotation\n", "line 1: a quotation"),
    ("Text\n\n<div>html</div>\n", "line 3: HTML"),
    ("See ![a picture](x.png)\n", "line 1: an image"),
    ("```\nnever closed\n", "line 1: a code block that is never closed"),
    ("| A | B |\n|---|---|\n| 1 | 2 | 3 |\n", "line 3: a table row with 3 cells"),
    ("| A | B |\n| 1 | 2 |\n", "line 1: a table needs a header row"),
    ("An arrow → here\n", "line 1: '→' cannot be shown"),
    ("Title\n=====\n", "line 2: an underlined heading"),
    ("- An item\nnot indented under it\n", "line 2: a line under a list item that is not indented"),
    ("Some **bold that never closes\n", "line 1: a * or **"),
    ("Text\n\n---\n\nMore\n", "line 3: a horizontal rule"),
    ("\tIndented with a tab\n", "line 1: a tab"),
    ("Text\n\n    indented code\n", "line 3: text indented four spaces"),
    ("A footnote[^1]\n", "line 1: a footnote"),
    ("#Heading without a space\n", "line 1: a heading needs"),
    ("Status | Use it when\n--- | ---\nWaiting | The fix is not in yet.\n", "line 1: a table must start and end"),
    ("Text\n\nStatus | Use it when\n:--- | ---:\n", "line 3: a table must start and end"),
    ("~~~\nmonthend status\n~~~\n", "line 1: a code block fenced with ~~~"),
    ("- [ ] Send the report\n- [x] Back up the folder\n", "line 1: a check-box list item"),
])
def test_what_cannot_be_rendered_stops_the_build_and_names_the_line(markdown, says, tmp_path):
    with pytest.raises(mdpdf.CannotRender, match="doc.md " + says.replace("*", r"\*").replace("(", r"\(")):
        mdpdf.make_pdf(markdown, "doc.md", tmp_path / "doc.pdf")


def test_a_wrapped_line_that_begins_with_a_number_stays_in_its_paragraph():
    blocks = mdpdf.parse("The tool matched them by rule\n13. That rule is in the list.\n", "doc.md")
    assert [b.kind for b in blocks] == ["paragraph"]
    assert "13. That rule" in blocks[0].text


@pytest.mark.parametrize("document", DOCUMENTS)
def test_no_heading_is_left_alone_at_the_foot_of_a_page(document, tmp_path):
    import pdfplumber

    text = (REPO / document).read_text(encoding="utf-8")
    target = tmp_path / "out.pdf"
    mdpdf.make_pdf(text, document, target)
    headings = [mdpdf.plain(mdpdf.inline(b.text, document, b.line)) for b in mdpdf.parse(text, document)
                if b.kind == "heading"]
    with pdfplumber.open(str(target)) as pdf:
        for number, page in enumerate(pdf.pages[:-1], start=1):
            body = page.crop((0, 0, page.width, page.height - mdpdf.FOOTER_HEIGHT)).extract_text() or ""
            last = body.strip().splitlines()[-1].strip()
            assert not any(h == last or h.endswith(" " + last) for h in headings), \
                f"page {number} ends with the heading {last!r}"


def test_text_missing_from_the_pdf_stops_the_build(tmp_path):
    target = tmp_path / "doc.pdf"
    expected = mdpdf.render("# Title\n\nA paragraph.\n", "doc.md", target)
    mdpdf.check(target, expected, "doc.md")
    with pytest.raises(mdpdf.CannotRender, match="line 9: this text is missing"):
        mdpdf.check(target, expected + [(9, "text", "A paragraph that was dropped.")], "doc.md")
    with pytest.raises(mdpdf.CannotRender, match="line 7: a table cell is missing"):
        mdpdf.check(target, expected + [(7, "cell 7 1", "A cell that was dropped")], "doc.md")


def test_nothing_may_run_past_the_margin(tmp_path, monkeypatch):
    """A line of code too long to wrap, as a later edit could make it, is refused rather than cut off."""
    monkeypatch.setattr(mdpdf, "CODE_LINE", 400)
    with pytest.raises(mdpdf.CannotRender, match="runs past the margin on page 1"):
        mdpdf.make_pdf("```\n" + "x" * 300 + "\n```\n", "doc.md", tmp_path / "doc.pdf")


# --------------------------------------------------------------------------- the folder


def test_the_handover_folder_holds_what_was_agreed_and_the_results_as_committed(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    out = tmp_path / "out"
    package.build(out, source=REPO, cache=cache, handover=True)
    folder = out / package.HANDOVER
    top = sorted(path.name for path in folder.iterdir())
    assert top == sorted(["Read me first.pdf",       # the guide is Help, in the tool; the assumptions are on main only
                          "September 2026 results", "Month-end tool for Windows.zip", "Month-end tool for Mac.zip",
                          "Source code.zip"])
    results = folder / "September 2026 results"
    committed = REPO / "deliverables" / "September_2026_Lakeshore"
    sent = sorted(path.name for path in results.iterdir())
    assert sent == sorted(path.name for path in committed.iterdir()
                          if path.is_file() and not path.name.startswith(package.NOT_SENT) and path.name != ".DS_Store")
    assert not any(name.startswith("Cover_note") for name in sent), "the cover note is not sent"
    for name in sent:
        assert (results / name).read_bytes() == (committed / name).read_bytes(), f"{name} was changed"
    for spec in package.SYSTEMS.values():
        with zipfile.ZipFile(folder / spec["zip"]) as archive:
            assert not any(n.startswith("Tool files/deliverables/") for n in archive.namelist())
            assert not _about_assumptions(archive.namelist())               # kept on main only, 2026-12-02
    with zipfile.ZipFile(folder / "Source code.zip") as archive:
        assert all(n.startswith(package.SOURCE_PREFIX) for n in archive.namelist())
        assert not _about_assumptions(archive.namelist())
        assert f"{package.SOURCE_PREFIX}deliverables/September_2026_Lakeshore/Cover_note_to_Marcus.md" in archive.namelist()
        in_source = {n[len(package.SOURCE_PREFIX):] for n in archive.namelist()}
    tree = {entry.name for entry in package.files_from_folder(REPO)}
    assert in_source == tree - set(package.ON_MAIN_ONLY)                      # all the rest, as it is
    with zipfile.ZipFile(out / f"{package.HANDOVER}.zip") as archive:
        in_zip = sorted(archive.namelist())
    assert in_zip == sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
    assert not _about_assumptions(in_zip)


def test_a_file_put_in_the_folder_by_someone_stops_the_build_and_is_kept(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    out = tmp_path / "out"
    package.build(out, source=REPO, cache=cache, handover=True)
    folder = out / package.HANDOVER
    mine = folder / "My cover email.txt"
    mine.write_text("Hi Marcus, here it is.")
    (folder / "September 2026 results" / "notes.txt").write_text("mine too")
    before = sorted((p.relative_to(folder).as_posix(), p.read_bytes()) for p in folder.rglob("*") if p.is_file())
    with pytest.raises(SystemExit, match=r"holds files this build did not make: My cover email.txt, "
                                         r"September 2026 results/notes.txt\. Move them out"):
        package.build(out, source=REPO, cache=cache, handover=True)
    after = sorted((p.relative_to(folder).as_posix(), p.read_bytes()) for p in folder.rglob("*") if p.is_file())
    assert after == before, "nothing in the folder was changed"


@pytest.mark.parametrize("system_file", [".DS_Store", "Thumbs.db", "desktop.ini", "._Read me first.pdf",
                                         "September 2026 results/.DS_Store", "September 2026 results/._notes.xlsx"])
def test_a_file_the_computer_made_by_itself_neither_stops_the_build_nor_is_sent(system_file, tmp_path, monkeypatch):
    """Finder leaves .DS_Store in a folder someone looked at, Windows Thumbs.db and desktop.ini, a share ._ files."""
    cache = fake_uv(tmp_path, monkeypatch)
    out = tmp_path / "out"
    package.build(out, source=REPO, cache=cache, handover=True)
    folder = out / package.HANDOVER
    (folder / system_file).write_bytes(b"made by the computer")
    package.build(out, source=REPO, cache=cache, handover=True)
    assert not (folder / system_file).exists(), "not carried into the new folder"
    with zipfile.ZipFile(out / f"{package.HANDOVER}.zip") as archive:
        assert system_file not in archive.namelist()
    assert not [p.name for p in out.iterdir() if ".earlier" in p.name or ".partial" in p.name]


def test_a_file_only_the_earlier_build_made_goes_with_the_earlier_folder(tmp_path, monkeypatch, capsys):
    """A result renamed between two builds (the report went from .pdf to .xlsx) was the earlier build's own."""
    cache = fake_uv(tmp_path, monkeypatch)
    out = tmp_path / "out"
    package.build(out, source=REPO, cache=cache, handover=True)
    real = package.files_from_folder

    def renamed(folder):
        return [package.Entry(e.name.replace("Vendor_Spend_Report", "Vendor_Report"), e.data, e.executable)
                for e in real(folder)]

    monkeypatch.setattr(package, "files_from_folder", renamed)
    package.build(out, source=REPO, cache=cache, handover=True)
    results = sorted(p.name for p in (out / package.HANDOVER / "September 2026 results").iterdir())
    assert any(name.startswith("Vendor_Report") for name in results)
    assert not any(name.startswith("Vendor_Spend_Report") for name in results)
    assert not [p.name for p in out.iterdir() if ".earlier" in p.name], "nothing kept in a hidden folder"
    assert "kept" not in capsys.readouterr().out


def test_a_build_that_stops_leaves_the_earlier_folder_and_zip_as_they_were(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    out = tmp_path / "out"
    package.build(out, source=REPO, cache=cache, handover=True)
    folder, handover_zip = out / package.HANDOVER, out / f"{package.HANDOVER}.zip"
    before = sorted((p.relative_to(folder).as_posix(), p.read_bytes()) for p in folder.rglob("*") if p.is_file())
    zip_before = handover_zip.read_bytes()
    calls = []

    def it_fails(text, source, target):          # the folder's one PDF since 2026-12-02 (the assumptions are on main)
        calls.append(source)
        raise mdpdf.CannotRender(f"{source} line 7: a quotation ('>') is not understood.")

    monkeypatch.setattr(mdpdf, "make_pdf", it_fails)
    with pytest.raises(SystemExit, match="Nothing was changed"):
        package.build(out, source=REPO, cache=cache, handover=True)
    after = sorted((p.relative_to(folder).as_posix(), p.read_bytes()) for p in folder.rglob("*") if p.is_file())
    assert after == before and handover_zip.read_bytes() == zip_before
    assert not [p.name for p in out.iterdir() if ".partial" in p.name or ".earlier" in p.name], "nothing half made"
    assert calls == ["docs/READ_ME_FIRST.md"]


def test_a_document_that_cannot_be_rendered_stops_the_handover(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)

    def refuse(text, source, target):
        raise mdpdf.CannotRender(f"{source} line 12: a quotation ('>') is not understood.")

    monkeypatch.setattr(mdpdf, "make_pdf", refuse)
    with pytest.raises(SystemExit, match="The handover was not built. docs/READ_ME_FIRST.md line 12"):
        package.build(tmp_path / "out", source=REPO, cache=cache, handover=True)


def test_one_systems_zip_needs_no_pdf_maker(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "reportlab", None)       # as on a plain Python
    made = package.build(tmp_path / "out", source=REPO, cache=cache, systems=["mac"], source_zip=False)
    assert [path.name for path in made] == ["Month-end tool for Mac.zip"]


# --------------------------------------------------------------------------- where a build puts things


def an_earlier_build(root: Path) -> None:
    """What a build leaves in a project folder: the handover folder, its zip, and .build/ with the rest."""
    (root / package.HANDOVER / "September 2026 results").mkdir(parents=True)
    (root / package.HANDOVER / "Read me first.pdf").write_bytes(b"%PDF")
    shutil.copy(REPO / "September_2026_Lakeshore" / "GL_Export_Sep2026.xlsx", root / package.HANDOVER)
    (root / f"{package.HANDOVER}.zip").write_bytes(b"zip")
    (root / ".build" / "October_2026_Lakeshore_rehearsal").mkdir(parents=True)
    shutil.copy(REPO / "September_2026_Lakeshore" / "GL_Export_Sep2026.xlsx", root / ".build" / "October_2026_Lakeshore_rehearsal")
    (root / ".build" / "Month-end tool for Mac.zip").write_bytes(b"zip")


def test_by_default_the_handover_is_the_one_thing_at_the_top_and_the_rest_is_out_of_sight(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setattr(package, "REPO", root)               # a stand-in: never the live repository
    for _ in range(2):                                        # and the same again on a second build
        package.build(source=REPO, cache=cache, handover=True)
        assert sorted(p.name for p in root.iterdir() if not p.name.startswith(".")) == \
            sorted([package.HANDOVER, f"{package.HANDOVER}.zip"])
        work = root / package.BUILD_FOLDER
        assert sorted(p.name for p in work.iterdir() if p.is_file() and not p.name.startswith(".")) == \
            sorted([spec["zip"] for spec in package.SYSTEMS.values()] + [package.SOURCE_ZIP])
        assert (work / package.MADE).is_file()
        assert not [p.name for p in work.iterdir() if ".partial" in p.name or ".earlier" in p.name]
    assert (root / package.HANDOVER / "Read me first.pdf").is_file()


def test_a_build_from_a_folder_never_takes_in_an_earlier_build(tmp_path):
    an_earlier_build(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    names = [entry.name for entry in package.files_from_folder(tmp_path)]
    assert names == ["pyproject.toml"]


def test_a_start_from_the_project_folder_never_copies_the_handover(tmp_path):
    from monthend import launcher

    (tmp_path / "monthend").mkdir()
    (tmp_path / "monthend" / "engine.py").write_text("VERSION = 1\n")
    before = launcher.fingerprint(tmp_path)
    an_earlier_build(tmp_path)
    assert [p.relative_to(tmp_path).as_posix() for p in launcher.tool_files(tmp_path)] == ["monthend/engine.py"]
    assert launcher.fingerprint(tmp_path) == before


def test_add_files_never_offers_the_handover_or_the_build_folder_as_a_month(tmp_path):
    from test_app import _ui

    an_earlier_build(tmp_path)
    (tmp_path / "September_2026_Lakeshore").mkdir()
    shutil.copy(REPO / "September_2026_Lakeshore" / "GL_Export_Sep2026.xlsx", tmp_path / "September_2026_Lakeshore")
    found = [Path(folder).name for folder in _ui()._month_folders(str(tmp_path))]
    assert found == ["September_2026_Lakeshore"]



# --------------------------------------------------------------------------- the assumptions, on main only

# The user's decisions, 2026-12-02: the short list of assumptions is on main as a PDF, at the top of the repository,
# and the handover does not include the assumptions at all. Being committed, the PDF can fall behind
# docs/ASSUMPTIONS.md: these tests hold it to the Markdown, and say how to remake it.
ON_MAIN = REPO / package.PDF_ON_MAIN[0][1]
REMAKE = "uv run --no-sync python tools/mdpdf.py docs/ASSUMPTIONS.md Assumptions.pdf"


def _as_read(path: Path) -> list[tuple[float, float, str]]:
    """What a reader sees: each page's size and its text. (The bytes differ at each making: the PDF dates itself.)"""
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        return [(float(page.width), float(page.height), page.extract_text() or "") for page in pdf.pages]


def _made_now(tmp_path: Path, markdown: str | None = None) -> Path:
    target = tmp_path / "made-now.pdf"
    text = (REPO / "docs" / "ASSUMPTIONS.md").read_text(encoding="utf-8") if markdown is None else markdown
    mdpdf.make_pdf(text, "docs/ASSUMPTIONS.md", target)
    return target


@on_main_only
def test_the_assumptions_pdf_on_main_reads_as_docs_assumptions_md_does_now(tmp_path):
    assert package.PDF_ON_MAIN == [("docs/ASSUMPTIONS.md", "Assumptions.pdf")]
    assert set(package.ON_MAIN_ONLY) == {"docs/ASSUMPTIONS.md", "Assumptions.pdf"}
    assert ON_MAIN.is_file(), f"Assumptions.pdf is not at the top of the repository. Make it, from there: {REMAKE}"
    assert _as_read(ON_MAIN) == _as_read(_made_now(tmp_path)), (
        "Assumptions.pdf at the top of the repository no longer reads as docs/ASSUMPTIONS.md does. Remake it, from "
        f"the top of the repository, and commit it with the change: {REMAKE}")


@on_main_only
@pytest.mark.parametrize("change", [("capped", "limited"), ("$1.00", "$2.00"), ("\n## ", "\n## Extra\n\nNew.\n\n## ")])
def test_one_word_changed_in_the_assumptions_is_caught(tmp_path, change):
    text = (REPO / "docs" / "ASSUMPTIONS.md").read_text(encoding="utf-8")
    old, new = change
    assert old in text
    assert _as_read(ON_MAIN) != _as_read(_made_now(tmp_path, text.replace(old, new, 1)))


@on_main_only
def test_the_remake_command_makes_it_and_never_leaves_it_half_made(tmp_path):
    target = tmp_path / "Assumptions.pdf"
    assert mdpdf.main([str(REPO / "docs" / "ASSUMPTIONS.md"), str(target)]) == 0
    assert _as_read(target) == _as_read(ON_MAIN)
    before = target.read_bytes()
    (tmp_path / "broken.md").write_text("# Assumptions\n\n> a quotation is not understood\n", encoding="utf-8")
    assert mdpdf.main([str(tmp_path / "broken.md"), str(target)]) == 1
    assert mdpdf.main([str(tmp_path / "missing.md"), str(target)]) == 1
    assert target.read_bytes() == before                                   # the PDF there is left as it was
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Assumptions.pdf", "broken.md"]
    assert mdpdf.main(["only-one-argument.md"]) == 2


@on_main_only
def test_a_pdf_at_the_top_of_the_tool_is_nothing_to_the_tool():
    from test_app import _ui

    from monthend import helpbot

    assert ON_MAIN.is_file()
    offered = _ui()._month_folders(str(REPO))                                  # what Add files offers on a first start
    assert all(Path(folder).is_dir() for folder in offered)
    assert "September_2026_Lakeshore" in [Path(folder).name for folder in offered]
    files = helpbot.tool_files(REPO)                                           # what the help assistant may read
    assert "Assumptions.pdf" not in files and not any(name.endswith(".pdf") for name in files)
    assert "cannot be read" in helpbot.run_tool("read_file", {"path": "Assumptions.pdf"}, files)
    hits = helpbot.run_tool("search_files", {"text": "Assumptions"}, files).splitlines()
    assert hits and not any(hit.startswith("Assumptions.pdf") for hit in hits)


@on_main_only
def test_a_build_over_one_that_held_the_assumptions_takes_them_out_and_does_not_stop(tmp_path, monkeypatch):
    """What the user saw on 2026-12-02: the earlier build's Assumptions.pdf still in the folder. A build takes it out."""
    cache = fake_uv(tmp_path, monkeypatch)
    out = tmp_path / "out"
    with monkeypatch.context() as earlier:                                      # as the builds before 2026-12-02 did
        earlier.setattr(package, "HANDOVER_DOCUMENTS", package.HANDOVER_DOCUMENTS + package.PDF_ON_MAIN)
        earlier.setattr(package, "ON_MAIN_ONLY", ())
        package.build(out, source=REPO, cache=cache, handover=True)
    assert (out / package.HANDOVER / "Assumptions.pdf").is_file()
    package.build(out, source=REPO, cache=cache, handover=True)
    folder = out / package.HANDOVER
    assert not _about_assumptions(path.name for path in folder.rglob("*"))
    for name in [spec["zip"] for spec in package.SYSTEMS.values()] + ["Source code.zip"]:
        with zipfile.ZipFile(folder / name) as archive:
            assert not _about_assumptions(archive.namelist()), name
    with zipfile.ZipFile(out / f"{package.HANDOVER}.zip") as archive:
        assert not _about_assumptions(archive.namelist())
    assert not list(out.glob(f".{package.HANDOVER}.earlier-*"))                 # the earlier folder is not kept


def test_a_build_from_a_commit_leaves_the_assumptions_out_of_every_zip_and_keeps_the_rest(tmp_path, monkeypatch):
    """From a commit that holds both (as main does): no zip carries either; the source zip is the rest of the tree."""
    from test_bugs_install_g2 import a_commit, a_small_tool, stand_in_uv

    cache, _ = stand_in_uv(tmp_path, monkeypatch)
    monkeypatch.setattr("test_bugs_install_g2.a_small_tool", lambda folder: _with_assumptions(a_small_tool(folder)))
    repository = a_commit(tmp_path, monkeypatch)
    committed = sorted(path.relative_to(repository).as_posix() for path in repository.rglob("*")
                       if path.is_file() and ".git" not in path.relative_to(repository).parts)
    assert {"Assumptions.pdf", "docs/ASSUMPTIONS.md", "docs/RULES.md"} <= set(committed)
    made = package.build(tmp_path / "out", ref="HEAD", cache=cache, systems=["mac", "windows"], source_zip=True)
    for path in made:
        with zipfile.ZipFile(path) as archive:
            assert not _about_assumptions(archive.namelist()), path.name
    with zipfile.ZipFile(tmp_path / "out" / package.SOURCE_ZIP) as archive:
        in_source = sorted(n[len(package.SOURCE_PREFIX):] for n in archive.namelist())
    assert in_source == [name for name in committed if name not in package.ON_MAIN_ONLY]


def _with_assumptions(folder: Path) -> Path:
    (folder / "docs").mkdir()
    (folder / "docs" / "ASSUMPTIONS.md").write_text("# Assumptions\n\n1. One.\n", encoding="utf-8")
    (folder / "docs" / "RULES.md").write_text("# Rules\n", encoding="utf-8")
    (folder / "Assumptions.pdf").write_bytes(b"%PDF-1.4 stand-in")
    return folder

