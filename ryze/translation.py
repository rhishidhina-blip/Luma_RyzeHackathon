"""Local NLLB translation with bounded batches and protected notation."""

from collections import Counter, OrderedDict
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from typing import Protocol

from .contracts import ServiceError

LANGUAGES = {"en": "eng_Latn", "es": "spa_Latn", "ta": "tam_Taml"}
_NUMBER = r"[-+−]?\d+(?:[.,]\d+)*(?:\s*/\s*\d+)?%?"
_OPERATOR = r"[+−\-×*÷/=<>≤≥^]"
_ATOM = rf"(?:{_NUMBER}|[A-Za-zα-ωΑ-Ω](?:[²³])?)"
_CHAIN = rf"[+−-]?{_ATOM}(?:\s*{_OPERATOR}\s*{_ATOM})+"
_PAREN = rf"\(\s*(?:{_CHAIN}|{_ATOM})\s*\)"
_OPERAND = rf"(?:{_PAREN}|{_ATOM})"
_EQUATION = rf"(?<!\w){_OPERAND}(?:\s*{_OPERATOR}\s*{_OPERAND})+(?!\w)"
_NOTATION = rf"{_EQUATION}|{_PAREN}|{_NUMBER}"
_CODE = re.compile(r"[a-z]{3}_[A-Z][a-z]{3}\Z")
_SENTENCE_END = re.compile(r'''[.!?。！？।]+["”’»')\]]*(?P<space>\s+)(?=\S)''')
_ABBREVIATION = re.compile(r"\b(?:(?i:mr|mrs|ms|dr|prof|sr|jr|st|vs|e\.g|i\.e)|[A-Z])\.$")
_BATCH = 8


class TranslationBackend(Protocol):
    def translate(self, texts: list[str], source: str, target: str,
                  deadline: float | None) -> list[str]: ...


class NllbBackend:
    def __init__(self, path: Path):
        self.path = path
        self.model = None
        self.tokenizer = None

    def translate(self, texts, source, target, deadline):
        if self.model is None:
            if not all((self.path / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
                raise ServiceError("unavailable: set RYZE_TRANSLATION_MODEL to the local CT2 model directory")
            try:
                from ctranslate2 import Translator
                from transformers import AutoTokenizer
            except ImportError:
                raise ServiceError("unavailable: use a Python environment with ctranslate2 and transformers") from None
            tokenizer = AutoTokenizer.from_pretrained(
                str(self.path.resolve()), local_files_only=True, trust_remote_code=False, src_lang="eng_Latn",
            )
            model = Translator(str(self.path), device="cpu", compute_type="int8", intra_threads=4)
            self.tokenizer, self.model = tokenizer, model

        tokenizer = self.tokenizer
        if any(tokenizer.convert_tokens_to_ids(tag) == tokenizer.unk_token_id for tag in (source, target)):
            raise ServiceError("unavailable: language tag missing from the local NLLB tokenizer")
        inputs = []
        tokenizer.src_lang = source
        for ids in tokenizer(list(texts), truncation=False, verbose=False)["input_ids"]:
            tokens = tokenizer.convert_ids_to_tokens(ids)
            if len(tokens) > 512:
                raise ServiceError("unavailable: translation input exceeds 510 text tokens")
            if (tokens[:1] != [source] or tokens[-1:] != ["</s>"]
                    or any(_CODE.fullmatch(t) or t in {"<s>", "</s>", "<pad>"} for t in tokens[1:-1])):
                raise ServiceError("unavailable: unexpected control token in translation input")
            inputs.append(tokens)
        _check_deadline(deadline)
        results = self.model.translate_batch(
            inputs, target_prefix=[[target] for _ in inputs], beam_size=2,
            max_input_length=512, max_decoding_length=256, return_end_token=True,
        )
        _check_deadline(deadline)
        translated = []
        for result in results:
            tokens = result.hypotheses[0]
            if not tokens or tokens[0] != target or tokens[-1] != "</s>" or len(tokens) >= 257:
                raise ServiceError("unavailable: translation returned incomplete text")
            ids = tokenizer.convert_tokens_to_ids(tokens[1:-1])
            if tokenizer.unk_token_id in ids:
                raise ServiceError("unavailable: translation returned unknown tokens")
            translated.append(tokenizer.decode(ids).strip())
        return translated


def _check_deadline(deadline):
    if deadline is not None and monotonic() >= deadline:
        raise ServiceError("timeout")


def _sentence_parts(text):
    """Split into sentences and their original intervening whitespace."""
    parts = []
    start = 0
    for boundary in _SENTENCE_END.finditer(text):
        end = boundary.start("space")
        sentence = text[start:end]
        if _ABBREVIATION.search(sentence):
            continue
        parts.extend((sentence, boundary["space"]))
        start = boundary.end()
    parts.append(text[start:])
    return parts


class TranslationService:
    def __init__(self, backend: TranslationBackend, *, languages=None, protected_terms=()):
        self.backend = backend
        languages = languages or {}
        if any(alias in LANGUAGES and LANGUAGES[alias] != tag for alias, tag in languages.items()):
            raise ValueError("The en, es and ta aliases have fixed NLLB tags")
        self.languages = {**LANGUAGES, **languages}
        if any(not isinstance(tag, str) or not _CODE.fullmatch(tag) for tag in self.languages.values()):
            raise ValueError("Expected NLLB language tags such as fra_Latn")
        self.protected_terms = tuple(protected_terms)
        terms = [rf"(?<!\w){re.escape(term)}(?!\w)"
                 for term in sorted(self.protected_terms, key=len, reverse=True)]
        self.protected = re.compile("|".join([*terms, _NOTATION]))
        self.cache = OrderedDict()
        self.lock = Lock()

    def _tag(self, locale):
        if locale in self.languages:
            return self.languages[locale]
        if _CODE.fullmatch(locale):
            return locale
        raise ServiceError("unavailable: configure the translation language")

    def translate_batch(self, texts, source, target, *, deadline=None, cache=False,
                        preserve_notation=True):
        texts = tuple(texts)
        source, target = self._tag(source), self._tag(target)
        if source == target:
            return texts
        if any(not isinstance(text, str) or not text.strip() or len(text) > 3000 for text in texts):
            raise ServiceError("unavailable: translation needs nonempty text up to 3000 characters")
        if not texts:
            return ()
        timeout = -1 if deadline is None else max(0, deadline - monotonic())
        if not self.lock.acquire(timeout=timeout):
            raise ServiceError("timeout")
        try:
            _check_deadline(deadline)
            return self._translate(texts, source, target, deadline, cache, preserve_notation)
        except ServiceError:
            raise
        except (OSError, RuntimeError, ValueError, TypeError, IndexError):
            raise ServiceError("unavailable: local translation failed") from None
        finally:
            self.lock.release()

    def _translate(self, texts, source, target, deadline, cache, preserve_notation):
        # NLLB can emit a valid end token after translating only the first
        # sentence. Request each sentence separately so all get translated.
        parts = {text: _sentence_parts(text) for text in dict.fromkeys(texts)}
        sentences = dict.fromkeys(sentence for field in parts.values() for sentence in field[::2])
        results = {}
        pending = []
        for text in sentences:
            key = (source, target, text, preserve_notation)
            if not any(char.isalpha() for char in text):
                results[text] = text
            elif cache and key in self.cache:
                self.cache.move_to_end(key)
                results[text] = self.cache[key]
            else:
                pending.append(text)
        for start in range(0, len(pending), _BATCH):
            batch = pending[start:start + _BATCH]
            translations = self._run(batch, source, target, deadline)
            for original, translated in zip(batch, translations, strict=True):
                if preserve_notation and self._inventory(original) != self._inventory(translated):
                    translated = self._protect_and_translate(original, source, target, deadline)
                results[original] = translated
                if cache:
                    self.cache[(source, target, original, preserve_notation)] = translated
                    while len(self.cache) > 1024:
                        self.cache.popitem(last=False)
        return tuple("".join(part if i % 2 else results[part] for i, part in enumerate(parts[text]))
                     for text in texts)

    def _inventory(self, text):
        return Counter(self.protected.findall(text))

    def _protect_and_translate(self, text, source, target, deadline):
        matches = {}

        def mark(match):
            marker = f"[XQZ{len(matches)}XQZ]"
            if marker in text:
                raise ServiceError("unavailable: translation protection marker collision")
            matches[marker] = match[0]
            return marker

        protected = self.protected.sub(mark, text)
        translated, = self._run([protected], source, target, deadline)
        for marker, original in matches.items():
            if translated.count(marker) != 1:
                raise ServiceError("unavailable: translation changed mathematical notation or a protected term")
            translated = translated.replace(marker, original)
        if self._inventory(text) != self._inventory(translated):
            raise ServiceError("unavailable: translation changed mathematical notation or a protected term")
        return translated

    def _run(self, texts, source, target, deadline):
        _check_deadline(deadline)
        result = self.backend.translate(texts, source, target, deadline)
        _check_deadline(deadline)
        if len(result) != len(texts) or any(not isinstance(text, str) or not text.strip() for text in result):
            raise ServiceError("unavailable: translation returned incomplete text")
        return result

