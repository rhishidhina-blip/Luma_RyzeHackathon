"""Seat controller and independent scripted or subprocess audio sinks."""
from __future__ import annotations

import subprocess
import logging
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Lock, RLock
from uuid import uuid4

from . import learner
from .contracts import (
    Bilingual, GradeResult, LessonPackV1, Locale, PlayCommand, SeatEvent, SeatPort, SeatState, ServiceError,
    TutorRequest, TutorResult,
)

_logger = logging.getLogger(__name__)
_PRACTICE_PAUSE = Bilingual(
    "Press Retry Practice to try again, or take a break. Your progress is saved.",
    "Pulsa Reintentar práctica para volver a intentarlo, o toma un descanso. Tu progreso está guardado.",
)


class ScriptedSeatPort:
    """Record starts; the simulator explicitly delivers completion envelopes."""

    def __init__(self, *, on_start: Callable[[PlayCommand], None] | None = None):
        self.commands: list[PlayCommand] = []
        self._on_start = on_start

    def play(self, command: PlayCommand) -> None:
        self.commands.append(command)
        if self._on_start:
            self._on_start(command)

    def close(self) -> None:
        pass


class DeviceSeatPort:
    """Queue one seat's playback commands for its authenticated network device."""

    def __init__(self, on_start, on_finished):
        self._on_start = on_start
        self._on_finished = on_finished
        self._lock = Lock()
        self._pending = deque()
        self._current = None
        self._last = None
        self._closed = False

    def play(self, command):
        with self._lock:
            if not self._closed:
                self._pending.append(command)

    def take(self, session_id):
        with self._lock:
            if self._closed or self._current is not None:
                return None
            while self._pending:
                command = self._pending.popleft()
                if command.session_id == session_id:
                    self._current = command
                    self._last = command
                    self._on_start(command)
                    return command
            return None

    def current(self):
        with self._lock:
            return self._current

    def interrupt(self):
        with self._lock:
            self._current = None
            self._pending.clear()

    def token_for(self, session_id):
        with self._lock:
            if self._current and self._current.session_id == session_id:
                return self._current.playback_token
            for command in self._pending:
                if command.session_id == session_id:
                    return command.playback_token
            return ""

    def replay(self, session_id):
        with self._lock:
            if self._closed:
                return False
            if self._current is not None:
                command = self._current
                if command.session_id != session_id:
                    return False
                self._pending.appendleft(command)
                self._current = None
            else:
                command = self._last
                if command is None or command.session_id != session_id:
                    return False
                command = replace(command, playback_token=uuid4().hex, kind="device_replay")
                self._pending.appendleft(command)
            return True

    def complete(self, session_id, playback_token):
        with self._lock:
            command = self._current
            if (self._closed or command is None or command.session_id != session_id
                    or command.playback_token != playback_token):
                return False
            self._current = None
        if command.kind != "device_replay":
            self._on_finished(command)
        return True

    def close(self):
        with self._lock:
            self._closed = True
            self._pending.clear()
            self._current = None


class CommandSeatPort:
    """Run one local audio command at a time for this seat."""

    def __init__(
        self,
        argv: Sequence[str],
        resolve_audio: Callable[[str], Path],
        on_finished: Callable[[PlayCommand], None],
        *,
        on_start: Callable[[PlayCommand], None] | None = None,
        on_error: Callable[[PlayCommand, Exception], None] | None = None,
        timeout: float = 60,
    ):
        if not argv or not argv[0]:
            raise ValueError("Configure a local audio player command for the seat")
        self._argv = tuple(argv)
        self._resolve_audio = resolve_audio
        self._on_finished = on_finished
        self._on_start = on_start
        self._on_error = on_error
        self._timeout = timeout
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._lock = Lock()
        self._closed = False
        self._process: subprocess.Popen | None = None

    def play(self, command: PlayCommand) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Audio seat is closed")
            self._executor.submit(self._play, command)

    def _play(self, command: PlayCommand) -> None:
        path = None
        try:
            path = self._resolve_audio(command.audio_ref)
            argv = (*self._argv, str(path))
            with self._lock:
                if self._closed:
                    return
                child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
                self._process = child
            try:
                if self._on_start:
                    self._on_start(command)
                status = child.wait(timeout=self._timeout)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                with self._lock:
                    self._process = None
                    closed = self._closed
            if closed:
                return
            if status:
                raise subprocess.CalledProcessError(status, argv)
            self._on_finished(command)
        except Exception as error:
            if self._on_error:
                self._on_error(command, error)
            else:
                _logger.warning("Playback failed for seat %s (%s)", command.seat_id, type(error).__name__)
        finally:
            if path and command.kind == "private_prompt":
                path.unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._process:
                try:
                    self._process.terminate()
                except ProcessLookupError:
                    pass
        self._executor.shutdown(wait=False, cancel_futures=True)


class SeatController:
    """Serialize effects for one seat and keep all learner decisions on the laptop."""

    def __init__(
        self,
        pack: LessonPackV1,
        seat_id: str,
        locale: Locale,
        port: SeatPort,
        prompt_audio: Callable[[str, Locale], str] | None = None,
        request_tutor: Callable[[TutorRequest], bool | None] | None = None,
        *,
        restored: SeatState | None = None,
        messages: tuple[tuple[str, str], ...] = (),
    ):
        self.pack = pack
        self.port = port
        self._lock = RLock()
        self._prompt_audio = prompt_audio or (lambda text, locale: f"prompt:{text}")
        self._request_tutor = request_tutor
        self._learner = learner.Learner(SeatState(seat_id, uuid4().hex, locale, pack.revision),
                                        messages=messages)
        if (restored and restored.seat_id == seat_id and restored.locale == locale
                and restored.pack_revision == pack.revision):
            self._learner = learner.Learner(replace(
                restored, session_id=uuid4().hex, pending_choice=None, playback_token=None,
                pending_request_id=None,
            ), messages=messages)

    @property
    def state(self) -> SeatState:
        with self._lock:
            return self._learner.seat

    @property
    def activity(self):
        with self._lock:
            if self._learner.grading:
                return "Checking your answer locally"
            if self.state.pending_request_id:
                return "Preparing your spoken hint"
            if self.state.pending_choice is not None:
                return "Listen to the readback, then confirm or cancel"
            if self.state.playback_token:
                return "Playing lesson or prompt"
            return "Ready for your next action"

    @property
    def choices(self) -> tuple[tuple[str, str], ...]:
        with self._lock:
            return learner.choices(self.pack, self._learner)

    @property
    def score(self) -> int:
        with self._lock:
            return learner.academic_score(self.pack, self._learner)

    @property
    def academic_score(self) -> int:
        return self.score

    @property
    def level(self) -> int | None:
        with self._lock:
            return learner.academic_level(self.pack, self._learner)

    @property
    def academic_level(self) -> int | None:
        return self.level

    @property
    def can_confirm(self) -> bool:
        with self._lock:
            return self._learner.can_confirm and bool(self._learner.seat.pending_choice)

    def _play(self, command: PlayCommand | None) -> None:
        if command is not None:
            if command.kind == "private_prompt":
                command = replace(command, audio_ref=f"private:{command.audio_ref}")
            elif command.kind == "prompt":
                path = self._prompt_audio(command.audio_ref, self._learner.seat.locale)
                command = replace(command, audio_ref=path)
            self.port.play(command)

    def start(self) -> None:
        with self._lock:
            self._learner, command = learner.begin(self.pack, self._learner)
            self._play(command)

    def reset(self, locale: Locale | None = None) -> None:
        with self._lock:
            state = self._learner.seat
            self._learner = learner.Learner(
                SeatState(state.seat_id, uuid4().hex, locale or state.locale, self.pack.revision),
                messages=self._learner.messages,
            )
            self.start()

    def dispatch(self, event: SeatEvent) -> bool:
        with self._lock:
            self._learner, command, accepted = learner.transition(self.pack, self._learner, event)
            self._play(command)
            return accepted

    @property
    def practice_item(self):
        with self._lock:
            if learner.practice_ready(self.pack, self._learner):
                return learner.current_item(self.pack, self._learner)
            return None

    def begin_grade(self, event):
        with self._lock:
            current = self._learner
            item = learner.current_item(self.pack, current)
            if (event.kind != "confirm" or not item or item.kind != "free_response"
                    or not learner.practice_ready(self.pack, current)
                    or not current.can_confirm or not current.seat.pending_choice):
                return None
            tracked = learner.track(current, event)
            if tracked is None:
                return None
            self._learner = replace(tracked, grading=True, can_confirm=False)
            return item, current.seat.pending_choice

    def finish_grade(self, session, item, result: GradeResult):
        with self._lock:
            current = self._learner
            if (current.seat.session_id != session or not current.grading
                    or learner.current_item(self.pack, current) != item):
                return False
            current = replace(current, grading=False,
                              seat=replace(current.seat, pending_choice=None))
            current = learner.record_grade(self.pack, current, result.status)
            if result.reason in {"timeout", "busy", "unavailable"}:
                fallback = self.pack.lesson(current.seat.lesson_id).hint.audio.get(current.seat.locale)
                state = replace(current.seat, mastery=replace(current.seat.mastery, assisted=True))
                current = replace(current, seat=state, hint_ref=fallback, prompt="")
            self._learner, command = learner._advance(self.pack, current)
            self._play(command)
            return True

    def needs_item(self):
        with self._lock:
            current = self._learner
            state = current.seat
            return bool(state.mastery and not state.mastery.complete
                        and not state.mastery.current_item_id and not state.playback_token
                        and not state.pending_request_id and not current.grading)

    def supply_item(self, snapshot, item):
        with self._lock:
            if self.state != snapshot or not self.needs_item():
                return False
            if item is None or item.problem_id in snapshot.mastery.seen_problem_ids:
                path = self.pack.lesson(snapshot.lesson_id).hint.audio.get(snapshot.locale)
                current = replace(self._learner, prompt=self._learner.message(_PRACTICE_PAUSE))
                self._learner, command = learner._emit(current, "hint", path)
                self._play(command)
                return False
            # The extra item lives in this session. Remember its problem before playback
            # so a restart cannot turn a previously assisted question into a fresh one.
            mastery = replace(snapshot.mastery, current_item_id=item.id,
                              seen_problem_ids=(*snapshot.mastery.seen_problem_ids, item.problem_id))
            current = replace(self._learner, extra_item=item,
                              seat=replace(snapshot, mastery=mastery))
            self._learner, command = learner._advance(self.pack, current)
            self._play(command)
            return True

    def capture_choice(
        self,
        event: SeatEvent,
        audio: bytes,
        transcribe: Callable[[bytes, Locale], str],
    ) -> bool:
        """Transcribe bounded transient speech; commit only if its menu is still current."""
        with self._lock:
            snapshot = self._learner.seat
            if (not audio or len(audio) > 1_000_000
                    or learner.track(self._learner, event) is None
                    or not (learner.choices(self.pack, self._learner) or self.practice_item)):
                return False
        try:
            text = transcribe(audio, snapshot.locale)
        except ServiceError:
            text = ""
        with self._lock:
            state = self._learner.seat
            if (snapshot.session_id != state.session_id or snapshot.placement != state.placement
                    or snapshot.lesson_id != state.lesson_id or snapshot.mastery != state.mastery
                    or snapshot.pending_choice != state.pending_choice):
                return False
            return self.dispatch(replace(event, kind="recognized", value=text))

    def interrupt_lesson(self):
        with self._lock:
            current = self._learner
            if (not current.seat.lesson_id or current.seat.pending_request_id
                    or current.playing_kind == "hint" or current.grading):
                return False
            self._learner = replace(current, seat=replace(current.seat, playback_token=None),
                                    playing_kind="")
            self.port.interrupt()
            return True

    def request_help(self, event: SeatEvent, *, text: str = "", audio: bytes = b"") -> bool:
        with self._lock:
            self._learner, request = learner.request(self.pack, self._learner, event, text, audio)
            if request is None:
                return False
            queued = self._request_tutor(request) if self._request_tutor else False
            if queued is False:
                lesson = self.pack.lesson(request.lesson_id)
                reason = "busy" if self._request_tutor else "unavailable"
                self.deliver(TutorResult(request, lesson.hint.audio.get(request.locale), reason))
            return True

    def deliver(self, result: TutorResult) -> bool:
        with self._lock:
            self._learner, command, accepted = learner.deliver(self.pack, self._learner, result)
            self._play(command)
            return accepted
