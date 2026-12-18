"""Deterministic FIFO and clip routing exercise with two scripted sinks."""
from threading import Event

from .app import Laptop
from .contracts import TutorResult
from .fixtures import FRACTIONS, FixturePorts


def simulate(root, *, fallback=False):
    entered = Event()
    release = Event()
    order = []

    def resolve(request, ports, store):
        order.append(request.seat_id)
        if request.seat_id == "A":
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Simulation did not release inference.")
        refs = store.published().lesson(request.lesson_id).hint.audio
        reason = "unclear" if fallback and request.seat_id == "B" else None
        return TutorResult(request, refs.get(request.locale), reason)

    marker = root / ".scripted-fixtures"
    if (root / "published.json").exists() and not marker.exists():
        raise ValueError("Choose a separate fixture data directory.")
    root.mkdir(parents=True, exist_ok=True)
    marker.touch()
    laptop = Laptop(root, FixturePorts(), resolve)
    report = laptop.import_text(FRACTIONS, True)
    if report.status != "published":
        laptop.close()
        raise RuntimeError(f"Fixture import failed: {report.error}")

    def finish(id):
        token = laptop.seats[id].state.playback_token
        assert token
        assert laptop.event(id, "clip_finished", token)

    def kinds(id):
        return [command.kind for command in laptop.sinks[id].commands if command.kind != "prompt"]

    try:
        for id, locale in (("A", "en"), ("B", "es")):
            laptop.start(id, locale)
            for _ in range(3):
                finish(id)
                if id == "A":
                    assert laptop.event(id, "button", "a")
                else:
                    assert laptop.event(id, "recognized", "uno")
                    finish(id)
                    assert laptop.event(id, "confirm")
            finish(id)
            assert laptop.event(id, "button", "advanced")

        assert laptop.event("A", "help", "Why?")
        assert entered.wait(5)
        assert laptop.event("B", "help", "¿Por qué?")
        finish("B")
        assert kinds("B") == ["clip", "clip"]
        release.set()
        laptop.queue.close()
        assert order == ["A", "B"]
        finish("A")
        finish("A")
        finish("A")
        finish("B")
        finish("B")
        assert kinds("A") == ["clip", "hint", "clip"]
        assert kinds("B") == ["clip", "clip", "hint"]
        assert laptop.event("A", "refresher")
        finish("A")
        finish("A")
        assert kinds("A")[-1] == "refresher"
        assert laptop.seats["A"].state.lesson_id == "advanced"
        assert laptop.seats["A"].state.next_clip_index == 2
        assert laptop.flags == ([("es", "advanced", "unclear")] if fallback else [])
        events = laptop.queue.events + laptop.timings
        waits = {}
        for id, locale in (("A", "en"), ("B", "es")):
            records = [(name, request, stamp) for name, seat_id, request, stamp in events if seat_id == id]
            assert [row[0] for row in records] == ["requested", "ready", "playback_start"]
            assert len({row[1] for row in records}) == 1
            assert records[0][2] <= records[1][2] <= records[2][2]
            waits[id] = round((records[2][2] - records[0][2]) * 1000, 3)
            hints = [event for event in laptop.sinks[id].commands if event.kind == "hint"]
            assert len(hints) == 1 and hints[0].request_id == records[0][1]
            assert hints[0].audio_ref == report.pack.lesson("advanced").hint.audio.get(locale)
        resumed = Laptop(root, FixturePorts(), resolve)
        try:
            resumed.restore()
            for id in ("A", "B"):
                before, after = laptop.seats[id].state, resumed.seats[id].state
                assert before.session_id != after.session_id
                assert before.placement == after.placement
                assert before.next_clip_index == after.next_clip_index
                assert after.pending_request_id is None
        finally:
            resumed.close()
        return {"mode": "scripted fixture", "fifo": order, "wait_ms": waits,
                "clips": {id: kinds(id) for id in ("A", "B")}, "review_flags": laptop.flags}
    finally:
        release.set()
        laptop.close()
