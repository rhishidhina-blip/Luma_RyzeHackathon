"""Extract local PDF text for the existing lesson import pipeline."""
from io import BytesIO

MAX_PDF_BYTES = 5 * 1024 * 1024


def extract_pdf(data: bytes, max_chars: int) -> str:
    if not data or len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Choose a PDF file up to 5 MB.")
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError:
        raise ValueError("Install PDF support with python3 -m pip install -r requirements-pdf.txt.") from None
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Export an unencrypted copy of the PDF before importing.")
        if len(reader.pages) > 100:
            raise ValueError("Select a PDF excerpt of up to 100 pages.")
        pages = []
        for page in reader.pages:
            text = (page.extract_text() or "").strip()
            if not text:
                raise ValueError("A PDF page has no extractable text. Run OCR or select text-based pages.")
            pages.append(text)
            if sum(map(len, pages)) + 2 * (len(pages) - 1) > max_chars:
                raise ValueError(f"Select a shorter PDF excerpt, up to {max_chars:,} extracted characters.")
        text = "\n\n".join(pages)
        if not text:
            raise ValueError("The PDF contains no extractable text. Run OCR first.")
        return text
    except (PyPdfError, OSError, KeyError, TypeError) as error:
        raise ValueError("Could not read this PDF. Export a text-based PDF and try again.") from error
