from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import json
from dataclasses import asdict

from ryze.generation import PackStore
from ryze.simulate import simulate


class LaptopTests(unittest.TestCase):
    def test_subject_switching_preserves_per_seat_progress_and_restart(self):
        from threading import Event

        from ryze.app import Laptop
        from ryze.fixtures import FRACTIONS, GARDEN, FixturePorts

        with TemporaryDirectory() as directory:
            root = Path(directory)
            ports = FixturePorts()
            store = PackStore(root)
            garden = store.import_text(GARDEN, ports, approve=True).pack
            fractions = store.import_text(FRACTIONS, ports, approve=True).pack
            laptop = Laptop(root, ports, None)

            def finish(app, seat_id):
                token = app.seats[seat_id].state.playback_token
                self.assertIsNotNone(token)
                self.assertTrue(app.event(seat_id, "clip_finished", token))

            try:
                learner_a = laptop.start("A", "en")
                learner_b = laptop.start("B", "es")
                self.assertEqual(learner_a.state.pack_revision, fractions.revision)
                finish(laptop, "A")
                self.assertTrue(laptop.event("A", "button", "a"))
                self.assertEqual(learner_a.state.placement, ("a",))
                peer_before = learner_b.state

                self.assertTrue(laptop.speech_choice("A", b"switch subject to Mint"))
                for _ in range(100):
                    if laptop.seats["A"].state.pack_revision == garden.revision:
                        break
                    Event().wait(0.01)
                learner_a = laptop.seats["A"]
                self.assertEqual(learner_a.state.pack_revision, garden.revision)
                self.assertEqual(learner_a.state.placement, ())
                self.assertEqual(learner_b.state, peer_before)
                finish(laptop, "A")
                self.assertTrue(laptop.event("A", "button", "basic"))
                finish(laptop, "A")
                self.assertEqual(learner_a.state.next_clip_index, 1)

                learner_a = laptop.switch_subject("A", fractions.revision)
                self.assertEqual(learner_a.state.placement, ("a",))
                learner_a = laptop.switch_subject("A", garden.revision)
                self.assertEqual((learner_a.state.lesson_id, learner_a.state.next_clip_index),
                                 ("basic", 1))
                self.assertEqual(learner_b.state, peer_before)
            finally:
                laptop.close()

            restored = Laptop(root, ports, None)
            try:
                restored.restore()
                learner_a = restored.seats["A"]
                learner_b = restored.seats["B"]
                self.assertEqual(learner_a.state.pack_revision, garden.revision)
                self.assertEqual((learner_a.state.lesson_id, learner_a.state.next_clip_index),
                                 ("basic", 1))
                self.assertEqual(learner_b.state.pack_revision, fractions.revision)
                self.assertEqual(learner_b.state.placement, ())
                peer_restored = learner_b.state
                learner_a = restored.switch_subject("A", fractions.revision)
                self.assertEqual(learner_a.state.placement, ("a",))
                self.assertEqual(learner_b.state, peer_restored)
            finally:
                restored.close()

    def test_lesson_progress_survives_laptop_restart_per_seat(self):
        from ryze.app import Laptop
        from ryze.fixtures import FixturePorts, fixture_pack

        with TemporaryDirectory() as directory:
            root = Path(directory)
            ports = FixturePorts()
            store = PackStore(root)
            pack = store._render(fixture_pack(two_levels=True), ports, "lesson-progress")
            (root / "published.json").write_text(json.dumps(asdict(pack)), encoding="utf-8")
            laptop = Laptop(root, ports, None)

            def finish(seat_id):
                token = laptop.seats[seat_id].state.playback_token
                self.assertIsNotNone(token)
                self.assertTrue(laptop.event(seat_id, "clip_finished", token))

            try:
                seat = laptop.start("A", "en")
                for _ in pack.placement:
                    finish("A")
                    self.assertTrue(laptop.event("A", "button", "a"))
                self.assertTrue(laptop.event("A", "button", "advanced"))
                finish("A")  # Finish the last placement prompt to enter the lesson.
                self.assertTrue(laptop.event("A", "menu"))
                finish("A")
                self.assertEqual(next(progress.next_clip_index for progress in seat.state.lesson_progress
                                      if progress.lesson_id == "advanced"), 1)
                finish("A")  # Menu prompt.
                self.assertTrue(laptop.event("A", "button", "basic"))
                finish("A")  # Basic lesson clip.
                self.assertTrue(laptop.event("A", "menu"))
                finish("A")  # Menu prompt.
                saved = json.loads((root / "seats.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["A"]["lesson_progress"][0]["lesson_id"], "advanced")
            finally:
                laptop.close()

            restored = Laptop(root, ports, None)
            try:
                restored.restore()
                seat = restored.seats["A"]
                self.assertTrue(restored.event("A", "clip_finished", seat.state.playback_token))
                self.assertTrue(restored.event("A", "button", "advanced"))
                self.assertEqual(seat.state.lesson_id, "advanced")
                self.assertEqual(seat.state.next_clip_index, 1)
                self.assertTrue(seat.port.commands[-1].audio_ref.endswith("/recap-en.wav"))
                self.assertNotIn("B", restored.seats)
            finally:
                restored.close()

    def test_live_seat_switch_keeps_other_seat_and_placement_answers(self):
        from dataclasses import replace
        from unittest.mock import patch

        from ryze.app import Laptop
        from ryze.fixtures import fixture_pack
        from ryze.local_services import LocalServices, RuntimeConfig
        from ryze.seat import ScriptedSeatPort

        pack = fixture_pack(two_levels=True)
        with TemporaryDirectory() as directory:
            ports = LocalServices(RuntimeConfig())
            languages = dict.fromkeys(("en", "es", "ta", "ar", "uk"), "test")
            laptop = Laptop(directory, ports, None, scripted=False,
                            playback={"A": (), "B": ()})
            try:
                with (patch.object(laptop, "_learner_pack", return_value=pack),
                      patch.object(ports, "seat_languages", return_value=languages),
                      patch.object(ports.translator, "translate_batch",
                                   side_effect=lambda texts, source, target, **kw:
                                   tuple(f"{target} {item}" for item in texts)),
                      patch("ryze.app.CommandSeatPort", side_effect=lambda *a, **kw: ScriptedSeatPort())):
                    peer = laptop.start("B", "es")
                    before = peer.state
                    first = laptop.start("A", "en")
                    self.assertTrue(laptop.event("A", "clip_finished", first.state.playback_token))
                    self.assertTrue(laptop.event("A", "button", first.choices[0][0]))
                    placement = first.state.placement
                    for locale in ("ta", "ar", "uk", "es", "en"):
                        old_session = laptop.seats["A"].state.session_id
                        seat = laptop.switch_language("A", locale)
                        self.assertNotEqual(seat.state.session_id, old_session)
                        self.assertEqual(seat.state.placement, placement)
                        self.assertEqual(peer.state, before)
                        self.assertIs(pack, laptop.canonical_pack)
                        first_clip = seat.pack.lessons[0].clips[0]
                        if locale in {"ta", "ar", "uk"}:
                            self.assertTrue(seat.port.commands[-1].audio_ref.startswith(f"prompt:{locale} "))
                            self.assertTrue(first_clip.audio.get(locale).startswith(f"localized:{locale} "))
                            self.assertEqual(first_clip.evidence, pack.lessons[0].clips[0].evidence)
                        self.assertEqual(replace(peer.state, locale="es"), before)
            finally:
                laptop.close()

    def test_two_fresh_runs_and_restart(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback), TemporaryDirectory() as directory:
                root = Path(directory)
                self.assertEqual(simulate(root, fallback=fallback)["fifo"], ["A", "B"])
                self.assertEqual(PackStore(root).published().levels, 2)

    def test_facilitator_handlers_without_socket(self):
        from email.message import Message
        from io import BytesIO
        from urllib.parse import urlencode
        from unittest.mock import patch

        from ryze.app import Laptop, serve
        from ryze.fixtures import FRACTIONS, GARDEN, FixturePorts

        with TemporaryDirectory() as directory:
            laptop = Laptop(directory, FixturePorts(), None)
            try:
                with patch("ryze.app.ThreadingHTTPServer") as factory:
                    server = factory.return_value.__enter__.return_value
                    server.server_port = 8765
                    serve(laptop, 8765)
                handler = factory.call_args.args[1]

                def request(path="/", **action):
                    instance = object.__new__(handler)
                    instance.server = server
                    instance.path = path
                    instance.headers = Message()
                    instance.headers["Host"] = "127.0.0.1:8765"
                    instance.wfile = BytesIO()
                    statuses = []
                    headers = {}
                    instance.send_response = statuses.append
                    instance.send_header = headers.__setitem__
                    instance.end_headers = lambda: None
                    if action:
                        payload = urlencode(action).encode()
                        instance.rfile = BytesIO(payload)
                        instance.headers["Content-Length"] = str(len(payload))
                        instance.do_POST()
                    else:
                        instance.do_GET()
                    return statuses[0], headers.get("Location"), instance.wfile.getvalue()

                self.assertIn(b'id="hero-title"', request()[2])
                self.assertIn(b"Load .txt or .pdf", request("/facilitator")[2])
                status, _, preview = request("/facilitator", action="preview", source=FRACTIONS, languages="en")
                self.assertEqual(status, 200)
                self.assertIn(b"Approve validated preview", preview)
                self.assertIn(b"published", request("/facilitator", action="publish", source=FRACTIONS, languages="en")[2])
                garden = laptop.store.import_text(GARDEN, laptop.ports, approve=True).pack
                fractions = laptop.store.import_text(FRACTIONS, laptop.ports, approve=True).pack

                status, _, learner = request("/learner")
                self.assertEqual(status, 200)
                self.assertIn(b"A en", learner)
                self.assertIn(b"B es", learner)
                self.assertNotIn(b"Load .txt or .pdf", learner)
                status, seat_a, _ = request("/learner", action="A en")
                self.assertEqual((status, seat_a), (303, "/learner?seat=A"))
                self.assertEqual(request("/?seat=A")[:2], (303, seat_a))
                self.assertIn(b"Placement or lesson menu", request(seat_a)[2])
                self.assertNotIn(b"<h2>Seat B", request(seat_a)[2])
                self.assertEqual(request(seat_a, action="A finish")[:2], (303, seat_a))
                self.assertEqual(request(seat_a, action="A choose a")[:2], (303, seat_a))
                self.assertEqual(laptop.seats["A"].state.placement, ("a",))
                pack = laptop.store.published()
                for question in pack.placement[1:]:
                    self.assertEqual(request(seat_a, action=f"A finish")[:2], (303, seat_a))
                    self.assertEqual(laptop.seats["A"].state.playback_token, None)
                    self.assertEqual(request(seat_a, action=f"A choose {question.key}")[:2], (303, seat_a))
                if laptop.seats["A"].state.playback_token:
                    self.assertEqual(request(seat_a, action="A finish")[:2], (303, seat_a))
                lesson_id = laptop.seats["A"].choices[0][0]
                self.assertEqual(request(seat_a, action=f"A choose {lesson_id}")[:2], (303, seat_a))
                active_lesson = request(seat_a)[2]
                self.assertIn(b"Lessons", active_lesson)
                self.assertIn(b"Subject:", active_lesson)
                self.assertEqual(request(seat_a, action=f"A subject {garden.revision}")[:2],
                                 (303, seat_a))
                self.assertEqual(laptop.seats["A"].state.pack_revision, garden.revision)
                self.assertEqual(request(seat_a, action=f"A subject {fractions.revision}")[:2],
                                 (303, seat_a))
                self.assertEqual(laptop.seats["A"].state.pack_revision, fractions.revision)
                self.assertEqual(len(laptop.seats["A"].state.placement), len(fractions.placement))
                self.assertEqual(request(seat_a, action="A menu")[:2], (303, seat_a))
                if laptop.seats["A"].state.playback_token:
                    self.assertEqual(request(seat_a, action="A finish")[:2], (303, seat_a))
                self.assertIsNone(laptop.seats["A"].state.lesson_id)
                self.assertEqual(request("/facilitator", action="B es")[:2], (303, "/facilitator"))
                self.assertEqual(laptop.seats["B"].state.locale, "es")
            finally:
                laptop.close()
