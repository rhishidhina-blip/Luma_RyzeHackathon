from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ryze.contracts import ServiceError, Span, TutorRequest
from ryze.generation import PackStore
from ryze.tutor import resolve

from test_generation import FakePorts, FRACTIONS, PORTABILITY


class TutorPorts(FakePorts):
    def __init__(self, failure=None):
        super().__init__()
        self.failure = failure
        self.calls = []

    def transcribe(self, audio, locale):
        self.calls.append(("transcribe", locale))
        if self.failure == "unclear":
            return ""
        return "¿Por qué es igual?" if locale == "es" else "Why is it equal?"

    def hint(self, evidence, question, locale):
        self.calls.append(("hint", locale))
        if self.failure == "timeout":
            raise ServiceError("timeout")
        return "Piensa en dos cuartos." if locale == "es" else "Think about two fourths."

    def verify_hint(self, evidence, hint, locale):
        self.calls.append(("verify", locale))
        return self.failure != "out_of_lesson"


class TutorTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = PackStore(self.root)
        self.pack = self.store.import_text(FRACTIONS, FakePorts(2), approve=True).pack
        self.lesson = self.pack.lesson("advanced")

    def request(self, locale):
        return TutorRequest("request", "B", "session", locale, self.lesson.id, self.pack.revision,
                            self.lesson.clips[0].evidence, "", b"scripted speech")

    def test_verified_bilingual_hint_routes_with_redacted_identity(self):
        for locale in ("en", "es"):
            with self.subTest(locale=locale):
                ports = TutorPorts()
                request = self.request(locale)
                result = resolve(request, ports, self.store)
                self.assertEqual(result.request, replace(request, evidence=(), audio=b""))
                self.assertIsNone(result.reason)
                self.assertTrue((self.root / result.audio_ref).is_file())
                self.assertEqual(ports.calls, [(name, locale) for name in ("transcribe", "hint", "verify")])
                self.assertEqual(ports.rendered[0][1], locale)

    def test_fallbacks_play_current_lesson_and_language(self):
        for reason in ("unclear", "out_of_lesson", "timeout"):
            for locale in ("en", "es"):
                with self.subTest(reason=reason, locale=locale):
                    ports = TutorPorts(reason)
                    result = resolve(self.request(locale), ports, self.store)
                    self.assertEqual(result.reason, reason)
                    self.assertEqual(result.audio_ref, self.lesson.hint.audio.get(locale))
                    self.assertEqual(result.request.audio, b"")
                    self.assertEqual(ports.rendered, [])
        self.assertFalse((self.root / "tutor").exists())

    def test_forged_evidence_and_stale_revision_do_no_inference(self):
        ports = TutorPorts()
        request = self.request("en")
        stale = resolve(replace(request, pack_revision="stale"), ports, self.store)
        self.assertEqual((stale.reason, stale.audio_ref), ("unavailable", ""))
        forged = resolve(replace(request, evidence=(Span("input", 0, 3, "bad"),)), ports, self.store)
        self.assertEqual((forged.reason, forged.audio_ref), ("out_of_lesson", self.lesson.hint.audio.en))
        self.assertEqual(ports.calls, [])

    def test_tutor_resolves_the_requested_archived_subject(self):
        self.store.import_text(PORTABILITY, FakePorts(), approve=True)
        ports = TutorPorts()
        result = resolve(self.request("en"), ports, self.store)
        self.assertIsNone(result.reason)
        self.assertTrue((self.root / result.audio_ref).is_file())
        self.assertEqual(ports.rendered[0][1], "en")
