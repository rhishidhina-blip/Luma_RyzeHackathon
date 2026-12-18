from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ryze.fixtures import FixturePorts, GARDEN
from ryze.generation import PackStore
from ryze.pdf_import import MAX_PDF_BYTES, extract_pdf


def text_pdf(text):
    stream = f"BT /F1 12 Tf 50 750 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    data = b"%PDF-1.4\n"
    offsets = [0]
    for number, value in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n".encode() + value + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    for offset in offsets[1:]:
        data += f"{offset:010d} 00000 n \n".encode()
    return data + f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


class PdfImportTests(unittest.TestCase):
    def test_rejects_non_pdf_and_oversized_input(self):
        for data in (b"plain text", b"%PDF-" + b"x" * MAX_PDF_BYTES):
            with self.assertRaisesRegex(ValueError, "5 MB"):
                extract_pdf(data, 12000)

    @unittest.skipUnless(find_spec("pypdf"), "Install requirements-pdf.txt for extraction tests")
    def test_pdf_import_reaches_existing_preview_and_keeps_source(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "lesson.pdf"
            path.write_bytes(text_pdf(GARDEN))
            store = PackStore(Path(directory) / "data")
            result = store.import_file(path, FixturePorts())
            self.assertEqual(result.status, "preview", result.error)
            self.assertEqual(result.pack.sources[0].text, GARDEN)
            self.assertIsNone(store.published())

    @unittest.skipUnless(find_spec("pypdf"), "Install requirements-pdf.txt for extraction tests")
    def test_extraction_errors(self):
        with self.assertRaisesRegex(ValueError, "shorter"):
            extract_pdf(text_pdf(GARDEN), 10)
        with self.assertRaisesRegex(ValueError, "OCR"):
            extract_pdf(text_pdf(""), 12000)
        with self.assertRaisesRegex(ValueError, "Could not read"):
            extract_pdf(b"%PDF-invalid", 12000)
