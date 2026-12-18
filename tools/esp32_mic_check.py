#!/usr/bin/env python3
"""Run a focused real-model ESP32 microphone, answer-match, and tutor check.

The test server speaks the existing LumaESP32.ino authenticated HTTP protocol.
It uses a temporary copy of the selected approved pack so learner progress and
application data are not changed.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep

# Direct execution places tools/, rather than the project root, on sys.path.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _copy_tree(source, destination):
    def copy_file(src, dst):
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    shutil.copytree(source, destination, copy_function=copy_file)


def _copy_test_data(source, destination, pack):
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("published.json",):
        shutil.copy2(source / name, destination / name)
    for name in ("media",):
        if (source / name).is_dir():
            _copy_tree(source / name, destination / name)
    for name in ("eligibility", "packs"):
        folder = source / name
        if folder.is_dir():
            destination.joinpath(name).mkdir()
            if name == "eligibility":
                for receipt in folder.glob("*.json"):
                    shutil.copy2(receipt, destination / name / receipt.name)
            else:
                archived = folder / f"{pack.revision}.json"
                if archived.exists():
                    shutil.copy2(archived, destination / name / archived.name)
    delivery = source / "reviews" / pack.revision / "delivery.json"
    if delivery.exists():
        target = destination / "reviews" / pack.revision
        target.mkdir(parents=True)
        shutil.copy2(delivery, target / "delivery.json")


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path("validation/final-readiness/live-data-final"),
                     help="Data root containing the approved pack to test")
    cli.add_argument("--port", type=int, default=int(os.environ.get("RYZE_SERVER_PORT", "8765")))
    cli.add_argument("--seat", choices=("A", "B"), default="A")
    cli.add_argument("--locale", choices=("en", "es", "ta", "ar", "uk"), default="en")
    cli.add_argument("--mode", choices=("speaker", "headphones"), default="speaker")
    cli.add_argument("--headphones-disconnected", action="store_true",
                     help="Required confirmation for speaker mode")
    cli.add_argument("--speaker-isolated", action="store_true",
                     help="Required confirmation for headphones mode")
    cli.add_argument("--show-transcript", action="store_true",
                     help="Print Whisper's recognized text locally during this diagnostic run")
    return cli


def main():
    args = parser().parse_args()
    token = os.environ.get("RYZE_DEVICE_TOKEN", "")
    if len(token) < 16:
        raise SystemExit("Set RYZE_DEVICE_TOKEN in the environment; the token is never displayed.")
    if args.mode == "speaker":
        if args.seat != "A" or not args.headphones_disconnected:
            raise SystemExit("Speaker check requires --seat A --headphones-disconnected.")
        isolated = False
    else:
        if not args.speaker_isolated:
            raise SystemExit("Headphone check requires --speaker-isolated after physically isolating the speaker.")
        isolated = True

    from ryze.__main__ import configured_ports
    from ryze.app import Laptop, serve
    from ryze.generation import PackStore
    from ryze.contracts import MasteryState, SeatState
    from ryze.tutor import resolve as resolve_tutor

    source = PackStore(args.root)
    try:
        pack = source.eligible()
    except Exception as error:
        raise SystemExit(f"Approved pack unavailable: {error}") from error
    if pack is None or not hasattr(pack, "assessments"):
        raise SystemExit("The selected root needs a published, currently eligible pack with practice questions.")
    lesson = next((lesson for lesson in pack.lessons
                   if any(item.kind == "mcq" for item in pack.assessment(lesson.id).items)), None)
    if lesson is None:
        raise SystemExit("No lesson in the approved pack has an MCQ suitable for the answer-match test.")
    item = next(item for item in pack.assessment(lesson.id).items if item.kind == "mcq")
    if not item.evidence or not any(clip.evidence for clip in (*lesson.clips, lesson.hint)):
        raise SystemExit("The selected lesson lacks evidence required for a grounded tutor response.")

    with TemporaryDirectory(prefix="luma-esp32-mic-check-") as temp:
        test_root = Path(temp)
        _copy_test_data(args.root, test_root, pack)
        ports = configured_ports(test_root)
        try:
            languages = ports.seat_languages()
            if args.locale not in languages:
                raise SystemExit(f"No local speech voice is configured for {args.locale}.")
            delivery_path = test_root / "reviews" / pack.revision / "delivery.json"
            delivery = json.loads(delivery_path.read_text()) if delivery_path.exists() else None
            if delivery and args.locale not in delivery.get("languages", []):
                raise SystemExit(f"This pack was prepared for {delivery.get('languages', [])}; choose one of those languages.")
        except Exception:
            raise

        laptop = Laptop(test_root, ports, resolve_tutor, scripted=False, device_mode=True,
                        speaker_isolated=isolated, mic_check=True,
                        mic_check_show_transcript=args.show_transcript)
        laptop.audio_mode = args.mode
        state = SeatState(args.seat, "mic-check", args.locale, pack.revision,
                          lesson_id=lesson.id, next_clip_index=len(lesson.clips),
                          mastery=MasteryState(lesson.id, current_item_id=item.id))
        laptop.start(args.seat, args.locale, restored=state, canonical_pack=pack)
        localized = laptop.seats[args.seat].pack
        lesson = localized.lesson(lesson.id)
        item = next(value for value in localized.assessment(lesson.id).items if value.id == item.id)

        server_errors = []
        def run_server():
            try:
                serve(laptop, args.port, host="0.0.0.0", device_token=token,
                      speaker_isolated=isolated)
            except BaseException as error:
                server_errors.append(error)

        server_thread = Thread(target=run_server, name="luma-mic-check-http", daemon=True)
        server_thread.start()
        sleep(0.3)
        if server_errors:
            laptop.close()
            raise SystemExit(f"Could not start mic-check server on port {args.port}: {server_errors[0]}")

        print("\nLuma microphone check is running with the current ESP32 firmware protocol.")
        print(f"Pack: {lesson.title.get(args.locale)} · seat {args.seat} · {args.locale} · {args.mode}")
        print("Open http://127.0.0.1:%d/learner?seat=%s on the laptop." % (args.port, args.seat))
        print("The app is positioned at its first MCQ; only the temporary diagnostic session is changed.")
        print("Question:", item.text.get(args.locale))
        for index, option in enumerate(item.options, 1):
            print(f"  {index}. {option.text.get(args.locale)}")
        print("\nANSWER TEST: Hold the seat's Talk button, say one displayed option in the selected language, release.")
        print("TUTOR TEST: Hold Replay + Next together, ask a question about this lesson, then release either button.")
        print("No raw recording or recognized transcript is written. Ctrl+C stops the test server.\n")

        previous = 0
        try:
            while server_thread.is_alive():
                if server_errors:
                    raise server_errors[0]
                with laptop.lock:
                    events = list(laptop.mic_check_events)
                for event in events[previous:]:
                    stage = event["stage"]
                    if stage == "capture_received":
                        print(f"CAPTURE {event['intent']}: {event['seconds']:.2f}s, peak={event['peak']}, RMS={event['rms']} "
                              f"({ 'LEVEL OK' if event['level_ok'] else 'LOW/SILENT: inspect mic signal/wiring' })", flush=True)
                    elif stage == "answer_match":
                        if args.show_transcript:
                            print(f"WHISPER TRANSCRIPT: {event.get('transcript') or '(empty)'}", flush=True)
                        if not event["recognized"]:
                            print("ANSWER: no speech recognized; capture reached Whisper but was unclear/empty.", flush=True)
                        elif not event["matched"]:
                            print("ANSWER: speech recognized but did not match a displayed option. Try the option wording in the seat language.", flush=True)
                        else:
                            print("ANSWER: matched an option; " + ("correct key" if event["correct"] else "different option/key") + ".", flush=True)
                    elif stage == "tutor_queued":
                        print("TUTOR: captured question; local Whisper/Qwen/Piper response is processing.", flush=True)
                    elif stage == "tutor_result":
                        print("TUTOR: " + ("model response ready" if event["generated"] else
                              f"fallback/error ({event['reason']}); inspect source, models, and timing"), flush=True)
                    elif stage == "playback_started" and event["kind"] in {"hint", "prompt", "private_prompt"}:
                        print(f"PLAYBACK: ESP32 requested {event['kind']} WAV.", flush=True)
                    elif stage == "playback_completed" and event["kind"] in {"hint", "prompt", "private_prompt"}:
                        print("PLAYBACK: ESP32 acknowledged completion. Confirm that it was audible.", flush=True)
                    previous += 1
                sleep(0.25)
        except KeyboardInterrupt:
            print("\nStopping microphone check.")
        finally:
            laptop.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
