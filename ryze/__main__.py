"""Ryze laptop commands."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
from tempfile import TemporaryDirectory


def parser():
    root = argparse.ArgumentParser(prog="python3 -m ryze")
    commands = root.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser("preflight")
    preflight.add_argument("--root", type=Path, default=Path("ryze-data"))
    preflight.add_argument("--source", type=Path,
                           help="Generate and validate a bilingual preview from this .txt or .pdf file.")
    translation = commands.add_parser("translate", help="Translate a short text from standard input offline.")
    translation.add_argument("--from", dest="source_locale", required=True)
    translation.add_argument("--to", dest="target_locale", required=True)
    lesson_text = commands.add_parser("lesson-text", help="Show a published lesson pack in a text language.")
    lesson_text.add_argument("--root", type=Path, default=Path("ryze-data"))
    lesson_text.add_argument("--locale", required=True)
    laptop = commands.add_parser("serve")
    laptop.add_argument("--root", type=Path)
    laptop.add_argument("--port", type=int, default=int(os.environ.get("RYZE_SERVER_PORT", "8765")))
    laptop.add_argument("--host", default=os.environ.get("RYZE_SERVER_HOST"), help="Bind address; defaults to 0.0.0.0 when --device-token is set.")
    laptop.add_argument("--device-token", default=os.environ.get("RYZE_DEVICE_TOKEN", ""),
                        help="Shared 16+ character token for an ESP32 Wi-Fi device.")
    laptop.add_argument("--speaker-isolated", action="store_true",
                        help="Operator confirms the physical speaker isolation switch is set for private use.")
    laptop.add_argument("--fixture", action="store_true")
    laptop.add_argument("--player", help="Default player command with arguments, followed by WAV path.")
    for id in ("a", "b"):
        laptop.add_argument(f"--player-{id}", help=f"Player command for seat {id.upper()}.")
    bank = commands.add_parser("bank", help="Manage the offline source bank.")
    bank.add_argument("--root", type=Path, default=Path("ryze-data"))
    bank_commands = bank.add_subparsers(dest="action", required=True)
    ingest = bank_commands.add_parser("ingest")
    ingest.add_argument("path", type=Path)
    for field in ("title", "topic", "authority"):
        ingest.add_argument(f"--{field}", required=True)
    ingest.add_argument("--locale", choices=("en", "es"), required=True)
    bank_commands.add_parser("list")
    search = bank_commands.add_parser("search")
    search.add_argument("query")
    simulation = commands.add_parser("simulate")
    simulation.add_argument("--root", type=Path, help="Keep the test artifacts at this path.")
    simulation.add_argument("--fallback", action="store_true")
    return root


def main():
    args = parser().parse_args()
    from .contracts import ServiceError

    if args.command == "preflight":
        try:
            return preflight(args)
        except ServiceError as error:
            print(str(error), file=sys.stderr)
            return 1
    if args.command in {"translate", "lesson-text"}:
        try:
            if args.command == "translate":
                text = sys.stdin.read(3001)
                if not text.strip() or len(text) > 3000:
                    raise ValueError("Provide one text of 1–3000 characters on standard input.")
                ports = configured_ports(Path("ryze-data"))
                print(ports.translate(text, args.source_locale, args.target_locale))
            else:
                from .generation import PackStore

                pack = PackStore(args.root).published()
                if pack is None:
                    raise ValueError("Publish a pack before localizing its text.")
                print(json.dumps(configured_ports(args.root).lesson_text(pack, args.locale), ensure_ascii=False))
        except (ServiceError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 1
        return 0
    if args.command == "bank":
        from dataclasses import asdict

        from .source_bank import SourceBank

        bank = SourceBank(args.root / "source-bank")
        if args.action == "ingest":
            documents = (bank.ingest_file(args.path, title=args.title, topic=args.topic,
                                          locale=args.locale, authority=args.authority),)
        elif args.action == "search":
            print(json.dumps([asdict(hit.span) for hit in bank.search(args.query)], ensure_ascii=False))
            return 0
        else:
            documents = bank.manifest()
        output = [{"id": document.source.id, "title": document.title, "topic": document.topic,
                   "locale": document.locale, "authority": document.authority} for document in documents]
        print(json.dumps(output, ensure_ascii=False))
        return 0
    if args.command == "simulate":
        from .simulate import simulate

        if args.root:
            result = simulate(args.root, fallback=args.fallback)
        else:
            with TemporaryDirectory(dir=".") as folder:
                result = simulate(Path(folder), fallback=args.fallback)
        print(json.dumps(result, ensure_ascii=False))
        return 0

    from .app import Laptop, serve
    from .fixtures import FixturePorts

    args.root = args.root or Path("ryze-fixture-data" if args.fixture else "ryze-data")
    if args.fixture:
        from .contracts import TutorResult

        ports = FixturePorts()

        def resolve(request, ports, store):
            pack = store.published()
            return TutorResult(request, pack.lesson(request.lesson_id).hint.audio.get(request.locale))
    else:
        try:
            ports = configured_ports(args.root)
        except ServiceError as error:
            print(str(error), file=sys.stderr)
            return 1
        from .tutor import resolve
    players = {}
    device_mode = bool(args.device_token)
    if device_mode and len(args.device_token) < 16:
        raise ValueError("--device-token must be at least 16 characters.")
    if not device_mode and args.speaker_isolated:
        raise ValueError("--speaker-isolated requires --device-token.")
    if not args.fixture and not device_mode:
        for id, command in (("A", args.player_a), ("B", args.player_b)):
            player = shlex.split(command or args.player or "")
            if not player or not shutil.which(player[0]):
                raise ValueError(f"Configure an available local WAV player for seat {id}.")
            players[id] = player
    marker = args.root / ".scripted-fixtures"
    if args.fixture:
        if (args.root / "published.json").exists() and not marker.exists():
            raise ValueError("Choose a separate fixture data directory.")
        args.root.mkdir(parents=True, exist_ok=True)
        marker.touch()
    elif marker.exists():
        raise ValueError("Choose a live data directory without scripted fixtures.")
    laptop = Laptop(args.root, ports, resolve, scripted=args.fixture, playback=players,
                    device_mode=device_mode, speaker_isolated=args.speaker_isolated)
    host = args.host or ("0.0.0.0" if device_mode else "127.0.0.1")
    if host not in {"127.0.0.1", "localhost", "::1"} and not device_mode:
        raise ValueError("Non-local binding requires --device-token authentication.")
    try:
        laptop.restore()
        serve(laptop, args.port, host=host, device_token=args.device_token,
              speaker_isolated=args.speaker_isolated)
    except KeyboardInterrupt:
        pass
    finally:
        laptop.close()
    return 0


def preflight(args):
    args.root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.root) as directory:
        (Path(directory) / "probe").write_bytes(b"test")
    print(f"Storage writable: {args.root}")
    ports = configured_ports(args.root)
    print(json.dumps(ports.preflight(), ensure_ascii=False))
    if args.source:
        from .generation import PackStore

        report = PackStore(args.root).import_file(args.source, ports)
        review = args.root / "reviews" / report.review_id
        print(json.dumps({"status": report.status, "review": str(review),
                          "elapsed_seconds": report.elapsed_seconds, "error": report.error},
                         ensure_ascii=False))
        return 0 if report.status == "preview" else 1
    return 0


def configured_ports(root):
    from .local_services import LocalServices, RuntimeConfig

    return LocalServices(RuntimeConfig.from_env(scratch=root / "transient"))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
