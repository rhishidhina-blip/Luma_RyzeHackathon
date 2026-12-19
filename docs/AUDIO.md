# Multilingual audio showcase

These clips use the same short fractions example in five languages. The project recorded the prepared scripts with local Piper voices. Play them through the language selector on the running app’s landing page, or open the WAV files below.

| Language | Prepared narration | Audio | Configured Piper voice family |
| --- | --- | --- | --- |
| English | Two equal halves make one whole. | [WAV](../static/demo/en.wav) | [Lessac medium](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium) |
| Spanish | Dos mitades iguales forman un entero. | [WAV](../static/demo/es.wav) | [Sharvard medium](https://huggingface.co/rhasspy/piper-voices/tree/main/es/es_ES/sharvard/medium) |
| Tamil | இரண்டு சமமான பாதிகள் ஒரு முழுமையை உருவாக்குகின்றன. | [WAV](../static/demo/ta.wav) | [Google medium](https://huggingface.co/rhasspy/piper-voices/blob/main/ta/ta_IN/google/medium/MODEL_CARD) |
| Arabic | نصفان متساويان يشكلان واحدًا كاملًا. | [WAV](../static/demo/ar.wav) | [Kareem medium](https://huggingface.co/rhasspy/piper-voices/tree/main/ar/ar_JO/kareem/medium) |
| Ukrainian | Дві рівні половини утворюють одне ціле. | [WAV](../static/demo/uk.wav) | [Ukrainian TTS medium](https://huggingface.co/rhasspy/piper-voices/tree/main/uk/uk_UA/ukrainian_tts/medium) |

The [sample manifest](../static/demo/languages.json) records one authored script per language and marks native review as pending. The voice names above come from the app’s default voice registry. The saved manifest does not include the exact voice revision or speaker ID used for each WAV. Confirm each clip’s provenance and the applicable voice and dataset terms before public redistribution.

## What the language evidence covers

| Scope | Evidence |
| --- | --- |
| Translation model | NLLB-200 provides broader text translation coverage. Its model coverage does not establish Luma’s speech or tutoring coverage. |
| Live installer | Provisions English and Spanish Piper voices. Additional locales need compatible voices, recognition settings and translation mappings. |
| Prepared showcase | Five authored scripts synthesized as single clips. These examples do not exercise live translation, microphone recognition or tutoring. |
| Saved live probes | The project recorded local translation, synthesis and synthetic speech recognition probes across five locales. Small sample sizes and observed errors limit quality claims. See the [validation report](../validation.md). |
