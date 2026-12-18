from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import json
import unittest
from unittest.mock import patch

from ryze.contracts import Bilingual
from ryze.generation import PackError
from ryze.local_services import LocalServices, RuntimeConfig


class OptimizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ports = LocalServices(RuntimeConfig(scratch=Path(self.temp.name)))

    def test_temporary_quantity_bypass_does_not_trigger_regeneration(self):
        record = {"text": "There are 2 roots."}
        with (patch.object(self.ports.translator, "translate_batch", return_value=("Hay 3 raíces.",)),
              patch.object(self.ports, "_llm") as llm):
            self.ports._localize_fields([(record, "text")], monotonic() + 30)
        llm.assert_not_called()
        self.assertEqual(record["text"]["es"], "Hay 3 raíces.")

    def test_supported_question_combines_draft_but_still_reviews(self):
        with patch.object(self.ports, "_llm", side_effect=[
            {"status": "supported", "hint": "Look at the roots."},
            {"supported": True, "locale_matches": True},
        ]) as llm:
            hint, origin = self.ports.resolve_hint((), "Which part takes in water?", "en")
        self.assertEqual((hint, origin), ("Look at the roots.", "lesson"))
        self.assertEqual(llm.call_count, 2)

    def test_server_path_does_not_require_completion_binary(self):
        self.ports.config = replace(self.ports.config, llm_server_url="http://127.0.0.1:18081",
                                    llm_bin="does-not-exist")
        with patch("ryze.llm_transport.complete", return_value=(b'{"ok":true}', b'{}')) as complete:
            self.assertEqual(self.ports._llm("Return JSON.", {}, tokens=8, timeout=2), {"ok": True})
        complete.assert_called_once()
