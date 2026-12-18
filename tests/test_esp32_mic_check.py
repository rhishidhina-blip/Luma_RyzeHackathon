import struct
from tempfile import TemporaryDirectory
import unittest

from ryze.app import Laptop, _pcm16_levels
from ryze.fixtures import FixturePorts


class ESP32MicCheckTests(unittest.TestCase):
    def test_pcm_levels_report_signal_without_retaining_audio(self):
        pcm = struct.pack("<4h", -100, 100, -100, 100)
        self.assertEqual(_pcm16_levels(pcm), (100, 100))
        self.assertEqual(_pcm16_levels(b"\0\0" * 16), (0, 0))
        self.assertEqual(_pcm16_levels(b""), (0, 0))

    def test_diagnostic_records_are_bounded_and_content_free(self):
        with TemporaryDirectory() as root:
            laptop = Laptop(root, FixturePorts(), lambda *args: None, mic_check=True)
            self.addCleanup(laptop.close)
            laptop.mic_check_record("A", "capture_received", peak=120, rms=45)
            laptop.mic_check_record("A", "answer_match", recognized=True,
                                    matched=True, correct=True)
            self.assertEqual([event["stage"] for event in laptop.mic_check_events],
                             ["capture_received", "answer_match"])
            self.assertFalse(any("transcript" in event or "audio" in event
                                 for event in laptop.mic_check_events))
            for _ in range(45):
                laptop.mic_check_record("A", "playback_started", kind="prompt")
            self.assertEqual(len(laptop.mic_check_events), 40)

    def test_diagnostics_are_disabled_in_normal_app_mode(self):
        with TemporaryDirectory() as root:
            laptop = Laptop(root, FixturePorts(), lambda *args: None)
            self.addCleanup(laptop.close)
            laptop.mic_check_record("A", "capture_received", peak=120, rms=45)
            self.assertEqual(laptop.mic_check_events, [])


if __name__ == "__main__":
    unittest.main()
