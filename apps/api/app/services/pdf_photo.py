"""The photo inside a one-page PDF (IReV forms from 2023 are PDFs wrapping one
photo of the EC8A), for reading only. Our stored copy stays the PDF, unchanged.

A page holding one JPEG image (DCTDecode): its bytes exactly as INEC stored
them, not re-encoded. Anything else (another image format, several images,
drawn content): the page rendered at READ_DPI as a JPEG, so the reader still
gets a picture of the whole form.
"""

import io

JPEG_MAGIC = b"\xff\xd8\xff"
PDF_MAGIC = b"%PDF-"
READ_DPI = 200


class PdfPhotoError(ValueError):
    pass


def is_pdf(data: bytes) -> bool:
    return data.startswith(PDF_MAGIC)


def photo_from_pdf(data: bytes) -> bytes:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise PdfPhotoError(f"Not a readable PDF: {exc}") from exc
    try:
        if len(pdf) != 1:
            raise PdfPhotoError(f"The PDF has {len(pdf)} pages; an EC8A form has one.")
        page = pdf[0]
        images = list(page.get_objects(filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,)))
        if len(images) == 1 and images[0].get_filters() == ["DCTDecode"]:
            raw = bytes(images[0].get_data(decode_simple=False))
            if raw.startswith(JPEG_MAGIC):
                return raw
        image = page.render(scale=READ_DPI / 72).to_pil().convert("RGB")
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=92)
        return out.getvalue()
    finally:
        pdf.close()


def photo_for_reading(data: bytes) -> bytes:
    """What the OCR model reads: the photo itself (a PDF is unwrapped)."""
    return photo_from_pdf(data) if is_pdf(data) else data
