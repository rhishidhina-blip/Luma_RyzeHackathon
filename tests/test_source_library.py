from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import json
import unittest
from unittest.mock import patch

from ryze.app import Laptop
from ryze.fixtures import FixturePorts, FRACTIONS, GARDEN
from ryze.source_library import SourceLibrary, text_chunks, generation_source_text


class SourceLibraryTests(unittest.TestCase):
    def wait(self, library, job):
        for _ in range(500):
            state = library.status(job['id'])
            if state['status'] != 'running':
                return state
            Event().wait(.01)
        self.fail('source job did not finish')

    def test_page_furniture_masked_document_wide_without_changing_offsets(self):
        blocks = [{'reference': f'Page {page}', 'text':
                   f'FOR EXCELLENCE\nTopic {page}\nPlants use sunlight to make food.\nEnd of page {page}'}
                  for page in range(1, 5)]
        text = '\n\n'.join(block['text'] for block in blocks)
        record = {'name': 'science.pdf', 'text': text, 'blocks': blocks, 'edited': False}
        clean = generation_source_text(record)
        self.assertNotIn('FOR EXCELLENCE', clean)
        self.assertEqual(len(clean), len(text))
        self.assertEqual(clean.index('Plants'), text.index('Plants'))
        self.assertEqual(record['text'], text)
        self.assertEqual(generation_source_text(dict(record, edited=True)), text)
        self.assertEqual(generation_source_text(dict(record, name='notes.txt')), text)
        record['blocks'] = blocks[:2]
        record['text'] = '\n\n'.join(block['text'] for block in blocks[:2])
        self.assertEqual(generation_source_text(record), record['text'])

    def test_chunks_keep_original_offsets_and_math(self):
        text = ('# Fractions\n\nA half is 1/2. Two halves make one.\n\n' * 300)
        chunks = text_chunks(text)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(''.join(c['text'] for c in chunks), text)
        self.assertTrue(all(c['text'] == text[c['start']:c['end']] for c in chunks))
        with self.assertRaises(ValueError):
            text_chunks('\x00bad')

    def test_multiple_sources_edit_dedup_persist_and_generate(self):
        with TemporaryDirectory() as folder:
            laptop = Laptop(Path(folder), FixturePorts(), None)
            library = laptop.sources
            try:
                records = []
                for name, text in [('fractions.txt', FRACTIONS), ('plants.md', GARDEN)]:
                    state = self.wait(library, library.extract(name, text.encode(), 'en'))
                    self.assertEqual(state['status'], 'complete', state)
                    records.append(state['result'])
                duplicate = self.wait(library, library.extract('copy.txt', FRACTIONS.encode(), 'en'))
                self.assertEqual(duplicate['result']['id'], records[0]['id'])
                library.edit(records[0]['id'], FRACTIONS + '\n\nAdditional source note.', 'en')
                self.assertTrue(SourceLibrary(Path(folder)).get(records[0]['id'])['edited'])
                library.edit(records[0]['id'], FRACTIONS, 'en')
                job = self.wait(library, library.curriculum([r['id'] for r in records], laptop))
                self.assertEqual(job['status'], 'complete', job)
                self.assertEqual([r['sequence'] for r in job['result']], [1, 2])
                self.assertEqual([r['status'] for r in job['result']], ['preview', 'preview'])
                first = job['result'][0]
                mapping = json.loads((Path(folder) / 'reviews' / first['review_id'] / 'source-map.json').read_text())
                self.assertFalse(mapping['edited'])
                self.assertEqual(mapping['source_id'], records[0]['id'])
                repeat = self.wait(library, library.curriculum([r['id'] for r in records], laptop))
                self.assertEqual(repeat['result'], job['result'])
                with patch('ryze.source_library.VALIDATOR_POLICY', 'changed-policy'):
                    refreshed = self.wait(library, library.curriculum([r['id'] for r in records], laptop))
                self.assertNotEqual(refreshed['result'][0]['review_id'], first['review_id'])
                library.delete(records[1]['id'])
                self.assertEqual(len(library.list()), 1)
            finally:
                laptop.close()

    def test_failures_and_single_job_limit(self):
        with TemporaryDirectory() as folder:
            library = SourceLibrary(Path(folder))
            gate = Event()
            job = library.job(lambda state: gate.wait(2))
            try:
                with self.assertRaisesRegex(ValueError, 'operation'):
                    library.job(lambda state: None)
            finally:
                gate.set()
            self.assertEqual(self.wait(library, job)['status'], 'complete')
            bad = self.wait(library, library.extract('../bad.txt', b'bad data', 'en'))
            self.assertEqual(bad['status'], 'failed')
            with self.assertRaises(ValueError):
                library.get('../outside')

    def test_source_http_upload_preview_edit_generate_and_review(self):
        from email.message import Message
        from io import BytesIO
        from unittest.mock import patch
        from ryze.app import serve
        with TemporaryDirectory() as folder:
            laptop = Laptop(Path(folder), FixturePorts(), None)
            try:
                with patch('ryze.app.ThreadingHTTPServer') as factory:
                    server = factory.return_value.__enter__.return_value
                    server.server_port = 8765
                    serve(laptop, 8765)
                handler = factory.call_args.args[1]
                def request(path, data=None, raw=None):
                    h = object.__new__(handler)
                    h.path, h.server, h.headers = path, server, Message()
                    h.headers['Host'] = '127.0.0.1:8765'
                    h.headers['Content-Type'] = 'application/json'
                    h.headers['X-Luma-Filename'] = 'fractions.md'
                    h.headers['X-Luma-Language'] = 'en'
                    h.wfile = BytesIO()
                    statuses = []
                    h.send_response = statuses.append
                    h.send_header = lambda *args: None
                    h.end_headers = lambda: None
                    if data is not None or raw is not None:
                        payload = raw if raw is not None else json.dumps(data).encode()
                        h.headers['Content-Length'] = str(len(payload))
                        h.rfile = BytesIO(payload)
                        h.do_POST()
                    else:
                        h.do_GET()
                    body = h.wfile.getvalue()
                    return statuses[0], body
                page = request('/facilitator')[1]
                self.assertIn(b'Source library', page)
                self.assertIn(b'/static/sources.js', page)
                code, payload = request('/sources/upload', raw=FRACTIONS.encode())
                self.assertEqual(code, 202)
                job = self.wait(laptop.sources, json.loads(payload))
                record = job['result']
                self.assertEqual(len(json.loads(request('/sources')[1])), 1)
                self.assertEqual(request('/sources/edit', {'id':record['id'],'text':FRACTIONS,'locale':'en'})[0], 200)
                _, payload = request('/sources/generate', {'ids':[record['id']]})
                result = self.wait(laptop.sources, json.loads(payload))['result'][0]
                review = request('/sources/review/' + result['review_id'])
                self.assertEqual(review[0], 200)
                self.assertIn(b'Approve validated preview', review[1])
                self.assertIn(b'source_id', review[1])
                self.assertEqual(request('/sources/delete', {'id':record['id']})[0], 200)
                code, payload = request('/sources/upload', raw=b'bad')
                self.assertEqual(code, 202)
                self.wait(laptop.sources, json.loads(payload))
                # Invalid extraction is surfaced by its job, without terminating the server.
                self.assertEqual(request('/sources/unknown', {})[0], 400)
            finally:
                laptop.close()

    def test_translation_cache_tracks_original_revision_and_blank_ocr_can_be_edited(self):
        with TemporaryDirectory() as folder:
            ports = FixturePorts()
            ports.translate = lambda text, source, target: GARDEN
            laptop = Laptop(Path(folder), ports, None)
            library = laptop.sources
            try:
                record = library.save({'name': 'scan.png', 'digest': 'test-digest', 'locale': 'es',
                    'text': '', 'blocks': [], 'warnings': ['OCR found no readable text.']})
                self.assertEqual(library.get(record['id'])['text'], '')
                library.edit(record['id'], 'Las hojas de menta tienen aroma.', 'es')
                first = self.wait(library, library.curriculum([record['id']], laptop))['result'][0]
                library.edit(record['id'], 'La menta tiene hojas con aroma.', 'es')
                second = self.wait(library, library.curriculum([record['id']], laptop))['result'][0]
                self.assertNotEqual(first['review_id'], second['review_id'])
                mapping = json.loads((Path(folder) / 'reviews' / second['review_id'] / 'source-map.json').read_text())
                self.assertEqual(mapping['original'], 'La menta tiene hojas con aroma.')
                self.assertEqual(mapping['blocks'][0]['reference'], 'Edited text')
            finally:
                laptop.close()

    def test_warned_file_import_requires_review(self):
        from unittest.mock import patch
        from ryze.generation import PackStore
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'scan.png'
            source.write_bytes(b'fake image; parser replaced by test')
            extraction = {'name': 'scan.png', 'digest': 'test-digest', 'locale': 'en',
                'text': FRACTIONS, 'blocks': [], 'warnings': ['Review OCR mathematics.']}
            store = PackStore(Path(folder))
            with patch('ryze.ingestion.IngestionStore.extract', return_value=extraction):
                report = store.import_file(source, FixturePorts(), approve=True)
            self.assertEqual(report.status, 'preview')
            self.assertIsNone(store.published())
            mapping = json.loads((Path(folder) / 'reviews' / report.review_id / 'source-map.json').read_text())
            self.assertEqual(mapping['warnings'], extraction['warnings'])
