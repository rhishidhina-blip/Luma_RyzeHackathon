"""Validate, preview and publish generated lesson packs on local storage."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import time
from typing import Literal
from uuid import uuid4
import wave

from .contracts import (
    AnswerRubric,
    Assessment,
    AssessmentItem,
    Bilingual,
    Clip,
    Lesson,
    LessonPackV1,
    LessonPackV2,
    ModelPorts,
    Option,
    Question,
    ServiceError,
    Source,
    Span,
)

MAX_SOURCE_CHARS = 12_000
MAX_AUDIO_BYTES = 4 * 1024 * 1024
SOURCE_SEGMENT_CHARS = 1_000
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
REVIEW_ID_PATTERN = re.compile(r"[a-f0-9]{32}")
PACK_REVISION_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,96}")
NUMERIC_OPTION = re.compile(r"[+-]?\d{1,8}(?:\s*/\s*\d{1,8}|[.,]\d{1,8})?")
_generation_review: ContextVar[Path | None] = ContextVar("generation_review", default=None)


class PackError(ValueError):
    """The input, output or review failed a publication check."""

    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class PracticeReviewError(PackError):
    """Review accepted lesson content and rejected only its practice/scoring."""


def _array(value):
    if not isinstance(value, list):
        raise PackError("Expected a JSON array.")
    return value


def _span_list(data) -> tuple[Span, ...]:
    return tuple(Span(**span) for span in _array(data))


def _clip(data) -> Clip:
    return Clip(data["id"], Bilingual(**data["text"]), Bilingual(**data["audio"]),
                _span_list(data["evidence"]), data.get("provenance", "uploaded"))


def _options(data) -> tuple[Option, ...]:
    return tuple(Option(option["id"], Bilingual(**option["text"])) for option in _array(data))


def _assessment_item(data) -> AssessmentItem:
    rubric = data.get("rubric")
    audio = data.get("audio")
    return AssessmentItem(
        id=data["id"], problem_id=data["problem_id"], kind=data["kind"],
        text=Bilingual(**data["text"]), evidence=_span_list(data["evidence"]),
        provenance=data["provenance"], explanation=Bilingual(**data["explanation"]),
        hint=Bilingual(**data["hint"]), options=_options(data.get("options", [])), key=data.get("key"),
        rubric=None if rubric is None else AnswerRubric(
            tuple(Bilingual(**fact) for fact in _array(rubric.get("required_facts", []))),
            tuple(Bilingual(**fact) for fact in _array(rubric.get("contradictions", []))),
            rubric.get("numeric_answer"),
        ),
        audio=None if audio is None else Bilingual(**audio),
    )


def decode_pack(data: dict) -> LessonPackV1:
    """Decode JSON data into the shared immutable representation."""
    try:
        version = data.get("schema_version", 1)
        if type(version) is not int or version not in (1, 2):
            raise PackError("Unsupported lesson pack version.")
        sources = tuple(Source(**source) for source in _array(data["sources"]))
        placement = tuple(
            Question(
                item["id"], Bilingual(**item["text"]),
                _options(item["options"]),
                item["key"], _span_list(item["evidence"]), item.get("answer_check"),
            )
            for item in _array(data["placement"])
        )
        lessons = tuple(
            Lesson(
                item["id"], item["level"], Bilingual(**item["title"]),
                tuple(_clip(clip) for clip in _array(item["clips"])),
                _clip(item["hint"]), item.get("prerequisite"),
            )
            for item in _array(data["lessons"])
        )
        pack_fields = data["id"], data["revision"], sources, data["levels"], placement, lessons
        if version == 2:
            assessments = tuple(Assessment(item["lesson_id"], tuple(
                _assessment_item(question) for question in _array(item["items"])
            )) for item in _array(data["assessments"]))
            return LessonPackV2(*pack_fields, assessments)
        if "assessments" in data:
            raise PackError("Assessments require lesson pack version 2.")
        return LessonPackV1(*pack_fields)
    except (AttributeError, KeyError, TypeError) as error:
        raise PackError("Malformed lesson pack.") from error


def segment_source(source: Source) -> tuple[Span, ...]:
    """Bound individual prompt sections while preserving absolute text offsets."""
    spans = []
    start = 0
    while start < len(source.text):
        limit = min(start + SOURCE_SEGMENT_CHARS, len(source.text))
        end = limit
        if limit < len(source.text):
            break_at = source.text.rfind("\n", start + SOURCE_SEGMENT_CHARS // 2, limit)
            if break_at < 0:
                break_at = source.text.rfind(" ", start + SOURCE_SEGMENT_CHARS // 2, limit)
            if break_at >= 0:
                end = break_at + 1
        spans.append(Span(source.id, start, end, source.text[start:end]))
        start = end
    return tuple(spans)


def _text(value, label: str, maximum: int = 800) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise PackError(f"Missing or oversized {label}.")


def _translation(value: Bilingual, label: str) -> None:
    _text(value.en, f"{label} in English")
    _text(value.es, f"{label} in Spanish")


def _ids(values, label: str) -> None:
    seen = set()
    for value in values:
        if not isinstance(value, str) or not ID_PATTERN.fullmatch(value) or value in seen:
            raise PackError(f"Invalid or duplicate {label} ID.")
        seen.add(value)


def _evidence(spans: tuple[Span, ...], sources: dict[str, str]) -> None:
    if not 1 <= len(spans) <= 8:
        raise PackError("Each claim needs at least one evidence span and at most eight.")
    for span in spans:
        source = sources.get(span.source_id) if isinstance(span.source_id, str) else None
        if (source is None or type(span.start) is not int or type(span.end) is not int
                or not 0 <= span.start < span.end <= len(source)
                or source[span.start:span.end] != span.quote or not span.quote.strip()):
            raise PackError("Evidence must quote the exact source at its stated offsets.")


def _provenance_evidence(provenance, spans, sources, source_kinds) -> None:
    if provenance == "model":
        if spans:
            raise PackError("Model-derived material cannot claim source spans.")
        return
    if provenance not in ("uploaded", "bank"):
        raise PackError("Unknown content provenance.")
    _evidence(spans, sources)
    if any(source_kinds[span.source_id] != provenance for span in spans):
        raise PackError("Evidence source does not match content provenance.")


def _numeric(text: str) -> Fraction:
    if not isinstance(text, str):
        raise PackError("An arithmetic check requires a plain numeric option.")
    value = text.strip()
    if not NUMERIC_OPTION.fullmatch(value):
        raise PackError("An arithmetic check requires a plain numeric option.")
    try:
        return Fraction(value.replace(" ", "").replace(",", "."))
    except (ValueError, ZeroDivisionError) as error:
        raise PackError("Invalid numeric option in arithmetic check.") from error


def _check_numeric_key(options: tuple[Option, ...], key: str | None, target: Fraction) -> None:
    for locale in ("en", "es"):
        matches = [option.id for option in options
                   if _numeric(option.text.get(locale)) == target]
        if matches != [key]:
            raise PackError("The arithmetic check and bilingual answer key disagree.")


def _check_answer(question: Question) -> None:
    check = question.answer_check
    if check is None:
        return
    prefix = "fraction_equivalent:"
    if not isinstance(check, str) or not check.startswith(prefix):
        raise PackError("Unknown arithmetic answer check.")
    _check_numeric_key(question.options, question.key, _numeric(check.removeprefix(prefix)))


def _check_options(options: tuple[Option, ...], key: str | None, label: str) -> None:
    if not 2 <= len(options) <= 5:
        raise PackError(f"A {label} question requires two to five options.")
    _ids((option.id for option in options), "option")
    if not isinstance(key, str) or key not in {option.id for option in options}:
        raise PackError(f"A {label} key must identify an offered option.")
    for option in options:
        _translation(option.text, f"{label} option")
    for locale in ("en", "es"):
        normalized = {option.text.get(locale).strip().casefold() for option in options}
        if len(normalized) != len(options):
            raise PackError(f"{label.capitalize()} options must be distinct in each locale.")


def _wav(stream) -> None:
    try:
        with wave.open(stream, "rb") as audio:
            frames = audio.getnframes()
            if (audio.getnchannels() not in (1, 2)
                    or not 8_000 <= audio.getframerate() <= 48_000
                    or not 1 <= audio.getsampwidth() <= 4
                    or not 1 <= frames <= audio.getframerate() * 45):
                raise PackError("Expected a short PCM WAV recording.")
            if len(audio.readframes(frames)) != frames * audio.getnchannels() * audio.getsampwidth():
                raise PackError("WAV recording is truncated.")
    except (EOFError, wave.Error) as error:
        raise PackError("Audio must be a readable PCM WAV recording.") from error


def _media_ref(ref: str, media_root: Path | None) -> None:
    _text(ref, "audio reference", 240)
    path = PurePosixPath(ref)
    if (path.is_absolute() or path.suffix.lower() != ".wav" or ".." in path.parts
            or "\\" in ref or "\0" in ref):
        raise PackError("Expected a relative WAV audio reference.")
    if media_root is not None:
        root = Path(media_root).resolve()
        wav = (root / path).resolve()
        if not wav.is_relative_to(root) or not wav.is_file() or wav.stat().st_size > MAX_AUDIO_BYTES:
            raise PackError("Required lesson audio is missing or invalid.")
        with wav.open("rb") as stream:
            _wav(stream)


def _validate_assessments(pack: LessonPackV2, sources, source_kinds, media_root, require_refs) -> None:
    _ids((assessment.lesson_id for assessment in pack.assessments), "assessment lesson")
    if {assessment.lesson_id for assessment in pack.assessments} != {lesson.id for lesson in pack.lessons}:
        raise PackError("Every lesson needs an assessment.")
    _ids((item.id for assessment in pack.assessments for item in assessment.items), "assessment item")
    for assessment in pack.assessments:
        if not 1 <= len(assessment.items) <= 16:
            raise PackError("Each assessment needs one to sixteen items.")
        _ids((item.problem_id for item in assessment.items), "assessment problem")
        for item in assessment.items:
            _translation(item.text, "assessment question")
            _translation(item.explanation, "assessment explanation")
            _translation(item.hint, "assessment hint")
            _provenance_evidence(item.provenance, item.evidence, sources, source_kinds)
            if item.kind == "mcq":
                _check_options(item.options, item.key, "assessment")
            elif item.kind != "free_response" or item.options or item.key is not None:
                raise PackError("Free-response items require a rubric and no options or key.")
            rubric = item.rubric
            if rubric is None:
                if item.kind == "free_response":
                    raise PackError("Free-response items require a rubric.")
            else:
                if rubric.numeric_answer is None and not rubric.required_facts:
                    raise PackError("A semantic rubric needs at least one required fact.")
                for facts in (rubric.required_facts, rubric.contradictions):
                    if len(facts) > 8:
                        raise PackError("A rubric may list up to eight facts and eight contradictions.")
                    for fact in facts:
                        _translation(fact, "rubric fact")
            if item.audio is not None and require_refs:
                for locale in ("en", "es"):
                    _media_ref(item.audio.get(locale), media_root)


def _validate(pack: LessonPackV1, media_root: Path | None, *, require_refs: bool) -> None:
    _ids((pack.id,), "pack")
    _ids((pack.revision,), "revision")
    if not 1 <= len(pack.sources) <= 8:
        raise PackError("Expected one to eight sources.")
    _ids((source.id for source in pack.sources), "source")
    for source in pack.sources:
        _text(source.text, "source", MAX_SOURCE_CHARS)
        if source.provenance not in ("uploaded", "bank"):
            raise PackError("Unknown source provenance.")
        if Source.create(source.id, source.text).digest != source.digest:
            raise PackError("Source hash does not match the source text.")
    sources = {source.id: source.text for source in pack.sources}
    source_kinds = {source.id: source.provenance for source in pack.sources}

    if type(pack.levels) is not int or pack.levels not in (1, 2):
        raise PackError("A pack must contain one or two levels.")
    if (pack.levels == 1 and pack.placement) or (pack.levels == 2 and not 1 <= len(pack.placement) <= 3):
        raise PackError("One-level packs skip placement and two-level packs need one to three questions.")
    _ids((question.id for question in pack.placement), "question")
    for question in pack.placement:
        _translation(question.text, "placement question")
        _evidence(question.evidence, sources)
        _check_options(question.options, question.key, "placement")
        # Keep answer_check metadata for compatibility; its semantics are reviewed
        # by the independent content reviewer.

    if not 1 <= len(pack.lessons) <= 8:
        raise PackError("Expected one to eight lessons.")
    _ids((lesson.id for lesson in pack.lessons), "lesson")
    _ids((clip.id for lesson in pack.lessons for clip in (*lesson.clips, lesson.hint)), "clip")
    lessons = {lesson.id: lesson for lesson in pack.lessons}
    level_ids = set()
    for lesson in pack.lessons:
        if type(lesson.level) is not int or not 1 <= lesson.level <= pack.levels:
            raise PackError("Lesson level is outside the level range.")
        level_ids.add(lesson.level)
        _translation(lesson.title, "lesson title")
        if not 1 <= len(lesson.clips) <= 12:
            raise PackError("Expected one to twelve clips per lesson.")
        if lesson.prerequisite is not None:
            if not isinstance(lesson.prerequisite, str):
                raise PackError("The prerequisite must identify a lesson.")
            prerequisite = lessons.get(lesson.prerequisite)
            if prerequisite is None or prerequisite.id == lesson.id:
                raise PackError("The prerequisite must identify another lesson.")
            if prerequisite.prerequisite is not None:
                raise PackError("The prerequisite must be a direct, non-chaining link.")
            if isinstance(pack, LessonPackV2) and prerequisite.level >= lesson.level:
                raise PackError("A version 2 prerequisite must have a simpler level.")
        for clip in (*lesson.clips, lesson.hint):
            _translation(clip.text, "clip")
            if isinstance(pack, LessonPackV2):
                _provenance_evidence(clip.provenance, clip.evidence, sources, source_kinds)
            else:
                _evidence(clip.evidence, sources)
            if require_refs:
                for locale in ("en", "es"):
                    _media_ref(clip.audio.get(locale), media_root)
    if level_ids != set(range(1, pack.levels + 1)):
        raise PackError("Each declared level requires a lesson.")
    if isinstance(pack, LessonPackV2):
        if pack.schema_version != 2:
            raise PackError("Unsupported lesson pack version.")
        _validate_assessments(pack, sources, source_kinds, media_root, require_refs)


def validate_pack(pack: LessonPackV1, media_root: Path | None = None) -> None:
    """Validate shape, content references and media when a root is supplied."""
    _validate(pack, media_root, require_refs=True)


@dataclass(frozen=True)
class ImportReport:
    review_id: str
    status: Literal["preview", "published", "invalid"]
    pack: LessonPackV1 | None
    error: str | None
    elapsed_seconds: float


def _atomic_write(path: Path, payload: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _json_bytes(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False).encode()


def _read_checkpoint(path: Path, source: Source) -> tuple[LessonPackV1 | None, bool]:
    try:
        record = json.loads(path.read_bytes())
        binding = {key: record[key] for key in ("key", "candidate", "verified")}
        if (binding["key"] != path.stem
                or record["sha256"] != sha256(_json_bytes(binding)).hexdigest()
                or type(binding["verified"]) is not bool):
            return None, False
        pack = decode_pack(binding["candidate"])
        if pack.sources == (source,):
            _validate(pack, None, require_refs=False)
            return pack, binding["verified"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None, False


def _save_checkpoint(path: Path, pack: LessonPackV1, *, verified: bool) -> None:
    record = {"key": path.stem, "candidate": asdict(pack), "verified": verified}
    record["sha256"] = sha256(_json_bytes(record)).hexdigest()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _atomic_write(path, _json_bytes(record))
    except OSError:
        # The review can still finish if the optional cache is unavailable.
        pass


class PackStore:
    """Keep review artifacts, a current pointer, and immutable approved pack revisions."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._pack_cache: tuple[LessonPackV1, ...] | None = None

    def import_file(self, path: Path, ports: ModelPorts, *, approve: bool = False) -> ImportReport:
        from .ingestion import IngestionStore, MAX_UPLOAD_BYTES

        with path.open("rb") as stream:
            data = stream.read(MAX_UPLOAD_BYTES + 1)
        extracted = IngestionStore(self.root / "extraction-cache").extract(path.name, data)
        if len(extracted["text"]) > MAX_SOURCE_CHARS:
            raise PackError("Use the facilitator source library to split large documents into sequenced lessons.")
        report = self.import_text(extracted["text"], ports, approve=approve and not extracted['warnings'])
        _atomic_write(self.root / "reviews" / report.review_id / "source-map.json", _json_bytes(extracted))
        return report

    def import_text(self, text: str, ports: ModelPorts, *, approve: bool = False,
                    generation_timeout: float | None = None, progress=None) -> ImportReport:
        start = time.monotonic()
        review_id = uuid4().hex
        review = self.root / "reviews" / review_id
        review.mkdir(parents=True)
        try:
            _text(text, "source", MAX_SOURCE_CHARS)
            if len(text.strip()) < 20 or len(re.findall(r"\w+", text)) < 4:
                raise PackError("The source is too short to support a usable lesson.")
            source = Source.create("input", text)
            verify = ports.verify
            assessed = getattr(ports, "generate_assessed", None)
            if generation_timeout is not None and not 30 <= generation_timeout <= 1800:
                raise PackError("Generation timeout must be between 30 and 1800 seconds.")
            deadline = start + (generation_timeout or ports.config.generation_timeout) if assessed else None
            fingerprint = getattr(ports, "generation_fingerprint", None)
            identity = fingerprint() if assessed and fingerprint else None
            checkpoint = None
            resumed, reviewed = None, False
            if identity:
                from .eligibility import VALIDATOR_POLICY

                key = sha256(_json_bytes({"source": source.digest, "runtime": identity,
                                         "policy": VALIDATOR_POLICY, "format": 1})).hexdigest()
                checkpoint = self.root / "generation-checkpoints" / f"{key}.json"
                resumed, reviewed = _read_checkpoint(checkpoint, source)
            feedback = ""
            failures = []
            repair_base = None
            for attempt in range(3 if assessed else 1):
                stage = "generation"
                try:
                    candidate = resumed
                    if candidate is None:
                        if progress:
                            progress("Generating lesson and questions" if attempt == 0 else "Repairing rejected generation")
                        if assessed:
                            review_scope = _generation_review.set(review)
                            try:
                                repair = getattr(ports, 'repair_assessed', None)
                                candidate = (repair(repair_base, feedback=feedback, deadline=deadline)
                                             if repair_base is not None and callable(repair) else
                                             assessed(source, feedback=feedback, deadline=deadline))
                                repair_base = None
                            finally:
                                _generation_review.reset(review_scope)
                        else:
                            candidate = ports.generate(source, ("en", "es"))
                    elif progress:
                        progress("Resuming saved lesson and questions")
                    candidate_data = _json_bytes(asdict(candidate))
                    _atomic_write(review / "candidate.json", candidate_data)
                    if assessed:
                        _atomic_write(review / f"candidate-{attempt + 1}.json", candidate_data)
                    if candidate.sources != (source,):
                        raise PackError("The generated pack changed the supplied source.")
                    pack = replace(candidate, revision=review_id)
                    _validate(pack, None, require_refs=False)
                    stage = "independent_review"
                    if not reviewed:
                        if checkpoint:
                            _save_checkpoint(checkpoint, candidate, verified=False)
                        if progress:
                            progress("Independently checking sources, questions and translations")
                        review_scope = _generation_review.set(review)
                        try:
                            verified = verify(pack, deadline=deadline) if assessed else verify(pack)
                        finally:
                            _generation_review.reset(review_scope)
                        if verified is not True:
                            raise PackError("Independent verification rejected evidence, levels or bilingual scoring.")
                        if checkpoint:
                            _save_checkpoint(checkpoint, candidate, verified=True)
                    break
                except (PackError, ServiceError) as error:
                    feedback = str(error)
                    if isinstance(error, PracticeReviewError):
                        repair_base = candidate
                    if not assessed:
                        raise
                    if checkpoint and stage == "independent_review" and isinstance(error, PackError):
                        try:
                            checkpoint.unlink(missing_ok=True)
                        except OSError:
                            pass
                    resumed, reviewed = None, False
                    failures.append({"attempt": attempt + 1, "stage": stage, "reason": feedback})
                    _atomic_write(review / "repair.json", _json_bytes({"failures": failures}))
                    retryable = (error.retryable and "cannot support" not in feedback
                                 if isinstance(error, PackError)
                                 else feedback.startswith("unavailable: model did not return"))
                    if attempt == 2 or not retryable:
                        raise
            pack = self._render(pack, ports, review_id, deadline=deadline, progress=progress)
            if progress:
                progress("Checking audio and saving validated preview")
            validate_pack(pack, self.root)
            payload = _json_bytes({"schema_version": 1, **asdict(pack)})
            if assessed:
                from .eligibility import issue_eligibility

                # The verified candidate differs only by rendered audio references.
                issue_eligibility(self.root, payload, lambda rendered: rendered == pack)
            _atomic_write(review / "manifest.json", payload)
            _atomic_write(review / "verified.sha256", sha256(payload).hexdigest().encode())
        except (PackError, ServiceError, OSError, TypeError, AttributeError) as error:
            message = str(error) if isinstance(error, (PackError, ServiceError)) else "Import could not be staged."
            report = ImportReport(review_id, "invalid", None, message, time.monotonic() - start)
            self._record(review, report)
            return report

        result = ImportReport(review_id, "preview", pack, None, time.monotonic() - start)
        self._record(review, result)
        if not approve:
            return result
        try:
            self.approve(review_id)
        except (PackError, OSError) as error:
            message = str(error) if isinstance(error, PackError) else "The validated review could not be published."
            result = replace(result, error=message, elapsed_seconds=time.monotonic() - start)
        else:
            result = replace(result, status="published", elapsed_seconds=time.monotonic() - start)
        self._record(review, result)
        return result

    def _render(self, pack: LessonPackV1, ports: ModelPorts, review_id: str, *,
                deadline: float | None = None, progress=None) -> LessonPackV1:
        media = self.root / "media" / review_id
        media.mkdir(parents=True)
        rendered_count = 0
        render_total = 2 * (sum(len(lesson.clips) + 1 for lesson in pack.lessons) +
                           (sum(len(assessment.items) for assessment in pack.assessments)
                            if isinstance(pack, LessonPackV2) else 0))
        fingerprint = getattr(ports, "audio_fingerprint", None)
        audio_identities = {locale: fingerprint(locale) for locale in ("en", "es")} if fingerprint else {}

        def render(identity, script, *, folder=media):
            nonlocal rendered_count
            refs = {}
            for locale in ("en", "es"):
                if progress:
                    progress(f"Rendering spoken audio {rendered_count + 1}/{render_total}")
                spoken = script(locale)
                voice = audio_identities.get(locale)
                cached = None
                data = None
                if voice:
                    key = sha256(_json_bytes({"voice": voice, "locale": locale, "text": spoken,
                                             "format": 1})).hexdigest()
                    cached = self.root / "generation-audio" / key
                    try:
                        with cached.open("rb") as stream:
                            digest = stream.read(32)
                            audio = stream.read(MAX_AUDIO_BYTES + 1)
                        if (len(audio) <= MAX_AUDIO_BYTES
                                and digest == sha256(key.encode() + audio).digest()):
                            _wav(BytesIO(audio))
                            data = audio
                    except (OSError, PackError):
                        pass
                if data is None:
                    data = (ports.synthesize(spoken, locale, deadline=deadline) if deadline is not None
                            else ports.synthesize(spoken, locale))
                    if not isinstance(data, bytes) or len(data) > MAX_AUDIO_BYTES:
                        raise PackError("Synthesis returned missing or oversized audio.")
                    _wav(BytesIO(data))
                    if cached is not None:
                        try:
                            cached.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                            _atomic_write(cached, sha256(key.encode() + data).digest() + data)
                        except OSError:
                            pass
                path = folder / f"{identity}-{locale}.wav"
                _atomic_write(path, data)
                refs[locale] = path.relative_to(self.root).as_posix()
                rendered_count += 1
            return Bilingual(**refs)

        lessons = []
        for lesson in pack.lessons:
            clips = [replace(clip, audio=render(clip.id, clip.text.get)) for clip in (*lesson.clips, lesson.hint)]
            lessons.append(replace(lesson, clips=tuple(clips[:-1]), hint=clips[-1]))
        if isinstance(pack, LessonPackV2):
            practice = media / "practice"
            practice.mkdir()

            def question_script(item, locale):
                options = " ".join(f"{index}. {option.text.get(locale)}."
                                   for index, option in enumerate(item.options, 1))
                return f"{item.text.get(locale)} {options}".strip()

            assessments = []
            for assessment in pack.assessments:
                items = []
                for item in assessment.items:
                    audio = render(item.id, lambda locale: question_script(item, locale),
                                   folder=practice)
                    items.append(replace(item, audio=audio))
                assessments.append(replace(assessment, items=tuple(items)))
            return replace(pack, lessons=tuple(lessons), assessments=tuple(assessments))
        return replace(pack, lessons=tuple(lessons))

    def _record(self, review: Path, report: ImportReport) -> None:
        _atomic_write(review / "report.json", _json_bytes({
            "status": report.status, "error": report.error, "elapsed_seconds": report.elapsed_seconds,
        }))

    def _archive(self, payload: bytes) -> LessonPackV1:
        pack = decode_pack(json.loads(payload))
        if not PACK_REVISION_PATTERN.fullmatch(pack.revision):
            raise PackError("Published pack revision is not a valid archive key.")
        folder = self.root / "packs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{pack.revision}.json"
        if path.exists():
            if path.read_bytes() != payload:
                raise PackError("A pack revision cannot be replaced with different content.")
        else:
            _atomic_write(path, payload)
        return pack

    def get_pack(self, revision: str, *, require_eligible: bool = True) -> LessonPackV1:
        """Load a validated pack by immutable revision, including archived subjects."""
        if not PACK_REVISION_PATTERN.fullmatch(revision):
            raise PackError("Invalid pack revision.")
        path = self.root / "packs" / f"{revision}.json"
        try:
            payload = path.read_bytes()
        except FileNotFoundError:
            current = self.published()
            if current is None or current.revision != revision:
                raise PackError("That subject pack is no longer available.") from None
            payload = (self.root / "published.json").read_bytes()
        try:
            pack = decode_pack(json.loads(payload))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PackError("Archived pack manifest cannot be read.") from error
        if pack.revision != revision:
            raise PackError("Archived pack revision does not match its filename.")
        if isinstance(pack, LessonPackV2) and require_eligible:
            from .eligibility import require_eligible_pack

            return require_eligible_pack(self.root, payload)
        validate_pack(pack, self.root)
        return pack

    def packs(self) -> tuple[LessonPackV1, ...]:
        """List approved subject packs; invalid or ineligible archives are not selectable."""
        if self._pack_cache is not None:
            return self._pack_cache
        revisions = {path.stem for path in (self.root / "packs").glob("*.json")
                     if PACK_REVISION_PATTERN.fullmatch(path.stem)}
        current = self.published()
        if current is not None:
            revisions.add(current.revision)
        available = []
        for revision in sorted(revisions):
            try:
                available.append(self.get_pack(revision))
            except (PackError, OSError):
                continue
        self._pack_cache = tuple(available)
        return self._pack_cache

    def approve(self, review_id: str) -> LessonPackV1:
        if not REVIEW_ID_PATTERN.fullmatch(review_id):
            raise PackError("Invalid review ID.")
        review = self.root / "reviews" / review_id
        try:
            payload = (review / "manifest.json").read_bytes()
            verified = (review / "verified.sha256").read_text(encoding="ascii")
        except FileNotFoundError as error:
            raise PackError("This review has no verified preview.") from error
        if sha256(payload).hexdigest() != verified:
            raise PackError("The verified preview was modified.")
        pack = decode_pack(json.loads(payload))
        if isinstance(pack, LessonPackV2):
            from .eligibility import require_eligible_pack

            pack = require_eligible_pack(self.root, payload)
        else:
            validate_pack(pack, self.root)
        # Preserve the previous published subject before advancing the current pointer.
        try:
            previous = (self.root / "published.json").read_bytes()
        except FileNotFoundError:
            previous = None
        if previous:
            self._archive(previous)
        self._archive(payload)
        _atomic_write(self.root / "published.json", payload)
        self._pack_cache = None
        return pack

    def published(self) -> LessonPackV1 | None:
        try:
            payload = (self.root / "published.json").read_bytes()
        except FileNotFoundError:
            return None
        try:
            pack = decode_pack(json.loads(payload))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PackError("Published manifest cannot be read.") from error
        validate_pack(pack, self.root)
        return pack

    def eligible(self, verify=None, *, revision: str | None = None) -> LessonPackV1 | None:
        from .eligibility import issue_eligibility, require_eligible_pack

        if revision is not None:
            if not PACK_REVISION_PATTERN.fullmatch(revision):
                raise PackError("Invalid pack revision.")
            try:
                payload = (self.root / "packs" / f"{revision}.json").read_bytes()
            except FileNotFoundError:
                current = self.published()
                if current is None or current.revision != revision:
                    return None
                payload = (self.root / "published.json").read_bytes()
            try:
                return require_eligible_pack(self.root, payload)
            except PackError:
                if verify is None:
                    raise
            issue_eligibility(self.root, payload, verify)
            self._pack_cache = None
            return require_eligible_pack(self.root, payload)

        try:
            payload = (self.root / "published.json").read_bytes()
        except FileNotFoundError:
            return None
        try:
            return require_eligible_pack(self.root, payload)
        except PackError:
            if verify is None:
                raise
        issue_eligibility(self.root, payload, verify)
        self._pack_cache = None
        return require_eligible_pack(self.root, payload)
