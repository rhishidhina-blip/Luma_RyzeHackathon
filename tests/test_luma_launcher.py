from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import luma


class LauncherTests(unittest.TestCase):
    def test_artifact_pins_use_complete_sha256_digests(self):
        digests = {
            **{platform: digest for platform, (_, digest) in luma.LLAMA_BINARIES.items()},
            "whisper Windows": luma.WHISPER_WINDOWS.sha256,
            **{name: artifact.sha256 for name, artifact in luma.MODEL_FILES.items()},
            **{name: artifact.sha256 for name, artifact in luma.TRANSLATOR_FILES.items()
               if artifact.sha256},
            **{locale: digest for locale, (_, _, digest) in luma.VOICES.items()},
        }
        for name, digest in digests.items():
            with self.subTest(artifact=name):
                self.assertRegex(digest, r"\A[0-9a-f]{64}\Z")

    def test_corrupt_download_never_replaces_preexisting_file(self):
        class Response(BytesIO):
            def geturl(self):
                return "https://example.com/model"

        with TemporaryDirectory() as directory:
            destination = Path(directory) / "model"
            destination.write_bytes(b"old")
            artifact = luma.Download("https://example.com/model", "0" * 64)
            with patch("luma.urlopen", return_value=Response(b"corrupt")):
                with self.assertRaisesRegex(RuntimeError, "verification failed"):
                    luma.fetch(artifact, destination)
            self.assertEqual(destination.read_bytes(), b"old")
            self.assertEqual(list(destination.parent.iterdir()), [destination])

    def test_zip_rejects_paths_outside_install_directory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../escaped", "invalid")
            with self.assertRaisesRegex(RuntimeError, "Unsafe ZIP"):
                luma.unpack(archive, root / "output")
            self.assertFalse((root / "escaped").exists())

    def test_start_uses_live_server_loopback_and_propagates_app_status(self):
        @contextmanager
        def server(env):
            env["RYZE_LLM_SERVER_URL"] = "http://127.0.0.1:55000"
            yield

        with (patch("luma.python_path", return_value=Path(__file__)),
              patch("luma.provision_tools"),
              patch("luma.model_server", side_effect=server),
              patch("luma.player", return_value="test-player"),
              patch("luma.subprocess.run") as process,
              patch.dict("os.environ", {"RYZE_DEVICE_TOKEN": "unused-token"})):
            process.return_value.returncode = 7
            self.assertEqual(luma.main(["start", "--port", "9000"]), 7)
        command = process.call_args.args[0]
        self.assertIn("serve", command)
        self.assertIn("127.0.0.1", command)
        self.assertIn("9000", command)
        self.assertNotIn("--fixture", command)
        env = process.call_args.kwargs["env"]
        self.assertEqual(env["RYZE_LLM_SERVER_URL"], "http://127.0.0.1:55000")
        self.assertNotIn("RYZE_DEVICE_TOKEN", env)


if __name__ == "__main__":
    unittest.main()
