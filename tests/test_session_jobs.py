from threading import Event
from time import monotonic
import unittest

from ryze.contracts import TutorRequest
from ryze.queue import TutorQueue


class SessionJobTests(unittest.TestCase):
    def test_queued_job_expires_without_waiting_for_busy_seat(self):
        entered = Event()
        unblock = Event()
        fallback_delivered = Event()
        b_ran = Event()
        outcomes = []
        a = TutorRequest("a", "A", "session-a", "en", "lesson", "rev", ())
        b = TutorRequest("b", "B", "session-b", "es", "lesson", "rev", ())

        def block(_):
            entered.set()
            unblock.wait(3)
            return "a"

        def deliver(value):
            outcomes.append(value)
            if value == "timeout":
                fallback_delivered.set()

        queue = TutorQueue(block, deliver)
        try:
            self.assertTrue(queue.submit(a))
            self.assertTrue(entered.wait(1))
            self.assertTrue(queue.submit(b, resolve=lambda _: b_ran.set(),
                                         expires=monotonic() + 0.03, timeout=lambda: "timeout"))
            self.assertTrue(fallback_delivered.wait(1), "Fallback was held by seat A")
            self.assertEqual(outcomes, ["timeout"])
            self.assertFalse(b_ran.is_set())
        finally:
            unblock.set()
            queue.close()
        self.assertFalse(b_ran.is_set())
        self.assertEqual(outcomes, ["timeout", "a"])
        self.assertEqual([row[0] for row in queue.events if row[1] == "B"],
                         ["requested", "ready"])
