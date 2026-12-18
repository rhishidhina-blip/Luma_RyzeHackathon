"""Shared immutable data and local service boundaries."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal, Protocol

Locale = str
Provenance = Literal["uploaded", "bank", "model"]


@dataclass(frozen=True)
class Source:
    id: str
    text: str
    digest: str
    provenance: Literal["uploaded", "bank"] = "uploaded"

    @classmethod
    def create(cls, id: str, text: str, provenance: Literal["uploaded", "bank"] = "uploaded") -> Source:
        return cls(id, text, sha256(text.encode()).hexdigest(), provenance)


@dataclass(frozen=True)
class Span:
    source_id: str
    start: int
    end: int
    quote: str


@dataclass(frozen=True)
class Bilingual:
    en: str
    es: str

    def get(self, locale: Locale) -> str:
        return self.en if locale == "en" else self.es


@dataclass(frozen=True)
class SeatTranslation(Bilingual):
    """A localized field in a runtime seat view of an eligible pack."""

    locale: Locale
    localized: str

    def get(self, locale: Locale) -> str:
        return self.localized if locale == self.locale else super().get(locale)


@dataclass(frozen=True)
class Option:
    id: str
    text: Bilingual


@dataclass(frozen=True)
class Question:
    id: str
    text: Bilingual
    options: tuple[Option, ...]
    key: str
    evidence: tuple[Span, ...]
    answer_check: str | None = None


@dataclass(frozen=True)
class Clip:
    id: str
    text: Bilingual
    audio: Bilingual
    evidence: tuple[Span, ...]
    provenance: Provenance = "uploaded"


@dataclass(frozen=True)
class Lesson:
    id: str
    level: int
    title: Bilingual
    clips: tuple[Clip, ...]
    hint: Clip
    prerequisite: str | None = None


@dataclass(frozen=True)
class LessonPackV1:
    id: str
    revision: str
    sources: tuple[Source, ...]
    levels: int
    placement: tuple[Question, ...]
    lessons: tuple[Lesson, ...]

    def lesson(self, id: str) -> Lesson:
        return next(lesson for lesson in self.lessons if lesson.id == id)


@dataclass(frozen=True)
class AnswerRubric:
    required_facts: tuple[Bilingual, ...] = ()
    contradictions: tuple[Bilingual, ...] = ()
    numeric_answer: str | None = None


@dataclass(frozen=True)
class AssessmentItem:
    id: str
    problem_id: str
    kind: Literal["mcq", "free_response"]
    text: Bilingual
    evidence: tuple[Span, ...]
    provenance: Provenance
    explanation: Bilingual
    hint: Bilingual
    options: tuple[Option, ...] = ()
    key: str | None = None
    rubric: AnswerRubric | None = None
    audio: Bilingual | None = None


@dataclass(frozen=True)
class Assessment:
    lesson_id: str
    items: tuple[AssessmentItem, ...]


@dataclass(frozen=True)
class LessonPackV2(LessonPackV1):
    assessments: tuple[Assessment, ...]
    schema_version: Literal[2] = 2

    def assessment(self, lesson_id: str) -> Assessment:
        return next(assessment for assessment in self.assessments if assessment.lesson_id == lesson_id)


@dataclass(frozen=True)
class RepairFeedback:
    code: str
    message: str


@dataclass(frozen=True)
class GradeResult:
    status: Literal["correct", "incorrect", "uncertain"]
    feedback: Bilingual | None = None
    reason: str | None = None


@dataclass(frozen=True)
class MasteryState:
    lesson_id: str
    current_item_id: str | None = None
    seen_problem_ids: tuple[str, ...] = ()
    correct_problem_ids: tuple[str, ...] = ()
    assisted: bool = False
    wrong_count: int = 0
    return_lesson_id: str | None = None
    complete: bool = False


@dataclass(frozen=True)
class LessonProgress:
    lesson_id: str
    next_clip_index: int = 0
    mastery: MasteryState | None = None


@dataclass(frozen=True)
class SubjectProgress:
    pack_revision: str
    placement: tuple[str, ...] = ()
    lesson_id: str | None = None
    next_clip_index: int = 0
    refresher_return: tuple[str, int] | None = None
    mastery: MasteryState | None = None
    lesson_progress: tuple[LessonProgress, ...] = ()


@dataclass(frozen=True)
class SeatState:
    seat_id: str
    session_id: str
    locale: Locale
    pack_revision: str
    placement: tuple[str, ...] = ()
    pending_choice: str | None = None
    lesson_id: str | None = None
    next_clip_index: int = 0
    playback_token: str | None = None
    pending_request_id: str | None = None
    refresher_return: tuple[str, int] | None = None
    mastery: MasteryState | None = None
    lesson_progress: tuple[LessonProgress, ...] = ()
    subject_progress: tuple[SubjectProgress, ...] = ()


def decode_seat_state(data: dict) -> SeatState:
    """Restore JSON arrays and mastery fields from both legacy and current sessions."""
    record = dict(data)
    record["placement"] = tuple(record.get("placement", ()))
    if record.get("refresher_return") is not None:
        record["refresher_return"] = tuple(record["refresher_return"])

    def decode_mastery(value):
        if value is None:
            return None
        mastery = dict(value)
        for name in ("seen_problem_ids", "correct_problem_ids"):
            mastery[name] = tuple(mastery.get(name, ()))
        return MasteryState(**mastery)

    def decode_lessons(entries):
        progress = []
        for entry in entries:
            item = dict(entry)
            item["mastery"] = decode_mastery(item.get("mastery"))
            progress.append(LessonProgress(**item))
        return tuple(progress)

    record["mastery"] = decode_mastery(record.get("mastery"))
    record["lesson_progress"] = decode_lessons(record.get("lesson_progress", ()))
    subjects = []
    for entry in record.get("subject_progress", ()):
        item = dict(entry)
        item["placement"] = tuple(item.get("placement", ()))
        if item.get("refresher_return") is not None:
            item["refresher_return"] = tuple(item["refresher_return"])
        item["mastery"] = decode_mastery(item.get("mastery"))
        item["lesson_progress"] = decode_lessons(item.get("lesson_progress", ()))
        subjects.append(SubjectProgress(**item))
    record["subject_progress"] = tuple(subjects)
    return SeatState(**record)


@dataclass(frozen=True)
class SeatEvent:
    seat_id: str
    session_id: str
    event_id: str
    kind: str
    value: str = ""


@dataclass(frozen=True)
class PlayCommand:
    seat_id: str
    session_id: str
    playback_token: str
    kind: str
    audio_ref: str
    request_id: str | None = None


class SeatPort(Protocol):
    def play(self, command: PlayCommand) -> None: ...


@dataclass(frozen=True)
class TutorRequest:
    request_id: str
    seat_id: str
    session_id: str
    locale: Locale
    lesson_id: str
    pack_revision: str
    evidence: tuple[Span, ...]
    text: str = ""
    audio: bytes = b""


@dataclass(frozen=True)
class TutorResult:
    request: TutorRequest
    audio_ref: str
    reason: Literal["unclear", "out_of_lesson", "timeout", "unavailable", "busy"] | None = None


class ServiceError(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class ModelPorts(Protocol):
    def generate(self, source: Source, locales: tuple[Locale, ...]) -> LessonPackV1: ...
    def verify(self, pack: LessonPackV1) -> bool: ...
    def transcribe(self, audio: bytes, locale: Locale) -> str: ...
    def synthesize(self, text: str, locale: Locale) -> bytes: ...
    def hint(self, evidence: tuple[Span, ...], question: str, locale: Locale) -> str: ...
    def verify_hint(self, evidence: tuple[Span, ...], hint: str, locale: Locale) -> bool: ...
