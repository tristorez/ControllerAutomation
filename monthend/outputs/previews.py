"""Page pictures for the web app: the source document shown beside the number it supports."""

from __future__ import annotations

import io
from pathlib import Path

from ..readers import office, ocr

IMAGE_TYPES = ocr.IMAGE_SUFFIXES | {".gif"}
TIFF = {".tif", ".tiff"}     # a scanner's TIFF may hold several pages


OFFICE = office.SUFFIXES     # shown as their words set on pages, or the scan pasted into them


def can_preview(path: Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_TYPES | OFFICE | {".pdf"}


def page_count(source: Path) -> int:
    """Pages in a PDF, a multi-page TIFF or a Word or Excel file (any other picture is one page). 0 if it cannot be opened."""
    suffix = source.suffix.lower()
    if suffix != ".pdf":
        try:
            if suffix in OFFICE:
                return len(ocr.page_images(source))
            if suffix in TIFF:
                from PIL import Image

                with Image.open(str(source)) as image:
                    return getattr(image, "n_frames", 1)
        except Exception:
            return 0
        return 1 if suffix in IMAGE_TYPES else 0
    import pypdfium2 as pdfium

    try:
        with ocr._PDF_LOCK:
            document = pdfium.PdfDocument(str(source))
            try:
                return len(document)
            finally:
                document.close()
    except Exception:
        return 0


def page_image(source: Path, page: int = 1, width: int = 1400):
    """One page of a PDF, or a picture, as an image no wider than ``width``. None if it cannot be shown."""
    try:
        if source.suffix.lower() != ".pdf":
            # Every page of a TIFF, or of a Word or Excel file; one for any other picture.
            pictures = ocr.page_images(source) if source.suffix.lower() in OFFICE else ocr.open_images(source)
            image = pictures[min(max(page, 1), len(pictures)) - 1]
        else:
            import pypdfium2 as pdfium

            with ocr._PDF_LOCK:
                document = pdfium.PdfDocument(str(source))
                try:
                    index = min(max(page, 1), len(document)) - 1
                    image = document[index].render(scale=2.0).to_pil().convert("RGB")
                finally:
                    document.close()
        if image.width > width:
            image = image.resize((width, round(image.height * width / image.width)))
        return image
    except Exception:
        return None


def png_bytes(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
