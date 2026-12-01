"""Invoices written as Word and Excel files, for the tests.

The Word files are written the way Word writes them: a zip of XML parts, with layout tables
for the letterhead, a table of lines with set column widths, totals on right tab stops, the
vendor's tax number in the page footer, and, when asked, a letterhead in the page header, a
text box, a tracked deletion, hidden text and a page-number field. The Excel files are
written with openpyxl, with the number formats, merged cells and column widths an invoice
template uses.
"""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

NAMESPACES = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml" mc:Ignorable="wps"'
)


@dataclass
class Sample:
    vendor: str = "Clearwater Diagnostics Lab"
    address: list[str] = field(default_factory=lambda: ["220 Harbour Rd", "Toronto, ON M5J 2N8"])
    number: str = "CDL-06138"
    date: dt.date = dt.date(2026, 9, 23)
    due: dt.date = dt.date(2026, 10, 23)
    bill_to: list[str] = field(default_factory=lambda: ["Lakeshore Veterinary Clinic", "1180 Lakeshore Blvd W",
                                                        "Toronto, ON M6K 3C1"])
    lines: list[tuple[str, object, str, str]] = field(default_factory=lambda: [
        ("Fecal flotation", 12, "26.75", "321.00"), ("Chemistry panel 17", 10, "54.00", "540.00"),
        ("Heartworm antigen", 14, "38.00", "532.00"), ("Urinalysis, complete", 7, "31.25", "218.75")])
    subtotal: str = "1611.75"
    tax_label: str = "HST 13%"
    tax: str = "209.53"
    total: str = "1821.28"
    taxes: list[tuple[str, str]] | None = None     # several tax lines, in place of tax_label and tax
    tax_number: str = "78270 8138 RT0001"
    sign: str = "$"                 # printed before each amount in Word; in Excel, the cells' currency format
    code: str = ""                  # printed in the totals' labels: "Total due (USD)"
    european: bool = False          # amounts as 1.234,56

    @property
    def tax_lines(self) -> list[tuple[str, str]]:
        return self.taxes if self.taxes is not None else [(self.tax_label, self.tax)]

    def money(self, amount: str) -> str:
        if amount in ("", None):
            return ""
        value = Decimal(amount)
        text = f"{value:,.2f}"
        if self.european:
            text = text.replace(",", " ").replace(".", ",").replace(" ", ".")
        return text


# --------------------------------------------------------------------------- Word


def _run(text: str, bold: bool = False, hidden: bool = False) -> str:
    properties = ("<w:b/>" if bold else "") + ("<w:vanish/>" if hidden else "")
    pieces = []
    for number, line in enumerate(text.split("\n")):
        if number:
            pieces.append("<w:br/>")
        for index, stretch in enumerate(line.split("\t")):
            if index:
                pieces.append("<w:tab/>")
            if stretch:
                pieces.append(f'<w:t xml:space="preserve">{escape(stretch)}</w:t>')
    return f"<w:r>{f'<w:rPr>{properties}</w:rPr>' if properties else ''}{''.join(pieces)}</w:r>"


def paragraph(text: str = "", align: str | None = None, bold: bool = False, stops: list[tuple[int, str]] | None = None,
              extra: str = "") -> str:
    properties = ""
    if stops:
        properties += "<w:tabs>" + "".join(f'<w:tab w:val="{kind}" w:pos="{pos}"/>' for pos, kind in stops) + "</w:tabs>"
    if align:
        properties += f'<w:jc w:val="{align}"/>'
    return f"<w:p>{f'<w:pPr>{properties}</w:pPr>' if properties else ''}{_run(text, bold) if text else ''}{extra}</w:p>"


def table(rows: list[list[str]], widths: list[int], aligns: list[str] | None = None, bold_first: bool = False) -> str:
    aligns = aligns or ["left"] * len(widths)
    grid = "".join(f'<w:gridCol w:w="{width}"/>' for width in widths)
    body = []
    for index, row in enumerate(rows):
        cells = []
        for text, width, align in zip(row, widths, aligns):
            paragraphs = "".join(paragraph(line, align if align != "left" else None, bold=bold_first and index == 0)
                                 for line in (text.split("\n") if text else [""]))
            cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>{paragraphs}</w:tc>')
        body.append(f"<w:tr>{''.join(cells)}</w:tr>")
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>'
            f"{''.join(body)}</w:tbl>")


def text_box(lines: list[str]) -> str:
    """A text box as Word 2010 and later writes one: the shape, and an older VML copy of the same words as fallback."""
    inner = "".join(paragraph(line) for line in lines)
    return ("<w:r><mc:AlternateContent><mc:Choice Requires=\"wps\"><w:drawing><wp:anchor><wp:positionH relativeFrom=\"page\">"
            "<wp:posOffset>4572000</wp:posOffset></wp:positionH><a:graphic><a:graphicData><wps:wsp><wps:txbx>"
            f"<w:txbxContent>{inner}</w:txbxContent></wps:txbx></wps:wsp></a:graphicData></a:graphic></wp:anchor>"
            "</w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape><v:textbox>"
            f"<w:txbxContent>{inner}</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>")


def picture_run(relation: str) -> str:
    return (f'<w:r><w:drawing><wp:inline><a:graphic><a:graphicData><pic:pic><pic:blipFill><a:blip r:embed="{relation}"/>'
            "</pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>")


def word_document(path: Path, body: str, header: str = "", footer: str = "", media: dict[str, bytes] | None = None,
                  first_page_header: str = "") -> Path:
    """Write a .docx: the body's blocks, and a header and footer if given."""
    media = media or {}
    relations = ['<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                 'styles" Target="styles.xml"/>']
    section = ""
    parts = {}
    if header:
        relations.append('<Relationship Id="rIdH1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                         'header" Target="header1.xml"/>')
        section += '<w:headerReference w:type="default" r:id="rIdH1"/>'
        parts["word/header1.xml"] = f"<w:hdr {NAMESPACES}>{header}</w:hdr>"
    if first_page_header:
        relations.append('<Relationship Id="rIdH2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                         'header" Target="header2.xml"/>')
        section += '<w:headerReference w:type="first" r:id="rIdH2"/>'
        parts["word/header2.xml"] = f"<w:hdr {NAMESPACES}>{first_page_header}</w:hdr>"
    if footer:
        relations.append('<Relationship Id="rIdF1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                         'footer" Target="footer1.xml"/>')
        section += '<w:footerReference w:type="default" r:id="rIdF1"/>'
        parts["word/footer1.xml"] = f"<w:ftr {NAMESPACES}>{footer}</w:ftr>"
    if first_page_header:
        section += "<w:titlePg/>"
    for name in media:
        relations.append(f'<Relationship Id="rId{name}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                         f'relationships/image" Target="media/{name}"/>')
        parts[f"word/media/{name}"] = media[name]
    section = (f'<w:sectPr>{section}<w:pgSz w:w="12240" w:h="15840"/>'
               '<w:pgMar w:top="1440" w:right="1080" w:bottom="1440" w:left="1080"/></w:sectPr>')
    parts["word/document.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NAMESPACES}><w:body>{body}{section}</w:body></w:document>'
    parts["word/styles.xml"] = f"<w:styles {NAMESPACES}/>"
    parts["word/_rels/document.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
                                             'openxmlformats.org/package/2006/relationships">' + "".join(relations)
                                             + "</Relationships>")
    parts["_rels/.rels"] = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                            'package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                            'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    parts["[Content_Types].xml"] = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
                                    'package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/>'
                                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                                    'relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/'
                                    'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in parts.items():
            bundle.writestr(name, data)
    return path


def word_invoice(path: Path, sample: Sample | None = None, letterhead_in_header: bool = False, with_text_box: bool = False,
                 tracked_change: bool = False, hidden_note: bool = False, totals_on_tabs: bool = True) -> Path:
    """An invoice as a Word template lays one out."""
    s = sample or Sample()
    sign = s.sign
    code = f" ({s.code})" if s.code else ""
    letterhead = [s.vendor] + s.address
    right = ["INVOICE", f"Invoice #: {s.number}", f"Invoice date: {s.date:%B %d, %Y}", f"Due date: {s.due:%B %d, %Y}"]
    blocks = []
    if letterhead_in_header:
        header = paragraph(s.vendor, bold=True) + "".join(paragraph(line) for line in s.address)
        blocks.append(table([["", "\n".join(right)]], [5040, 5040], ["left", "right"]))
    else:
        header = ""
        blocks.append(table([["\n".join(letterhead), "\n".join(right)]], [5040, 5040], ["left", "right"]))
    blocks.append(paragraph())
    blocks.append(paragraph("Bill to:", bold=True))
    blocks += [paragraph(line) for line in s.bill_to]
    if with_text_box:
        blocks.append(f"<w:p>{text_box(['PAID BY CHEQUE', 'Ref 4471'])}</w:p>")
    blocks.append(paragraph())
    rows = [["Description", "Qty", "Unit price", f"Amount{code}"]]
    rows += [[description, str(quantity or ""), f"{sign}{s.money(unit)}" if unit else "", f"{sign}{s.money(amount)}"]
             for description, quantity, unit, amount in s.lines]
    blocks.append(table(rows, [5040, 1200, 1800, 2040], ["left", "right", "right", "right"], bold_first=True))
    if tracked_change:
        blocks.append('<w:p><w:del w:id="1" w:author="Dana"><w:r><w:delText>Freight 45.00</w:delText></w:r></w:del></w:p>')
    if hidden_note:
        blocks.append(f"<w:p>{_run('Internal: margin 38% 999.99', hidden=True)}</w:p>")
    blocks.append(paragraph())
    totals = [("Subtotal", s.subtotal), *s.tax_lines, (f"Total due{code}", s.total)]
    if totals_on_tabs:
        for label, amount in totals:
            blocks.append(paragraph(f"\t{label}\t{sign}{s.money(amount)}", stops=[(6480, "left"), (10080, "right")],
                                    bold=label.startswith("Total")))
    else:
        blocks.append(table([[label, f"{sign}{s.money(amount)}"] for label, amount in totals], [8040, 2040],
                            ["right", "right"]))
    footer = paragraph(f"GST/HST No. {s.tax_number}   Thank you for your business.", align="center")
    footer += ('<w:p><w:r><w:t xml:space="preserve">Page </w:t></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
               '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/>'
               '</w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    return word_document(path, "".join(blocks), header=header, footer=footer)


def png(width: int, height: int, text: str = "") -> bytes:
    """A picture of the given size, with some text drawn on it."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (width, height), "white")
    if text:
        pen = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=28)
        for number, line in enumerate(text.split("\n")):
            pen.text((60, 60 + 44 * number), line, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


# --------------------------------------------------------------------------- Excel


def excel_invoice(path: Path, sample: Sample | None = None, number_format: str = '"$"#,##0.00',
                  formulas: bool = False, extra_hidden_sheet: bool = False) -> Path:
    """An invoice as an Excel template lays one out: amounts as numbers in currency-formatted cells."""
    import openpyxl
    from openpyxl.styles import Alignment, Font

    s = sample or Sample()
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Invoice"
    for letter, width in zip("ABCDE", (34, 8, 14, 16, 4)):
        sheet.column_dimensions[letter].width = width
    sheet["A1"] = s.vendor
    sheet["A1"].font = Font(bold=True, size=16)
    for number, line in enumerate(s.address, 2):
        sheet.cell(row=number, column=1, value=line)
    sheet["D1"] = "INVOICE"
    sheet["D1"].alignment = Alignment(horizontal="right")
    sheet["C3"], sheet["D3"] = "Invoice #", s.number
    sheet["C4"], sheet["D4"] = "Invoice date", s.date
    sheet["C5"], sheet["D5"] = "Due date", s.due
    for cell in ("D3", "D4", "D5"):
        sheet[cell].alignment = Alignment(horizontal="right")
    sheet["D4"].number_format = sheet["D5"].number_format = "mmmm d, yyyy"
    sheet["A7"] = "Bill to"
    for number, line in enumerate(s.bill_to, 8):
        sheet.cell(row=number, column=1, value=line)
    top = 8 + len(s.bill_to) + 1
    for column, heading in enumerate(["Description", "Qty", "Unit price", "Amount" + (f" ({s.code})" if s.code else "")], 1):
        sheet.cell(row=top, column=column, value=heading).font = Font(bold=True)
    for number, (description, quantity, unit, amount) in enumerate(s.lines, top + 1):
        sheet.cell(row=number, column=1, value=description)
        if quantity not in ("", None):
            sheet.cell(row=number, column=2, value=float(quantity) if "." in str(quantity) else int(quantity))
        if unit:
            sheet.cell(row=number, column=3, value=float(unit)).number_format = number_format
        cell = sheet.cell(row=number, column=4, value=f"=B{number}*C{number}" if formulas else float(amount))
        cell.number_format = number_format
    end = top + len(s.lines)
    taxes = [(label, amount, f"=ROUND(D{end + 2}*0.13,2)") for label, amount in s.tax_lines]
    totals = [("Subtotal", s.subtotal, f"=SUM(D{top + 1}:D{end})"), *taxes,
              ("Total due" + (f" ({s.code})" if s.code else ""), s.total, f"=SUM(D{end + 2}:D{end + 2 + len(taxes)})")]
    for number, (label, amount, formula) in enumerate(totals, end + 2):
        sheet.cell(row=number, column=3, value=label).alignment = Alignment(horizontal="right")
        cell = sheet.cell(row=number, column=4, value=formula if formulas else float(amount))
        cell.number_format = number_format
    sheet.merge_cells(start_row=end + 6, start_column=1, end_row=end + 6, end_column=4)
    sheet.cell(row=end + 6, column=1, value=f"GST/HST No. {s.tax_number}. Thank you for your business.").alignment = \
        Alignment(horizontal="center")
    if extra_hidden_sheet:
        prices = workbook.create_sheet("Prices")
        prices["A1"], prices["B1"] = "Price list total", 99999.99
        prices.sheet_state = "hidden"
    workbook.save(path)
    return path
