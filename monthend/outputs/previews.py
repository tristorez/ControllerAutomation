"""Page pictures for the web app: the source document shown beside the number it supports."""

from __future__ import annotations

import io
from pathlib import Path

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic", ".heif"}
TIFF = {".tif", ".tiff"}     # a scanner's TIFF may hold several pages


OFFICE = {".docx", ".docm", ".xlsx", ".xlsm"}   # shown as their words set on pages, or the scan pasted into them


def can_preview(path: Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_TYPES | OFFICE | {".pdf"}


def _office_pages(path: Path) -> list:
    from ..readers.ocr import page_images

    return page_images(path)


def page_count(source: Path | bytes) -> int:
    """Pages in a PDF, a multi-page TIFF or a Word or Excel file (any other picture is one page). 0 if it cannot be opened."""
    if isinstance(source, Path) and source.suffix.lower() in OFFICE:
        try:
            return len(_office_pages(source))
        except Exception:
            return 0
    if isinstance(source, Path) and source.suffix.lower() != ".pdf":
        if source.suffix.lower() in TIFF:
            try:
                from PIL import Image

                with Image.open(str(source)) as image:
                    return getattr(image, "n_frames", 1)
            except Exception:
                return 0
        return 1 if source.suffix.lower() in IMAGE_TYPES else 0
    import pypdfium2 as pdfium

    from ..readers.ocr import _PDF_LOCK

    try:
        with _PDF_LOCK:
            document = pdfium.PdfDocument(str(source) if isinstance(source, Path) else source)
            try:
                return len(document)
            finally:
                document.close()
    except Exception:
        return 0


def page_image(source: Path | bytes, page: int = 1, width: int = 1400):
    """One page of a PDF, or a picture, as an image no wider than ``width``. None if it cannot be shown."""
    try:
        if isinstance(source, Path) and source.suffix.lower() != ".pdf":
            from ..readers.ocr import open_images

            # Every page of a TIFF, or of a Word or Excel file; one for any other picture.
            pictures = _office_pages(source) if source.suffix.lower() in OFFICE else open_images(source)
            image = pictures[min(max(page, 1), len(pictures)) - 1]
        else:
            import pypdfium2 as pdfium

            from ..readers.ocr import _PDF_LOCK

            with _PDF_LOCK:
                document = pdfium.PdfDocument(str(source) if isinstance(source, Path) else source)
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
