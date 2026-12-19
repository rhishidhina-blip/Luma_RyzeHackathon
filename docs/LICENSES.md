# Dependencies, model terms and credits

Luma invokes model and audio tools installed by the user and keeps their binaries and weights outside Git. This inventory covers direct dependencies and the configured models. It does not assign a license to Luma. Complete a package and notice review for the exact dependency tree before distributing an installer bundle, binaries, or model copies.

## Software used by the runtime

| Dependency | Use | Published license or terms |
| --- | --- | --- |
| Python | Application and launcher | [Python Software Foundation license](https://docs.python.org/3/license.html) |
| llama.cpp | Local generation and tutoring | [MIT](https://github.com/ggml-org/llama.cpp/blob/b13412/LICENSE) |
| whisper.cpp | Local recognition | [MIT](https://github.com/ggml-org/whisper.cpp/blob/v1.8.3/LICENSE) |
| CTranslate2 4.6.3 | Translation inference | [MIT](https://pypi.org/project/ctranslate2/4.6.3/) |
| Transformers 4.57.6 | Translation tokenizer | [Apache-2.0](https://pypi.org/project/transformers/4.57.6/) |
| Piper TTS 1.9.1 | Speech synthesis executable | [GPL-3.0 engine and separate voice terms](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md). See the [installed release](https://pypi.org/project/piper-tts/1.9.1/). |
| pypdf 6.x | PDF text extraction | [BSD-3-Clause](https://pypi.org/project/pypdf/) |
| Arduino-ESP32 2.x | Firmware build | [LGPL-2.1 at the 2.0.17 core](https://github.com/espressif/arduino-esp32/blob/2.0.17/LICENSE.md). Verify notices for the selected core, bundled libraries and binary distribution. |

Optional OCR and document extraction can use [PyMuPDF](https://github.com/pymupdf/PyMuPDF), [python-docx](https://github.com/python-openxml/python-docx), [Pillow](https://github.com/python-pillow/Pillow), [NumPy](https://github.com/numpy/numpy), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) and [PaddlePaddle](https://github.com/PaddlePaddle/Paddle). This path is separately configured. Versions and transitive licenses have not been locked or audited. PyMuPDF is offered under AGPL or commercial terms. Check the terms of your selected OCR model files separately. System audio players also have separate terms.

## Model artifacts

| Artifact | Source, credit and caveats |
| --- | --- |
| Qwen3.5-2B Q4_K_M | Qwen team base model and Unsloth GGUF conversion. Both model cards list Apache-2.0. Credit the upstream work and retain required license and notice material if redistributing. [Base model](https://huggingface.co/Qwen/Qwen3.5-2B) · [Conversion](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF) |
| Whisper multilingual base | OpenAI Whisper weights converted to the ggml format by whisper.cpp. OpenAI documents MIT for the code and weights. [Upstream license](https://github.com/openai/whisper#license) · [Weight files](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861) |
| NLLB-200 distilled 600M | Meta's upstream model is CC BY-NC 4.0 and is described as a research model outside production deployment. The launcher uses Tushe's CTranslate2 conversion with Meta tokenizer files. The conversion does not establish broader rights. Retain Meta attribution, the license and conversion notice if sharing; resolve the noncommercial requirement for the intended use. [Meta card](https://huggingface.co/facebook/nllb-200-distilled-600M) · [Conversion](https://huggingface.co/Tushe/nllb-200-600M-ct2-int8) |
| Piper English and Spanish | The launcher pins Lessac medium and Sharvard medium. Piper's engine license is separate from voice terms. Lessac is sourced from the Blizzard 2013 corpus, for which Piper documents research restrictions. The Sharvard model card's dataset license does not settle base-model or voice rights. Preserve the exact downloaded model cards and check the training chain before redistribution. [Piper voice guidance](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md) · [Voice collection](https://huggingface.co/rhasspy/piper-voices) |

## Bundled media and source fixtures

The five WAV clips in `static/demo/` are prepared synthetic examples. The exact installed voice revisions used for render are not recorded in the WAV manifest. Upstream model or dataset credits do not establish permission to publish the rendered audio. Confirm the exact voice lineage and permission for the clips, project logo, sample lesson text, and any added photos, CAD, or video. Preserve creator credit and release conditions for approved assets. No learner recordings or model weights are intended for public distribution.
