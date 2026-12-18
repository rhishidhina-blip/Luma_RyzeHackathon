"""Regression checks for offline document extraction and chunk provenance."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ryze.ingestion import CHUNK_CHARS, IngestionStore, chunk_blocks

OCR_PYTHON = Path(os.environ.get("RYZE_OCR_PYTHON", "~/ryze-tools/ocr-env/bin/python")).expanduser()
OCR_MODELS = Path(os.environ.get("RYZE_OCR_MODELS", "~/ryze-models/ocr")).expanduser()
OCR_FONT = Path("/usr/share/fonts/truetype/freefont/FreeSerif.ttf")


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = IngestionStore(self.root)

    def test_native_utf8_markdown_keeps_structure_symbols_and_refs(self):
        text = "# Fractions\n\n1/2 + 1/2 = 1\n\nதமிழ் العربية Українська español"
        result = self.store.extract("lesson.md", text.encode(), "ta")
        self.assertEqual(result["text"], text)
        self.assertEqual(result["chunks"][0]["references"], ["Section 1", "Section 2", "Section 3"])
        self.assertEqual(result["warnings"], [])

    def test_large_block_is_split_with_ref_and_no_lost_content(self):
        text = ("Words and fractions 1/2 + 1/2 = 1 " * 1000).strip()
        chunks = chunk_blocks([{"reference": "Page 1", "text": text}])
        self.assertGreater(len(chunks), 1)
        self.assertEqual(" ".join(chunk["text"] for chunk in chunks), text)
        self.assertTrue(all(len(chunk["text"]) <= CHUNK_CHARS
                            and chunk["references"] == ["Page 1"] for chunk in chunks))

    def test_duplicate_bytes_reuse_ocr_but_language_change_does_not(self):
        with patch.object(self.store, "_extract_binary", return_value=[
            {"method": "ocr", "reference": "Image, line 1", "text": "1/2",
             "warning": "Check the original."}
        ]) as binary:
            first = self.store.extract("a.png", b"image", "en")
            second = self.store.extract("b.png", b"image", "en")
            self.store.extract("b.png", b"image", "es")
        self.assertEqual(first["digest"], second["digest"])
        self.assertEqual(second["name"], "b.png")
        self.assertEqual(binary.call_count, 2)
        self.assertEqual(len(first["warnings"]), 2)

    def test_rejects_bad_names_formats_or_text(self):
        for name, data, locale in (
            ("../source.md", b"text", "en"), ("a.exe", b"text", "en"),
            ("a.txt", b"", "en"), ("a.txt", b"bad\x00", "en"),
            ("a.txt", b"bad\xff", "en"), ("a.txt", b"text", "bad")
        ):
            with self.subTest(name=name, data=data, locale=locale):
                with self.assertRaises(ValueError):
                    self.store.extract(name, data, locale)

    @unittest.skipUnless(OCR_PYTHON.is_file() and OCR_FONT.is_file()
                         and (OCR_MODELS / "en_PP-OCRv5_mobile_rec" / "inference.json").is_file()
                         and (OCR_MODELS / "PP-OCRv5_mobile_det" / "inference.json").is_file(),
                         "Local OCR inference resources unavailable")
    def test_real_native_and_scanned_pdf_and_docx(self):
        subprocess.run([str(OCR_PYTHON), "-c", """
from io import BytesIO
from pathlib import Path
import sys

from docx import Document
from PIL import Image, ImageDraw, ImageFont
import pymupdf

root = Path(sys.argv[1])
docx = Document()
docx.add_heading('Fractions', 1)
docx.add_paragraph('1/2 + 1/2 = 1')
table = docx.add_table(rows=1, cols=2)
table.cell(0, 0).text = 'Numerator'
table.cell(0, 1).text = 'Denominator'
docx.save(root / 'test.docx')
font = ImageFont.truetype('/usr/share/fonts/truetype/freefont/FreeSerif.ttf', 46)
image = Image.new('RGB', (900, 180), 'white')
ImageDraw.Draw(image).text((35,45), 'Fraction: 1/2 + 1/2 = 1', fill='black', font=font)
image.save(root / 'test.png')
image.save(root / 'test.jpg')
pdf = pymupdf.open()
page = pdf.new_page()
page.insert_text((40,50), 'From the embedded text layer.')
pdf.save(root / 'native.pdf')
page = pdf.new_page()
page.insert_image(pymupdf.Rect(40,40,540,140), filename=str(root / 'test.png'))
page.insert_text((40,220), 'From the mixed page text layer.')
page = pdf.new_page()
page.insert_image(pymupdf.Rect(40,40,540,140), filename=str(root / 'test.png'))
pdf.save(root / 'mixed.pdf')
""", str(self.root)], check=True, timeout=20)
        def extract(name):
            return self.store.extract(name, (self.root / name).read_bytes())
        self.assertIn("# Fractions\n\n1/2 + 1/2 = 1\n\nNumerator | Denominator",
                      extract("test.docx")["text"])
        self.assertEqual(extract("native.pdf")["warnings"], [])
        self.assertIn("1/2 + 1/2 = 1", extract("test.jpg")["text"])
        mixed = extract("mixed.pdf")
        self.assertIn("From the mixed page text layer.", mixed["text"])
        self.assertIn("1/2 + 1/2 = 1", mixed["text"])
        self.assertTrue(any(part["reference"].startswith("Page 2, image") for part in mixed["blocks"]))
        self.assertTrue(any(part["reference"].startswith("Page 3, line") for part in mixed["blocks"]))
        with self.assertRaisesRegex(ValueError, "not a PDF"):
            self.store.extract("bad.pdf", b"invalid pdf")
