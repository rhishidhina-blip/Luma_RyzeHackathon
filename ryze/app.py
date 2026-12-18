"""Local composition root and facilitator HTTP endpoint."""
from dataclasses import asdict, replace
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, RLock
from time import monotonic
from urllib.parse import parse_qs
from uuid import uuid4
import html
import io
import json
import re
import struct
import wave

from .contracts import (GradeResult, SeatEvent, SeatState, ServiceError, SubjectProgress,
                        TutorRequest, TutorResult, decode_seat_state)
from .generation import MAX_AUDIO_BYTES, MAX_SOURCE_CHARS, PackError, PackStore
from .generation_options import GenerationOptions, current_options
from .learner import CONTROL_MESSAGES
from .queue import TutorQueue
from .seat import (CommandSeatPort, DeviceSeatPort, ScriptedSeatPort, SeatController,
                   _PRACTICE_PAUSE)


def _device_wav_16k(data):
    """Normalize a bounded WAV to mono 16 kHz PCM16 for the ESP32 TX bus."""
    with wave.open(io.BytesIO(data), "rb") as source:
        channels, width, rate, frames = (source.getnchannels(), source.getsampwidth(),
                                         source.getframerate(), source.getnframes())
        if channels not in (1, 2) or width not in (1, 2, 3, 4) or not 8000 <= rate <= 48000:
            raise ValueError("Device playback requires 8–48 kHz mono or stereo PCM WAV.")
        if frames <= 0 or frames > rate * 60:
            raise ValueError("Device playback WAV duration is outside the supported limit.")
        raw = source.readframes(frames)
    step = width * channels
    if len(raw) != frames * step:
        raise ValueError("Device playback WAV is truncated.")

    def sample(offset):
        chunk = raw[offset:offset + width]
        if width == 1:
            return (chunk[0] - 128) << 8
        value = int.from_bytes(chunk, "little", signed=True)
        return max(-32768, min(32767, value >> (8 * (width - 2))))

    if channels == 1 and width == 2 and rate == 16000:
        result = io.BytesIO()
        with wave.open(result, "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            target.writeframes(raw)
        return result.getvalue()
    mono = []
    for frame in range(frames):
        offset = frame * step
        value = sample(offset)
        if channels == 2:
            value = (value + sample(offset + width)) // 2
        mono.append(value)
    out_frames = max(1, round(frames * 16000 / rate))
    pcm = bytearray(out_frames * 2)
    for i in range(out_frames):
        position = i * rate / 16000
        left = min(int(position), frames - 1)
        right = min(left + 1, frames - 1)
        fraction = position - left
        value = round(mono[left] * (1 - fraction) + mono[right] * fraction)
        pcm[2 * i:2 * i + 2] = int(value).to_bytes(2, "little", signed=True)
    result = io.BytesIO()
    with wave.open(result, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16000)
        target.writeframes(pcm)
    return result.getvalue()


def _pcm16_levels(pcm):
    """Return bounded peak/RMS values without retaining or logging speech."""
    if not pcm or len(pcm) % 2:
        return 0, 0
    count = len(pcm) // 2
    peak = total = 0
    for (sample,) in struct.iter_unpack("<h", pcm):
        peak = max(peak, abs(sample))
        total += sample * sample
    return peak, round((total / count) ** 0.5)


def _delivery_preview(delivery, revision, labels):
    """Show learner-facing selected languages rather than the internal pack codec."""
    def questions_html(questions):
        rendered = '<ol>'
        for question in questions:
            rendered += '<li><p>' + html.escape(question['text']) + '</p><ul>'
            rendered += ''.join('<li>' + html.escape(option['id'] + '. ' + option['text']) + '</li>' for option in question['options'])
            rendered += '</ul><p>Answer key: ' + html.escape(question.get('key') or '') + '</p></li>'
        return rendered + '</ol>'

    locales = delivery.get("languages", [])
    rendered = '<h2>Prepared lesson languages: ' + html.escape(', '.join(labels.get(tag, tag) for tag in locales)) + '</h2>'
    for locale in locales:
        rendered += f'<section lang="{html.escape(locale, quote=True)}" dir="auto"><h2>{html.escape(labels.get(locale, locale))}</h2>'
        ref = delivery.get("samples", {}).get(locale)
        if ref:
            name = html.escape(Path(ref).name, quote=True)
            rendered += f'<audio controls preload="none" src="/sample/{revision}/{name}"></audio>'
        placement = delivery.get('placement', {}).get(locale, [])
        if placement:
            rendered += '<h3>Placement questions</h3>' + questions_html(placement)
        for lesson in delivery.get("lessons", {}).get(locale, []):
            rendered += '<h3>' + html.escape(lesson['title']) + '</h3>'
            rendered += ''.join('<p>' + html.escape(text) + '</p>' for text in lesson['clips'])
            rendered += '<p>Hint: ' + html.escape(lesson['hint']) + '</p>' + questions_html(lesson['questions'])
        rendered += '</section>'
    return rendered


class Laptop:
    def __init__(self, root, ports, resolve, *, scripted=True, playback=None,
                 device_mode=False, speaker_isolated=False, mic_check=False,
                 mic_check_show_transcript=False):
        self.store = PackStore(Path(root))
        from .source_library import SourceLibrary
        self.sources = SourceLibrary(root)
        self.store.root.mkdir(parents=True, exist_ok=True)
        self.ports = ports
        self.resolve = resolve
        self.scripted = scripted
        self.playback = playback
        self.device_mode = device_mode
        self.speaker_isolated = speaker_isolated
        self.mic_check = mic_check
        self.mic_check_show_transcript = mic_check_show_transcript
        self.mic_check_events = []
        self.mic_check_tutor_requests = set()
        self.audio_mode = "headphones"
        self.device_capture_lock = Lock()
        self.device_captures = {}
        self.device_capture_by_seat = {}
        self.device_controls_seen = {"A": [], "B": []}
        self.seats = {}
        self.sinks = {}
        self.timings = []
        self.lock = RLock()
        self.inference_lock = RLock()
        self.log_lock = Lock()
        self.flags = []
        self.audio_errors = {}
        self.recognizing = {}
        self.exhausted = {}
        self.replenishing = {}
        self.canonical_pack = None
        self.canonical_packs = {}
        self.queue = TutorQueue(self._resolve, self._deliver, on_event=self.log_event)
        self.state_file = self.store.root / "seats.json"

    def mic_check_record(self, seat_id, stage, **details):
        """Keep bounded, content-free diagnostics for the standalone mic check."""
        if not self.mic_check:
            return
        with self.lock:
            self.mic_check_events.append({"seat": seat_id, "stage": stage, **details})
            del self.mic_check_events[:-40]

    def _resolve(self, request):
        with self.inference_lock:
            return self.resolve(request, self.ports, self.store)

    def _deliver(self, result):
        with self.lock:
            seat = self.seats.get(result.request.seat_id)
            if seat and seat.deliver(result):
                if (self.mic_check and
                        result.request.request_id in self.mic_check_tutor_requests):
                    self.mic_check_tutor_requests.discard(result.request.request_id)
                    self.mic_check_record(result.request.seat_id, "tutor_result",
                                          generated=result.reason is None,
                                          reason=result.reason or "generated")
                if result.reason:
                    flag = (result.request.locale, result.request.lesson_id, result.reason)
                    self.flags.append(flag)
                    self.log_event(("review", *flag))
                self._save()

    def log_event(self, record):
        with self.log_lock, (self.store.root / "events.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(record) + "\n")

    def playback_started(self, command):
        if self.mic_check:
            self.mic_check_record(command.seat_id, "playback_started", kind=command.kind)
        if command.request_id:
            record = ("playback_start", command.seat_id, command.request_id, monotonic())
            self.timings.append(record)
            self.log_event(record)

    def playback_failed(self, command, error):
        with self.lock:
            seat = self.seats.get(command.seat_id)
            if seat and seat.state.session_id == command.session_id:
                self.audio_errors[command.seat_id] = type(error).__name__

    def playback_finished(self, command):
        with self.lock:
            seat = self.seats.get(command.seat_id)
            if seat and seat.dispatch(SeatEvent(command.seat_id, command.session_id, uuid4().hex,
                                               "clip_finished", command.playback_token)):
                if self.mic_check:
                    self.mic_check_record(command.seat_id, "playback_completed", kind=command.kind)
                self._save()
                self._replenish(seat)

    def _submit(self, request):
        pack = self.seats[request.seat_id].pack
        if self.mic_check and request.audio:
            self.mic_check_tutor_requests.add(request.request_id)
        audio = pack.lesson(request.lesson_id).hint.audio.get(request.locale)
        deadline = monotonic() + 60

        def resolve(request):
            with self.inference_lock:
                if self.scripted:
                    return self.resolve(request, self.ports, self.store)
                options = {"fallback_audio": audio} if request.locale not in {"en", "es"} else {}
                return self.resolve(request, self.ports, self.store, deadline=deadline, **options)

        if not self.queue.submit(request, resolve=resolve, expires=deadline,
                                 timeout=lambda: TutorResult(request, audio, "timeout")):
            self._deliver(TutorResult(request, audio, "busy"))
        return True

    def session_version(self, seat_id=None):
        with self.lock:
            states = {id: {"state": asdict(seat.state), "activity": seat.activity,
                           "recognizing": id in self.recognizing, "audio_error": self.audio_errors.get(id)}
                      for id, seat in self.seats.items() if seat_id is None or id == seat_id}
            return sha256(json.dumps(states, sort_keys=True).encode()).hexdigest()

    def _save(self):
        config = {id: dict(asdict(seat.state), pending_choice=None) for id, seat in self.seats.items()}
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(config), encoding="utf-8")
        tmp.replace(self.state_file)

    def _prompt(self, text, locale):
        folder = self.store.root / "prompts"
        folder.mkdir(exist_ok=True)
        fingerprint = getattr(self.ports, "audio_fingerprint", None)
        voice = fingerprint(locale) if fingerprint else "legacy"
        key = sha256(f"{voice}:{locale}:{text}".encode()).hexdigest()
        ref = f"prompts/{key}.wav"
        path = self.store.root / ref
        if not path.exists():
            pending = folder / f"{uuid4().hex}.tmp"
            try:
                with self.inference_lock:
                    pending.write_bytes(self.ports.synthesize(text, locale))
                pending.replace(path)
            finally:
                pending.unlink(missing_ok=True)
        return ref

    def _learner_pack(self):
        if self.scripted:
            return self.store.published()
        with self.inference_lock:
            return self.store.eligible(self.ports.verify)

    def _pack_for_seat(self, revision=None):
        if revision is None:
            return self._learner_pack()
        if self.scripted:
            return self.store.get_pack(revision, require_eligible=False)
        return self.store.eligible(self.ports.verify, revision=revision)

    def subject_options(self, locale="en"):
        options = []
        for pack in self.store.packs():
            lesson = pack.lessons[0]
            title = lesson.title.get(locale) if locale in {"en", "es"} else lesson.title.en
            options.append((pack.revision, f"{title} · {pack.revision[:6]}"))
        return tuple(options)

    @staticmethod
    def _subject_command(text, locale, options):
        normalized = " ".join(re.findall(r"[^\W_]+", text.casefold()))
        prefixes = {
            "en": ("switch subject to ", "change subject to ", "switch to ", "subject "),
            "es": ("cambiar materia a ", "cambiar a ", "materia "),
            "ta": ("பாடத்தை மாற்று ", "பாடம் "),
            "ar": ("غيّر المادة إلى ", "المادة "),
            "uk": ("змінити предмет на ", "предмет "),
        }.get(locale, ("switch subject to ", "change subject to ", "switch to ", "subject "))
        for prefix in prefixes:
            normalized_prefix = " ".join(re.findall(r"[^\W_]+", prefix.casefold()))
            if not normalized_prefix:
                continue
            marker = normalized_prefix + " "
            start = normalized.find(marker)
            if start < 0:
                continue
            requested = normalized[start + len(marker):].strip()
            for revision, label in options:
                title = label.rsplit(" · ", 1)[0]
                normalized_title = " ".join(re.findall(r"[^\W_]+", title.casefold()))
                if requested == normalized_title:
                    return revision
        return None

    def switch_subject(self, seat_id, revision):
        with self.lock:
            current = self.seats.get(seat_id)
            if current and current.state.pack_revision == revision:
                return current
            locale = current.state.locale if current else "en"
            progress = list(current.state.subject_progress if current else ())
            if current:
                state = current.state
                snapshot = SubjectProgress(
                    state.pack_revision, state.placement, state.lesson_id, state.next_clip_index,
                    state.refresher_return, state.mastery, state.lesson_progress,
                )
                progress = [item for item in progress if item.pack_revision != state.pack_revision]
                progress.append(snapshot)
            saved = next((item for item in progress if item.pack_revision == revision), None)
            progress = [item for item in progress if item.pack_revision != revision]
            if saved:
                restored = SeatState(
                    seat_id, uuid4().hex, locale, saved.pack_revision,
                    placement=saved.placement, lesson_id=saved.lesson_id,
                    next_clip_index=saved.next_clip_index,
                    refresher_return=saved.refresher_return, mastery=saved.mastery,
                    lesson_progress=saved.lesson_progress, subject_progress=tuple(progress),
                )
            else:
                restored = SeatState(seat_id, uuid4().hex, locale, revision,
                                     subject_progress=tuple(progress))
            return self.start(seat_id, locale, restored=restored, pack_revision=revision)

    def seat_languages(self):
        if self.scripted:
            return {"en": "English", "es": "Spanish"}
        return self.ports.seat_languages()

    def switch_language(self, seat_id, locale):
        with self.lock:
            seat = self.seats.get(seat_id)
            if seat and seat.state.locale == locale:
                return seat
            restored = replace(seat.state, locale=locale) if seat else None
            return self.start(seat_id, locale, restored=restored,
                              canonical_pack=self.canonical_packs.get(seat_id) if seat else None,
                              pack_revision=seat.state.pack_revision if seat else None)

    def start(self, seat_id, locale, *, restored=None, pack_revision=None, canonical_pack=None):
        with self.lock:
            if self.audio_mode == "speaker" and seat_id != "A":
                raise ValueError("Speaker mode supports seat A only, with one language.")
            pack = canonical_pack or self._pack_for_seat(pack_revision)
            if not pack:
                raise ValueError("Publish a pack before starting a seat.")
            if seat_id not in {"A", "B"}:
                raise ValueError("Select seat A or B.")
            if locale not in self.seat_languages():
                if not self.scripted:
                    self.ports._voice(locale)
                raise ValueError(f"Language {locale} is unavailable for this seat.")
            delivery = self.delivery(pack.revision)
            if delivery and locale not in delivery["languages"]:
                raise ValueError("This pack was prepared in " + ", ".join(delivery["languages"]) + ". Choose one of those languages.")
            self.canonical_pack = pack
            self.canonical_packs[seat_id] = pack
            messages = {}
            if locale not in {"en", "es"}:
                with self.inference_lock:
                    pack = self.ports.seat_content(pack, locale)
                    messages = self.ports.seat_messages((*CONTROL_MESSAGES, _PRACTICE_PAUSE), locale)
            self.audio_errors.pop(seat_id, None)
            self.recognizing.pop(seat_id, None)
            self.exhausted.pop(seat_id, None)
            self.replenishing.pop(seat_id, None)
            old_sink = self.sinks.get(seat_id)
            if old_sink and hasattr(old_sink, "close"):
                old_sink.close()
            def resolve_audio(ref):
                if ref.startswith("private:"):
                    from tempfile import NamedTemporaryFile

                    with self.inference_lock:
                        data = self.ports.synthesize(ref.removeprefix("private:"), locale)
                    with NamedTemporaryFile(suffix=".wav", delete=False) as audio:
                        audio.write(data)
                        return Path(audio.name)
                if ref.startswith(("prompt:", "localized:")):
                    ref = self._prompt(ref.partition(":")[2], locale)
                return self.store.root / ref

            sink = (DeviceSeatPort(self.playback_started, self.playback_finished) if self.device_mode
                    else ScriptedSeatPort(on_start=self.playback_started) if self.scripted
                    else CommandSeatPort(self.playback[seat_id], resolve_audio,
                                         self.playback_finished, on_start=self.playback_started,
                                         on_error=self.playback_failed))
            self.sinks[seat_id] = sink
            seat = SeatController(pack, seat_id, locale, sink,
                                  request_tutor=self._submit, restored=restored,
                                  messages=tuple(messages.items()))
            self.seats[seat_id] = seat
            seat.start()
            self._save()
            self._replenish(seat)
            return seat

    def restore(self):
        if not self.state_file.exists():
            return
        records = json.loads(self.state_file.read_text(encoding="utf-8"))
        for id, record in records.items():
            try:
                self.start(id, record["locale"], restored=decode_seat_state(record),
                           pack_revision=record["pack_revision"])
            except (PackError, ServiceError, ValueError):
                continue

    def end(self, seat_id):
        with self.lock:
            self.seats.pop(seat_id, None)
            self.recognizing.pop(seat_id, None)
            self.canonical_packs.pop(seat_id, None)
            self.exhausted.pop(seat_id, None)
            self.replenishing.pop(seat_id, None)
            sink = self.sinks.pop(seat_id, None)
            if sink and hasattr(sink, "close"):
                sink.close()
            self._save()

    def delivery(self, revision):
        path = self.store.root / "reviews" / revision / "delivery.json"
        return json.loads(path.read_text()) if path.exists() else None

    def prepare_delivery(self, pack, options, progress=None):
        """Prepare chosen languages before publication; keep canonical pack interfaces intact."""
        samples, lesson_views, placements = {}, {}, {}
        for locale in options.languages:
            if progress:
                progress(f"Preparing {locale} translation and spoken audio")
            localized = self.ports.seat_content(pack, locale) if locale not in {"en", "es"} else pack
            first = None
            lesson_views[locale] = [{"id": lesson.id, "title": lesson.title.get(locale),
                "clips": [clip.text.get(locale) for clip in lesson.clips], "hint": lesson.hint.text.get(locale),
                "questions": [{"id": item.id, "text": item.text.get(locale),
                    "options": [{"id": option.id, "text": option.text.get(locale)} for option in item.options],
                    "key": item.key} for assessment in getattr(localized, "assessments", ())
                    if assessment.lesson_id == lesson.id for item in assessment.items]}
                for lesson in localized.lessons]
            placements[locale] = [{"id": q.id, "text": q.text.get(locale), "key": q.key,
                "options": [{"id": option.id, "text": option.text.get(locale)} for option in q.options]}
                for q in localized.placement]
            for lesson in localized.lessons:
                for clip in (*lesson.clips, lesson.hint):
                    ref = clip.audio.get(locale)
                    if ref.startswith("localized:"):
                        ref = self._prompt(ref.partition(":")[2], locale)
                    if first is None:
                        first = ref
            for assessment in getattr(localized, "assessments", ()):
                for item in assessment.items:
                    if item.audio and item.audio.get(locale).startswith("localized:"):
                        self._prompt(item.audio.get(locale).partition(":")[2], locale)
            # Samples stay in the existing bounded review-audio route.
            sample = self.store.root / "media" / pack.revision / f"delivery-{locale}.wav"
            sample.write_bytes((self.store.root / first).read_bytes())
            samples[locale] = sample.relative_to(self.store.root).as_posix()
        record = dict(asdict(options), samples=samples, lessons=lesson_views, placement=placements)
        from .generation import _atomic_write, _json_bytes
        _atomic_write(self.store.root / "reviews" / pack.revision / "delivery.json", _json_bytes(record))
        return record

    def import_text(self, text, automatic, *, generation_timeout=None, progress=None, options=None):
        started = monotonic()
        with self.lock:
            if self.seats:
                raise ValueError("End both seats before importing a pack.")
            with self.inference_lock:
                if options is None:
                    return self.store.import_text(text, self.ports, approve=automatic,
                                                  generation_timeout=generation_timeout, progress=progress)
                if self.audio_mode == "speaker" and len(options.languages) != 1:
                    raise ValueError("Speaker mode requires exactly one lesson language.")
                if any(locale not in self.seat_languages() for locale in options.languages):
                    raise ValueError("A selected language has no usable local voice.")
                scope = current_options.set(options)
                try:
                    report = self.store.import_text(text, self.ports, approve=False,
                        generation_timeout=generation_timeout, progress=progress)
                    if report.status == "preview":
                        marker = self.store.root / "reviews" / report.review_id / "verified.sha256"
                        verified = marker.read_bytes()
                        # A crash during selected-language preparation must leave
                        # a held review, rather than an approvable partial delivery.
                        marker.unlink()
                        try:
                            self.prepare_delivery(report.pack, options, progress)
                            marker.write_bytes(verified)
                            if automatic:
                                self.store.approve(report.review_id)
                                report = replace(report, status="published")
                        except (ServiceError, ValueError, OSError) as error:
                            marker.unlink(missing_ok=True)
                            report = replace(report, status="invalid", error=f"Selected-language preparation failed: {error}")
                        report = replace(report, elapsed_seconds=monotonic() - started)
                        self.store._record(self.store.root / "reviews" / report.review_id, report)
                    return report
                finally:
                    current_options.reset(scope)

    def event(self, seat_id, kind, value="", *, audio=b""):
        with self.lock:
            seat = self.seats[seat_id]
            event = SeatEvent(seat_id, seat.state.session_id, uuid4().hex, kind, value)
            if kind == "practice_retry":
                if not self.can_retry_practice(seat):
                    return False
                self.exhausted.pop(seat_id)
                self._replenish(seat)
                return True
            if kind == "help":
                changed = seat.request_help(event, text=value, audio=audio)
            elif kind == "confirm" and (answer := seat.begin_grade(event)) is not None:
                self._submit_grade(seat, event, *answer)
                changed = True
            else:
                changed = seat.dispatch(event)
            self._save()
            self._replenish(seat)
            return changed

    def _submit_grade(self, seat, event, item, response):
        state = seat.state
        request = TutorRequest(event.event_id, state.seat_id, state.session_id, state.locale,
                               state.lesson_id, state.pack_revision, item.evidence)
        deadline = monotonic() + 60

        def grade(_):
            try:
                with self.inference_lock:
                    return self.ports.grade(item, response, state.locale, deadline=deadline)
            except (AttributeError, ServiceError):
                return GradeResult("uncertain", reason="unavailable")

        def deliver(result):
            with self.lock:
                if self.seats.get(state.seat_id) is seat and seat.finish_grade(state.session_id, item, result):
                    if result.reason:
                        flag = (state.locale, state.lesson_id, result.reason)
                        self.flags.append(flag)
                        self.log_event(("review", *flag))
                    self._save()
                    self._replenish(seat)

        if not self.queue.submit(request, resolve=grade, deliver=deliver, expires=deadline,
                                 timeout=lambda: GradeResult("uncertain", reason="timeout")):
            deliver(GradeResult("uncertain", reason="busy"))

    def can_retry_practice(self, seat):
        state = seat.state
        return (seat.needs_item()
                and self.exhausted.get(state.seat_id) == (state.session_id, state.mastery))

    def _replenish(self, seat):
        state = seat.state
        if self.exhausted.get(state.seat_id) != (state.session_id, state.mastery):
            self.exhausted.pop(state.seat_id, None)
        if (not seat.needs_item() or state.seat_id in self.replenishing
                or self.can_retry_practice(seat)):
            return
        request = TutorRequest(uuid4().hex, state.seat_id, state.session_id, state.locale,
                               state.lesson_id, state.pack_revision, ())
        deadline = monotonic() + 60
        self.exhausted.pop(state.seat_id, None)
        self.replenishing[state.seat_id] = request.request_id
        pack = seat.pack if state.locale in {"en", "es"} else self.canonical_packs[state.seat_id]

        def replenish(_):
            try:
                with self.inference_lock:
                    item = self.ports.replenish(pack, state.lesson_id, state.mastery.seen_problem_ids,
                                                deadline=deadline)
                    if state.locale not in {"en", "es"} and item is not None:
                        item = self.ports.seat_content(item, state.locale, deadline=deadline)
                    return item
            except (AttributeError, ServiceError, ValueError):
                return None

        def deliver(item):
            with self.lock:
                if self.replenishing.get(state.seat_id) != request.request_id:
                    return
                self.replenishing.pop(state.seat_id)
                if seat.state != state:
                    self._replenish(seat)
                    return
                if not seat.supply_item(state, item):
                    self.exhausted[state.seat_id] = state.session_id, state.mastery
                    flag = (state.locale, state.lesson_id, "assessment_exhausted")
                    self.flags.append(flag)
                    self.log_event(("review", *flag))
                self._save()

        if not self.queue.submit(request, resolve=replenish, deliver=deliver, expires=deadline,
                                 timeout=lambda: None):
            deliver(None)

    def speech_choice(self, seat_id, audio):
        with self.lock:
            seat = self.seats[seat_id]
            state = seat.state
            practice_item = seat.practice_item
            subjects = self.subject_options(state.locale)
            can_switch_subject = state.lesson_id is not None and len(subjects) > 1
            if not audio or len(audio) > 1_000_000 or not (
                    seat.choices or seat.practice_item or can_switch_subject):
                return False
            event = SeatEvent(seat_id, state.session_id, uuid4().hex, "recognized")
            request = TutorRequest(event.event_id, seat_id, state.session_id, state.locale,
                                   state.lesson_id or "", state.pack_revision, ())
            deadline = monotonic() + 60

            def transcribe(_):
                try:
                    with self.inference_lock:
                        if self.scripted:
                            return self.ports.transcribe(audio, state.locale)
                        return self.ports.transcribe(audio, state.locale, deadline=deadline)
                except ServiceError:
                    return ""

            def deliver(response):
                with self.lock:
                    if self.recognizing.get(seat_id) == event.event_id:
                        self.recognizing.pop(seat_id, None)
                    if self.seats.get(seat_id) is seat and seat.state == state:
                        revision = self._subject_command(response, state.locale, subjects)
                        if revision:
                            self.switch_subject(seat_id, revision)
                            self._save()
                        elif seat.dispatch(SeatEvent(seat_id, state.session_id, event.event_id,
                                                     "recognized", response)):
                            if self.mic_check and state.mastery:
                                selected = seat.state.pending_choice
                                self.mic_check_record(
                                    seat_id, "answer_match",
                                    recognized=bool(response.strip()),
                                    matched=selected is not None,
                                    correct=(selected == practice_item.key)
                                    if practice_item and practice_item.kind == "mcq" else None,
                                    **({"transcript": response} if self.mic_check_show_transcript else {}),
                                )
                            self._save()

            self.recognizing[seat_id] = event.event_id
            accepted = self.queue.submit(request, resolve=transcribe, deliver=deliver,
                                         expires=deadline, timeout=lambda: "")
            if not accepted:
                self.recognizing.pop(seat_id, None)
            return accepted

    def device_session(self, seat_id):
        with self.lock:
            seat = self.seats.get(seat_id)
            return seat.state.session_id if seat else ""

    def device_audio(self, seat_id, session_id):
        with self.lock:
            seat = self.seats.get(seat_id)
            sink = self.sinks.get(seat_id)
            if not seat or seat.state.session_id != session_id or not isinstance(sink, DeviceSeatPort):
                return None
            command = sink.current() or sink.take(session_id)
            if not command:
                return None
            ref = command.audio_ref
            if ref.startswith("private:"):
                with self.inference_lock:
                    data = self.ports.synthesize(ref.removeprefix("private:"), seat.state.locale)
            else:
                if ref.startswith(("prompt:", "localized:")):
                    ref = self._prompt(ref.partition(":")[2], seat.state.locale)
                try:
                    data = (self.store.root / ref).read_bytes()
                except OSError:
                    sink.complete(session_id, command.playback_token)
                    return None
            if not data or len(data) > MAX_AUDIO_BYTES:
                sink.complete(session_id, command.playback_token)
                return None
            return command, data

    def device_complete(self, seat_id, session_id, playback_token):
        with self.lock:
            sink = self.sinks.get(seat_id)
            seat = self.seats.get(seat_id)
            if (not seat or seat.state.session_id != session_id
                    or not isinstance(sink, DeviceSeatPort)):
                return False
            return sink.complete(session_id, playback_token)

    def device_control(self, seat_id, session_id, action, event_id=""):
        with self.lock:
            seat = self.seats.get(seat_id)
            sink = self.sinks.get(seat_id)
            if (not seat or seat.state.session_id != session_id
                    or not isinstance(sink, DeviceSeatPort)):
                return False
            seen = self.device_controls_seen[seat_id]
            if event_id:
                if not re.fullmatch(r"[a-f0-9]{32}", event_id):
                    return False
                if event_id in seen:
                    return True
            if action == "replay":
                accepted = sink.replay(session_id)
            elif action == "next":
                command = sink.current() or sink.take(session_id)
                if not command:
                    accepted = self.event(seat_id, "confirm") if seat.can_confirm else False
                else:
                    accepted = sink.complete(session_id, command.playback_token)
            else:
                return False
            if accepted and event_id:
                seen.append(event_id)
                del seen[:-128]
            return accepted

    def close(self):
        self.queue.close()
        for sink in self.sinks.values():
            if hasattr(sink, "close"):
                sink.close()


def serve(laptop, port, *, host="127.0.0.1", device_token="", speaker_isolated=False):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/device/"):
                self.device_get()
                return
            try:
                self.check_local()
            except ValueError as error:
                self.reply(f"<p>{html.escape(str(error))}</p>", 400)
                return
            if self.path.startswith("/session-status"):
                query = parse_qs(self.path.partition("?")[2])
                seat = query.get("seat", [None])[0]
                if seat not in {None, "A", "B"}:
                    self.source_json({"error": "Unknown seat."}, 400)
                else:
                    self.source_json({"version": laptop.session_version(seat)})
                return
            if self.path.startswith("/sources/review/"):
                revision = self.path.rsplit("/", 1)[1]
                if not re.fullmatch(r"[a-f0-9]{32}", revision):
                    self.reply("<p>Invalid review.</p>", 400)
                    return
                try:
                    review = laptop.store.root / "reviews" / revision
                    manifest = json.loads((review / "manifest.json").read_text())
                    mapping_path = review / "source-map.json"
                    mapping = (json.loads(mapping_path.read_text()) if mapping_path.exists()
                               else {"sources": manifest["sources"]})
                    samples = ""
                    delivery = laptop.delivery(revision)
                    sample_refs = delivery["samples"] if delivery else manifest["lessons"][0]["clips"][0]["audio"]
                    for locale, ref in sample_refs.items():
                        name = html.escape(Path(ref).name, quote=True)
                        samples += f'<p>{html.escape(locale)} <audio controls src="/sample/{revision}/{name}"></audio></p>'
                    content = html.escape(json.dumps({"source": mapping, "selected_languages": delivery, "pack": manifest}, ensure_ascii=False, indent=2))
                    self.reply(f'<h1>Lesson preview</h1>{_delivery_preview(delivery, revision, laptop.seat_languages()) if delivery else samples}<details><summary>Technical pack details</summary><pre>{content}</pre></details>'
                        f'<form method="post" action="/facilitator"><button name="action" value="approve {revision}">'
                        'Approve validated preview</button></form><p>After approval, choose a language and start the lesson on seat A or B in Educator studio. Preview audio plays on this browser only.</p><a href="/facilitator">Back</a>')
                except (OSError, ValueError, KeyError, IndexError):
                    self.reply("<p>Review unavailable.</p>", 404)
                return
            if self.path.startswith("/sources"):
                try:
                    if self.path == "/sources/curricula":
                        self.source_json(laptop.sources.curricula())
                    elif self.path == "/sources":
                        self.source_json(laptop.sources.list())
                    elif self.path.startswith("/sources/job/"):
                        self.source_json(laptop.sources.status(self.path.rsplit("/", 1)[1]))
                    else:
                        self.source_json(laptop.sources.get(self.path.rsplit("/", 1)[1]))
                except (ValueError, OSError) as error:
                    self.source_json({"error": str(error)}, 400)
                return
            if self.path.startswith("/sample/"):
                match = re.fullmatch(r"/sample/([a-f0-9]{32})/([A-Za-z0-9_-]+[.]wav)", self.path)
                if not match:
                    self.reply("<p>Sample unavailable.</p>", 404)
                    return
                revision, name = match.groups()
                path = laptop.store.root / "media" / revision / name
                try:
                    with path.open("rb") as audio:
                        data = audio.read(MAX_AUDIO_BYTES + 1)
                except OSError:
                    data = b""
                if not data or len(data) > MAX_AUDIO_BYTES:
                    self.reply("<p>Sample unavailable.</p>", 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if re.fullmatch(r"/static/demo/(?:languages[.]json|(?:en|es|ta|ar|uk)[.]wav)", self.path):
                asset = Path(__file__).resolve().parent.parent / self.path.lstrip("/")
                try:
                    data = asset.read_bytes()
                except OSError:
                    self.reply("<p>Prepared audio is unavailable.</p>", 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8" if asset.suffix == ".json" else "audio/wav")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path == "/static/luma-logo.png":
                logo = Path(__file__).resolve().parent.parent / "static" / "luma-logo.png"
                try:
                    data = logo.read_bytes()
                except OSError:
                    self.reply("<p>Logo unavailable.</p>", 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path in {"/static/luma.css", "/static/luma.js", "/static/sources.js", "/static/app.css"}:
                asset = Path(__file__).resolve().parent.parent / "static" / self.path.rsplit("/", 1)[1]
                try:
                    data = asset.read_bytes()
                except OSError:
                    self.reply("<p>Asset unavailable.</p>", 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/css" if asset.suffix == ".css" else "text/javascript")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            route, _, query = self.path.partition("?")
            selected = parse_qs(query).get("seat", [None])[0]
            if route == "/" and selected in {"A", "B"}:
                self.send_response(303)
                self.send_header("Location", f"/learner?seat={selected}")
                self.end_headers()
                return
            if route == "/":
                self.home()
                return
            if route not in {"/learner", "/facilitator"}:
                self.reply("<p>Page unavailable.</p>", 404)
                return
            self.controls(route, selected)

        def controls(self, route, selected):
            facilitator = route == "/facilitator"
            seats = (selected,) if not facilitator and selected in {"A", "B"} else ("A", "B")
            with laptop.lock:
                sections = []
                languages = laptop.seat_languages()
                has_pack = laptop.store.published() is not None
                for id in seats:
                    if laptop.audio_mode == "speaker" and id == "B":
                        continue
                    seat = laptop.seats.get(id)
                    state = seat.state if seat else None
                    active_pack = laptop.canonical_packs.get(id) or laptop.store.published()
                    delivery = laptop.delivery(active_pack.revision) if active_pack else None
                    language_buttons = "".join(
                        f'<button{" disabled" if not has_pack else ""} name="action" value="{id} {locale}">'
                        f'Start {html.escape(label)}</button>' if seat is None else
                        f'<button name="action" value="{id} language {locale}">'
                        f'{html.escape(label)}</button>'
                        for locale, label in languages.items()
                        if not delivery or locale in delivery["languages"]
                        if seat is None or locale != seat.state.locale
                    )
                    if seat is None:
                        # Offer archived subjects in their prepared languages, independently
                        # of the currently published pack's language restrictions.
                        for archived in laptop.store.packs():
                            if active_pack and archived.revision == active_pack.revision:
                                continue
                            prepared = laptop.delivery(archived.revision)
                            if not prepared:
                                continue
                            for locale, label in languages.items():
                                if locale not in prepared["languages"]:
                                    continue
                                title = prepared.get("lessons", {}).get(locale, [{}])[0].get("title") or archived.lessons[0].title.en
                                language_buttons += (f'<button name="action" value="{id} start-pack {archived.revision} {locale}">'
                                    f'Start {html.escape(label)} · {html.escape(title)}</button>')
                    subject_buttons = ""
                    if seat:
                        subject_buttons = "".join(
                            f'<button name="action" value="{id} subject {revision}">'
                            f'Subject: {html.escape(label)}</button>'
                            for revision, label in laptop.subject_options(state.locale)
                            if revision != seat.state.pack_revision
                        )
                    if seat:
                        summary = f"{state.locale.upper()} · {state.lesson_id or 'Placement or lesson menu'}"
                        if id in laptop.audio_errors:
                            summary += f" · Audio player failed ({laptop.audio_errors[id]})"
                        summary += " · " + ("Recognizing speech locally" if id in laptop.recognizing else seat.activity)
                        status = html.escape(summary)
                        prompt = ""
                        controls = [("confirm", "Confirm"), ("cancel", "Cancel"),
                                    ("help", "Ask"), ("refresher", "Refresher")]
                        if state.lesson_id:
                            controls.append(("menu", {
                                "en": "Lessons", "es": "Lecciones", "ta": "பாடங்கள்",
                                "ar": "الدروس", "uk": "Уроки",
                            }.get(state.locale, "Lessons")))
                        item = seat.practice_item
                        if item:
                            prompt = f'<p lang="{state.locale}" dir="auto">{html.escape(item.text.get(state.locale))}</p>'
                            controls.append(("practice_hint", "Practice hint"))
                            if item.kind == "free_response":
                                controls.append(("response", "Read back answer"))
                        if laptop.can_retry_practice(seat):
                            label = "Reintentar práctica" if state.locale == "es" else "Retry practice"
                            controls.append(("practice_retry", label))
                        if state.mastery and state.mastery.complete:
                            summary += " · Lesson complete"
                            status = html.escape(summary)
                        if laptop.scripted:
                            controls += [("recognized", "Simulate speech"), ("finish", "Finish clip")]
                            commands = laptop.sinks[id].commands
                            current = commands[-1] if commands else None
                            if current and current.kind == "prompt" and current.playback_token == state.playback_token:
                                text = html.escape(current.audio_ref.removeprefix("prompt:"))
                                prompt = f"<p>{text}</p>"
                        options = "".join(
                            f'<button lang="{state.locale}" dir="auto" name="action" value="{id} choose {html.escape(key, quote=True)}">'
                            f'{html.escape(label)}</button>' for key, label in seat.choices
                        )
                        speech = (f'<label>Speech WAV <input type="file" id="speech-{id}" accept=".wav"></label>'
                                  f'<button type="button" onclick="upload(&quot;{id}&quot;,&quot;choice&quot;)">Use speech for choice</button>'
                                  f'<button type="button" onclick="upload(&quot;{id}&quot;,&quot;help&quot;)">Use speech for help</button>')

                        sections.append(f'<section><h2>Seat {id}</h2><p>{status}</p>{language_buttons}{subject_buttons}{prompt}{options}{speech}'
                                        f'<button name="action" value="{id} end">End seat</button>'
                                        f'<input name="{id}_value" aria-label="Seat {id} question or answer">'
                                        + "".join(f'<button name="action" value="{id} {kind}"' +
                                                  (' disabled' if (kind == "confirm" and not seat.can_confirm) or
                                                   (kind == "cancel" and state.pending_choice is None) or
                                                   (kind in {"help", "refresher"} and not state.lesson_id) else '') +
                                                  f'>{label}</button>'
                                                  for kind, label in controls) + "</section>")
                    else:
                        sections.append(f'<section><h2>Seat {id}</h2>{language_buttons}</section>')
                flags = html.escape(str(laptop.flags[-10:]))
            heading = "<h1>Learner seats</h1><p class=page-intro>Choose a language for each seat. Progress is saved locally.</p>"
            source_form = ""
            if not has_pack:
                heading += '<p class="empty-state">No lesson is published yet. Open Educator studio, add source material, preview the lesson and approve it before starting a seat.</p>'
            if facilitator:
                heading = f"<h1>Facilitator studio</h1><p class=page-intro>Import material, review the lesson, then start learner sessions.</p><details><summary>Recent review flags</summary><p>{flags}</p></details>"
                transport = (f'<p role="status">ESP32 audio bridge: port {self.server.server_port}. '
                             + ('Ready for private playback.' if laptop.speaker_isolated else
                                'Audio blocked: restart with --speaker-isolated only after physically isolating the speaker.')
                             + ' Choose a language under each seat to start playback.</p>'
                             if laptop.device_mode else '<p role="status">Local laptop playback mode. Set RYZE_DEVICE_TOKEN and restart to enable ESP32 playback.</p>')
                heading += transport
                heading += ('<section><h2>Audio output</h2><p>Stop playback before changing the physical speaker switch. '
                            'Speaker mode: unplug headphones, connect speaker; one seat and one language. '
                            'Headphones: physically isolate speaker; independent seats.</p>'
                            f'<p>Current mode: {laptop.audio_mode}</p>'
                            '<form method="post" action="/facilitator"><button name="action" value="output speaker">'
                            'Confirm speaker connected, headphones unplugged</button>'
                            '<button name="action" value="output headphones">Confirm speaker isolated — headphones</button></form></section>')
                language_choices = "".join(
                    f'<label><input type="{"radio" if laptop.audio_mode == "speaker" else "checkbox"}" name="languages" value="{tag}"' +
                    (' checked' if tag == 'en' else '') + f'> {html.escape(label)}</label>'
                    for tag, label in laptop.seat_languages().items())
                settings = (f'<fieldset id="lesson-generation-settings" data-audio-mode="{laptop.audio_mode}"><legend>Lesson output languages and settings</legend>'
                    '<p>Choose the languages learners will hear, separately from the uploaded document language. Speaker: one language; headphones: one or more.</p>'
                    + language_choices + '<p id="lesson-language-summary" role="status"></p><label>Initial practice questions per lesson <select id="question-mode" name="questions">'
                    '<option value="light">Light · 2 questions</option><option value="standard" selected>Standard · 3 questions</option>'
                    '<option value="extended">Extended · 5 questions</option></select></label>'
                    '<label>Approximate spoken lesson length <select id="lesson-length" name="length">'
                    '<option value="source">Fit the source</option><option value="brief">Brief · 30–60 seconds</option>'
                    '<option value="regular">Regular · 1–2 minutes</option><option value="detailed">Detailed · 2–3 minutes</option>'
                    '</select></label><p>Mastery requires 2–3 independent correct answers; mistakes may require fresh questions. Length is a target, excluding practice and hints. Short sources may produce shorter lessons; unsupported questions are rejected.</p></fieldset>')
                source_form = ('<section><h2>Lesson source</h2><form id="lesson-generation-form" method="post" action="/facilitator">'
                               + settings + '<p class=page-intro>Quick text preview: up to 12,000 characters. For scans, images, large files or multiple documents, use Source library below.</p><label>Source <textarea id="source" name="source" maxlength="12000">'
                               '</textarea></label><label>Load .txt or .pdf <input type="file" '
                               'accept=".txt,.pdf,text/plain,application/pdf" onchange="loadSource(this)"></label>'
                               '<p>AI validation can miss content errors. Preview the lesson, questions and answer keys before using a pack with learners.</p>'
                               '<button name="action" value="preview">Preview</button>'
                               '<button name="action" value="publish">Auto-publish</button></form></section>'
                               '<section><h2>Source library</h2><p>Import documents, review extraction, then generate a sequence of lesson previews.</p>'
                               '<label>Uploaded document language (input only) <select id="source-language">'
                               '<option value="en">English</option><option value="es">Spanish</option>'
                               '<option value="ta">Tamil</option><option value="ar">Arabic</option>'
                               '<option value="uk">Ukrainian</option></select></label>'
                               '<input id="source-files" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.docx,.txt,.md,.markdown">'
                               '<button type="button" onclick="sourceFiles()">Upload documents</button>'
                               '<button type="button" onclick="sourcePaste()">Save pasted text above</button>'
                               '<progress id="source-progress" max="100" value="0"></progress>'
                               '<p id="source-status" role="status">No source operation is running.</p><div id="source-list"></div>'
                               '<button type="button" onclick="sourceGenerate()">Generate selected sources in order</button>'
                               '<div id="source-results"></div></section><script src="/static/sources.js" defer></script>')
            refresh = (f'<div id="session-watch" data-version="{laptop.session_version(selected if selected in {"A", "B"} else None)}" hidden></div>'
                       if not facilitator and laptop.seats else '')
            self.reply(heading + refresh + source_form + f'<form method="post" action="{route}">' 
                       + "".join(sections) + """</form><script>
                       async function loadSource(input) {
                           const file = input.files[0];
                           if (!file) return;
                           if (file.name.toLowerCase().endsWith(".pdf")) {
                               if (file.size > 5 * 1024 * 1024) {
                                   alert("Choose a PDF up to 5 MB.");
                                   return;
                               }
                               window.setLumaBusy?.("Extracting PDF text locally…");
                               try {
                               const response = await fetch("/source/pdf", {
                                   method: "POST", body: file,
                                   headers: {"Content-Type": "application/pdf"}
                               });
                               const text = await response.text();
                               if (response.ok) {
                                   document.getElementById("source").value = text;
                                   const warnings = JSON.parse(response.headers.get("X-Luma-Extraction-Warnings") || "[]");
                                   if (warnings.length) alert(warnings.join("\\n"));
                               } else alert(text);
                               } catch { alert("PDF loading failed. Try the Source library below."); }
                               finally { window.setLumaBusy?.(""); }
                               return;
                           }
                           if (!file.name.toLowerCase().endsWith(".txt") || file.size > 48000) {
                               alert("Choose a .txt file up to 48 KB.");
                               return;
                           }
                           const text = await file.text();
                           if (text.length > 12000) {
                               alert("Use Source library below to split documents longer than 12,000 characters.");
                               return;
                           }
                           document.getElementById("source").value = text;
                       }
                       async function upload(seat, kind) {
                           const file = document.getElementById("speech-" + seat).files[0];
                           if (!file) return;
                           window.setLumaBusy?.("Sending speech to the local model…");
                           try {
                               const response = await fetch("/speech/" + seat + "/" + kind,
                                   {method: "POST", body: file, headers: {"Content-Type": "audio/wav"}});
                               if (response.ok) location.reload();
                               else alert(await response.text());
                           } catch {
                               alert("Speech upload failed. Check the local app connection and retry.");
                           } finally { window.setLumaBusy?.(""); }
                       }
                       </script>""")

        def do_POST(self):
            if self.path.startswith("/device/"):
                self.device_post()
                return
            try:
                self.check_local()
                length = int(self.headers["Content-Length"])
                if self.path.startswith("/sources/"):
                    self.source_post(length)
                    return
                if self.path == "/source/pdf":
                    from .pdf_import import MAX_PDF_BYTES

                    if not 0 < length <= MAX_PDF_BYTES or self.headers.get_content_type() != "application/pdf":
                        raise ValueError("Upload a PDF file up to 5 MB.")
                    extracted = laptop.sources.ingestion.extract("source.pdf", self.rfile.read(length), "en")
                    if not extracted["text"] or len(extracted["text"]) > MAX_SOURCE_CHARS:
                        raise ValueError("Use Source library to review empty scans or split large PDF documents.")
                    text = extracted["text"].encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    warnings = extracted["warnings"][:5]
                    if len(extracted["warnings"]) > 5:
                        warnings = [*warnings, "More warnings are available through Source library. Review the original document."]
                    self.send_header("X-Luma-Extraction-Warnings", json.dumps(warnings, ensure_ascii=True))
                    self.send_header("Content-Length", str(len(text)))
                    self.end_headers()
                    self.wfile.write(text)
                    return
                if self.path.startswith("/speech/"):
                    _, _, seat, kind = self.path.split("/")
                    if seat not in {"A", "B"} or kind not in {"choice", "help"}:
                        raise ValueError("Unknown speech endpoint.")
                    if not 0 < length <= 1_000_000 or self.headers.get_content_type() != "audio/wav":
                        raise ValueError("Upload one WAV file of up to 1 MB.")
                    audio = self.rfile.read(length)
                    accepted = (laptop.speech_choice(seat, audio) if kind == "choice"
                                else laptop.event(seat, "help", audio=audio))
                    if not accepted:
                        raise ValueError("The seat is not ready for this speech input.")
                    self.send_response(204)
                    self.end_headers()
                    return
                if not 0 <= length <= 200_000:
                    raise ValueError("Request is too large.")
                fields = parse_qs(self.rfile.read(length).decode())
                action = fields["action"][0]
                if action in {"preview", "publish"}:
                    options = GenerationOptions.from_data({"questions": fields.get("questions", ["standard"])[0],
                        "length": fields.get("length", ["source"])[0], "languages": fields.get("languages", [])})
                    report = laptop.import_text(fields.get("source", [""])[0], action == "publish", options=options)
                    message = html.escape(json.dumps({"result": asdict(report), "selected_languages": laptop.delivery(report.review_id)}, ensure_ascii=False, indent=2))
                    approval = ""
                    if report.status == "preview":
                        key = html.escape(report.review_id, quote=True)
                        approval = (f'<form method="post" action="/facilitator"><button name="action" value="approve {key}">'
                                    'Approve validated preview</button></form>')
                    samples = ""
                    if report.pack:
                        clip = report.pack.lessons[0].clips[0]
                        delivery = laptop.delivery(report.review_id)
                        refs = delivery["samples"] if delivery else {locale: clip.audio.get(locale) for locale in ("en", "es")}
                        for locale, ref in refs.items():
                            name = html.escape(Path(ref).name, quote=True)
                            samples += (f'<p>{locale.upper()} sample <audio controls preload="none" '
                                        f'src="/sample/{report.review_id}/{name}"></audio></p>')
                    if report.pack and delivery:
                        samples = _delivery_preview(delivery, report.review_id, laptop.seat_languages())
                    self.reply(f"{samples}<details><summary>Technical pack details</summary><pre>{message}</pre></details>{approval}<p>Preview samples play in this browser. Approve the pack, then choose each seat’s language to start ESP32 playback.</p><a href='/facilitator'>Assign languages and start seats</a>")
                    return
                destination = "/facilitator"
                if action.startswith("output "):
                    mode = action.split()[1]
                    if mode not in {"speaker", "headphones"}:
                        raise ValueError("Unknown audio mode.")
                    with laptop.lock:
                        if laptop.seats and mode != laptop.audio_mode:
                            raise ValueError("End all learner sessions before switching audio mode.")
                        laptop.audio_mode = mode
                        laptop.speaker_isolated = mode == "headphones"
                        self.server.speaker_isolated = laptop.speaker_isolated
                elif action.startswith("approve "):
                    with laptop.lock:
                        if laptop.seats:
                            raise ValueError("End both seats before approval.")
                        laptop.store.approve(action.split()[1])
                else:
                    id, kind, *choice = action.split()
                    if id not in {"A", "B"}:
                        raise ValueError("Select seat A or B.")
                    if self.path.partition("?")[0] != "/facilitator":
                        destination = f"/learner?seat={id}"
                    if kind in laptop.seat_languages():
                        laptop.start(id, kind)
                    elif kind == "start-pack" and len(choice) == 2:
                        if id in laptop.seats:
                            raise ValueError("End this seat before starting a different pack.")
                        laptop.start(id, choice[1], pack_revision=choice[0])
                    elif kind == "language" and len(choice) == 1:
                        laptop.switch_language(id, choice[0])
                    elif kind == "subject" and len(choice) == 1:
                        laptop.switch_subject(id, choice[0])
                    elif kind == "choose" and len(choice) == 1:
                        laptop.event(id, "button", choice[0])
                    elif kind == "end":
                        laptop.end(id)
                    else:
                        with laptop.lock:
                            value = fields.get(f"{id}_value", [""])[0]
                            if kind == "finish":
                                if not laptop.scripted:
                                    raise ValueError("The audio player completes live clips.")
                                kind = "clip_finished"
                                value = laptop.seats[id].state.playback_token or ""
                            laptop.event(id, kind, value)
                self.send_response(303)
                self.send_header("Location", destination)
                self.end_headers()
            except (KeyError, TypeError, ServiceError, ValueError, RuntimeError, OSError) as error:
                if self.path.startswith("/sources/"):
                    self.source_json({"error": str(error)}, 400)
                else:
                    self.reply(f"<p>{html.escape(str(error))}</p>", 400)

        def source_json(self, value, status=200):
            data = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def source_post(self, length):
            from .ingestion import MAX_UPLOAD_BYTES
            from urllib.parse import unquote
            if not 0 < length <= MAX_UPLOAD_BYTES:
                raise ValueError("Document upload exceeds the allowed size.")
            payload = self.rfile.read(length)
            if len(payload) != length:
                raise ValueError("Upload was interrupted.")
            if self.path == "/sources/upload":
                name = unquote(self.headers.get("X-Luma-Filename", ""))
                self.source_json(laptop.sources.extract(name, payload, self.headers.get("X-Luma-Language", "en")), 202)
                return
            data = json.loads(payload.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected a source operation object.")
            if self.path == "/sources/paste":
                text = data.get("text", "")
                from .source_library import text_chunks
                text_chunks(text)
                locale = data.get("locale", "en")
                if locale not in {"en", "es", "ta", "ar", "uk"}:
                    raise ValueError("Unsupported source language.")
                self.source_json(laptop.sources.save({"name": "Pasted text", "digest": sha256(text.encode()).hexdigest(),
                    "locale": locale, "text": text, "blocks": [{"reference": "pasted text", "text": text,
                    "method": "native", "warning": None}], "warnings": []}))
            elif self.path == "/sources/edit":
                self.source_json(laptop.sources.edit(data.get("id"), data.get("text"), data.get("locale")))
            elif self.path == "/sources/delete":
                laptop.sources.delete(data.get("id"))
                self.source_json({"deleted": True})
            elif self.path == "/sources/generate":
                if laptop.seats:
                    raise ValueError("End both seats before generating new lessons.")
                self.source_json(laptop.sources.curriculum(data.get("ids"), laptop, options=GenerationOptions.from_data(data)), 202)
            else:
                raise ValueError("Unknown source operation.")

        def device_auth(self):
            expected = getattr(self.server, "device_token", "")
            supplied = self.headers.get("X-Luma-Token", "")
            if not expected or len(expected) < 16 or not compare_digest(supplied, expected):
                self.device_reply(401, {"error": "unauthorized"})
                return False
            return True

        def device_reply(self, status, payload):
            output = json.dumps(payload, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(output)))
            self.end_headers()
            self.wfile.write(output)

        def device_get(self):
            if not self.device_auth():
                return
            match = re.fullmatch(r"/device/status/([AB])", self.path)
            if match:
                seat_id = match.group(1)
                with laptop.lock:
                    seat = laptop.seats.get(seat_id)
                    state = seat.state if seat else None
                    sink = laptop.sinks.get(seat_id) if seat else None
                    device_token = sink.token_for(state.session_id) if isinstance(sink, DeviceSeatPort) else ""
                    payload = {"seat": seat_id, "locale": state.locale if state else "",
                               "session_id": state.session_id if state else "",
                               "playback_token": device_token or (state.playback_token or "") if state else "",
                               "audio_mode": laptop.audio_mode}
                self.device_reply(200, payload)
                return
            match = re.fullmatch(r"/device/play/([AB])", self.path.partition("?")[0])
            if match:
                if not self.server.speaker_isolated and laptop.audio_mode != "speaker":
                    self.device_reply(423, {"error": "speaker isolation not confirmed by operator"})
                    return
                seat_id = match.group(1)
                session_id = parse_qs(self.path.partition("?")[2]).get("session_id", [""])[0]
                with laptop.lock:
                    result = laptop.device_audio(seat_id, session_id)
                    seat = laptop.seats.get(seat_id)
                    packet_locale = seat.state.locale if seat else ""
                    packet_mode = laptop.audio_mode
                    packet_isolated = laptop.speaker_isolated
                if not result:
                    self.send_response(204)
                    self.end_headers()
                    return
                command, original = result
                if command.seat_id != seat_id or command.session_id != session_id:
                    laptop.audio_errors[seat_id] = "PlaybackRoutingMismatch"
                    self.device_reply(409, {"error": "playback seat/session mismatch"})
                    return
                try:
                    data = _device_wav_16k(original)
                except (ValueError, wave.Error, EOFError):
                    self.server.laptop.device_complete(seat_id, session_id, command.playback_token)
                    self.device_reply(422, {"error": "unsupported playback WAV"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Luma-Session", command.session_id)
                self.send_header("X-Luma-Playback-Token", command.playback_token)
                self.send_header("X-Luma-Speaker-Isolated", "1" if packet_isolated else "0")
                self.send_header("X-Luma-Audio-Mode", packet_mode)
                self.send_header("X-Luma-Seat", seat_id)
                self.send_header("X-Luma-Language", packet_locale)
                self.end_headers()
                self.wfile.write(data)
                return
            self.device_reply(404, {"error": "unknown device endpoint"})

        def device_post(self):
            if not self.device_auth():
                return
            try:
                if self.path == "/device/control":
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= length <= 2048:
                        raise ValueError("Invalid control request size.")
                    body = json.loads(self.rfile.read(length))
                    seat, session, action = body.get("seat"), body.get("session_id"), body.get("action")
                    event_id = body.get("event_id", "")
                    if (seat not in {"A", "B"} or action not in {"replay", "next"}
                            or not re.fullmatch(r"[a-f0-9]{32}", event_id)):
                        raise ValueError("Unknown seat or control action.")
                    if not self.server.laptop.device_control(seat, session, action, event_id):
                        self.device_reply(409, {"error": "stale session or unavailable action"})
                        return
                    self.device_reply(202, {"accepted": True})
                    return
                match = re.fullmatch(r"/device/speech/([AB])", self.path)
                if match:
                    seat, session = match.group(1), self.headers.get("X-Luma-Session", "")
                    capture = self.headers.get("X-Luma-Capture", "")
                    sequence = self.headers.get("X-Luma-Sequence", "")
                    final = self.headers.get("X-Luma-Final", "0")
                    intent = self.headers.get("X-Luma-Intent", "answer")
                    length = int(self.headers.get("Content-Length", "-1"))
                    if (self.headers.get_content_type() != "application/octet-stream"
                            or not re.fullmatch(r"[a-f0-9]{32}", capture)
                            or not sequence.isdigit() or final not in {"0", "1"}
                            or intent not in {"question", "answer"}
                            or not 0 <= length <= 6400):
                        raise ValueError("Invalid speech chunk metadata.")
                    chunk = self.rfile.read(length)
                    if len(chunk) != length:
                        raise ValueError("Speech chunk body ended early.")
                    key = (seat, capture)
                    if (len(chunk) % 2 or (not chunk and not (final == "1" and sequence != "0"))):
                        self.device_reply(400, {"error": "speech chunks must contain PCM16 frames"})
                        return
                    with self.server.laptop.device_capture_lock:
                        captures = self.server.laptop.device_captures
                        if sequence == "0":
                            with self.server.laptop.lock:
                                active = self.server.laptop.seats.get(seat)
                                if active and active.state.session_id == session and active.state.lesson_id:
                                    active.interrupt_lesson()
                            previous = self.server.laptop.device_capture_by_seat.get(seat)
                            if previous:
                                captures.pop(previous, None)
                            captures[key] = {"session": session, "intent": intent, "next": 0, "pcm": bytearray()}
                            self.server.laptop.device_capture_by_seat[seat] = key
                        state = captures.get(key)
                        if (not state or state["session"] != session
                                or state["intent"] != intent
                                or int(sequence) != state["next"]
                                or self.server.laptop.device_session(seat) != session):
                            captures.pop(key, None)
                            if self.server.laptop.device_capture_by_seat.get(seat) == key:
                                self.server.laptop.device_capture_by_seat.pop(seat, None)
                            self.device_reply(409, {"error": "stale or out-of-order speech chunk"})
                            return
                        if len(state["pcm"]) + len(chunk) > 384000:
                            captures.pop(key, None)
                            if self.server.laptop.device_capture_by_seat.get(seat) == key:
                                self.server.laptop.device_capture_by_seat.pop(seat, None)
                            self.device_reply(413, {"error": "speech capture exceeds 12 seconds"})
                            return
                        state["pcm"].extend(chunk)
                        state["next"] += 1
                        complete = final == "1"
                        pcm = bytes(state["pcm"]) if complete else b""
                        if complete:
                            captures.pop(key, None)
                            if self.server.laptop.device_capture_by_seat.get(seat) == key:
                                self.server.laptop.device_capture_by_seat.pop(seat, None)
                    if complete:
                        if not pcm or len(pcm) % 2:
                            self.device_reply(400, {"error": "empty or malformed PCM capture"})
                            return
                        if self.server.laptop.mic_check:
                            peak, rms = _pcm16_levels(pcm)
                            self.server.laptop.mic_check_record(
                                seat, "capture_received", intent=intent,
                                seconds=round(len(pcm) / 32000, 2), peak=peak, rms=rms,
                                level_ok=peak >= 32 and rms >= 8,
                            )
                        output = io.BytesIO()
                        with wave.open(output, "wb") as audio:
                            audio.setnchannels(1)
                            audio.setsampwidth(2)
                            audio.setframerate(16000)
                            audio.writeframes(pcm)
                        with self.server.laptop.lock:
                            active = self.server.laptop.seats.get(seat)
                            accepted = (active is not None and active.state.session_id == session and
                                        (self.server.laptop.event(seat, "help", audio=output.getvalue())
                                         if intent == "question"
                                         else self.server.laptop.speech_choice(seat, output.getvalue())))
                        if not accepted:
                            self.device_reply(409, {"error": "seat is not accepting speech"})
                            return
                        if intent == "question" and self.server.laptop.mic_check:
                            self.server.laptop.mic_check_record(seat, "tutor_queued")
                    self.device_reply(202, {"accepted": True, "complete": complete})
                    return
                match = re.fullmatch(r"/device/complete/([AB])", self.path)
                if match:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= length <= 2048:
                        raise ValueError("Invalid completion request size.")
                    body = json.loads(self.rfile.read(length))
                    if not self.server.laptop.device_complete(
                            match.group(1), body.get("session_id", ""), body.get("playback_token", "")):
                        self.device_reply(409, {"error": "stale playback completion"})
                        return
                    self.device_reply(202, {"accepted": True})
                    return
                self.device_reply(404, {"error": "unknown device endpoint"})
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                self.device_reply(400, {"error": str(error)})

        def check_local(self):
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                raise ValueError("Use the facilitator URL on this laptop.")
            if origin and origin != f"http://{host}":
                raise ValueError("Cross-origin actions are unavailable.")

        def reply(self, body, status=200):
            promotional = self.path.partition("?")[0] == "/" and status == 200
            current = "/" if promotional else ("/learner" if self.path.startswith("/learner") else "/facilitator")
            links = "".join(f'<a href="{route}"' + (' aria-current="page"' if route == current else '') +
                            f'>{label}</a>' for route, label in (("/", "Discover Luma"),
                            ("/facilitator", "Educator studio"), ("/learner", "Learner sessions")))
            page = ("<!doctype html><html lang=en><head><meta charset=utf-8>"
                    "<meta name=viewport content='width=device-width,initial-scale=1'>"
                    "<meta name=description content='Luma brings offline, multilingual, voice-led learning to interrupted education.'>"
                    "<title>Luma — Learning belongs everywhere</title><link rel=icon href=/static/luma-logo.png>"
                    '<link rel=stylesheet href="/static/luma.css">' +
                    ('' if promotional else '<link rel=stylesheet href="/static/app.css">') +
                    '</head><body class="' + ('product-page' if promotional else 'app-page') + '">'
                    '<a class="skip-link" href="#main">Skip to content</a>'
                    '<header class="site-header"><a href="/" aria-label="Luma home">'
                    '<img src="/static/luma-logo.png" alt="Luma" width="128" height="54"></a>'
                    '<nav aria-label="Product and application">' + links + '</nav></header>' +
                    ('<p class="fixture-banner">Scripted fixture mode — app inference is simulated and fixture lessons use silent audio. Promotional samples use prepared recordings.</p>' if laptop.scripted else '') +
                    (body if promotional else '<main id="main" class="app-shell">' + body + '</main>') +
                    '<script src="/static/luma.js" defer></script></body></html>')
            output = page.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(output)))
            self.end_headers()
            self.wfile.write(output)

        def home(self):
            path = Path(__file__).resolve().parent.parent / "static" / "home.html"
            self.reply(path.read_text(encoding="utf-8"))

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer((host, port), Handler) as server:
        server.laptop = laptop
        server.device_token = device_token
        server.speaker_isolated = speaker_isolated
        print(f"Facilitator: http://{host}:{server.server_port}", flush=True)
        server.serve_forever()
