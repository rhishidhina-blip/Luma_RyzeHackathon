from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from ryze.app import Laptop
from ryze.fixtures import FixturePorts, FRACTIONS
from ryze.generation_options import GenerationOptions, current_options
from ryze.local_services import _teaching_target
from ryze.contracts import Source


class GenerationOptionTests(TestCase):
    def test_light_pool_requires_two_independent_correct_answers(self):
        from dataclasses import replace
        from ryze.contracts import Assessment, AssessmentItem, LessonPackV2
        from ryze.fixtures import fixture_pack
        from ryze.seat import SeatController, ScriptedSeatPort
        from ryze.contracts import SeatEvent
        base = fixture_pack()
        lessons = []
        for lesson in base.lessons:
            items = tuple(AssessmentItem(f"item-{lesson.id}-{i}", f"p-{lesson.id}-{i}", "mcq",
                base.placement[0].text, lesson.clips[0].evidence, "uploaded",
                lesson.hint.text, lesson.hint.text, base.placement[0].options, "a") for i in range(2))
            lessons.append(Assessment(lesson.id, items))
        pack = LessonPackV2(base.id, base.revision, base.sources, base.levels, base.placement, base.lessons, tuple(lessons))
        seat = SeatController(pack, "A", "en", ScriptedSeatPort())
        serial = 0
        def send(kind, value):
            nonlocal serial
            serial += 1
            return seat.dispatch(SeatEvent("A", seat.state.session_id, str(serial), kind, value))
        def drain():
            for _ in range(30):
                if not seat.state.playback_token: return
                send("clip_finished", seat.state.playback_token)
            raise AssertionError("Playback did not stop")
        seat.start(); drain()
        for question in pack.placement:
            send("button", question.key); drain()
        send("button", pack.lessons[0].id); drain()
        for _ in range(2):
            send("button", "a"); drain()
        self.assertTrue(seat.state.mastery.complete)

    def test_validation_counts_and_request_isolation(self):
        for mode, count in [('light', 2), ('standard', 3), ('extended', 5)]:
            options = GenerationOptions.from_data(dict(questions=mode, languages=['en']))
            self.assertEqual(options.question_count, count)
        for data in [dict(languages=[]), dict(languages=['xx']), dict(languages='es'),
                     dict(questions='100'), dict(length='infinite')]:
            with self.assertRaises(ValueError):
                GenerationOptions.from_data(data)
        before = current_options.get()
        scope = current_options.set(GenerationOptions(length='brief'))
        try:
            minimum, target = _teaching_target(Source.create('input', FRACTIONS))
            self.assertIn('30–60', target)
            self.assertLessEqual(minimum, len(FRACTIONS.split()) // 2)
        finally:
            current_options.reset(scope)
        self.assertEqual(current_options.get(), before)

    def test_question_modes_change_joint_schema_without_extra_question_call(self):
        from copy import deepcopy
        from ryze.local_services import LocalServices, RuntimeConfig
        from ryze.fixtures import GARDEN
        draft = {"id": "plants", "levels": 1, "placement": [], "lessons": [{
            "id": "mint", "level": 1, "title": "Mint", "prerequisite": None,
            "clips": [{"text": "Mint grows leaves.", "evidence": [{"segment": 0}]}],
            "hint": {"text": "Review the plant description.", "evidence": [{"segment": 0}]},
            "practice": []}]}
        with TemporaryDirectory() as directory:
            ports = LocalServices(RuntimeConfig(scratch=Path(directory)))
            ports._joint_generation = True
            ports._practice_drafts = {}
            for mode, count in [('light', 2), ('standard', 3), ('extended', 5)]:
                ports._sufficiency_cache = set()
                scope = current_options.set(GenerationOptions(questions=mode))
                try:
                    with (patch.object(ports, '_llm', side_effect=[{'usable': True}, deepcopy(draft)]) as qwen,
                          patch.object(ports.translator, 'translate_batch', side_effect=lambda texts, *a, **k: tuple(texts))):
                        ports.generate(Source.create('input', GARDEN), ('en', 'es'))
                    schema = qwen.call_args.kwargs['schema']['properties']['lessons']['items']['properties']['practice']
                    self.assertEqual((schema['minItems'], schema['maxItems']), (count, count))
                    self.assertEqual(qwen.call_count, 2)
                finally:
                    current_options.reset(scope)

    def test_selected_language_preparation_and_restart(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            app = Laptop(root, FixturePorts(), None, device_mode=True)
            try:
                options = GenerationOptions(languages=('en',))
                report = app.import_text(FRACTIONS, True, options=options)
                self.assertEqual(report.status, 'published', report.error)
                delivery = app.delivery(report.review_id)
                self.assertEqual(delivery['languages'], ['en'])
                self.assertEqual(set(delivery['samples']), {'en'})
                self.assertTrue((root / delivery['samples']['en']).read_bytes().startswith(b'RIFF'))
                with self.assertRaisesRegex(ValueError, 'prepared in'):
                    app.start('A', 'es')
                app.start('A', 'en')
                self.assertIsNotNone(app.device_audio('A', app.device_session('A')))
            finally:
                app.close()
            restored = Laptop(root, FixturePorts(), None, device_mode=True)
            try:
                restored.restore()
                self.assertEqual(restored.seats['A'].state.locale, 'en')
                self.assertEqual(restored.delivery(report.review_id)['languages'], ['en'])
            finally:
                restored.close()

    def test_speaker_rejects_multiple_languages_and_failed_preparation_cannot_publish(self):
        with TemporaryDirectory() as directory:
            app = Laptop(Path(directory), FixturePorts(), None)
            try:
                app.audio_mode = 'speaker'
                with self.assertRaisesRegex(ValueError, 'exactly one'):
                    app.import_text(FRACTIONS, True, options=GenerationOptions())
                def fail_preparation(pack, *args):
                    self.assertFalse((app.store.root / 'reviews' / pack.revision / 'verified.sha256').exists())
                    raise ValueError('voice unavailable')
                with patch.object(app, 'prepare_delivery', side_effect=fail_preparation):
                    result = app.import_text(FRACTIONS, True, options=GenerationOptions(languages=('en',)))
                self.assertEqual(result.status, 'invalid')
                self.assertIsNone(app.store.published())
                from ryze.generation import PackError
                with self.assertRaises(PackError):
                    app.store.approve(result.review_id)
                self.assertEqual(current_options.get(), GenerationOptions())
            finally:
                app.close()
