"""Install and run Luma's local inference stack from a source checkout."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
from http.client import HTTPConnection, HTTPException
import os
from pathlib import Path
import platform
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
import venv
import zipfile


ROOT = Path(__file__).resolve().parent
INSTALL = ROOT / ".luma"
MODELS = INSTALL / "models"
ENV_DIR = INSTALL / "venv"
LIVE = ROOT / "runtime" / "live"
LLAMA_TAG = "b13412"
WHISPER_TAG = "v1.8.3"


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str = ""


def hf(repo, revision, name, sha256=""):
    return Download(f"https://huggingface.co/{repo}/resolve/{revision}/{name}", sha256)


def release(project, tag, name, sha256):
    return Download(f"https://github.com/ggml-org/{project}/releases/download/{tag}/{name}", sha256)


LLAMA_BINARIES = {
    ("Linux", "x86_64"): ("ubuntu-x64.tar.gz", "c37cd880a50c8316c77028503e1448d46b3b46beba4b9b1209c9d20cad8102cb"),
    ("Linux", "arm64"): ("ubuntu-arm64.tar.gz", "f8ce7c56d266a5bb2da35a9eb008306688d9b1d80cb55b84f6d8fb096c03273d"),
    ("Darwin", "arm64"): ("macos-arm64.tar.gz", "a780643fa53ec11b68cafe735bf32629dde14de9a5112a0ec8ae754b6620c230"),
    ("Windows", "x86_64"): ("win-cpu-x64.zip", "e5f1190ae5d1f48c29c01557e6536f52cf2c9af8395278c7528e18a99b6178c6"),
}
WHISPER_WINDOWS = release("whisper.cpp", WHISPER_TAG, "whisper-bin-x64.zip",
                          "d824b1e37599f882b396e73f1ee0bfd5d0529f700314c48311dcbd00b803321d")
LLM_MODEL = "Qwen3.5-2B-Q4_K_M.gguf"
STT_MODEL = "ggml-base.bin"
MODEL_FILES = {
    LLM_MODEL: hf("unsloth/Qwen3.5-2B-GGUF", "802854b", LLM_MODEL,
                  "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"),
    STT_MODEL: hf("ggerganov/whisper.cpp", "5359861", STT_MODEL,
                  "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"),
}
CT2 = "Tushe/nllb-200-600M-ct2-int8"
FACEBOOK = "facebook/nllb-200-distilled-600M"
FACEBOOK_REV = "f8d333a098d19b4fd9a8b18f94170487ad3f821d"
TRANSLATOR_FILES = {
    "model.bin": hf(CT2, "40b7d0a", "model.bin",
                    "398726640cc2a02cc6a35277fa3cf2159ce8a1a66b48aa1b6c8837a47e3dd00c"),
    "config.json": hf(CT2, "40b7d0a", "config.json"),
    "shared_vocabulary.json": hf(CT2, "40b7d0a", "shared_vocabulary.json"),
    "tokenizer.json": hf(FACEBOOK, FACEBOOK_REV, "tokenizer.json",
                         "e316b82de11d0f951f370943b3c438311629547285129b0b81dadabd01bca665"),
    "tokenizer_config.json": hf(FACEBOOK, FACEBOOK_REV, "tokenizer_config.json"),
    "special_tokens_map.json": hf(FACEBOOK, FACEBOOK_REV, "special_tokens_map.json"),
}
VOICES = {
    "EN": ("en/en_US/lessac/medium/en_US-lessac-medium.onnx", "217ddc7",
           "5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f"),
    "ES": ("es/es_ES/sharvard/medium/es_ES-sharvard-medium.onnx", "0ca208a",
           "234dc4cf0fdb53ccb76b9b2c4d7ef1330364762674c1b78c1b62d8608c528a54"),
}


def python_path():
    return ENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def host_platform():
    arch = platform.machine().lower()
    arch = {"amd64": "x86_64", "aarch64": "arm64"}.get(arch, arch)
    return platform.system(), arch


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(artifact, destination):
    if destination.is_file() and destination.stat().st_size:
        if not artifact.sha256 or checksum(destination) == artifact.sha256:
            return
    destination.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {destination.name} from {urlsplit(artifact.url).hostname}", flush=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        path = Path(temporary.name)
    try:
        with urlopen(artifact.url, timeout=60) as response, path.open("wb") as stream:
            if urlsplit(response.geturl()).scheme != "https":
                raise RuntimeError("Download was redirected outside HTTPS.")
            shutil.copyfileobj(response, stream, 1024 * 1024)
        if not path.stat().st_size or (artifact.sha256 and checksum(path) != artifact.sha256):
            raise RuntimeError(f"Download verification failed for {destination.name}.")
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)


def unpack(archive, directory):
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                target = (directory / member.filename).resolve()
                if not target.is_relative_to(directory.resolve()):
                    raise RuntimeError("Unsafe ZIP member path.")
            bundle.extractall(directory)
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(directory, filter="data")


def executable_in(directory, name):
    suffix = ".exe" if os.name == "nt" else ""
    return next((item for item in sorted(directory.rglob(name + suffix))
                 if item.is_file() and os.access(item, os.X_OK)), None)


def native_tool(name, project, tag, archive=None):
    directory = INSTALL / f"{project}-{tag}"
    if found := executable_in(directory, name):
        return str(found.resolve())
    with TemporaryDirectory(dir=INSTALL) as stage:
        staged = Path(stage) / "files"
        staged.mkdir()
        if archive:
            cached = INSTALL / "downloads" / archive.url.rsplit("/", 1)[-1]
            fetch(archive, cached)
            unpack(cached, staged)
            for executable in staged.rglob(name):
                executable.chmod(executable.stat().st_mode | 0o111)
        else:
            source = INSTALL / "downloads" / f"{project}-{tag}-source.tar.gz"
            fetch(Download(f"https://github.com/ggml-org/{project}/archive/refs/tags/{tag}.tar.gz"), source)
            unpack(source, staged)
            source_dir, = staged.iterdir()
            build = staged / "build"
            cmake = ["cmake", "-S", str(source_dir), "-B", str(build),
                     "-DCMAKE_BUILD_TYPE=Release", "-DGGML_NATIVE=OFF", "-DGGML_METAL=OFF",
                     "-DBUILD_SHARED_LIBS=OFF"]
            if project == "llama.cpp":
                cmake.append("-DLLAMA_CURL=OFF")
            subprocess.run(cmake, check=True)
            subprocess.run(["cmake", "--build", str(build), "--config", "Release", "--target", name,
                            "--parallel", "2"], check=True)
            executable = executable_in(build, name)
            if executable is None:
                raise RuntimeError(f"The {project} build did not produce {name}.")
            binary_dir = Path(stage) / "bin"
            binary_dir.mkdir()
            shutil.copy2(executable, binary_dir)
            staged = binary_dir
        if executable_in(staged, name) is None:
            raise RuntimeError(f"The {project} distribution did not provide {name}.")
        staged.rename(directory)
    return str(executable_in(directory, name).resolve())


def provision_tools(env, *, install=False):
    host = host_platform()
    specifications = (
        ("LUMA_LLAMA_SERVER", "llama-server", "llama.cpp", LLAMA_TAG,
         release("llama.cpp", LLAMA_TAG, f"llama-{LLAMA_TAG}-bin-{LLAMA_BINARIES[host][0]}",
                 LLAMA_BINARIES[host][1]) if host in LLAMA_BINARIES else None),
        ("RYZE_STT_BIN", "whisper-cli", "whisper.cpp", WHISPER_TAG,
         WHISPER_WINDOWS if host[0] == "Windows" else None),
    )
    for variable, name, project, tag, archive in specifications:
        if variable == "LUMA_LLAMA_SERVER" and env.get("RYZE_LLM_SERVER_URL"):
            continue
        command = env.get(variable)
        if command:
            found = shutil.which(command)
            if not found:
                raise RuntimeError(f"{variable} must point to an executable {name}.")
        else:
            found = executable_in(INSTALL / f"{project}-{tag}", name) or shutil.which(name)
        if not found and install:
            if archive is None and (not shutil.which("cmake") or not
                                    (shutil.which("c++") or shutil.which("clang++") or shutil.which("g++"))):
                raise RuntimeError(f"Install CMake and a C++ compiler to build {name}, or set {variable}.")
            found = native_tool(name, project, tag, archive)
        if not found:
            raise RuntimeError(f"{name} is missing. Run setup or set {variable}.")
        env[variable] = str(Path(found).resolve())


def set_model_defaults(env):
    env.setdefault("RYZE_LLM_MODEL", str(MODELS / LLM_MODEL))
    env.setdefault("RYZE_STT_MODEL", str(MODELS / STT_MODEL))
    env.setdefault("RYZE_TRANSLATION_MODEL", str(MODELS / "nllb"))
    env.setdefault("RYZE_TTS_MODELS_DIR", str(MODELS / "voices"))
    for locale, (remote, _, _) in VOICES.items():
        env.setdefault(f"RYZE_TTS_{locale}_MODEL", str(Path(env["RYZE_TTS_MODELS_DIR"]) / Path(remote).name))


def provision_models(env):
    for key, name in (("RYZE_LLM_MODEL", LLM_MODEL), ("RYZE_STT_MODEL", STT_MODEL)):
        if Path(env[key]) == MODELS / name:
            fetch(MODEL_FILES[name], MODELS / name)
    if Path(env["RYZE_TRANSLATION_MODEL"]) == MODELS / "nllb":
        for name, artifact in TRANSLATOR_FILES.items():
            fetch(artifact, MODELS / "nllb" / name)
    for locale, (remote, revision, digest) in VOICES.items():
        target = Path(env[f"RYZE_TTS_{locale}_MODEL"])
        if target == MODELS / "voices" / Path(remote).name:
            fetch(hf("rhasspy/piper-voices", revision, remote, digest), target)
            fetch(hf("rhasspy/piper-voices", revision, remote + ".json"), Path(f"{target}.json"))


def player():
    if os.name == "nt":
        return shlex.join([str(python_path()), str(ROOT / "luma.py"), "play-wav"])
    if platform.system() == "Darwin" and shutil.which("afplay"):
        return "afplay"
    for command in (("paplay",), ("aplay", "-q"), ("ffplay", "-nodisp", "-autoexit", "-loglevel", "error")):
        if shutil.which(command[0]):
            return shlex.join(command)
    raise RuntimeError("No WAV player found. Install paplay, aplay, or FFplay and rerun setup.")


def live_env():
    env = {key: value for key, value in os.environ.items() if not key.startswith("LLAMA_ARG_")}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONUTF8="1")
    env.pop("RYZE_DEVICE_TOKEN", None)
    executable = python_path().parent / ("piper.exe" if os.name == "nt" else "piper")
    env.setdefault("RYZE_TTS_BIN", str(executable))
    env.setdefault("RYZE_VOICE_TIMEOUT", "60")
    set_model_defaults(env)
    return env


def health_ready(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/health")
        with connection.getresponse() as result:
            return result.status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


@contextmanager
def model_server(env):
    if env.get("RYZE_LLM_SERVER_URL"):
        yield
        return
    with socket.socket() as staging_socket:
        staging_socket.bind(("127.0.0.1", 0))
        port = staging_socket.getsockname()[1]
    with (INSTALL / "llama-server.log").open("wb") as log:
        log_path = Path(log.name)
        server = subprocess.Popen(
            [env["LUMA_LLAMA_SERVER"], "--host", "127.0.0.1", "--port", str(port),
             "-m", env["RYZE_LLM_MODEL"], "-c", "16384", "-t", "4", "-ngl", "0",
             "--no-webui"], stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env)
        try:
            print("Loading the local lesson model…", flush=True)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    break
                if health_ready(port) and server.poll() is None:
                    env["RYZE_LLM_SERVER_URL"] = f"http://127.0.0.1:{port}"
                    yield
                    return
                time.sleep(0.25)
            raise RuntimeError(f"The local model server did not become ready. See {log_path}.")
        finally:
            env.pop("RYZE_LLM_SERVER_URL", None)
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


def preflight(env, source=None):
    command = [str(python_path()), "-m", "ryze", "preflight", "--root", str(LIVE)]
    if source:
        command.extend(("--source", str(Path(source).resolve())))
    return subprocess.run(command, cwd=ROOT, env=env).returncode


def setup(env, source=None):
    system, arch = host_platform()
    supported = system in {"Linux", "Darwin", "Windows"} and arch in {"x86_64", "arm64"}
    if not supported or (system == "Windows" and arch != "x86_64"):
        raise RuntimeError("The installer targets Linux/WSL x64 and ARM64, macOS x64 and ARM64, and Windows x64.")
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("Run setup using 64-bit Python 3.12 for the pinned dependency wheels.")
    player()
    INSTALL.mkdir(exist_ok=True)
    provision_tools(env, install=True)
    if not python_path().is_file():
        venv.EnvBuilder(with_pip=True).create(ENV_DIR)
    subprocess.run([str(python_path()), "-m", "pip", "install", "--only-binary=:all:",
                    "-r", str(ROOT / "requirements-live.txt")], check=True, cwd=ROOT, env=env)
    provision_models(env)
    with model_server(env):
        return preflight(env, source)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    install = commands.add_parser("setup", help="Install the live runtime, models, and verify local inference.")
    install.add_argument("--source", help="Also generate a preview from a local lesson source.")
    commands.add_parser("doctor", help="Probe each already installed live service.")
    start = commands.add_parser("start", help="Start the local model and the Luma server.")
    start.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    env = live_env()
    if args.command == "setup":
        return setup(env, args.source)
    if not python_path().is_file():
        raise RuntimeError("Luma has no live Python environment yet. Run setup first.")
    provision_tools(env)
    if args.command == "doctor":
        with model_server(env):
            return preflight(env)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    playback = player()
    with model_server(env):
        return subprocess.run([str(python_path()), "-m", "ryze", "serve", "--root", str(LIVE),
                               "--host", "127.0.0.1", "--port", str(args.port), "--player", playback],
                              cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    try:
        if os.name == "nt" and len(sys.argv) == 3 and sys.argv[1] == "play-wav":
            import winsound

            winsound.PlaySound(sys.argv[2], winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        else:
            sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, RuntimeError, ValueError, tarfile.TarError,
            zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        print(f"Luma: {error}", file=sys.stderr)
        sys.exit(1)
