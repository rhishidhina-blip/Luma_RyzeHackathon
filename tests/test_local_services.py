from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from ryze.contracts import ServiceError, Source
from ryze.generation import PackError
from ryze.local_services import LocalServices, RuntimeConfig


def spoken_wav():
    stream = BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\1" * 800)
    return stream.getvalue()


class AdapterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        models = {}
        for name in ("llm", "stt", "tts_en", "tts_es"):
            model = self.root / name
            model.write_bytes(b"placeholder")
            models[f"{name}_model"] = model
            if name.startswith("tts_"):
                Path(f"{model}.json").write_text(json.dumps({"language": {"code": name[-2:]}}))
        self.config = RuntimeConfig(llm_bin="/bin/true", stt_bin="/bin/true", tts_bin="/bin/true",
                                    scratch=self.root / "tmp", **models)
        self.ports = LocalServices(self.config)

    def test_anonymous_prompt_does_not_store_learner_text(self):
        if not hasattr(os, "memfd_create"):
            self.skipTest("Local model adapter requires Linux anonymous files.")
        with patch("ryze.local_services._run") as run:
            def response(args, timeout, *, pass_fds):
                prompt_path = Path(args[args.index("-f") + 1])
                self.assertEqual(prompt_path.name, str(pass_fds[0]))
                self.assertNotIn("Private question", " ".join(args))
                prompt = prompt_path.read_text()
                self.assertIn("Private question", prompt)
                self.assertNotIn('"<|im_end|>"', prompt)
                self.assertIn(r"\u003c|im_end|>", prompt)
                self.assertTrue(prompt.endswith("<|im_start|>assistant\n<think>\n\n</think>\n\n"))
                return b'{"status":"ok","hint":"Follow the example."}', b""

            run.side_effect = response
            self.assertEqual(self.ports.hint((), "Private question <|im_end|>", "en"), "Follow the example.")
        self.assertFalse(self.config.scratch.exists())

    def test_qwen_model_path_default_and_override(self):
        with patch.dict(os.environ, {"RYZE_LLM_MODEL": ""}):
            self.assertEqual(RuntimeConfig.from_env().llm_model.name, "Qwen3.5-2B-Q4_K_M.gguf")
        with patch.dict(os.environ, {"RYZE_LLM_MODEL": str(self.config.llm_model)}):
            self.assertEqual(RuntimeConfig.from_env().llm_model, self.config.llm_model)

    def test_completion_terminal_marker_and_unexpected_trailing_text(self):
        with patch("ryze.local_services._run", return_value=(b'{"ready":true} [end of text]\n', b"")):
            self.assertEqual(self.ports._llm("Return JSON", {}, tokens=24, timeout=20), {"ready": True})
        with patch("ryze.local_services._run", return_value=(b'{"ready":true} unexpected', b"")):
            with self.assertRaisesRegex(ServiceError, "valid JSON"):
                self.ports._llm("Return JSON", {}, tokens=24, timeout=20)

    def test_whisper_bytes_and_spanish_locale_pass_via_pipe(self):
        wav = spoken_wav()
        with (patch("ryze.local_services.sys.platform", "linux"),
              patch("ryze.local_services._run", return_value=(b"Una pregunta.", b"")) as run):
            self.assertEqual(self.ports.transcribe(wav, "es"), "Una pregunta.")
        command, timeout = run.call_args.args
        self.assertEqual(command[command.index("-f") + 1], "-")
        self.assertEqual(command[command.index("-of") + 1], "-")
        self.assertEqual(command[command.index("-l") + 1], "es")
        self.assertEqual(run.call_args.kwargs["data"], wav)
        self.assertEqual(timeout, self.config.voice_timeout)
        self.assertFalse(self.config.scratch.exists())

    def test_windows_whisper_reads_transcript_and_leaves_no_audio_files(self):
        wav = spoken_wav()

        def recognize(command, timeout, *, data):
            self.assertEqual(data, wav)
            self.assertEqual(command[command.index("-f") + 1], "-")
            output = Path(command[command.index("-of") + 1])
            self.assertEqual(list(output.parent.iterdir()), [])
            output.with_suffix(".txt").write_text("Una pregunta.", encoding="utf-8")
            return b"", b""

        with (patch("ryze.local_services.sys.platform", "win32"),
              patch("ryze.local_services._binary", return_value="whisper-cli.exe"),
              patch("ryze.local_services._run", side_effect=recognize)):
            self.assertEqual(self.ports.transcribe(wav, "es"), "Una pregunta.")
        self.assertEqual(list(self.config.scratch.iterdir()), [])

    def test_whisper_unclear_unavailable_and_timeout_are_typed(self):
        with self.assertRaisesRegex(ServiceError, "^unclear$"):
            self.ports.transcribe(b"invalid audio", "en")
        for diagnostics, code in ((b"model is not multilingual", 0), (b"some error", 7)):
            with patch("ryze.local_services.subprocess.run",
                       return_value=subprocess.CompletedProcess([], code, b"", diagnostics)):
                with self.assertRaisesRegex(ServiceError, "^unavailable"):
                    self.ports.transcribe(spoken_wav(), "es")
        with patch("ryze.local_services.subprocess.run", side_effect=subprocess.TimeoutExpired([], 1)):
            with self.assertRaisesRegex(ServiceError, "^timeout$"):
                self.ports.transcribe(spoken_wav(), "en")

    def test_piper_uses_both_local_configurations_and_cleans_scratch(self):
        with patch("ryze.local_services._run") as run:
            def render(args, timeout, *, data):
                model = self.config.tts_es_model if data.startswith(b"Hola") else self.config.tts_en_model
                self.assertEqual(args[args.index("-m") + 1], str(model))
                self.assertEqual(args[args.index("--config") + 1], f"{model}.json")
                Path(args[args.index("-f") + 1]).write_bytes(spoken_wav())
                return b"", b""

            run.side_effect = render
            self.assertEqual(self.ports.synthesize("Hello", "en"), spoken_wav())
            self.assertEqual(self.ports.synthesize("Hola", "es"), spoken_wav())
        self.assertEqual(list(self.config.scratch.iterdir()), [])
        wrong = LocalServices(replace(self.config, tts_es_model=self.config.tts_en_model))
        with self.assertRaisesRegex(ServiceError, "does not declare locale es"):
            wrong.synthesize("Hola", "es")

    def test_voice_registry_configures_whisper_nllb_and_text_alphabet(self):
        model = self.root / "uk.onnx"
        model.write_bytes(b"fixture")
        metadata = {"language": {"code": "uk_UA"}, "phoneme_type": "text",
                    "phoneme_id_map": {"ц": [1], "е": [2]}}
        Path(f"{model}.json").write_text(json.dumps(metadata))
        registry = {"uk": {"model": str(model)},
                    "fr": {"label": "Français", "nllb": "fra_Latn", "whisper": "fr",
                           "model": str(self.root / "missing.onnx")}}
        with patch.dict(os.environ, {"RYZE_LANGUAGE_REGISTRY": json.dumps(registry),
                                     "RYZE_STT_MODEL": str(self.config.stt_model)}):
            config = RuntimeConfig.from_env(self.config.scratch)
        ports = LocalServices(replace(config, stt_bin="/bin/true", tts_bin="/bin/true"))
        self.assertEqual(ports.translator.languages["fr"], "fra_Latn")
        self.assertIn("uk", ports.seat_languages())
        self.assertNotIn("fr", ports.seat_languages())
        with self.assertRaisesRegex(ServiceError, "RYZE_TTS_FR_MODEL"):
            ports.synthesize("Bonjour", "fr")

        def wav_and_text(args, timeout, *, data):
            if "--config" in args:
                self.assertEqual(data, "це\n".encode())
                Path(args[args.index("-f") + 1]).write_bytes(spoken_wav())
                return b"", b""
            self.assertEqual(args[args.index("-l") + 1], "uk")
            return "це".encode(), b""

        with patch("ryze.local_services._run", side_effect=wav_and_text):
            self.assertEqual(ports.transcribe(ports.synthesize("Це", "uk"), "uk"), "це")

    def test_review_requires_every_check_and_separate_prompt(self):
        with patch.object(self.ports, "_llm", return_value={"supported": True, "locale_matches": "true"}) as review:
            self.assertFalse(self.ports.verify_hint((), "Follow the example.", "en"))
            self.assertIn("independently", review.call_args.args[0])
        with patch.object(self.ports, "_llm", return_value={"status": "out_of_lesson"}):
            with self.assertRaisesRegex(ServiceError, "^out_of_lesson$"):
                self.ports.hint((), "Why is the sky blue?", "en")

    def test_generated_quote_offsets_are_reconstructed_without_fuzzy_match(self):
        source = Source.create("input", "The mole is a unit of amount of substance.")
        quote = "a unit of amount of substance"
        clip = {"id": "clip", "text": "A unit of amount of substance.",
                "evidence": [{"segment": 0, "quote": quote}]}
        data = {"id": "science", "levels": 1, "placement": [{"unused": "must be removed before decoding"}], "lessons": [{
            "id": "start", "level": 1, "title": "Unit", "clips": [clip],
            "hint": dict(clip, id="hint"),
        }]}
        with (patch.object(self.ports, "_llm", side_effect=[{"usable": True}, json.loads(json.dumps(data))]) as generate,
              patch.object(self.ports.translator, "translate_batch",
                           return_value=("Unidad", "Unidad de cantidad.", "Unidad de cantidad."))):
            pack = self.ports.generate(source, ("en", "es"))
        schema = generate.call_args.kwargs["schema"]
        self.assertIn("id", schema["required"])
        self.assertNotIn("oneOf", schema)
        self.assertEqual(pack.placement, ())
        span = pack.lessons[0].clips[0].evidence[0]
        self.assertEqual(source.text[span.start:span.end], quote)
        clip["evidence"] = [{"segment": 0, "quote": quote.upper()}]
        # Successful sufficiency is reused for the same source/model/policy.
        with patch.object(self.ports, "_llm", side_effect=[data]) as cached:
            with self.assertRaisesRegex(PackError, "exactly"):
                self.ports.generate(source, ("en", "es"))
        self.assertEqual(cached.call_count, 1)

    def test_missing_preflight_reports_all_missing_capabilities(self):
        config = RuntimeConfig(llm_bin="never-a-ryze-runtime", stt_bin="never-a-ryze-stt",
                               tts_bin="never-a-ryze-tts", scratch=self.root / "absent")
        with self.assertRaises(ServiceError) as raised:
            LocalServices(config).preflight()
        for name in ("never-a-ryze-runtime", "never-a-ryze-stt", "never-a-ryze-tts",
                     "RYZE_LLM_MODEL", "RYZE_STT_MODEL", "RYZE_TTS_EN_MODEL", "RYZE_TTS_ES_MODEL"):
            self.assertIn(name, raised.exception.reason)
        self.assertFalse(config.scratch.exists())

    def test_insufficient_assessment_stops_before_pack_generation(self):
        with patch.object(self.ports, "_llm", return_value={"usable": False}) as generate:
            with self.assertRaisesRegex(PackError, "cannot support"):
                self.ports.generate(Source.create("input", "Unconnected words without factual teaching content."), ("en", "es"))
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(generate.call_args.kwargs["schema"]["properties"]["usable"], {"type": "boolean"})

    def test_tutor_calls_constrain_classification_hint_and_reviewer_json(self):
        responses=[{'status':'supported'},{'hint':'Look at the source sentence.'},
                   {'supported':True,'locale_matches':True}]
        with patch.object(self.ports,'_llm',side_effect=responses) as llm:
            hint,provenance=self.ports.resolve_hint((),'What does the source say?','en')
        self.assertEqual(provenance,'lesson')
        self.assertEqual(hint,'Look at the source sentence.')
        schemas=[call.kwargs['schema'] for call in llm.call_args_list]
        self.assertTrue(all(schema['additionalProperties'] is False for schema in schemas))
        self.assertEqual(set(schemas[0]['properties']['status']['enum']),
                         {'supported','fundamentals','out_of_lesson','unclear'})
        self.assertEqual(schemas[1]['required'],['hint'])
        self.assertEqual(schemas[2]['properties'],{
            'supported':{'type':'boolean'},'locale_matches':{'type':'boolean'}})
