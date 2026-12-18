import json
from dataclasses import asdict, replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from ryze.contracts import Bilingual, Clip, Lesson, LessonPackV1, Option, Question, ServiceError, Source, Span
from ryze.generation import PackError, PackStore, decode_pack, segment_source, validate_pack


FRACTIONS = "One half equals two fourths. A fraction describes equal parts of one whole."
PORTABILITY = "Bees transfer pollen between flowers as they gather nectar for food."


def make_pack(source, levels=1):
    evidence = (Span(source.id, 0, len(source.text), source.text),)
    media = Bilingual("en.wav", "es.wav")

    def lesson(id, level, prerequisite=None):
        title = Bilingual("Read the evidence", "Lee la evidencia")
        text = Bilingual(source.text, "Lee el fragmento.")
        return Lesson(id, level, title, (Clip(f"{id}-1", text, media, evidence),),
                      Clip(f"{id}-hint", title, media, evidence), prerequisite)

    placement = ()
    lessons = (lesson("starter", 1),)
    if levels == 2:
        options = (Option("same", Bilingual("2/4", "2/4")), Option("different", Bilingual("1/4", "1/4")))
        placement = tuple(
            Question(f"question-{i}", Bilingual("Which equals 1/2?", "¿Cuál equivale a 1/2?"),
                     options, "same", evidence, "fraction_equivalent:1/2")
            for i in range(1, 4)
        )
        lessons += (lesson("advanced", 2, "starter"),)
    return LessonPackV1("fake-pack", "generated", (source,), levels, placement, lessons)


class FakePorts:
    def __init__(self, levels=1, mutation=None, verify=True, synthesis_error=False):
        self.levels = levels
        self.mutation = mutation
        self.verify_result = verify
        self.synthesis_error = synthesis_error
        self.verified = []
        self.rendered = []

    def generate(self, source, locales):
        assert locales == ("en", "es")
        pack = make_pack(source, self.levels)
        return self.mutation(pack) if self.mutation else pack

    def verify(self, pack):
        self.verified.append(pack)
        if isinstance(self.verify_result, Exception):
            raise self.verify_result
        return self.verify_result

    def synthesize(self, text, locale):
        self.rendered.append((text, locale))
        if self.synthesis_error:
            raise ServiceError("timeout")
        buffer = BytesIO()
        with wave.open(buffer, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 80)
        return buffer.getvalue()


class GenerationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = PackStore(self.root)

    def test_preview_finishes_all_checks_and_requires_approval(self):
        ports = FakePorts(levels=2)
        result = self.store.import_text(FRACTIONS, ports)
        self.assertEqual(result.status, "preview")
        self.assertIsNone(self.store.published())
        self.assertEqual(len(ports.verified), 1)
        self.assertEqual(len(ports.rendered), 8)
        self.assertEqual(self.store.approve(result.review_id), result.pack)
        self.assertEqual(self.store.published(), result.pack)
        self.assertEqual(result.pack.lesson("advanced").prerequisite, "starter")
        self.assertEqual(self.store.packs(), (result.pack,))

    def test_approved_subject_revisions_remain_selectable_after_new_publish(self):
        first = self.store.import_text(FRACTIONS, FakePorts(levels=2), approve=True)
        second = self.store.import_text(PORTABILITY, FakePorts(), approve=True)
        self.assertEqual(first.status, "published")
        self.assertEqual(second.status, "published")
        catalog = {pack.revision: pack for pack in self.store.packs()}
        self.assertEqual(catalog[first.pack.revision], first.pack)
        self.assertEqual(catalog[second.pack.revision], second.pack)
        self.assertEqual(self.store.get_pack(first.pack.revision), first.pack)
        self.assertEqual(self.store.published(), second.pack)

    def test_short_one_level_and_unrelated_text_publish_without_placement(self):
        path = self.root / "source.txt"
        path.write_text(PORTABILITY, encoding="utf-8")
        result = self.store.import_file(path, FakePorts(), approve=True)
        self.assertEqual(result.status, "published")
        self.assertEqual(result.pack.levels, 1)
        self.assertEqual(result.pack.placement, ())
        self.assertEqual(result.pack.sources[0].text, PORTABILITY)

    def test_insufficient_input_is_held(self):
        result = self.store.import_text("too short", FakePorts(), approve=True)
        self.assertEqual(result.status, "invalid")
        self.assertIn("too short", result.error)
        self.assertIsNone(self.store.published())

    def test_numeric_metadata_is_reviewed_without_disabled_heuristic_gate(self):
        def different_key(pack):
            return replace(pack, placement=(replace(pack.placement[0], key="different"), *pack.placement[1:]))
        for automatic in (False, True):
            ports = FakePorts(2, mutation=different_key)
            result = self.store.import_text(FRACTIONS, ports, approve=automatic)
            self.assertEqual(result.status, "published" if automatic else "preview")
            self.assertTrue(ports.verified)

    def test_semantic_rejection_wins_even_with_real_citations(self):
        for false_text in (
            Bilingual("One half equals one third.", "Un medio equivale a un tercio."),
            Bilingual("One half equals two fourths.", "Un medio no equivale a dos cuartos."),
        ):
            for automatic in (False, True):
                with self.subTest(text=false_text, automatic=automatic):
                    def unsupported(pack):
                        lesson = pack.lessons[0]
                        clip = replace(lesson.clips[0], text=false_text)
                        return replace(pack, lessons=(replace(lesson, clips=(clip,)),))

                    ports = FakePorts(mutation=unsupported, verify=False)
                    result = self.store.import_text(FRACTIONS, ports, approve=automatic)
                    self.assertEqual(result.status, "invalid")
                    self.assertEqual(ports.verified[0].lessons[0].clips[0].text, false_text)
                    self.assertEqual(ports.rendered, [])
                    with self.assertRaisesRegex(PackError, "no verified"):
                        self.store.approve(result.review_id)
        self.assertIsNone(self.store.published())

    def test_exact_offsets_required_even_when_quote_exists_elsewhere(self):
        def misquote(pack):
            lesson = pack.lessons[0]
            clip = lesson.clips[0]
            span = Span("input", 1, 4, "One")
            return replace(pack, lessons=(replace(lesson, clips=(replace(clip, evidence=(span,)),)),))

        result = self.store.import_text(FRACTIONS, FakePorts(mutation=misquote), approve=True)
        self.assertIn("exact source", result.error)

    def test_verification_and_render_fail_closed_and_keep_previous_pack(self):
        old = self.store.import_text(FRACTIONS, FakePorts(), approve=True).pack
        for ports in (FakePorts(verify=ServiceError("timeout")), FakePorts(synthesis_error=True)):
            with self.subTest(ports=ports):
                result = self.store.import_text(PORTABILITY, ports, approve=True)
                self.assertEqual((result.status, result.error), ("invalid", "timeout"))
                self.assertEqual(self.store.published(), old)

    def test_broken_publish_keeps_old_manifest_and_recoverable_preview(self):
        old = self.store.import_text(FRACTIONS, FakePorts(), approve=True).pack
        with patch("ryze.generation.PackStore.approve", side_effect=OSError):
            result = self.store.import_text(PORTABILITY, FakePorts(), approve=True)
        self.assertEqual(result.status, "preview")
        self.assertEqual(self.store.published(), old)
        self.assertEqual(self.store.approve(result.review_id), result.pack)

    def test_approval_rejects_missing_audio_and_preview_edits(self):
        preview = self.store.import_text(FRACTIONS, FakePorts())
        media = self.root / preview.pack.lessons[0].clips[0].audio.en
        media.unlink()
        with self.assertRaisesRegex(PackError, "audio"):
            self.store.approve(preview.review_id)

        payload = self.root / "reviews" / preview.review_id / "manifest.json"
        payload.write_bytes(payload.read_bytes() + b" ")
        with self.assertRaisesRegex(PackError, "modified"):
            self.store.approve(preview.review_id)
        self.assertIsNone(self.store.published())

    def test_schema_roundtrip_and_invalid_prerequisite_cycle(self):
        pack = make_pack(Source.create("input", FRACTIONS), 2)
        self.assertEqual(decode_pack(json.loads(json.dumps(asdict(pack)))), pack)
        lessons = (replace(pack.lessons[0], prerequisite="advanced"), pack.lessons[1])
        with self.assertRaisesRegex(PackError, "non-chaining"):
            validate_pack(replace(pack, lessons=lessons))

    def test_source_segments_preserve_exact_offsets(self):
        source = Source.create("input", "Short sentence.\n" * 150)
        spans = segment_source(source)
        self.assertGreater(len(spans), 1)
        self.assertEqual("".join(span.quote for span in spans), source.text)
        for span in spans:
            self.assertEqual(span.quote, source.text[span.start:span.end])
            self.assertLessEqual(len(span.quote), 1000)

    def test_import_reports_real_validation_and_audio_progress(self):
        stages = []
        result = self.store.import_text(FRACTIONS, FakePorts(), progress=stages.append)
        self.assertEqual(result.status, 'preview', result.error)
        self.assertIn('Generating lesson and questions', stages)
        self.assertIn('Independently checking sources, questions and translations', stages)
        audio = [stage for stage in stages if stage.startswith('Rendering spoken audio')]
        self.assertTrue(audio)
        self.assertEqual(stages[-1], 'Checking audio and saving validated preview')
