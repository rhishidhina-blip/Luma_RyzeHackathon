"""Bounded offline extraction and source chunking."""
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
import json
import os
import re
import subprocess

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_CHARS = 500_000
CHUNK_CHARS = 6000
SUPPORTED_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".pdf", ".docx",
                                  ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"})
LANGUAGES = frozenset({"en", "es", "ta", "ar", "uk"})
_WORKER_SLOT = BoundedSemaphore(1)


def chunk_blocks(blocks, limit=CHUNK_CHARS):
    chunks, parts, references = [], [], []
    length = 0
    for block in blocks:
        remaining = block["text"]
        while remaining:
            if length >= limit - 2:
                chunks.append({"text": "\n\n".join(parts), "references": references})
                parts, references, length = [], [], 0
            separator = 2 if parts else 0
            available = limit - length - separator
            boundary = available
            if len(remaining) > available:
                candidates = [remaining.rfind(char, 0, available) for char in ("\n", " ")]
                soft = max(candidates)
                if soft >= available // 2:
                    boundary = soft
            part, remaining = remaining[:boundary].strip(), remaining[boundary:].lstrip()
            if part:
                parts.append(part)
                if block["reference"] not in references:
                    references.append(block["reference"])
                length += len(part) + separator
            if remaining and parts:
                chunks.append({"text": "\n\n".join(parts), "references": references})
                parts, references, length = [], [], 0
    if parts:
        chunks.append({"text": "\n\n".join(parts), "references": references})
    return chunks


class IngestionStore:
    def __init__(self, root):
        self.root = Path(root)
        self._cache = OrderedDict()
        self._lock = Lock()

    def extract(self, name, data, locale="en"):
        if (not isinstance(name, str) or not 0 < len(name) <= 200
                or any(char in name for char in "/\\")
                or any(ord(char) < 32 or ord(char) == 127 for char in name)):
            raise ValueError("Choose a file with a valid filename.")
        ext = Path(name).suffix.lower()
        if locale not in LANGUAGES:
            raise ValueError("Select English, Spanish, Tamil, Arabic or Ukrainian for extraction.")
        if ext not in SUPPORTED_EXTENSIONS:
            raise ValueError("Choose a PDF, image, DOCX, TXT or Markdown file.")
        if not isinstance(data, bytes) or not 0 < len(data) <= MAX_UPLOAD_BYTES:
            raise ValueError("Choose a nonempty file up to 20 MB.")
        digest = sha256(data).hexdigest()
        key = (ext, locale, digest, os.environ.get("RYZE_OCR_PYTHON"),
               os.environ.get("RYZE_OCR_MODELS"))
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
        if cached is not None:
            return dict(json.loads(cached), name=name)
        if ext in {".txt", ".md", ".markdown"}:
            try:
                content = data.decode("utf-8-sig")
            except UnicodeError as error:
                raise ValueError("Save text and Markdown files as UTF-8.") from error
            if len(content) > MAX_EXTRACTED_CHARS:
                raise ValueError(f"Split the document into sections of up to {MAX_EXTRACTED_CHARS:,} characters.")
            blocks = [{"reference": f"Section {index}", "text": section.strip(),
                       "method": "native", "warning": None}
                      for index, section in enumerate(re.split(r"\r?\n[ \t]*\r?\n", content), 1)
                      if section.strip()]
        else:
            blocks = self._extract_binary(ext, data, locale)
        parts = []
        end = 0
        for block in blocks:
            if block["text"]:
                start = end + (2 if parts else 0)
                parts.append(block["text"])
                end = start + len(block["text"])
                block.update(start=start, end=end)
        content = "\n\n".join(parts)
        if len(content) > MAX_EXTRACTED_CHARS:
            raise ValueError(f"Split the document into sections of up to {MAX_EXTRACTED_CHARS:,} characters.")
        if any(ord(char) < 32 and char not in "\r\n\t" for char in content):
            raise ValueError("The document contains invalid control characters.")
        warnings = [f"{block['reference']}: {block['warning']}" for block in blocks if block["warning"]]
        if any(block["method"] == "ocr" for block in blocks):
            warnings.insert(0, "Review OCR against the original, especially mathematics and symbols.")
        if not content:
            warnings.append("No text was recovered. Check the document or enter the text manually.")
        result = {"digest": digest, "locale": locale, "text": content, "blocks": blocks,
                  "warnings": warnings, "chunks": chunk_blocks(blocks)}
        with self._lock:
            self._cache[key] = json.dumps(result, ensure_ascii=False)
            self._cache.move_to_end(key)
            while len(self._cache) > 8:
                self._cache.popitem(last=False)
        return dict(result, name=name)

    def _extract_binary(self, ext, data, locale):
        python = os.path.expanduser(os.environ.get("RYZE_OCR_PYTHON", "~/ryze-tools/ocr-env/bin/python"))
        worker = Path(__file__).with_name("ocr_worker.py")
        with TemporaryDirectory(prefix="luma-extract-") as temp:
            source = Path(temp) / f"upload{ext}"
            result = Path(temp) / "result.json"
            source.write_bytes(data)
            if not _WORKER_SLOT.acquire(blocking=False):
                raise ValueError("Another document is being extracted. Retry when it finishes.")
            try:
                subprocess.run([python, "-I", str(worker), str(source), str(result), locale],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=240, check=True)
            except FileNotFoundError as error:
                raise ValueError("OCR Python is missing. Check RYZE_OCR_PYTHON.") from error
            except subprocess.TimeoutExpired as error:
                raise ValueError("Extraction timed out. Try a shorter document or smaller images.") from error
            except subprocess.CalledProcessError as error:
                raise ValueError("The extraction worker could not read this document.") from error
            finally:
                _WORKER_SLOT.release()
            payload = json.loads(result.read_text(encoding="utf-8"))
            if "error" in payload:
                raise ValueError(payload["error"])
            return payload["blocks"]
