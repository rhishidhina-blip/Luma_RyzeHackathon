"""Editable source records and bounded, auditable curriculum import jobs."""
from hashlib import sha256
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
from threading import Lock, Thread
from time import monotonic, process_time, time
from uuid import uuid4

from .generation import MAX_SOURCE_CHARS, _atomic_write, _json_bytes
from .eligibility import VALIDATOR_POLICY

LANGUAGES = {'en', 'es', 'ta', 'ar', 'uk'}
MAX_TEXT = 2_000_000


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value):
        raise ValueError('Invalid source or job identifier.')
    return value


def text_chunks(text, limit=6000):
    """Split at paragraph/sentence boundaries without dropping any source text."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or '\x00' in text:
        raise ValueError('Provide nonempty source text of up to 2 million characters.')
    result = []
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            boundary = max(text.rfind('\n\n', start + limit // 2, end),
                           text.rfind('. ', start + limit // 2, end))
            if boundary >= 0:
                end = boundary + 2
        heading = re.search(r'(?m)^#{1,6}\s+\S', text[start + 80:end])
        if heading:
            end = start + 80 + heading.start()
        result.append({'start': start, 'end': end, 'text': text[start:end]})
        start = end
    return result


def generation_source_text(record):
    """Mask repeated page-edge lines before splitting; retain original offsets."""
    text = record['text']
    if record.get('edited') or not record.get('name', '').lower().endswith('.pdf'):
        return text
    pages = {}
    for block in record.get('blocks', ()):
        match = re.match(r'Page (\d+)(?:,|$)', block.get('reference', ''))
        if match and block.get('text'):
            pages.setdefault(match[1], []).append(block['text'])
    candidates = {}
    for page, parts in pages.items():
        lines = [line.strip() for line in '\n'.join(parts).splitlines() if line.strip()]
        for line in lines[:1] + lines[-1:]:
            if len(line) <= 90 and len(line.split()) <= 8:
                candidates.setdefault(' '.join(line.casefold().split()), set()).add(page)
    repeated = {line for line, found in candidates.items()
                if len(found) >= 3 and len(found) >= len(pages) / 2}
    if not repeated:
        return text
    # Only mask occurrences at page edges, never matching prose in the middle.
    chars = list(text)
    offset = 0
    for block in record.get('blocks', ()):
        value = block.get('text', '')
        if not value:
            continue
        if text[offset:offset + len(value)] != value:
            return text  # Legacy/edited references cannot safely locate text.
        match = re.match(r'Page (\d+)(?:,|$)', block.get('reference', ''))
        if match:
            page_parts = pages[match[1]]
            if value == page_parts[0] or value == page_parts[-1]:
                lines = list(re.finditer(r'[^\r\n]+', value))
                nonempty = [line for line in lines if line.group().strip()]
                for line in nonempty[:1] + nonempty[-1:]:
                    if ' '.join(line.group().casefold().split()) in repeated:
                        for index in range(offset + line.start(), offset + line.end()):
                            chars[index] = ' '
        offset += len(value) + 2
    return ''.join(chars)


class SourceLibrary:
    def __init__(self, root):
        self.root = Path(root) / 'sources'
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / 'curriculum-cache').mkdir(exist_ok=True)
        (self.root / 'curricula').mkdir(exist_ok=True)
        from .ingestion import IngestionStore
        self.ingestion = IngestionStore(self.root / 'extraction-cache')
        self.lock = Lock()
        self.job_lock = Lock()
        self.jobs = {}
        self.busy = False

    def list(self):
        return sorted([self.get(path.stem) for path in self.root.glob('*.json')],
                      key=lambda record: (record.get('created_at', 0), record['id']))

    def get(self, id):
        try:
            return json.loads((self.root / f'{_key(id)}.json').read_text())
        except FileNotFoundError:
            raise ValueError('Source no longer exists.') from None

    def save(self, extraction):
        if extraction['text']:
            text_chunks(extraction['text'])
        with self.lock:
            for existing in self.list():
                if existing['digest'] == extraction['digest'] and existing['locale'] == extraction['locale']:
                    return existing
            record = dict(extraction, id=uuid4().hex, original_text=extraction['text'], edited=False, created_at=time())
            self._write(record)
            return record

    def _write(self, record):
        _atomic_write(self.root / f"{_key(record['id'])}.json", _json_bytes(record))

    def edit(self, id, text, locale):
        text_chunks(text)
        if locale not in LANGUAGES:
            raise ValueError('Choose a supported source language.')
        with self.lock:
            record = self.get(id)
            record.update(text=text, locale=locale, edited=text != record['original_text'])
            record['text_digest'] = sha256(text.encode()).hexdigest()
            if record['edited']:
                record['warnings'] = list(dict.fromkeys([*record['warnings'],
                    'Edited text: original extraction references are retained for comparison; offsets refer to this edited revision.']))
            self._write(record)
            return record

    def delete(self, id):
        with self.lock:
            (self.root / f'{_key(id)}.json').unlink(missing_ok=True)

    def job(self, action):
        with self.job_lock:
            if self.busy:
                raise ValueError('Another source operation is running. Wait for it to finish.')
            self.busy = True
            id = uuid4().hex
            self.jobs[id] = {'id': id, 'status': 'running', 'stage': 'Starting', 'done': 0, 'total': 1}
            # Keep bounded status history; durable records live on disk.
            if len(self.jobs) > 30:
                del self.jobs[next(iter(self.jobs))]
        def run():
            wall, cpu = monotonic(), process_time()
            try:
                value = action(self.jobs[id])
                terminal = {'status': 'complete', 'result': value}
            except Exception as error:
                terminal = {'status': 'failed', 'error': str(error)}
            finally:
                with self.job_lock:
                    self.jobs[id].update(**terminal, elapsed_seconds=monotonic() - wall,
                                         host_cpu_seconds=process_time() - cpu)
                    self.busy = False
        Thread(target=run, daemon=True).start()
        return {'id': id, 'status': 'running'}

    def status(self, id):
        try:
            with self.job_lock:
                return dict(self.jobs[_key(id)])
        except KeyError:
            raise ValueError('Source job unavailable; inspect saved sources and previews.') from None

    def extract(self, name, data, locale):
        if locale not in LANGUAGES:
            raise ValueError('Choose a supported source language.')
        def work(state):
            state['stage'] = 'Extracting text; OCR runs only when needed'
            record = self.save(self.ingestion.extract(name, data, locale))
            state['done'] = 1
            return record
        return self.job(work)

    @staticmethod
    def _references(record, chunk):
        if record['edited']:
            return [{'reference': 'Edited text', 'start': chunk['start'], 'end': chunk['end']}]
        references, offset = [], 0
        for block in record['blocks']:
            text = block['text']
            if not text:
                continue
            end = offset + len(text)
            if end > chunk['start'] and offset < chunk['end']:
                references.append({'reference': block['reference'], 'method': block['method'],
                                   'start': offset, 'end': end, 'warning': block.get('warning')})
            offset = end + 2
        return references

    def curricula(self):
        return [json.loads(path.read_text()) for path in sorted((self.root / 'curricula').glob('*.json'),
                    key=lambda path: path.stat().st_mtime, reverse=True)[:10]]

    def curriculum(self, ids, laptop, *, options=None):
        if (not isinstance(ids, list) or not ids or len(ids) > 20
                or any(not isinstance(id, str) for id in ids) or len(set(ids)) != len(ids)):
            raise ValueError('Select 1–20 distinct sources.')
        records = [self.get(id) for id in ids]
        def work(state):
            sequence, seen = [], set()
            for record in records:
                for chunk in text_chunks(generation_source_text(record)):
                    digest = sha256((record['locale'] + ':' + chunk['text']).encode()).hexdigest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                    sequence.append((record, chunk))
            state.update(total=len(sequence), stage='Generating sequenced lesson previews')
            results = []
            for index, (record, chunk) in enumerate(sequence):
                state['stage'] = f"Lesson {index + 1}/{len(sequence)}: {record['name']}"
                text = chunk['text']
                if record['locale'] != 'en':
                    # Translation uses the existing offline adapter; keep original alongside canonical evidence.
                    translated = []
                    for part in text_chunks(text, 1800):
                        with laptop.inference_lock:
                            translated.append(laptop.ports.translate(part['text'], record['locale'], 'en'))
                    text = '\n\n'.join(translated)
                if len(text) > MAX_SOURCE_CHARS:
                    raise ValueError('Translated chunk exceeds the lesson limit; shorten the source excerpt.')
                key = sha256(_json_bytes({'source': record['id'], 'locale': record['locale'],
                    'source_digest': sha256(record['text'].encode()).hexdigest(), 'edited': record['edited'],
                    'canonical': text, 'start': chunk['start'], 'end': chunk['end'], 'policy': 2,
                    'options': asdict(options) if options else None, 'validator': VALIDATOR_POLICY})).hexdigest()
                cache = self.root / 'curriculum-cache' / f'{key}.json'
                cached = json.loads(cache.read_text()) if cache.exists() else None
                manifest = laptop.store.root / 'reviews' / cached['review_id'] / 'manifest.json' if cached else None
                if cached and manifest.exists():
                    report_data = cached
                else:
                    timeout = float(os.environ.get('RYZE_SOURCE_GENERATION_TIMEOUT', '360'))
                    report = laptop.import_text(text, False, generation_timeout=timeout,
                        progress=lambda detail: state.update(stage=f"Lesson {index + 1}/{len(sequence)}: {detail}"),
                        **({"options": options} if options is not None else {}))
                    report_data = {'review_id': report.review_id, 'status': report.status, 'error': report.error,
                                   'topics': [lesson.title.en for lesson in report.pack.lessons] if report.pack else []}
                    # The sidecar maps exact canonical pack offsets back to the original document range.
                    mapping = {'source_id': record['id'], 'name': record['name'], 'locale': record['locale'],
                               'start': chunk['start'], 'end': chunk['end'], 'original': chunk['text'],
                               'canonical': text, 'edited': record['edited'], 'blocks': self._references(record, chunk),
                               'reference_precision': 'Original chunk range; translated quotes require comparison with the original.' if record['locale'] != 'en' else 'Exact offsets in the reviewed source text.',
                               'warnings': record['warnings'], 'sequence': index + 1}
                    _atomic_write(laptop.store.root / 'reviews' / report.review_id / 'source-map.json', _json_bytes(mapping))
                    if report.status == 'preview':
                        _atomic_write(cache, _json_bytes(report_data))
                results.append(dict(report_data, source_id=record['id'], sequence=index + 1,
                                    name=record['name'], start=chunk['start'], end=chunk['end']))
                state.update(done=index + 1, results=results[:])
                _atomic_write(self.root / 'curricula' / f"{state['id']}.json", _json_bytes({
                    'id': state['id'], 'done': index + 1, 'total': len(sequence), 'results': results}))
            if not results:
                raise ValueError('Selected sources contain no usable text.')
            return results
        return self.job(work)
