from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from ryze.contracts import ServiceError
from ryze.fixtures import FixturePorts, GARDEN, fixture_pack
from ryze.generation import PackStore, PracticeReviewError


class ResumablePorts(FixturePorts):
    config = SimpleNamespace(generation_timeout=30)
    model = "model-1"
    voice = "voice-1"

    def generation_fingerprint(self):
        return self.model

    def audio_fingerprint(self, locale):
        return self.voice

    def generate_assessed(self, source, *, feedback, deadline):
        return replace(fixture_pack(garden=True), sources=(source,))

    def verify(self, pack, *, deadline=None):
        return True

    def synthesize(self, text, locale, *, deadline=None):
        return super().synthesize(text, locale)


class GenerationResumeTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = PackStore(self.root)
        self.ports = ResumablePorts()

    def test_timed_out_review_resumes_draft_and_checks_it_again(self):
        with patch.object(self.ports, "verify", side_effect=ServiceError("timeout")):
            failed = self.store.import_text(GARDEN, self.ports, approve=True)
        self.assertEqual((failed.status, failed.error), ("invalid", "timeout"))
        self.assertIsNone(self.store.published())
        review = self.root / "reviews" / failed.review_id
        self.assertTrue((review / "candidate-1.json").is_file())
        failure, = json.loads((review / "repair.json").read_text())["failures"]
        self.assertEqual(failure["stage"], "independent_review")

        with (patch.object(self.ports, "generate_assessed") as generate,
              patch.object(self.ports, "verify", return_value=True) as verify):
            resumed = PackStore(self.root).import_text(GARDEN, self.ports)
        generate.assert_not_called()
        verify.assert_called_once()
        self.assertEqual(resumed.status, "preview", resumed.error)
        self.assertIsNone(self.store.published())

    def test_audio_failure_resumes_verified_draft_and_completed_clip(self):
        spoken = self.ports.synthesize
        completed = []

        def fail_after_first(text, locale, **options):
            if completed:
                raise ServiceError("timeout")
            completed.append((text, locale))
            return spoken(text, locale, **options)

        with patch.object(self.ports, "synthesize", side_effect=fail_after_first):
            failed = self.store.import_text(GARDEN, self.ports)
        self.assertEqual((failed.status, failed.error), ("invalid", "timeout"))

        with (patch.object(self.ports, "generate_assessed") as generate,
              patch.object(self.ports, "verify") as verify,
              patch.object(self.ports, "synthesize", wraps=spoken) as synthesize):
            resumed = PackStore(self.root).import_text(GARDEN, self.ports, approve=True)
        generate.assert_not_called()
        verify.assert_not_called()
        synthesize.assert_called()
        self.assertNotIn(completed[0], [call.args for call in synthesize.call_args_list])
        self.assertEqual(resumed.status, "published", resumed.error)
        self.assertEqual(self.store.eligible(), resumed.pack)

    def test_rejected_review_and_changed_model_require_new_generation(self):
        with patch.object(self.ports, "verify", return_value=False):
            rejected = self.store.import_text(GARDEN, self.ports)
        self.assertEqual(rejected.status, "invalid")
        self.assertFalse(list((self.root / "generation-checkpoints").glob("*.json")))

        baseline = self.store.import_text(GARDEN, self.ports)
        self.assertEqual(baseline.status, "preview", baseline.error)
        self.ports.model = "model-2"
        with patch.object(self.ports, "generate_assessed", wraps=self.ports.generate_assessed) as generate:
            generated = self.store.import_text(GARDEN, self.ports)
        generate.assert_called_once()
        self.assertEqual(generated.status, "preview", generated.error)

    def test_corrupt_checkpoint_cannot_skip_generation_or_review(self):
        baseline = self.store.import_text(GARDEN, self.ports)
        self.assertEqual(baseline.status, 'preview', baseline.error)
        checkpoint, = (self.root / 'generation-checkpoints').glob('*.json')
        checkpoint.write_text('{"verified": true, "candidate": "success"}')
        with (patch.object(self.ports, 'generate_assessed', wraps=self.ports.generate_assessed) as generate,
              patch.object(self.ports, 'verify', return_value=True) as verify):
            result = self.store.import_text(GARDEN, self.ports)
        self.assertEqual(result.status, 'preview', result.error)
        generate.assert_called_once()
        verify.assert_called_once()

    def test_practice_only_rejection_keeps_teaching_but_reviews_repair(self):
        replacement = replace(fixture_pack(garden=True), sources=(fixture_pack(garden=True).sources[0],))
        with (patch.object(self.ports, 'generate_assessed', wraps=self.ports.generate_assessed) as generate,
              patch.object(self.ports, 'repair_assessed', return_value=replacement, create=True) as repair,
              patch.object(self.ports, 'verify', side_effect=[PracticeReviewError('practice quality'), True]) as verify):
            result = self.store.import_text(GARDEN, self.ports)
        self.assertEqual(result.status, 'preview', result.error)
        generate.assert_called_once()
        repair.assert_called_once()
        self.assertEqual(verify.call_count, 2)
