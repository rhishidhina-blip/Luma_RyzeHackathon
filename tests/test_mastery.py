from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ryze.app import Laptop
from ryze.contracts import AnswerRubric, Assessment, AssessmentItem, GradeResult, LessonPackV2, SeatEvent
from ryze.fixtures import FixturePorts, fixture_pack
from ryze.seat import ScriptedSeatPort, SeatController


def practice_pack():
    base = fixture_pack()
    assessments = []
    for lesson in base.lessons:
        text = lesson.clips[0].text
        evidence = lesson.clips[0].evidence
        items = tuple(
            AssessmentItem(f"{lesson.id}-{n}", f"{lesson.id}-problem-{n}",
                           "mcq" if n != 1 else "free_response", text, evidence, "uploaded",
                           text, text, base.placement[0].options if n != 1 else (),
                           "a" if n != 1 else None,
                           AnswerRubric(required_facts=(text,)) if n == 1 else None)
            for n in range(8)
        )
        assessments.append(Assessment(lesson.id, items))
    return LessonPackV2(base.id, base.revision, base.sources, base.levels, base.placement,
                        base.lessons, tuple(assessments))


class MasteryTests(unittest.TestCase):
    def setUp(self):
        self.number = 0
        self.pack = practice_pack()
        self.seat = SeatController(self.pack, "A", "en", ScriptedSeatPort())
        self.seat.start()
        self.drain()
        for _ in self.pack.placement:
            self.assertTrue(self.send("button", "a"))
            self.drain()
        self.assertTrue(self.send("button", self.pack.lessons[1].id))
        self.drain()

    def event(self, kind, value=""):
        self.number += 1
        return SeatEvent("A", self.seat.state.session_id, str(self.number), kind, value)

    def send(self, kind, value=""):
        return self.seat.dispatch(self.event(kind, value))

    def drain(self):
        for _ in range(30):
            token = self.seat.state.playback_token
            if token is None:
                return
            self.assertTrue(self.send("clip_finished", token))
        self.fail("Playback did not yield to the learner")

    def free_response(self, status):
        self.assertTrue(self.send("response", "A learner response"))
        self.assertIsNone(self.seat.begin_grade(self.event("confirm")))
        self.drain()
        item, response = self.seat.begin_grade(self.event("confirm"))
        self.assertEqual(response, "A learner response")
        session = self.seat.state.session_id
        self.assertFalse(self.seat.finish_grade("stale-session", item, GradeResult(status)))
        self.assertTrue(self.seat.finish_grade(session, item, GradeResult(status)))
        self.drain()

    def test_assisted_answer_requires_fresh_item_and_independent_mastery(self):
        first = self.seat.practice_item.problem_id
        self.assertTrue(self.send("practice_hint"))
        self.drain()
        self.assertTrue(self.send("button", "a"))
        self.drain()
        self.assertEqual(self.seat.state.mastery.correct_problem_ids, ())
        self.assertNotEqual(first, self.seat.practice_item.problem_id)
        self.free_response("correct")
        for _ in range(2):
            self.assertTrue(self.send("button", "a"))
            self.drain()
        self.assertTrue(self.seat.state.mastery.complete)

    def test_fundamentals_mastery_returns_to_original_with_fresh_items(self):
        original = self.seat.state.lesson_id
        self.assertTrue(self.send("button", "b"))
        self.assertIn("That's incorrect.", self.seat.port.commands[-1].audio_ref)
        self.drain()
        self.free_response("incorrect")
        self.assertNotEqual(original, self.seat.state.lesson_id)
        self.assertEqual(self.seat.state.mastery.return_lesson_id, original)
        self.assertTrue(any("Let's practice the basics first." in command.audio_ref
                            for command in self.seat.port.commands))
        self.assertTrue(self.send("button", "a"))
        self.assertEqual(self.seat.port.commands[-1].audio_ref, "prompt:Correct.")
        self.drain()
        self.free_response("correct")
        self.assertTrue(self.send("button", "a"))
        self.drain()
        self.assertEqual(self.seat.state.lesson_id, original)
        self.assertEqual(self.seat.state.mastery.correct_problem_ids, ())
        self.assertFalse(self.seat.state.mastery.complete)
        self.assertTrue(any("Returning to your lesson." in command.audio_ref
                            for command in self.seat.port.commands))

    def test_spanish_spoken_practice_scores_only_after_readback_and_confirmation(self):
        state = self.seat.state
        self.seat = SeatController(self.pack, "A", "es", ScriptedSeatPort(),
                                   restored=replace(state, locale="es"))
        self.seat.start()
        self.drain()
        self.assertTrue(self.send("recognized", "uno"))
        self.assertIn("pulsa Siguiente", self.seat.port.commands[-1].audio_ref)
        self.assertFalse(self.send("confirm"))
        self.assertEqual(self.seat.state.mastery.correct_problem_ids, ())
        self.drain()
        self.assertTrue(self.send("confirm"))
        self.assertEqual(self.seat.port.commands[-1].audio_ref, "prompt:Correcto.")
        self.assertEqual(len(self.seat.state.mastery.correct_problem_ids), 1)

    def test_returning_to_menu_discards_unconfirmed_assessment_answer(self):
        self.assertTrue(self.send("button", "a"))
        self.drain()
        self.assertTrue(self.send("response", "A pending free response"))
        self.drain()
        self.assertTrue(self.send("menu"))
        self.drain()
        self.assertIsNone(self.seat.state.pending_choice)
        self.assertFalse(self.send("confirm"))
        self.assertIsNone(self.seat.state.lesson_id)

    def test_repeated_difficulty_at_lowest_level_replays_lesson_and_asks_fresh_item(self):
        self.assertTrue(self.send("button", "b"))
        self.drain()
        self.free_response("incorrect")
        fundamentals = self.seat.state.lesson_id
        self.assertTrue(self.send("button", "b"))
        self.drain()
        played = len(self.seat.port.commands)
        self.free_response("incorrect")
        self.assertEqual(self.seat.state.lesson_id, fundamentals)
        self.assertEqual(self.seat.state.mastery.wrong_count, 0)
        self.assertNotIn(self.seat.practice_item.problem_id, self.seat.state.mastery.seen_problem_ids)
        commands = self.seat.port.commands[played:]
        self.assertTrue(any("Let's review this lesson" in command.audio_ref for command in commands))
        self.assertTrue(any(command.kind == "clip" for command in commands))

    def test_restart_preserves_assistance_and_rejects_previous_session(self):
        self.assertTrue(self.send("practice_hint"))
        self.drain()
        before = self.seat.state
        old_event = SeatEvent("A", before.session_id, "late", "button", "a")
        self.seat = SeatController(self.pack, "A", "en", ScriptedSeatPort(), restored=before)
        self.seat.start()
        self.drain()
        self.assertNotEqual(self.seat.state.session_id, before.session_id)
        self.assertTrue(self.seat.state.mastery.assisted)
        self.assertFalse(self.seat.dispatch(old_event))
        self.assertTrue(self.send("button", "a"))
        self.drain()
        self.assertEqual(self.seat.state.mastery.correct_problem_ids, ())

    def test_other_seat_can_answer_while_first_waits_for_grade(self):
        first = self.seat
        self.assertTrue(self.send("button", "a"))
        self.drain()
        self.assertTrue(self.send("response", "Confirmed free response"))
        self.drain()
        item, _ = first.begin_grade(self.event("confirm"))
        second = SeatController(self.pack, "B", "es", ScriptedSeatPort())
        second.start()
        token = second.state.playback_token
        self.assertTrue(second.dispatch(SeatEvent("B", second.state.session_id, "heard", "clip_finished", token)))
        self.assertTrue(second.dispatch(SeatEvent("B", second.state.session_id, "answer", "button", "b")))
        self.assertEqual(second.state.placement, ("b",))
        self.assertTrue(first.finish_grade(first.state.session_id, item, GradeResult("correct")))
        self.assertEqual(len(first.state.mastery.correct_problem_ids), 2)
        self.assertEqual(second.state.placement, ("b",))

    def test_timed_out_grade_plays_fallback_without_mastery_credit(self):
        self.assertTrue(self.send("button", "a"))
        self.drain()
        self.assertTrue(self.send("response", "A learner response"))
        self.drain()
        item, _ = self.seat.begin_grade(self.event("confirm"))
        self.assertFalse(self.send("menu"))
        session = self.seat.state.session_id
        self.assertTrue(self.seat.finish_grade(session, item, GradeResult("uncertain", reason="timeout")))
        self.drain()
        self.assertTrue(self.seat.state.mastery.assisted)
        self.assertEqual(len(self.seat.state.mastery.correct_problem_ids), 1)
        self.free_response("correct")
        self.assertEqual(len(self.seat.state.mastery.correct_problem_ids), 1)

    def test_laptop_keeps_both_practice_seats_and_restores_progress(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with self.subTest("install fixture pack"):
                ports = FixturePorts()
                laptop = Laptop(root, ports, None)
                pack = laptop.store._render(self.pack, ports, "practice")
                (root / "published.json").write_text(json.dumps(asdict(pack)), encoding="utf-8")

            def finish(seat):
                for _ in range(30):
                    token = laptop.seats[seat].state.playback_token
                    if token is None:
                        return
                    self.assertTrue(laptop.event(seat, "clip_finished", token))
                self.fail("Playback did not yield to the learner")

            try:
                for seat, language, answer, lesson in (("A", "en", "a", 1), ("B", "es", "b", 0)):
                    laptop.start(seat, language)
                    finish(seat)
                    for _ in pack.placement:
                        self.assertTrue(laptop.event(seat, "button", answer))
                        finish(seat)
                    self.assertTrue(laptop.event(seat, "button", pack.lessons[lesson].id))
                    finish(seat)
                self.assertTrue(laptop.event("A", "button", "a"))
                finish("A")
                self.assertTrue(laptop.event("A", "response", "Transient scripted learner answer"))
                finish("A")
                self.assertNotIn("Transient scripted learner answer", (root / "seats.json").read_text())
                before = {seat: controller.state for seat, controller in laptop.seats.items()}
                self.assertEqual(len(before["A"].mastery.correct_problem_ids), 1)
                self.assertEqual(before["B"].mastery.correct_problem_ids, ())
            finally:
                laptop.close()

            laptop = Laptop(root, ports, None)
            try:
                laptop.restore()
                for seat in ("A", "B"):
                    after = laptop.seats[seat].state
                    self.assertEqual(after.mastery, before[seat].mastery)
                    self.assertNotEqual(after.session_id, before[seat].session_id)
                    self.assertIsNone(after.pending_choice)
            finally:
                laptop.close()

    def test_exhausted_practice_preserves_progress_and_recovers_on_retry_or_lesson_change(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ports = FixturePorts()
            laptop = Laptop(root, ports, None)
            assessments = tuple(replace(assessment, items=assessment.items[:1])
                                for assessment in self.pack.assessments)
            pack = laptop.store._render(replace(self.pack, assessments=assessments), ports, "short")
            (root / "published.json").write_text(json.dumps(asdict(pack)), encoding="utf-8")
            requests = []

            def submit(request, *, deliver, **kwargs):
                requests.append((request, deliver))
                return True

            def send(kind, value=""):
                return laptop.event("B", kind, value)

            def drain():
                for _ in range(30):
                    if (token := seat.state.playback_token) is None:
                        return
                    self.assertTrue(send("clip_finished", token))
                self.fail("Playback did not yield to the learner")

            try:
                with patch.object(laptop.queue, "submit", side_effect=submit):
                    seat = laptop.start("B", "es")
                    drain()
                    for _ in pack.placement:
                        self.assertTrue(send("button", "b"))
                        drain()
                    basic = pack.lessons[0].id
                    self.assertTrue(send("button", basic))
                    drain()
                    original = seat.practice_item
                    self.assertTrue(send("button", "a"))
                    drain()
                    self.assertEqual(len(requests), 1)
                    self.assertFalse(send("practice_retry"))

                    requests[0][1](original)
                    drain()
                    self.assertEqual(seat.state.mastery.correct_problem_ids, (original.problem_id,))
                    self.assertIn("Reintentar práctica", seat.port.commands[-1].audio_ref)
                    self.assertTrue(laptop.can_retry_practice(seat))
                    self.assertTrue(send("practice_retry"))
                    self.assertEqual(len(requests), 2)

                    requests[1][1](None)
                    drain()
                    self.assertTrue(send("menu"))
                    drain()
                    self.assertTrue(send("button", basic))
                    drain()
                    self.assertTrue(send("button", "a"))
                    drain()
                    self.assertEqual(len(requests), 3)

                    fresh = replace(original, id="fresh-item", problem_id="fresh-problem")
                    requests[2][1](fresh)
                    drain()
                    self.assertEqual(seat.practice_item.problem_id, fresh.problem_id)
                    self.assertFalse(laptop.can_retry_practice(seat))
                    self.assertTrue(send("practice_hint"))
                    drain()

                    laptop.restore()
                    seat = laptop.seats["B"]
                    self.assertEqual(len(requests), 4)
                    self.assertIn(fresh.problem_id, seat.state.mastery.seen_problem_ids)
                    requests[3][1](fresh)
                    drain()
                    self.assertTrue(laptop.can_retry_practice(seat))
                    self.assertIsNone(seat.practice_item)
                    self.assertEqual(seat.state.mastery.correct_problem_ids, (original.problem_id,))
            finally:
                laptop.close()
