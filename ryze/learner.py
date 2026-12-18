"""Deterministic per-seat learner transitions."""
from __future__ import annotations

from dataclasses import dataclass, replace

from .contracts import (
    AssessmentItem, Bilingual, LessonPackV1, LessonPackV2, LessonProgress, MasteryState, PlayCommand, SeatEvent, SeatState, TutorRequest, TutorResult,
)

_CONSENT = Bilingual("I heard {choice}. After this message, press Next to submit this answer. To change it, hold Talk and answer again.",
                     "He oído {choice}. Después de este mensaje, pulsa Siguiente para enviar esta respuesta. Para cambiarla, mantén pulsado Hablar y responde otra vez.")
_RETRY = Bilingual("Try again or use the buttons.", "Inténtalo otra vez o usa los botones.")
_MENU = Bilingual("Recommended level {level}. Choose a lesson.",
                  "Nivel recomendado {level}. Elige una lección.")
_RESUME = Bilingual("Returning to your lesson.", "Volvemos a tu lección.")
_NO_REFRESHER = Bilingual("This lesson has no refresher.", "Esta lección no tiene repaso.")
_CORRECT = Bilingual("Correct.", "Correcto.")
_INCORRECT = Bilingual("That's incorrect.", "No es correcto.")
_TRY_INDEPENDENTLY = Bilingual("Try the next question on your own.",
                              "Intenta responder la siguiente pregunta sin ayuda.")
_FUNDAMENTALS = Bilingual("Let's practice the basics first.", "Primero practiquemos lo básico.")
_REVIEW = Bilingual("Let's review this lesson and try new questions.",
                    "Repasemos esta lección e intentemos responder preguntas nuevas.")
_COMPLETE = Bilingual("Lesson complete.", "Lección completada.")
_MCQ_INSTRUCTION = Bilingual(
    "For this multiple choice question, hold Talk and say the option number, such as one or two. Release Talk, listen to the readback, then press Next to submit.",
    "Para esta pregunta de opción múltiple, mantén pulsado Hablar y di el número de la opción, como uno o dos. Suelta Hablar, escucha la confirmación y pulsa Siguiente para enviar.")
CONTROL_MESSAGES = (_CONSENT, _RETRY, _MENU, _RESUME, _NO_REFRESHER, _CORRECT, _INCORRECT,
                    _TRY_INDEPENDENTLY, _FUNDAMENTALS, _REVIEW, _COMPLETE, _MCQ_INSTRUCTION)
_NUMBER_WORDS = (
    ("one", "uno", "ஒன்று", "واحد", "один"),
    ("two", "dos", "இரண்டு", "اثنان", "два"),
    ("three", "tres", "மூன்று", "ثلاثة", "три"),
    ("four", "cuatro", "நான்கு", "أربعة", "чотири"),
    ("five", "cinco", "ஐந்து", "خمسة", "п'ять"),
    ("six", "seis", "ஆறு", "ستة", "шість"),
    ("seven", "siete", "ஏழு", "سبعة", "сім"),
    ("eight", "ocho", "எட்டு", "ثمانية", "вісім"),
)


@dataclass(frozen=True)
class Learner:
    seat: SeatState
    seen: frozenset[str] = frozenset()
    sequence: int = 0
    started: bool = False
    prompt: str = ""
    playing_kind: str = ""
    confirmation_token: str | None = None
    can_confirm: bool = False
    hint_ref: str = ""
    hint_request_id: str | None = None
    refresher_pending: bool = False
    next_lesson: str | None = None
    menu_pending: bool = False
    announced_item: str | None = None
    instructed_item: str | None = None
    extra_item: AssessmentItem | None = None
    grading: bool = False
    messages: tuple[tuple[str, str], ...] = ()

    def message(self, text: Bilingual) -> str:
        return next((localized for english, localized in self.messages if english == text.en),
                    text.get(self.seat.locale))


def current_item(pack, learner):
    mastery = learner.seat.mastery
    if (not isinstance(pack, LessonPackV2) or not mastery or not mastery.current_item_id
            or mastery.lesson_id != learner.seat.lesson_id):
        return None
    if learner.extra_item and learner.extra_item.id == mastery.current_item_id:
        return learner.extra_item
    return next((item for item in pack.assessment(mastery.lesson_id).items
                 if item.id == mastery.current_item_id
                 and item.problem_id not in mastery.seen_problem_ids), None)


def practice_ready(pack, learner):
    return (current_item(pack, learner) is not None and not learner.seat.playback_token
            and not learner.seat.pending_request_id and not learner.grading)



def academic_score(pack: LessonPackV1, learner: Learner) -> int:
    """Score source-grounded academic answers; selected language is not scored here."""
    return sum(answer == question.key
               for answer, question in zip(learner.seat.placement, pack.placement))


def academic_level(pack: LessonPackV1, learner: Learner) -> int | None:
    if len(learner.seat.placement) < len(pack.placement):
        return None
    return 2 if pack.levels == 2 and academic_score(pack, learner) * 3 >= len(pack.placement) * 2 else 1


# Compatibility aliases retained for existing seat and test interfaces.
score = academic_score
level = academic_level


def choices(pack: LessonPackV1, learner: Learner) -> tuple[tuple[str, str], ...]:
    seat = learner.seat
    recommended = level(pack, learner)
    if recommended is None:
        question = pack.placement[len(seat.placement)]
        return tuple((option.id, option.text.get(seat.locale)) for option in question.options)
    if seat.lesson_id:
        item = current_item(pack, learner) if practice_ready(pack, learner) else None
        return tuple((option.id, option.text.get(seat.locale))
                     for option in item.options) if item else ()
    return tuple((lesson.id, lesson.title.get(seat.locale)) for lesson in pack.lessons)


def _menu(pack: LessonPackV1, learner: Learner) -> str:
    seat = learner.seat
    recommended = level(pack, learner)
    if recommended is None:
        heading = learner.message(_MCQ_INSTRUCTION) + " " + pack.placement[len(seat.placement)].text.get(seat.locale)
    else:
        heading = learner.message(_MENU).format(level=recommended)
    options = (f"{index}. {name}." for index, (_, name) in enumerate(choices(pack, learner), 1))
    return " ".join((heading, *options))


def _match_choice(value: str, options: tuple[tuple[str, str], ...], *, spoken: bool, numbers_only: bool = True) -> str | None:
    value = value.strip().casefold().strip(".?!¿¡")
    if not spoken:
        exact = [id for id, _ in options if id == value]
        if exact:
            return exact[0]
        return next((id for index, (id, _) in enumerate(options, 1) if value == str(index)), None)

    if not numbers_only:
        labels = [id for id, label in options if label.casefold().strip(".?!¿¡") == value]
        if len(labels) == 1:
            return labels[0]
    # Speech MCQs use the choice number only. Whisper can wrap a correct number
    # in extra words (for example, "one of evaporation"), so accept one
    # unambiguous number token and ignore recognized answer wording.
    positions = set()
    for token in value.translate(str.maketrans({c: " " for c in ".,!?;:¿¡،؟"})).split():
        position = int(token) if token.isdecimal() else None
        if position is None:
            position = next((index for index, words in enumerate(_NUMBER_WORDS, 1)
                             if token in words), None)
        if position is not None:
            if not 1 <= position <= len(options):
                return None
            positions.add(position)
    if len(positions) != 1:
        return None
    return options[next(iter(positions)) - 1][0]


def _choose(pack: LessonPackV1, learner: Learner, choice: str) -> Learner:
    seat = learner.seat
    if level(pack, learner) is None:
        seat = replace(seat, pending_choice=None, placement=(*seat.placement, choice))
        learner = replace(learner, seat=seat)
        return replace(learner, prompt=_menu(pack, learner), confirmation_token=None,
                       can_confirm=False)
    return replace(learner, seat=replace(seat, pending_choice=None),
                   next_lesson=choice, prompt="", confirmation_token=None, can_confirm=False)


def _store_lesson_progress(seat: SeatState) -> SeatState:
    if not seat.lesson_id:
        return seat
    saved = LessonProgress(seat.lesson_id, seat.next_clip_index, seat.mastery)
    progress = tuple(item for item in seat.lesson_progress if item.lesson_id != seat.lesson_id)
    return replace(seat, lesson_progress=(*progress, saved))


def _open_menu(pack: LessonPackV1, learner: Learner) -> Learner:
    seat = _store_lesson_progress(learner.seat)
    seat = replace(seat, lesson_id=None, next_clip_index=0, refresher_return=None,
                   pending_choice=None, pending_request_id=None, mastery=None)
    learner = replace(learner, seat=seat, menu_pending=False, confirmation_token=None,
                      can_confirm=False, hint_ref="", hint_request_id=None,
                      refresher_pending=False, prompt="")
    return replace(learner, prompt=_menu(pack, learner))


def _emit(
    learner: Learner, kind: str, audio_ref: str, request_id: str | None = None,
) -> tuple[Learner, PlayCommand]:
    seat = learner.seat
    sequence = learner.sequence + 1
    token = f"{seat.session_id}:{sequence}"
    learner = replace(learner, seat=replace(seat, playback_token=token),
                      sequence=sequence, playing_kind=kind)
    return learner, PlayCommand(seat.seat_id, seat.session_id, token, kind, audio_ref, request_id)


def _advance(pack: LessonPackV1, learner: Learner) -> tuple[Learner, PlayCommand | None]:
    seat = learner.seat
    if seat.playback_token:
        return learner, None
    if learner.next_lesson:
        saved = next((item for item in seat.lesson_progress
                      if item.lesson_id == learner.next_lesson), None)
        progress = tuple(item for item in seat.lesson_progress
                         if item.lesson_id != learner.next_lesson)
        saved_mastery = saved.mastery if saved else None
        if (saved_mastery and not saved_mastery.complete and isinstance(pack, LessonPackV2)
                and not any(item.problem_id not in saved_mastery.seen_problem_ids
                            for item in pack.assessment(learner.next_lesson).items)):
            # An exhausted assessment has no resumable current item; reopen it cleanly.
            saved_mastery = None
        seat = replace(seat, lesson_id=learner.next_lesson,
                       next_clip_index=saved.next_clip_index if saved else 0,
                       pending_request_id=None, refresher_return=None,
                       mastery=saved_mastery, lesson_progress=progress)
        learner = replace(learner, seat=seat, next_lesson=None, announced_item=None, extra_item=None,
                          hint_ref="", hint_request_id=None, refresher_pending=False)
    if learner.prompt:
        item = current_item(pack, learner)
        private = seat.pending_choice and item and item.kind == "free_response"
        kind = "private_prompt" if private else "prompt"
        learner, command = _emit(replace(learner, prompt=""), kind, learner.prompt)
        if seat.pending_choice:
            learner = replace(learner, confirmation_token=command.playback_token)
        return learner, command
    if learner.hint_ref:
        return _emit(replace(learner, hint_ref="", hint_request_id=None), "hint",
                     learner.hint_ref, learner.hint_request_id)
    if seat.lesson_id is None:
        return learner, None

    lesson = pack.lesson(seat.lesson_id)
    if learner.refresher_pending and lesson.prerequisite and not seat.refresher_return:
        seat = replace(seat, lesson_id=lesson.prerequisite, next_clip_index=0,
                       refresher_return=(lesson.id, seat.next_clip_index), pending_request_id=None)
        learner = replace(learner, seat=seat, refresher_pending=False, announced_item=None)
        lesson = pack.lesson(seat.lesson_id)
    if seat.next_clip_index < len(lesson.clips):
        clip = lesson.clips[seat.next_clip_index]
        return _emit(learner, "refresher" if seat.refresher_return else "clip", clip.audio.get(seat.locale))
    if seat.refresher_return:
        lesson_id, cursor = seat.refresher_return
        learner = replace(learner, seat=replace(seat, lesson_id=lesson_id,
                                               next_clip_index=cursor, refresher_return=None,
                                               pending_request_id=None))
        return _emit(learner, "prompt", learner.message(_RESUME))
    if not isinstance(pack, LessonPackV2) or learner.grading:
        return learner, None
    mastery = seat.mastery or MasteryState(lesson.id)
    if mastery.complete:
        return learner, None
    item = current_item(pack, learner)
    if item is None:
        item = next((item for item in pack.assessment(lesson.id).items
                     if item.problem_id not in mastery.seen_problem_ids), None)
        mastery = replace(mastery, current_item_id=item.id if item else None, assisted=False)
        learner = replace(learner, seat=replace(seat, mastery=mastery))
    if not item or learner.announced_item == item.id:
        return learner, None
    if item.kind == "mcq" and learner.instructed_item != item.id:
        learner = replace(learner, instructed_item=item.id)
        return _emit(learner, "prompt", learner.message(_MCQ_INSTRUCTION))
    learner = replace(learner, announced_item=item.id)
    if item.audio:
        return _emit(learner, "assessment", item.audio.get(seat.locale))
    options = " ".join(f"{index}. {option.text.get(seat.locale)}."
                       for index, option in enumerate(item.options, 1))
    return _emit(learner, "prompt", f"{item.text.get(seat.locale)} {options}".strip())


def record_grade(pack, learner, status):
    seat = learner.seat
    mastery = seat.mastery
    item = current_item(pack, learner)
    if status == "uncertain":
        return replace(learner, prompt=learner.message(_RETRY), announced_item=None)
    correct = status == "correct"
    if correct:
        prompt = learner.message(_CORRECT)
        if mastery.assisted:
            prompt = f"{prompt} {learner.message(_TRY_INDEPENDENTLY)}"
    else:
        prompt = f"{learner.message(_INCORRECT)} {item.explanation.get(seat.locale)}"
    earned = mastery.correct_problem_ids
    if correct and not mastery.assisted and item.problem_id not in earned:
        earned = (*earned, item.problem_id)
    seen = mastery.seen_problem_ids
    if item.problem_id not in seen:
        seen = (*seen, item.problem_id)
    wrong = mastery.wrong_count + (not correct)
    mastery = replace(mastery, current_item_id=None, correct_problem_ids=earned,
                      seen_problem_ids=seen, wrong_count=wrong, assisted=False)
    lesson = pack.lesson(mastery.lesson_id)
    # Light practice still requires two independent correct answers; retain the
    # existing three-answer mastery target for larger initial question pools.
    target_correct = max(2, min(3, len(pack.assessment(lesson.id).items)))
    if len(earned) >= target_correct:
        if mastery.return_lesson_id:
            target = mastery.return_lesson_id
            mastery = MasteryState(target, seen_problem_ids=seen)
            seat = replace(seat, lesson_id=target, next_clip_index=0)
            prompt = f"{prompt} {learner.message(_RESUME)}"
        else:
            mastery = replace(mastery, complete=True)
            prompt = f"{prompt} {learner.message(_COMPLETE)}"
    elif wrong >= 2 and lesson.prerequisite and not mastery.return_lesson_id:
        mastery = MasteryState(lesson.prerequisite, seen_problem_ids=seen,
                               return_lesson_id=lesson.id)
        seat = replace(seat, lesson_id=lesson.prerequisite, next_clip_index=0)
        prompt = f"{prompt} {learner.message(_FUNDAMENTALS)}"
    elif wrong >= 2 and not lesson.prerequisite:
        seat = replace(seat, next_clip_index=0)
        mastery = replace(mastery, wrong_count=0)
        prompt = f"{prompt} {learner.message(_REVIEW)}"
    return replace(learner, seat=replace(seat, mastery=mastery, pending_choice=None), prompt=prompt,
                   can_confirm=False, confirmation_token=None,
                   announced_item=None, extra_item=None)


def begin(pack: LessonPackV1, learner: Learner) -> tuple[Learner, PlayCommand | None]:
    if learner.started:
        return learner, None
    prompt = "" if learner.seat.lesson_id else _menu(pack, learner)
    return _advance(pack, replace(learner, started=True, prompt=prompt))


def track(learner: Learner, event: SeatEvent) -> Learner | None:
    seat = learner.seat
    if (not learner.started or not event.event_id or event.event_id in learner.seen
            or event.seat_id != seat.seat_id or event.session_id != seat.session_id):
        return None
    return replace(learner, seen=learner.seen | {event.event_id})


def transition(
    pack: LessonPackV1, learner: Learner, event: SeatEvent,
) -> tuple[Learner, PlayCommand | None, bool]:
    tracked = track(learner, event)
    if tracked is None:
        return learner, None, False
    learner = tracked
    seat = learner.seat

    if event.kind == "clip_finished":
        if not seat.playback_token or event.value != seat.playback_token:
            return learner, None, False
        cursor = seat.next_clip_index + (learner.playing_kind in {"clip", "refresher"})
        learner = replace(learner, seat=replace(seat, playback_token=None,
                                               next_clip_index=cursor), playing_kind="",
                          can_confirm=learner.can_confirm or event.value == learner.confirmation_token)
        if learner.menu_pending:
            learner = _open_menu(pack, learner)
    elif seat.mastery and event.kind in {"button", "recognized", "response", "confirm", "cancel", "practice_hint"}:
        item = current_item(pack, learner)
        if not practice_ready(pack, learner):
            return learner, None, False
        if event.kind == "practice_hint":
            learner = replace(learner, seat=replace(seat, mastery=replace(seat.mastery, assisted=True),
                                                     pending_choice=None),
                              prompt=item.hint.get(seat.locale), can_confirm=False,
                              confirmation_token=None)
        elif event.kind == "cancel" and seat.pending_choice:
            learner = replace(learner, seat=replace(seat, pending_choice=None), can_confirm=False,
                              confirmation_token=None, announced_item=None)
        elif event.kind == "button" and item.kind == "mcq":
            choice = _match_choice(event.value, choices(pack, learner), spoken=False)
            if choice is None:
                return learner, None, False
            learner = record_grade(pack, learner, "correct" if choice == item.key else "incorrect")
        elif event.kind == "confirm" and seat.pending_choice and learner.can_confirm and item.kind == "mcq":
            learner = record_grade(pack, learner, "correct" if seat.pending_choice == item.key else "incorrect")
        elif event.kind in {"recognized", "response"}:
            response = event.value.strip()
            if item.kind == "mcq":
                response = _match_choice(response, choices(pack, learner), spoken=True)
            elif len(response) > 500:
                return learner, None, False
            label = dict(choices(pack, learner)).get(response, response)
            prompt = (learner.message(_CONSENT).format(choice=label)
                      if response else learner.message(_RETRY))
            learner = replace(learner, seat=replace(seat, pending_choice=response or None),
                              prompt=prompt, can_confirm=False, confirmation_token=None)
        else:
            return learner, None, False
    elif event.kind in {"button", "recognized"}:
        options = choices(pack, learner)
        if not options or learner.next_lesson:
            return learner, None, False
        choice = _match_choice(event.value, options, spoken=event.kind == "recognized",
                               numbers_only=level(pack, learner) is None)
        if event.kind == "recognized":
            prompt = (learner.message(_CONSENT).format(choice=dict(options)[choice])
                      if choice is not None else learner.message(_RETRY))
            prompt = f"{prompt} {_menu(pack, learner)}" if choice is None else prompt
            learner = replace(learner, seat=replace(seat, pending_choice=choice), prompt=prompt,
                              confirmation_token=None, can_confirm=False)
        elif choice is not None:
            learner = _choose(pack, learner, choice)
        else:
            return learner, None, False
    elif event.kind == "confirm" and seat.pending_choice and learner.can_confirm:
        learner = _choose(pack, learner, seat.pending_choice)
    elif event.kind == "cancel" and seat.pending_choice:
        learner = replace(learner, seat=replace(seat, pending_choice=None), prompt=_menu(pack, learner),
                          confirmation_token=None, can_confirm=False)
    elif event.kind == "menu" and seat.lesson_id:
        if learner.grading:
            return learner, None, False
        if seat.playback_token:
            learner = replace(learner, menu_pending=True)
        else:
            learner = _open_menu(pack, learner)
    elif (event.kind == "refresher" and seat.lesson_id and not seat.refresher_return
          and not learner.grading):
        if pack.lesson(seat.lesson_id).prerequisite:
            if seat.mastery and seat.mastery.current_item_id:
                seat = replace(seat, mastery=replace(seat.mastery, assisted=True),
                               pending_choice=None)
            learner = replace(learner, seat=seat, refresher_pending=True,
                              confirmation_token=None, can_confirm=False)
        else:
            learner = replace(learner, prompt=learner.message(_NO_REFRESHER))
    else:
        return learner, None, False
    learner, command = _advance(pack, learner)
    return learner, command, True


def request(
    pack: LessonPackV1, learner: Learner, event: SeatEvent, text: str, audio: bytes,
) -> tuple[Learner, TutorRequest | None]:
    if event.kind != "help":
        return learner, None
    tracked = track(learner, event)
    if tracked is None:
        return learner, None
    seat = tracked.seat
    if (not seat.lesson_id or seat.pending_request_id or tracked.hint_ref or tracked.grading
            or tracked.playing_kind == "hint" or len(audio) > 1_000_000 or len(text) > 500):
        return tracked, None
    lesson = pack.lesson(seat.lesson_id)
    evidence = tuple(dict.fromkeys(span for clip in (*lesson.clips, lesson.hint)
                                    for span in clip.evidence))
    request_id = f"{seat.session_id}:help:{event.event_id}"
    if seat.mastery and current_item(pack, tracked):
        seat = replace(seat, mastery=replace(seat.mastery, assisted=True),
                       pending_choice=None)
        tracked = replace(tracked, can_confirm=False, confirmation_token=None)
    result = TutorRequest(request_id, seat.seat_id, seat.session_id, seat.locale,
                          lesson.id, seat.pack_revision, evidence, text, audio)
    return replace(tracked, seat=replace(seat, pending_request_id=request_id)), result


def deliver(
    pack: LessonPackV1, learner: Learner, result: TutorResult,
) -> tuple[Learner, PlayCommand | None, bool]:
    seat = learner.seat
    request = result.request
    if (not seat.pending_request_id or not result.audio_ref
            or request.request_id != seat.pending_request_id
            or request.seat_id != seat.seat_id or request.session_id != seat.session_id
            or request.lesson_id != seat.lesson_id or request.pack_revision != seat.pack_revision
            or request.locale != seat.locale):
        return learner, None, False
    learner = replace(learner, seat=replace(seat, pending_request_id=None), hint_ref=result.audio_ref,
                      hint_request_id=request.request_id)
    learner, command = _advance(pack, learner)
    return learner, command, True
