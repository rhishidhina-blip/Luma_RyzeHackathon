# Installation and local models

## Browser fixture

Use Python 3.14, the version used for the submission check. Run from the repository root. The fixture path uses the standard library and bundled content.

```bash
python3 -m ryze serve --fixture --root runtime/fixture
python3 -m ryze simulate
python3 -m ryze simulate --fallback
```

The first command stays in the foreground. Run the other commands from another terminal, or stop the server first. The studio and learner links are in the [README](../README.md).

## Live runtime

The launcher targets the following 64-bit systems. Install Python 3.12 before running the commands in the [README](../README.md#run-luma-with-local-ai).

| System | Prerequisites |
| --- | --- |
| Linux and WSL | A glibc-based distribution, Python with `venv`, and CMake plus a C++ compiler to build whisper.cpp when `whisper-cli` is absent. Install `paplay`, `aplay`, or FFplay for WAV playback. WSL needs a working audio connection to Windows, such as WSLg. |
| Windows x64 | Python with the Windows `py` launcher and the Microsoft Visual C++ runtime. Playback uses Python's Windows WAV support. |
| macOS | Python 3.12 and CMake plus Xcode Command Line Tools to build missing native tools. Apple Silicon uses the pinned llama.cpp release binary. Intel Macs build it locally if needed. Playback uses `afplay`. |

The first setup needs internet access, temporary build space, and several gigabytes for model downloads and dependencies. It uses the checkout's ignored `.luma/` directory and needs no administrator access after prerequisites have been installed. Completed downloads are reused. Setup fails if a live inference check fails. `start` launches a CPU llama.cpp server and Luma, both on loopback, and shuts the model process down when Luma exits. Press Ctrl+C to stop. The packaged setup uses one system audio output for both seats. Follow the manual configuration for separate outputs or ESP32 hardware.

To repeat the installed model probes, run `python3.12 luma.py doctor` (Windows: `py -3.12 luma.py doctor`). To verify actual preview creation during setup, add `--source fixtures/fractions.txt` to the setup command. This uses local inference and records the generated review under `runtime/live/`.

### Models and licenses

- Lesson generation uses [Unsloth's Q4_K_M conversion of Qwen3.5-2B](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF). The launcher selects a pinned revision and checks its SHA-256.
- Recognition uses [whisper.cpp's multilingual base model](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861). Synthesis uses the Piper [English Lessac](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium) and [Spanish Sharvard](https://huggingface.co/rhasspy/piper-voices/tree/main/es/es_ES/sharvard/medium) models. Review each voice's model card for its terms.
- Translation uses a [CTranslate2 conversion of Meta's NLLB-200 distilled 600M](https://huggingface.co/Tushe/nllb-200-600M-ct2-int8) with the upstream tokenizer configuration. NLLB is published under CC BY-NC 4.0. Confirm the terms fit your use. [Upstream model card](https://huggingface.co/facebook/nllb-200-distilled-600M)
- Native tools come from the pinned [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases/tag/b13412) and [whisper.cpp release](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.8.3), or an executable you supply. The launcher verifies the published digests for downloaded binary archives. Source builds use upstream tagged archives.

### Use an existing installation

The launcher honors `LUMA_LLAMA_SERVER`, `RYZE_STT_BIN`, `RYZE_LLM_MODEL`, `RYZE_STT_MODEL`, `RYZE_TTS_BIN`, `RYZE_TTS_MODELS_DIR`, per-language voice settings, and `RYZE_TRANSLATION_MODEL` from the environment. Set paths before setup and each subsequent launch. You can also set `RYZE_LLM_SERVER_URL` to a compatible loopback llama.cpp server you manage. The model path must identify the same GGUF used by that server. Choose an unused app port with `start --port 8770`.

For a fully manual installation, create a Python environment with the dependencies needed for your use, and install the model CLIs separately. Set the real model locations in a private `.env` copied from the [runtime example](../examples/runtime.env.example). Model weights and voices are acquired separately. Check upstream terms for each artifact you choose.

| Service | Required local pieces |
| --- | --- |
| Lesson generation and tutor | Compatible llama.cpp `llama-completion` executable and Qwen3.5-2B GGUF. The code defaults to the Q4_K_M variant. The direct subprocess adapter requires Linux. On macOS and Windows, use the loopback server transport. Set `RYZE_LLM_BIN` and `RYZE_LLM_MODEL`. A compatible loopback llama.cpp server is an optional transport configured with `RYZE_LLM_SERVER_URL`. Keep `RYZE_LLM_MODEL` pointed at the same model for checkpoint identity. |
| Speech recognition | whisper.cpp `whisper-cli` and a compatible Whisper model file with the needed language coverage. Set `RYZE_STT_BIN` and `RYZE_STT_MODEL`. |
| Speech synthesis | Piper executable plus a compatible voice `.onnx` and adjacent `.onnx.json` per selected language. Set `RYZE_TTS_BIN`, `RYZE_TTS_MODELS_DIR`, or per-language settings such as `RYZE_TTS_EN_MODEL`. Check available languages in the studio. |
| Written translation | CTranslate2 and Transformers in the app environment, and a local compatible NLLB CTranslate2 model directory with `model.bin`, `config.json`, and `tokenizer.json`. Set `RYZE_TRANSLATION_MODEL`. |
| PDF text read | Install the optional `requirements-pdf.txt` for the pypdf import path. |
| Native document extraction and local OCR | Configured helper Python with PyMuPDF for PDF, python-docx for DOCX, Pillow and NumPy for images, and PaddleOCR and a compatible PaddlePaddle runtime when OCR is needed. Set `RYZE_OCR_PYTHON` and `RYZE_OCR_MODELS`. Model folder and per-language recognizer names are defined in the [worker](../ryze/ocr_worker.py). Each required OCR model folder contains `inference.yml`, `inference.json`, and `inference.pdiparams`. |

```bash
python3 -m venv .venv
source .venv/bin/activate
# Optional PDF importer dependency.
python3 -m pip install -r requirements-pdf.txt
# Required if using the local NLLB translator.
python3 -m pip install ctranslate2 transformers
cp examples/runtime.env.example .env
```

Edit `.env` before running the following commands. Package wheels for translation and OCR depend on your Python and platform. Choose compatible environments for the optional services. The extraction worker can use a different Python from the app.

```bash
source ./.env
python3 -m ryze preflight --root runtime/live
python3 -m ryze serve --root runtime/live --player "ffplay -nodisp -autoexit"
```

The browser-only live command requires a local WAV player for each seat. The example uses FFplay for both seats. Use `--player-a` and `--player-b` for separate output commands if needed. Use the studio to add an authorized lesson source, generate a preview, verify content and audio, approve it, then start seats. For hardware, follow [ESP32 setup](../firmware/LumaESP32/README.md). The source tree retains the internal Python module name `ryze`.

## Repeat software checks

```bash
python3 -m unittest discover -s tests -v
```

The firmware routing test uses `g++` to execute the mixer in a host harness. The suite skips optional checks if their dependencies are missing. See the [submission audit](SUBMISSION.md) for the recorded run and its limits.
