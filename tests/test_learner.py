"""Ticket 3 placement, playback, and isolation regressions."""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event

from ryze.contracts import PlayCommand, SeatEvent, SeatTranslation, ServiceError, TutorResult
from ryze.fixtures import fixture_pack
from ryze.learner import _match_choice
from ryze.seat import CommandSeatPort, ScriptedSeatPort, SeatController


class TestLearner(unittest.TestCase):
    def test_spoken_mcq_matches_only_unambiguous_choice_numbers(self):
        options = (("1", "evaporation"), ("2", "condensation"))
        self.assertEqual(_match_choice("1 of aberration", options, spoken=True), "1")
        self.assertEqual(_match_choice("option two", options, spoken=True), "2")
        self.assertEqual(_match_choice("evaporation", options, spoken=True), None)
        self.assertEqual(_match_choice("one or two", options, spoken=True), None)
        for spoken in ("ஒன்று", "uno", "واحد", "один", "١"):
            self.assertEqual(_match_choice(spoken, options, spoken=True), "1")
        self.assertIsNone(_match_choice("one or three", options, spoken=True))

    def seat(self, seat_id="A", locale="en", *, two_levels=True, submit=None):
        sink = ScriptedSeatPort()
        seat = SeatController(fixture_pack(two_levels), seat_id, locale, sink, request_tutor=submit)
        seat.start()
        return seat

    def event(self, seat, kind, value=""):
        self.sequence += 1
        return SeatEvent(seat.state.seat_id, seat.state.session_id, str(self.sequence), kind, value)

    def send(self, seat, kind, value=""):
        return seat.dispatch(self.event(seat, kind, value))

    def finish(self, seat):
        self.assertTrue(self.send(seat, "clip_finished", seat.state.playback_token))

    def setUp(self):
        self.sequence = 0

    def start_advanced(self, seat):
        for _ in range(3):
            self.finish(seat)
            self.assertTrue(self.send(seat, "button", "a"))
        self.finish(seat)
        self.assertTrue(self.send(seat, "button", "advanced"))

    def test_all_scores_and_voice_button_parity(self):
        for expected in range(4):
            with self.subTest(score=expected):
                buttons, voice = self.seat(), self.seat("B", "es")
                self.assertIsNone(voice.level)
                for index in range(3):
                    self.finish(buttons)
                    self.finish(voice)
                    answer = "a" if index < expected else "b"
                    text = "uno" if answer == "a" else "dos"
                    previous = voice.state.placement
                    self.assertTrue(self.send(voice, "recognized", text))
                    self.assertEqual(voice.state.pending_choice, answer)
                    self.assertEqual(voice.state.placement, previous)
                    self.assertEqual(voice.score, min(index, expected))
                    self.assertIn("pulsa Siguiente", voice.port.commands[-1].audio_ref)
                    self.assertFalse(self.send(voice, "confirm"))
                    self.assertEqual(voice.state.placement, previous)
                    self.finish(voice)
                    self.assertTrue(self.send(voice, "confirm"))
                    self.assertTrue(self.send(buttons, "button", answer))
                self.assertEqual(buttons.score, expected)
                self.assertEqual(voice.score, expected)
                self.assertEqual(voice.state.placement, buttons.state.placement)
                self.assertEqual(buttons.level, 1 if expected < 2 else 2)
                self.assertEqual(voice.level, buttons.level)
                self.assertEqual({lesson_id for lesson_id, _ in voice.choices}, {"basic", "advanced"})

    def test_academic_placement_score_is_independent_of_delivery_language(self):
        canonical = fixture_pack(two_levels=True)
        for locale in ("en", "es", "ta", "ar", "uk"):
            with self.subTest(locale=locale):
                localized_questions = tuple(replace(
                    question,
                    text=SeatTranslation(question.text.en, question.text.es, locale,
                                         f"{locale} academic question {index}"),
                    options=tuple(replace(option, text=SeatTranslation(
                        option.text.en, option.text.es, locale, f"{locale} answer {option.id}"))
                        for option in question.options),
                ) for index, question in enumerate(canonical.placement))
                pack = replace(canonical, placement=localized_questions)
                seat = SeatController(pack, "A", locale, ScriptedSeatPort())
                seat.start()
                for index in range(len(pack.placement)):
                    self.finish(seat)
                    self.assertTrue(self.send(seat, "button", "a" if index == 0 else "b"))
                self.assertEqual((seat.academic_score, seat.academic_level), (1, 1))

    def test_one_level_and_cancelled_or_unclear_spoken_choice(self):
        one = self.seat(two_levels=False)
        self.assertEqual(one.level, 1)
        self.assertEqual(one.choices, (("basic", "Halves"),))
        self.assertIn("Choose a lesson", one.port.commands[-1].audio_ref)

        seat = self.seat()
        self.finish(seat)
        packet = self.event(seat, "speech")
        self.assertTrue(seat.capture_choice(packet, b"transient", lambda audio, locale: "one"))
        self.assertEqual(seat.state.pending_choice, "a")
        self.assertFalse(seat.capture_choice(packet, b"transient", lambda audio, locale: "one"))
        self.assertTrue(self.send(seat, "cancel"))
        self.finish(seat)
        self.finish(seat)
        self.assertFalse(self.send(seat, "confirm"))
        self.assertEqual(seat.state.placement, ())
        self.assertIsNone(seat.state.pending_choice)

        def unavailable(audio, locale):
            raise ServiceError("unavailable")

        self.assertTrue(seat.capture_choice(self.event(seat, "speech"), b"noise", unavailable))
        self.assertIn("Try again", seat.port.commands[-1].audio_ref)
        self.assertIsNone(seat.state.pending_choice)
        self.assertEqual(seat.state.placement, ())

    def test_ready_hint_does_not_preempt_and_resumes_exactly_once(self):
        requests = []
        seat = self.seat(submit=requests.append)
        peer = self.seat("B", "es")
        self.start_advanced(seat)
        self.start_advanced(peer)
        token = seat.state.playback_token

        event = self.event(seat, "help")
        self.assertTrue(seat.request_help(event, text="How?"))
        self.assertFalse(seat.request_help(event, text="Duplicate"))
        self.assertFalse(seat.request_help(self.event(seat, "help"), text="Outstanding"))
        self.assertFalse(peer.deliver(TutorResult(requests[0], "wrong-seat.wav")))
        self.assertFalse(seat.deliver(TutorResult(replace(requests[0], locale="es"), "wrong-locale.wav")))
        self.assertTrue(seat.deliver(TutorResult(requests[0], "hint-en.wav")))
        self.assertFalse(seat.deliver(TutorResult(requests[0], "duplicate.wav")))
        self.assertEqual(seat.state.playback_token, token)

        peer_token = peer.state.playback_token
        self.finish(seat)
        self.assertEqual(peer.state.playback_token, peer_token)
        self.assertFalse(self.send(seat, "clip_finished", token))
        self.assertEqual(seat.port.commands[-1].request_id, requests[0].request_id)
        self.finish(seat)
        self.finish(seat)
        trace = [(cmd.kind, cmd.audio_ref) for cmd in seat.port.commands if cmd.kind != "prompt"]
        self.assertEqual(trace, [
            ("clip", "compare-en.wav"), ("hint", "hint-en.wav"), ("clip", "recap-en.wav"),
        ])
        self.assertEqual(seat.state.next_clip_index, 2)

    def test_refresher_returns_and_discards_stale_lesson_results(self):
        requests = []
        seat = self.seat(submit=requests.append)
        self.start_advanced(seat)
        self.assertTrue(seat.request_help(self.event(seat, "help"), text="?"))
        self.assertTrue(self.send(seat, "refresher"))
        self.assertEqual(seat.state.lesson_id, "advanced")
        self.finish(seat)
        self.assertEqual(seat.state.refresher_return, ("advanced", 1))
        self.assertEqual(seat.state.lesson_id, "basic")
        self.assertFalse(self.send(seat, "refresher"))
        self.assertFalse(seat.deliver(TutorResult(requests[0], "old-lesson.wav")))
        self.finish(seat)
        self.assertEqual(seat.state.lesson_id, "advanced")
        self.assertEqual(seat.state.next_clip_index, 1)
        self.assertIsNone(seat.state.refresher_return)
        self.finish(seat)
        self.finish(seat)
        trace = [(cmd.kind, cmd.audio_ref) for cmd in seat.port.commands if cmd.kind != "prompt"]
        self.assertEqual(trace, [
            ("clip", "compare-en.wav"), ("refresher", "intro-en.wav"), ("clip", "recap-en.wav"),
        ])

    def test_switching_lessons_saves_and_resumes_independent_progress(self):
        seat = self.seat()
        self.start_advanced(seat)
        self.assertTrue(self.send(seat, "menu"))
        self.finish(seat)
        self.assertEqual(next(item.next_clip_index for item in seat.state.lesson_progress
                              if item.lesson_id == "advanced"), 1)
        self.finish(seat)
        self.assertTrue(self.send(seat, "recognized", "Halves"))
        self.finish(seat)
        self.assertTrue(self.send(seat, "confirm"))
        self.assertEqual(seat.state.lesson_id, "basic")
        self.assertEqual(seat.state.next_clip_index, 0)
        self.finish(seat)
        self.assertEqual(seat.state.next_clip_index, 1)

        self.assertTrue(self.send(seat, "menu"))
        self.finish(seat)
        self.assertTrue(self.send(seat, "button", "advanced"))
        self.assertEqual(seat.state.lesson_id, "advanced")
        self.assertEqual(seat.state.next_clip_index, 1)
        self.assertEqual(seat.port.commands[-1].audio_ref, "recap-en.wav")

    def test_reset_and_restore_fence_old_and_cross_seat_events(self):
        requests = []
        seat = self.seat(submit=requests.append)
        peer = self.seat("B", "es")
        self.start_advanced(seat)
        old = self.event(seat, "clip_finished", seat.state.playback_token)
        self.assertFalse(peer.dispatch(old))
        self.assertTrue(seat.request_help(self.event(seat, "help"), text="?"))
        sink = ScriptedSeatPort()
        restarted = SeatController(seat.pack, "A", "en", sink, restored=seat.state)
        restarted.start()
        self.assertFalse(restarted.dispatch(old))
        self.assertFalse(restarted.deliver(TutorResult(requests[0], "stale.wav")))
        self.assertIsNone(restarted.state.pending_request_id)
        self.assertEqual(sink.commands[-1].audio_ref, "compare-en.wav")
        current = self.event(restarted, "clip_finished", restarted.state.playback_token)
        self.assertTrue(restarted.dispatch(current))
        self.assertFalse(restarted.dispatch(current))
        self.assertEqual(restarted.state.next_clip_index, 1)

        seat.reset("es")
        self.assertFalse(seat.dispatch(old))
        self.assertEqual(seat.state.locale, "es")
        self.assertEqual(seat.state.placement, ())
        self.assertFalse(seat.deliver(TutorResult(requests[0], "old-session.wav")))

    def test_busy_callback_falls_back_at_idle_in_selected_language(self):
        seat = self.seat("B", "es", two_levels=False, submit=lambda request: False)
        self.finish(seat)
        self.assertTrue(self.send(seat, "button", "basic"))
        self.finish(seat)
        self.assertIsNone(seat.state.playback_token)
        self.assertTrue(seat.request_help(self.event(seat, "help"), audio=b"speech"))
        self.assertEqual(seat.port.commands[-1].audio_ref, "basic-hint-es.wav")
        self.assertIsNotNone(seat.port.commands[-1].request_id)
        self.assertIsNone(seat.state.pending_request_id)


class TestSubprocessSeatPort(unittest.TestCase):
    def test_an_independent_port_finishes_while_other_waits(self):
        started = Event()
        released = Event()
        first_done = Event()
        second_done = Event()

        def hold(command):
            started.set()
            released.wait(5)

        argv = (sys.executable, "-c", "pass")
        a = CommandSeatPort(argv, Path, lambda command: first_done.set(), on_start=hold)
        b = CommandSeatPort(argv, Path, lambda command: second_done.set())
        try:
            a.play(PlayCommand("A", "sid-a", "clip-a", "clip", "test"))
            self.assertTrue(started.wait(5))
            b.play(PlayCommand("B", "sid-b", "clip-b", "clip", "test"))
            self.assertTrue(second_done.wait(5))
            self.assertFalse(first_done.is_set())
            released.set()
            self.assertTrue(first_done.wait(5))
        finally:
            released.set()
            a.close()
            b.close()
