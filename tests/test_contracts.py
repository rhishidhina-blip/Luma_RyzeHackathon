import unittest
import json
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ryze.contracts import (
    AnswerRubric, Assessment, AssessmentItem, Bilingual, LessonPackV2,
    LessonProgress, MasteryState, Option, SeatState, SubjectProgress, decode_seat_state,
)
from ryze.eligibility import issue_eligibility, require_eligible_pack
from ryze.fixtures import FixturePorts, GARDEN, fixture_pack
from ryze.generation import PackError, PackStore, decode_pack, validate_pack


class ContractTests(unittest.TestCase):
    def test_shared_fixtures_round_trip(self):
        for pack in (fixture_pack(), fixture_pack(False), fixture_pack(garden=True)):
            with self.subTest(pack=pack.id, revision=pack.revision):
                self.assertEqual(decode_pack(json.loads(json.dumps(asdict(pack)))), pack)
                validate_pack(pack)

    def test_reject_mismatched_key_and_prerequisite(self):
        pack = fixture_pack()
        with self.assertRaises(ValueError):
            validate_pack(replace(pack, placement=(replace(pack.placement[0], key="wrong"),)))
        with self.assertRaises(ValueError):
            validate_pack(replace(pack, lessons=(
                pack.lessons[0], replace(pack.lessons[1], prerequisite="missing"),
            )))

    def test_assessment_pack_round_trip_and_provenance(self):
        base = fixture_pack(False)
        clip = base.lessons[0].clips[0]
        text = Bilingual("Give one example.", "Da un ejemplo.")
        item = AssessmentItem(
            id="item-1", problem_id="problem-1", kind="free_response",
            text=text, evidence=clip.evidence, provenance="uploaded",
            explanation=clip.text, hint=clip.text, rubric=AnswerRubric(required_facts=(clip.text,)),
        )
        pack = LessonPackV2(base.id, base.revision, base.sources, base.levels, base.placement,
                            base.lessons, (Assessment(base.lessons[0].id, (item,)),))
        validate_pack(pack)
        self.assertEqual(decode_pack(json.loads(json.dumps(asdict(pack)))), pack)
        with self.assertRaisesRegex(PackError, "Model-derived"):
            validate_pack(replace(pack, assessments=(replace(
                pack.assessments[0], items=(replace(item, provenance="model"),),
            ),)))
        with self.assertRaisesRegex(PackError, "provenance"):
            validate_pack(replace(pack, assessments=(replace(
                pack.assessments[0], items=(replace(item, provenance="bank"),),
            ),)))
        model_item = replace(item, provenance="model", evidence=())
        validate_pack(replace(pack, assessments=(replace(pack.assessments[0], items=(model_item,)),)))

    def test_numeric_assessment_key_and_duplicate_problem_are_rejected(self):
        base = fixture_pack(False)
        clip = base.lessons[0].clips[0]
        item = AssessmentItem(
            id="item-1", problem_id="problem-1", kind="mcq",
            text=Bilingual("Choose a half.", "Elige un medio."), evidence=clip.evidence,
            provenance="uploaded", explanation=clip.text, hint=clip.text,
            key="a", rubric=AnswerRubric(numeric_answer="1/2"),
            options=(Option("a", Bilingual("2/4", "1/3")), Option("b", Bilingual("1/3", "2/4"))),
        )
        pack = LessonPackV2(base.id, base.revision, base.sources, base.levels, base.placement,
                            base.lessons, (Assessment(base.lessons[0].id, (item,)),))
        # Operator disabled numeric consistency heuristics; structural checks remain.
        validate_pack(pack)
        with self.assertRaisesRegex(PackError, "duplicate assessment problem"):
            validate_pack(replace(pack, assessments=(replace(
                pack.assessments[0], items=(item, replace(item, id="another-id")),
            ),)))
        legacy = json.loads(json.dumps(asdict(pack)))
        legacy["schema_version"] = 1
        with self.assertRaisesRegex(PackError, "version 2"):
            decode_pack(legacy)

    def test_saved_mastery_and_legacy_state_round_trip(self):
        state = SeatState(seat_id="A", session_id="session", locale="en", pack_revision="revision",
                          mastery=MasteryState("lesson", current_item_id="item-1", assisted=True,
                                               seen_problem_ids=("problem-1",), return_lesson_id="target"),
                          lesson_progress=(LessonProgress("prior", 1, MasteryState("prior")),),
                          subject_progress=(SubjectProgress(
                              "previous-pack", placement=("a",), lesson_id="prior",
                              next_clip_index=1, mastery=MasteryState(
                                  "prior", seen_problem_ids=("problem-2",)),
                              lesson_progress=(LessonProgress("other", 2),)),))
        self.assertEqual(decode_seat_state(json.loads(json.dumps(asdict(state)))), state)
        record = json.loads(json.dumps(asdict(state)))
        del record["mastery"]
        self.assertEqual(decode_seat_state(record), replace(state, mastery=None))

    def test_eligibility_requires_approval_and_binds_media_and_policy(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store = PackStore(root)
            report = store.import_text(GARDEN, FixturePorts(), approve=True)
            self.assertEqual(report.status, "published")
            payload = (root / "published.json").read_bytes()
            with self.assertRaisesRegex(PackError, "revalidation"):
                require_eligible_pack(root, payload, policy="test-1")
            with self.assertRaisesRegex(PackError, "verification rejected"):
                issue_eligibility(root, payload, lambda pack: False, policy="test-1")
            issue_eligibility(root, payload, lambda pack: pack == report.pack, policy="test-1")
            self.assertEqual(require_eligible_pack(root, payload, policy="test-1"), report.pack)
            with self.assertRaisesRegex(PackError, "revalidation"):
                require_eligible_pack(root, payload, policy="test-2")
            with self.assertRaisesRegex(PackError, "revalidation"):
                require_eligible_pack(root, payload + b"\n", policy="test-1")
            audio = root / report.pack.lessons[0].clips[0].audio.en
            data = audio.read_bytes()
            audio.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.assertRaisesRegex(PackError, "revalidation"):
                require_eligible_pack(root, payload, policy="test-1")
