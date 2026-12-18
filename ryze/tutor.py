"""Resolve one frozen help request against its current lesson evidence."""
from dataclasses import replace
from io import BytesIO
from uuid import uuid4
from time import monotonic

from .contracts import ModelPorts, ServiceError, TutorRequest, TutorResult
from .generation import MAX_AUDIO_BYTES, PackError, PackStore, _atomic_write, _json_bytes, _wav
from .local_services import MAX_HINT_CHARS, MAX_HINT_WORDS


def resolve(request: TutorRequest, ports: ModelPorts, store: PackStore, *,
            deadline: float | None = None, fallback_audio: str | None = None) -> TutorResult:
    result_request = replace(request, text="", audio=b"", evidence=())
    live = hasattr(ports, "resolve_hint")
    try:
        pack = (store.eligible(revision=request.pack_revision) if live
                else store.get_pack(request.pack_revision, require_eligible=False))
    except (PackError, OSError):
        return TutorResult(result_request, "", "unavailable")
    if (pack is None or pack.revision != request.pack_revision
            or (request.locale not in ("en", "es") and not (live and fallback_audio))):
        return TutorResult(result_request, "", "unavailable")
    try:
        lesson = pack.lesson(request.lesson_id)
    except StopIteration:
        return TutorResult(result_request, "", "unavailable")

    fallback = fallback_audio if fallback_audio is not None else lesson.hint.audio.get(request.locale)
    current_spans = {span for clip in (*lesson.clips, lesson.hint) for span in clip.evidence}
    if not request.evidence or not set(request.evidence) <= current_spans:
        return TutorResult(result_request, fallback, "out_of_lesson")
    try:
        if deadline is not None and monotonic() >= deadline:
            return TutorResult(result_request, fallback, "timeout")
        if request.audio and live:
            question = ports.transcribe(request.audio, request.locale, deadline=deadline).strip()
        else:
            question = (ports.transcribe(request.audio, request.locale) if request.audio else request.text).strip()
        if not question or len(question) > 500:
            return TutorResult(result_request, fallback, "unclear")
        if live:
            hint, provenance = ports.resolve_hint(request.evidence, question, request.locale, deadline=deadline)
            audio = ports.synthesize(hint, request.locale, deadline=deadline)
        else:
            hint = ports.hint(request.evidence, question, request.locale).strip()
            if (not hint or len(hint) > MAX_HINT_CHARS or len(hint.split()) > MAX_HINT_WORDS
                    or ports.verify_hint(request.evidence, hint, request.locale) is not True):
                return TutorResult(result_request, fallback, "out_of_lesson")
            audio = ports.synthesize(hint, request.locale)
        if not isinstance(audio, bytes) or len(audio) > MAX_AUDIO_BYTES:
            return TutorResult(result_request, fallback, "unavailable")
        _wav(BytesIO(audio))
        media = store.root / "tutor"
        media.mkdir(exist_ok=True)
        path = media / f"{uuid4().hex}.wav"
        _atomic_write(path, audio)
        if live:
            _atomic_write(path.with_suffix(".json"), _json_bytes({"provenance": provenance}))
        return TutorResult(result_request, path.relative_to(store.root).as_posix())
    except ServiceError as error:
        reason = error.reason if error.reason in ("unclear", "out_of_lesson", "timeout") else "unavailable"
        return TutorResult(result_request, fallback, reason)
    except (OSError, ValueError):
        return TutorResult(result_request, fallback, "unavailable")
