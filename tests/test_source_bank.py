from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ryze.source_bank import SourceBank


class SourceBankTests(TestCase):
    def test_persists_ranked_source_with_exact_offsets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bank = SourceBank(root / "bank")
            path = root / "source.txt"
            text = "El denominador indica cuántas partes iguales forman un entero.\n"
            path.write_text(text, encoding="utf-8")
            expected = bank.ingest_file(path, title="Fracciones", topic="Denominador",
                                        locale="es", authority="Local teaching notes")
            bank.ingest_text("Plants need light and carbon dioxide.", title="Plants",
                             topic="Photosynthesis", locale="en", authority="Local teaching notes")
            reopened = SourceBank(root / "bank")
            hit, = reopened.search("¿Cuantas partes indica el denominador?", limit=1)
            self.assertEqual(hit.source, expected.source)
            self.assertEqual(hit.span.source_id, expected.source.id)
            self.assertEqual(hit.span.quote, text[hit.span.start:hit.span.end])
            self.assertEqual(hit.source.provenance, "bank")
            self.assertEqual(reopened.search("galaxies and black holes"), ())

    def test_rejects_content_that_no_longer_matches_its_revision(self):
        with TemporaryDirectory() as directory:
            bank = SourceBank(Path(directory))
            doc = bank.ingest_text("A local reference.", title="Reference", topic="Writing",
                                   locale="en", authority="Local teaching notes")
            path = bank.root / (doc.source.digest + ".json")
            path.write_text(path.read_text().replace("reference.", "invented."))
            with self.assertRaisesRegex(ValueError, "invalid"):
                bank.search("reference")
