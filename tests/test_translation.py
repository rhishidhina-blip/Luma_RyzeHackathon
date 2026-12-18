from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

from ryze.contracts import AnswerRubric, AssessmentItem, Bilingual, ServiceError
from ryze.generation import PackStore
from ryze.local_services import LocalServices, RuntimeConfig
from ryze.translation import NllbBackend, TranslationService


class MemoryBackend:
    def __init__(self, translations):
        self.translations = translations
        self.calls = Counter()

    def translate(self, texts, source, target, deadline):
        self.calls[source, target] += len(texts)
        return [self.translations[source, target, text] for text in texts]


class TranslationTests(TestCase):
    def test_uses_configured_directions_and_caches_only_when_requested(self):
        backend = MemoryBackend({
            ("eng_Latn", "spa_Latn", "Intro"): "Introducción",
            ("spa_Latn", "tam_Taml", "Hola"): "வணக்கம்",
            ("tam_Taml", "eng_Latn", "வணக்கம்"): "Hello",
            ("eng_Latn", "fra_Latn", "Intro"): "Introduction",
        })
        translation = TranslationService(backend, languages={"fr": "fra_Latn"})
        self.assertEqual(translation.translate_batch(["Intro", "Intro"], "en", "es", cache=True),
                         ("Introducción", "Introducción"))
        self.assertEqual(translation.translate_batch(["Intro"], "en", "es", cache=True), ("Introducción",))
        self.assertEqual(translation.translate_batch(["Intro"], "en", "fr"), ("Introduction",))
        self.assertEqual(translation.translate_batch(["Hola"], "es", "ta"), ("வணக்கம்",))
        self.assertEqual(translation.translate_batch(["வணக்கம்"], "ta", "en"), ("Hello",))
        self.assertEqual(translation.translate_batch(["வணக்கம்"], "ta", "en"), ("Hello",))
        self.assertEqual(translation.translate_batch(["Private transcript"], "ta", "ta"), ("Private transcript",))
        self.assertEqual(translation.translate_batch(["1/2 + 1/2 = 1"], "en", "ta"), ("1/2 + 1/2 = 1",))
        self.assertEqual(backend.calls, {("eng_Latn", "spa_Latn"): 1, ("eng_Latn", "fra_Latn"): 1,
                                         ("spa_Latn", "tam_Taml"): 1, ("tam_Taml", "eng_Latn"): 2})

    def test_math_and_course_terms_survive_or_fail_closed(self):
        script = "Solve x + (2/3) = 4 with Ryze."
        backend = MemoryBackend({
            ("eng_Latn", "spa_Latn", script): "Resuelve x + (1/3) = 4 con Rize.",
        })
        translation = TranslationService(backend, protected_terms=("Ryze",))
        initial = backend.translate
        with patch.object(backend, "translate", side_effect=[
            initial([script], "eng_Latn", "spa_Latn", None), ["Resuelve [XQZ0XQZ] con [XQZ1XQZ]."],
        ]):
            self.assertEqual(translation.translate_batch([script], "en", "es"),
                             ("Resuelve x + (2/3) = 4 con Ryze.",))
        with patch.object(backend, "translate", side_effect=[
            ["Resuelve x + (1/3) = 4 con Rize."], ["Resuelve el problema."],
        ]):
            with self.assertRaisesRegex(ServiceError, "mathematical notation"):
                translation.translate_batch([script], "en", "es")

    def test_translates_every_sentence_of_questions_and_hints(self):
        first = "A container holds 12 cups of water when full."
        second = "If it is 3/4 full, how many cups does it contain?"
        hint = "Think of a whole object split into equal pieces."
        detail = "The denominator counts the pieces, and the numerator counts how many you are looking at."
        translations = {
            first: "Un recipiente contiene 12 tazas de agua cuando está lleno.",
            second: "Si está lleno a 3/4, ¿cuántas tazas contiene?",
            hint: "Piensa en un objeto entero dividido en partes iguales.",
            detail: "El denominador cuenta las partes y el numerador cuenta cuántas estás considerando.",
        }
        # Reproduce the observed backend behavior if multiple sentences go in as one input.
        backend = MemoryBackend({
            ("eng_Latn", "spa_Latn", script): result for script, result in {
                **translations, f"{first} {second}": translations[first], f"{hint} {detail}": translations[hint],
            }.items()
        })
        service = TranslationService(backend)
        scripts = [f"{first} {second}", f"{hint} {detail}", second]
        expected = (f"{translations[first]} {translations[second]}",
                    f"{translations[hint]} {translations[detail]}", translations[second])
        for _ in range(2):
            self.assertEqual(service.translate_batch(scripts, "en", "es", cache=True, preserve_notation=False),
                             expected)
        self.assertEqual(backend.calls["eng_Latn", "spa_Latn"], 4)

    def test_keeps_decimals_fractions_and_common_abbreviations_inside_sentences(self):
        first = "Dr. Rivera measured 2.5 cups."
        second = "Calculate 3/4 of the total."
        backend = MemoryBackend({
            ("eng_Latn", "spa_Latn", first): "La Dra. Rivera midió 2.5 tazas.",
            ("eng_Latn", "spa_Latn", second): "Calcula 3/4 del total.",
        })
        self.assertEqual(TranslationService(backend).translate_batch([f"{first}\n\n{second}"], "en", "es"),
                         ("La Dra. Rivera midió 2.5 tazas.\n\nCalcula 3/4 del total.",))

    def test_rejects_a_missing_or_empty_sentence_translation(self):
        service = TranslationService(MemoryBackend({}))
        for output in (["Lee la pregunta."], ["Lee la pregunta.", " "]):
            with self.subTest(output=output), patch.object(service.backend, "translate", return_value=output):
                with self.assertRaisesRegex(ServiceError, "translation returned incomplete text"):
                    service.translate_batch(["Read the question. Show your work."], "en", "es", cache=True)
                self.assertFalse(service.cache)

    def test_missing_model_and_expired_deadline(self):
        with TemporaryDirectory() as directory:
            translation = TranslationService(NllbBackend(Path(directory)))
            with self.assertRaisesRegex(ServiceError, "RYZE_TRANSLATION_MODEL"):
                translation.translate_batch(["A lesson"], "en", "es")
            with self.assertRaisesRegex(ServiceError, "^timeout$"):
                translation.translate_batch(["A lesson"], "en", "es", deadline=monotonic() - 1)


class PipelineTests(TestCase):
    def test_failed_localization_holds_pack_without_regenerating(self):
        backend = MemoryBackend({})
        with TemporaryDirectory() as directory:
            ports = LocalServices(RuntimeConfig(), translator=TranslationService(backend))
            draft = {"id": "halves", "levels": 1, "placement": [], "lessons": [{
                "id": "half", "level": 1, "title": "Halves",
                "clips": [{"text": "A half is 1/2.", "evidence": [{"segment": 0}]}],
                "hint": {"text": "Look at both parts.", "evidence": [{"segment": 0}]},
            }]}
            with (patch.object(ports, "_llm", side_effect=[{"usable": True}, draft]) as qwen,
                  patch.object(backend, "translate", side_effect=ServiceError("unavailable")),
                  patch.object(ports, "synthesize") as synthesize):
                report = PackStore(Path(directory)).import_text("A half is one of two equal parts.", ports,
                                                                approve=True)
            self.assertEqual(report.status, "invalid")
            self.assertIn("Lesson translation failed", report.error)
            self.assertEqual(qwen.call_count, 2)
            synthesize.assert_not_called()

    def test_confirmed_semantic_answers_and_tutor_use_english_reasoning(self):
        backend = MemoryBackend({
            ("spa_Latn", "eng_Latn", "No tiene hojas."): "It has no leaves.",
            ("tam_Taml", "eng_Latn", "ஏன்?"): "Why?",
            ("eng_Latn", "tam_Taml", "Think about the leaves."): "இலைகளைப் பற்றி யோசியுங்கள்.",
        })
        ports = LocalServices(RuntimeConfig(), translator=TranslationService(backend))
        text = Bilingual("What grows on mint?", "¿Qué crece en la menta?")
        item = AssessmentItem("q", "leaf", "free_response", text, (), "uploaded", text, text,
                              rubric=AnswerRubric(required_facts=(Bilingual("Leaves grow.", "Crecen hojas."),)))
        with patch.object(ports, "_llm", side_effect=[{"status": "incorrect"}] * 2) as qwen:
            self.assertEqual(ports.grade(item, "No tiene hojas.", "es").status, "incorrect")
            self.assertEqual(qwen.call_args.args[1]["answer"], "It has no leaves.")
            self.assertEqual(qwen.call_args.args[1]["required"], ["Leaves grow."])
        with patch.object(ports, "_llm", side_effect=[
            {"status": "supported"}, {"hint": "Think about the leaves."},
            {"supported": True, "locale_matches": True},
        ]) as qwen:
            hint, origin = ports.resolve_hint((), "ஏன்?", "ta")
            self.assertEqual((hint, origin), ("இலைகளைப் பற்றி யோசியுங்கள்.", "lesson"))
            self.assertEqual(qwen.call_args.args[1]["question"], "Why?")
            self.assertEqual(qwen.call_args.args[1]["locale"], "en")
        self.assertEqual(len(ports.translator.cache), 0)

    def test_draft_localizes_placement_lessons_and_practice_without_changing_structure(self):
        from ryze.fixtures import fixture_pack

        pack = fixture_pack(two_levels=True)
        source = pack.sources[0]
        base_lesson = pack.lessons[0]
        original_span = base_lesson.clips[0].evidence[0]
        clip = {"text": "A fraction describes equal parts.", "evidence": [{"segment": 0}]}
        draft = {"id": "fractions", "levels": 2, "placement": [{
            "id": "placement", "text": "Pick a fraction.", "key": "yes",
            "options": [{"id": "yes", "text": "1/2"}, {"id": "no", "text": "2"}],
            "evidence": [{"segment": 0}],
        }], "lessons": [
            {"id": "base", "title": "Fractions", "level": 1, "clips": [dict(clip)], "hint": dict(clip)},
            {"id": "advanced", "title": "More fractions", "level": 2, "prerequisite": "base",
             "clips": [dict(clip)], "hint": dict(clip)},
        ]}
        translated_fields = {
            "Pick a fraction.": "Elige una fracción.", "Fractions": "Fracciones",
            "More fractions": "Más fracciones", "A fraction describes equal parts.": "Una fracción describe partes iguales.",
            original_span.quote: "Una mitad representa una de dos partes iguales.",
        }
        translations = {("eng_Latn", "spa_Latn", script): text for script, text in translated_fields.items()}
        ports = LocalServices(RuntimeConfig(), translator=TranslationService(MemoryBackend(translations)))
        with patch.object(ports, "_llm", side_effect=[{"usable": True}, draft]) as qwen:
            translated = ports.generate(source, ("en", "es"))
        self.assertIn("in English", qwen.call_args.args[0])
        self.assertEqual(translated.sources, (source,))
        self.assertEqual(translated.placement[0].key, "yes")
        self.assertEqual(translated.placement[0].options[0].text, Bilingual("1/2", "1/2"))
        self.assertEqual(translated.lessons[1].prerequisite, "base")
        span = translated.lessons[0].clips[0].evidence[0]
        self.assertEqual(span.quote, source.text[span.start:span.end])
        self.assertEqual(span.source_id, original_span.source_id)

        item_result = {"items": [{
            "kind": "free_response", "question": "Pick a fraction.", "hint": "Fractions",
            "explanation": original_span.quote,
            "options": [], "correct": None, "facts": [original_span.quote], "number": None,
        }]}
        with patch.object(ports, "_llm", return_value=item_result) as qwen:
            item, = ports._items(translated.lessons[0], (span,), count=1, offset=0,
                                 deadline=monotonic() + 1)
        self.assertIn("English practice", qwen.call_args.args[0])
        self.assertEqual(item.text.es, "Elige una fracción.")
        self.assertEqual(item.rubric.required_facts[0].es, "Una mitad representa una de dos partes iguales.")
        self.assertEqual(item.evidence, (span,))
        self.assertEqual(ports.translator.backend.calls["eng_Latn", "spa_Latn"], len(translated_fields))

    def test_display_text_projection_keeps_keys_and_evidence(self):
        from ryze.fixtures import fixture_pack

        pack = fixture_pack(two_levels=True)
        ports = LocalServices(RuntimeConfig())
        projection = ports.lesson_text(pack, "es")["text_pack"]
        self.assertEqual(projection["placement"][0]["key"], pack.placement[0].key)
        self.assertEqual(projection["placement"][0]["text"], pack.placement[0].text.es)
        self.assertEqual(projection["lessons"][0]["clips"][0]["evidence"][0]["quote"],
                         pack.lessons[0].clips[0].evidence[0].quote)
        self.assertNotIn("audio", projection["lessons"][0]["clips"][0])
        self.assertFalse(ports.translator.backend.model)
