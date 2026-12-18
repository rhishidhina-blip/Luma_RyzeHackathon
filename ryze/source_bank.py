"""Offline, content-addressed source documents and deterministic excerpt retrieval."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from unicodedata import normalize

from .contracts import Locale, Source, Span

_STOP_WORDS = frozenset("""
a an and are as at be by can for from how in is it me of on or that the this to was what
when where which who why with you your al con cual como de del donde el en es esta
este la las lo los me o para por que quien se si su un una y
""".split())


def _terms(text: str) -> set[str]:
    # Combining marks are decomposed so Spanish queries can be entered without accents.
    decomposed = normalize("NFKD", text.casefold())
    unaccented = re.sub(r"[\u0300-\u036f]", "", decomposed)
    return set(re.findall(r"[^\W_]+", unaccented)) - _STOP_WORDS


@dataclass(frozen=True)
class BankDocument:
    source: Source
    title: str
    topic: str
    locale: Locale
    authority: str


@dataclass(frozen=True)
class BankHit:
    document: BankDocument
    span: Span
    score: float

    @property
    def source(self) -> Source:
        return self.document.source


class SourceBank:
    """Each document is published atomically under its verified content hash."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def ingest_text(
        self, text: str, *, title: str, topic: str, locale: Locale, authority: str,
    ) -> BankDocument:
        from .generation import MAX_SOURCE_CHARS

        if not text.strip() or len(text) > MAX_SOURCE_CHARS:
            raise ValueError(f"Bank text must contain 1–{MAX_SOURCE_CHARS:,} characters.")
        if locale not in ("en", "es") or any(
            not value.strip() or len(value) > 240 for value in (title, topic, authority)
        ):
            raise ValueError("Specify an English or Spanish locale, title, topic and source authority.")
        source = Source.create("bank", text, "bank")
        source = Source("bank-" + source.digest, text, source.digest, "bank")
        document = BankDocument(source, title.strip(), topic.strip(), locale, authority.strip())
        self.root.mkdir(parents=True, exist_ok=True)
        # Publish a new immutable document. Reimporting the same content preserves its authority.
        with NamedTemporaryFile(dir=self.root, mode="w", encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(asdict(document), stream, ensure_ascii=False)
        destination = self.root / (source.digest + ".json")
        try:
            os.link(temporary, destination)
        except FileExistsError:
            document = self._load(destination)
        finally:
            temporary.unlink()
        return document

    def ingest_file(
        self, path: Path, *, title: str, topic: str, locale: Locale, authority: str,
    ) -> BankDocument:
        from .generation import MAX_SOURCE_CHARS

        if path.suffix.lower() == ".txt":
            with path.open(encoding="utf-8", newline="") as stream:
                text = stream.read(MAX_SOURCE_CHARS + 1)
        elif path.suffix.lower() == ".pdf":
            from .pdf_import import MAX_PDF_BYTES, extract_pdf

            with path.open("rb") as stream:
                text = extract_pdf(stream.read(MAX_PDF_BYTES + 1), MAX_SOURCE_CHARS)
        else:
            raise ValueError("Choose a .txt or .pdf source-bank document.")
        return self.ingest_text(text, title=title, topic=topic, locale=locale, authority=authority)

    def _load(self, path: Path) -> BankDocument:
        try:
            data = json.loads(path.read_bytes())
            source = Source(**data.pop("source"))
            expected = Source.create("bank-" + path.stem, source.text, "bank")
            if source != expected or path.stem != source.digest:
                raise ValueError("Source document hash mismatch.")
            return BankDocument(source, **data)
        except (KeyError, TypeError, ValueError, UnicodeError) as error:
            raise ValueError(f"Bank document {path.name} is invalid.") from error

    def manifest(self) -> tuple[BankDocument, ...]:
        return tuple(self._load(path) for path in sorted(self.root.glob("*.json")))

    def search(self, query: str, *, limit: int = 3) -> tuple[BankHit, ...]:
        from .generation import segment_source

        if not 1 <= limit <= 8:
            raise ValueError("Source-bank result limit must be between 1 and 8.")
        terms = _terms(query[:1000])
        if not terms:
            return ()
        hits = []
        for document in self.manifest():
            metadata_match = terms & _terms(f"{document.title} {document.topic}")
            for span in segment_source(document.source):
                matches = terms & _terms(span.quote)
                if not matches or len(matches | metadata_match) * 2 < len(terms):
                    continue
                score = (len(matches) + 0.25 * len(metadata_match)) / len(terms)
                hits.append(BankHit(document, span, score))
        hits.sort(key=lambda hit: (-hit.score, hit.source.id, hit.span.start))
        return tuple(hits[:limit])
