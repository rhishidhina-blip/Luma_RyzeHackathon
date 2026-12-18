from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from sys import executable
import unittest
from unittest.mock import patch

from ryze.contracts import Source, Bilingual, AnswerRubric, AssessmentItem
from ryze.fixtures import fixture_pack
from ryze.generation import PackError, PackStore
from test_local_services import spoken_wav
from ryze.local_services import LocalServices, RuntimeConfig, _run
from ryze.contracts import ServiceError
from ryze.content_checks import numeric_claim_issues
from ryze.local_services import _equivalent_options
from ryze.contracts import Option


class LessonCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ports = LocalServices(RuntimeConfig(scratch=Path(self.temp.name)))

    def test_substantial_source_cannot_become_two_sentence_preview(self):
        source = Source.create('input', ' '.join(['Roots take in water from the soil.'] * 35))
        clip = {'text': 'Roots take in water.', 'evidence': [{'segment': 0}]}
        draft = {'id': 'plants', 'levels': 1, 'placement': [], 'lessons': [{
            'id': 'lesson', 'level': 1, 'title': 'Plants', 'clips': [clip, json.loads(json.dumps(clip))],
            'hint': json.loads(json.dumps(clip)), 'prerequisite': None}]}
        with (patch.object(self.ports, '_llm', side_effect=[{'usable': True}, draft]),
              patch.object(self.ports, '_localize_fields') as translate):
            with self.assertRaisesRegex(PackError, 'teaching words'):
                self.ports.generate(source, ('en', 'es'))
        translate.assert_not_called()

    def test_practice_never_receives_untaught_source_or_optional_hint(self):
        base = fixture_pack(garden=True)
        lesson = base.lessons[0]
        source = Source.create(base.sources[0].id, base.sources[0].text + ' A container holds 12 cups.')
        base = replace(base, sources=(source,))

        def generate(*args, **kwargs):
            self.ports._practice_drafts[lesson.id] = {'items': []}
            return base

        with (patch.object(self.ports, 'generate', side_effect=generate),
              patch.object(self.ports, '_items', side_effect=PackError('stop', retryable=False)) as items):
            with self.assertRaisesRegex(PackError, 'stop'):
                self.ports.generate_assessed(source, feedback='', deadline=monotonic() + 10)
        spans = items.call_args.args[1]
        expected = tuple(dict.fromkeys(span for clip in lesson.clips for span in clip.evidence))
        self.assertEqual(spans, expected)
        self.assertNotIn('A container holds 12 cups.', ' '.join(span.quote for span in spans))

    def test_word_problem_is_left_for_independent_review_while_numeric_gate_disabled(self):
        lesson = fixture_pack(garden=True).lessons[0]
        span = lesson.clips[0].evidence[0]
        data = {'items': [{'kind': 'free_response', 'question': 'How many cups does it contain?',
                'hint': 'Use the fraction of the total.', 'explanation': span.quote,
                'options': [], 'correct': None, 'facts': [span.quote], 'number': None}]}
        def localize(slots, deadline):
            for record, key in slots:
                record[key] = {'en': record[key], 'es': record[key]}
        with patch.object(self.ports, '_localize_fields', side_effect=localize):
            items = self.ports._items(lesson, (span,), count=1, offset=0,
                                     deadline=monotonic() + 10, draft=data)
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0].rubric.numeric_answer)

    def test_equivalent_fraction_is_not_misclassified_as_quantity_story_problem(self):
        clip = fixture_pack(garden=True).lessons[0].clips[0]
        item = AssessmentItem('item', 'problem', 'free_response',
                              Bilingual('Give an equivalent fraction for 3/5 with denominator 10.',
                                        'Da una fracción equivalente para 3/5 con denominador 10.'),
                              clip.evidence, 'uploaded', clip.text, clip.text,
                              rubric=AnswerRubric(required_facts=(Bilingual('6/10', '6/10'),)))
        from ryze.local_services import _numeric_rubric_issue
        self.assertEqual(_numeric_rubric_issue(item), '')

    def test_numeric_grade_accepts_requested_units_without_model_call(self):
        clip = fixture_pack(garden=True).lessons[0].clips[0]
        item = AssessmentItem('item', 'problem', 'free_response', clip.text, clip.evidence,
                              'uploaded', clip.text, clip.text)
        item = replace(item,
                       text=Bilingual('Calculate 12 × 3/4. How many cups is that?',
                                      'Calcula 12 × 3/4. ¿Cuántas tazas son?'),
                       rubric=AnswerRubric(numeric_answer='9'))
        with patch.object(self.ports, '_llm') as model:
            for locale, answer in [('en', '9'), ('en', '9 cups'), ('es', 'nueve tazas')]:
                self.assertEqual(self.ports.grade(item, answer, locale).status, 'correct')
            self.assertEqual(self.ports.grade(item, '8 cups', 'en').status, 'incorrect')
            self.assertEqual(self.ports.grade(item, '9 liters', 'en').status, 'uncertain')
        model.assert_not_called()

    def test_success_text_with_failed_process_is_not_success(self):
        with self.assertRaisesRegex(ServiceError, '^unavailable$'):
            _run([executable, '-c', 'print("success"); raise SystemExit(9)'], 3)

    def test_worked_equation_chains_keep_complete_sides(self):
        for text in ('1/2 + 1/4 = 2/4 + 1/4 = 3/4.',
                     '3/4 - 1/2 = 3/4 - 2/4 = 1/4.',
                     '1 + 2 × 3 = 7.', '1 + 2 + 3 = 6.'):
            with self.subTest(text=text):
                self.assertEqual(numeric_claim_issues(text, 'en'), ())
        for text in ('1/2 + 1/4 = 2/4 + 1/4 = 1/4.',
                     '1 + 2 × 3 = 9.', '1 ÷ 0 = 3.'):
            with self.subTest(text=text):
                self.assertTrue(numeric_claim_issues(text, 'en'))

    def test_equivalent_numeric_options_are_not_distinct_choices(self):
        clip = fixture_pack(garden=True).lessons[0].clips[0]
        item = AssessmentItem('item', 'problem', 'mcq', clip.text, clip.evidence,
                              'uploaded', clip.text, clip.text,
                              options=(Option('a', Bilingual('1/3', '1/3')),
                                       Option('b', Bilingual('2/6', '2/6'))), key='a')
        self.assertTrue(_equivalent_options(item))
        self.assertFalse(_equivalent_options(replace(item, options=(
            item.options[0], Option('b', Bilingual('1/6', '1/6'))))))

    def test_prose_numeric_gate_is_temporarily_opt_in(self):
        base = fixture_pack(garden=True)
        lesson = base.lessons[0]
        clip = replace(lesson.clips[0], text=Bilingual('1 + 1 = 3.', '1 + 1 = 3.'))
        pack = replace(base, lessons=(replace(lesson, clips=(clip,)),))
        with patch.dict('os.environ', {'RYZE_STRICT_NUMERIC_PROSE_CHECKS': '0'}):
            self.ports.check_numbers(pack)
        with patch.dict('os.environ', {'RYZE_STRICT_NUMERIC_PROSE_CHECKS': '1'}):
            with self.assertRaisesRegex(PackError, 'False numeric equality'):
                self.ports.check_numbers(pack)

    def test_repair_request_preserves_question_kind_and_deduplicates_input(self):
        lesson = fixture_pack(garden=True).lessons[0]
        fact = lesson.clips[0].text.en
        data = {'items': [{'kind': 'mcq', 'question': 'What grows on mint?',
                          'hint': 'Think of plant parts.', 'explanation': fact,
                          'options': ['Leaves', 'Roots'], 'correct_index': 0,
                          'facts': [fact], 'number': None}]}
        with (patch.object(self.ports, '_llm', return_value=data) as model,
              patch.object(self.ports.translator, 'translate_batch',
                           side_effect=lambda texts, *args, **kwargs: tuple(texts))):
            self.ports._items(lesson, lesson.clips[0].evidence, count=1, offset=0,
                              deadline=monotonic() + 10, required_kind='mcq')
        properties = model.call_args.kwargs['schema']['properties']['items']['items']['properties']
        self.assertEqual(properties['kind']['enum'], ['mcq'])
        self.assertEqual(model.call_args.args[1]['evidence'], [])

    def test_complete_generation_through_preview_with_bounded_evidence(self):
        texts = [
            'Roots take in water. They also take in minerals from the soil. These materials '
            'help the plant grow. Roots hold a plant in place, so it can stay supported '
            'while its other parts grow above the ground.',
            'Stems support plants. The stem connects the roots to the leaves. It carries water '
            'from the roots to other parts of a plant. This connection helps the leaves '
            'receive the water they need to make food.',
            'Leaves use sunlight to make food. Water reaches the leaves through the stem. '
            'Leaves need both water and sunlight for this job. This is why the parts of '
            'a plant work together rather than working alone.',
            'Flowers help plants reproduce. Some plants have flowers that later produce seeds. '
            'Seeds can grow into new plants when they have suitable conditions. Together, '
            'roots, stems, leaves, and flowers do different jobs that help a plant live.'
        ]
        source = ' '.join(texts)
        import re
        sentences = [m[0] for m in re.finditer(r'\S.*?(?:[.!?](?=\s|$)|$)', source)]
        clips = [{'text': text, 'evidence': [{'segment': sentences.index(sentence)}
                 for sentence in sentences if sentence in text]} for text in texts]
        practice = [
            {'kind': 'mcq', 'question': 'Which part takes in water?', 'options': ['Roots', 'Flowers'], 'correct_index': 0,
             'facts': [], 'number': None, 'hint': 'Look beneath the soil.',
             'explanation': 'Roots take in water.'},
            {'kind': 'mcq', 'question': 'Which part supports plants?', 'options': ['Stems', 'Flowers'], 'correct_index': 0,
             'facts': [], 'number': None, 'hint': 'Think about the connection to leaves.',
             'explanation': 'Stems support plants.'},
            {'kind': 'mcq', 'question': 'What do flowers help plants do?',
             'options': ['Reproduce', 'Take in water'], 'correct_index': 0,
             'facts': [], 'number': None,
             'hint': 'Think about the next generation.', 'explanation': 'Flowers help plants reproduce.'}]
        draft = {'id': 'plants', 'levels': 1, 'placement': [], 'lessons': [{
            'id': 'lesson', 'level': 1, 'title': 'Plant parts', 'prerequisite': None,
            'clips': clips, 'hint': {'text': 'Think about each part and its job.',
                                    'evidence': [{'segment': 0}]}, 'practice': practice}]}
        checks = dict.fromkeys(['entailment', 'translation', 'scoring', 'structure'], True)
        checks['answers'] = ['1', '1', '1']
        with (patch.object(self.ports, '_llm', side_effect=[{'usable': True}, draft, {'answers': ['1', '1', '1']}, checks]) as llm,
              patch.object(self.ports.translator, 'translate_batch',
                           side_effect=lambda texts, *args, **kwargs: tuple(texts)),
              patch.object(self.ports, 'synthesize', return_value=spoken_wav())):
            store = PackStore(Path(self.temp.name))
            result = store.import_text(source, self.ports)
        self.assertEqual(result.status, 'preview', result.error)
        self.assertIsNone(store.published())
        self.assertGreaterEqual(sum(len(clip.text.en.split()) for clip in result.pack.lessons[0].clips), 130)
        self.assertTrue(all(len(item.evidence) <= 8 for item in result.pack.assessments[0].items))
        self.assertEqual(llm.call_count, 4)
        self.assertTrue(all(item.kind == 'mcq' and len(item.options) == 2
                            and item.key in {option.id for option in item.options}
                            for assessment in result.pack.assessments for item in assessment.items))
