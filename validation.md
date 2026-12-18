# Luma validation record

This document consolidates existing saved validation evidence for the Luma prototype. It reports prior results only. No tests were run to prepare this document. Counts refer to recorded runs, not guarantees of future behavior. Automated checks, scripted model runs, and physical hardware checks are labeled separately.

## At a glance

| Area | Existing evidence | Result and limit |
|---|---|---|
| Software regression | Latest separate submission-copy run: 176 tests | 174 passed, 2 optional PDF tests skipped. Includes a firmware host mixer regression. |
| Live lesson creation | Recorded live runs from plant, fractions, and water-cycle sources | Successful previews/published packs in selected runs. Prior runs also contain invalid drafts and question-quality defects. This is not a five-document accuracy study. |
| Local model timing | One baseline and one optimized run on the same plant source | 172.11 s versus 124.06 s, observed 27.9% reduction. One run per path. |
| Tutoring | At least two successful timed requests from recorded app runs | 28.71 s and 23.78 s. Similar Spanish roots question. Another attempt used fallback. Not 20 distinct correctness-scored questions. |
| Translation and speech | One synthetic sentence roundtrip for English, Spanish, Tamil, Arabic, and Ukrainian | Inference completed. No reference transcripts, WER, or formal meaning score. Errors appear in transcripts and translations. |
| Offline operation | Network-blocked integration run | One source generated one lesson preview using local inference. Does not establish every core feature offline. |
| Seat separation | Scripted interaction records and automated isolation tests | Peer state remained unchanged in selected interactions. No 20-interaction study. |
| OCR and document import | Five ingestion tests; one integration test creates DOCX, native PDF, JPEG, and mixed PDF | Extraction paths exercised. No distinct five-document OCR accuracy set or CER/WER. |
| Resource use | Selected pipeline runs | Parent/child peak RSS and parent CPU recorded. No profile for every major operation. |
| Physical hardware | User-reported bench checks; software protocol and mixer tests | No counted reliability run. Firmware compile, final upload, and physical isolation acceptance remain incomplete. |

## Software regression and scripted behavior

The latest recorded full suite in the separate public-submission workspace discovered **176 tests, with 174 passing and 2 optional PDF checks skipped**. The skipped tests require the optional `pypdf` package. This suite covers application behavior, generation and ingestion, tutor paths, learner progression, session recovery, device protocol, and a host-compiled C++ firmware mixer harness.

Previously recorded suite runs in the development workspace used different code snapshots and should not be combined with the latest count. For example, `FINAL_READINESS.md` records 154 tests with 152 passing and 2 skips. Other progress entries record earlier suite sizes. These historical counts show test evolution, not additional independent validation samples.

Scripted learner tests cover wrong-answer explanations, requiring a fresh question after assistance, mastery rules, answer confirmation, seat isolation, subject switching, and restart recovery. These are software tests with scripted inputs. They do not measure real learner outcomes.

Device bridge tests cover authenticated status requests, expired sessions and tokens, interleaved seat captures, stale completion rejection, audio resampling/downmix, playback gating, and interruption behavior. The firmware mixer harness has exercised A-only, B-only, simultaneous private channels, replay with stale queued audio, and group speaker routing. Host tests do not establish electrical or acoustic behavior of a physical board.

## Live local inference

Recorded runs used local Qwen, NLLB, Whisper, and Piper components. Network blocking was explicitly applied in selected integration runs. These measurements describe the recorded machine and model configuration only.

### Lesson generation

Three source topics have saved live-generation evidence: plants, fractions, and the water cycle. The validation records include successful previews or published packs, along with failures and repair attempts. Examples:

- A plant lesson pipeline completed in **164.28 seconds** in one recorded run.
- Another plant run completed in **247.91 seconds**, with five Qwen calls and one targeted question repair.
- A water-cycle source produced an English and Tamil preview in **454.38 seconds**, including repairs.
- A fractions run completed in **283.8 seconds** with a one-level lesson and two practice MCQs. Notes flag verbose and similar questions.
- A separate fractions draft failed numeric rubric validation after **189.15 seconds**.

Earlier plant packs included incorrect or off-topic questions. A blind review rejected a known bad pack. Human review and educator approval remain important; successful generation is not proof of factual or teaching quality. The available set does not meet a five-document evaluation protocol.

### Generation timing comparison

A saved comparison used the same plant source and local model stack:

| Path | Elapsed | Qwen calls | Outcome |
|---|---:|---:|---|
| Separate lesson and question generation | 172.11 s | 5 | Validated preview |
| Joint generation | 124.06 s | 3 | Validated preview |

The observed reduction was **27.9%** for these two runs. There was one run per path, so this is preliminary and does not establish a repeatable benchmark.

A later recorded plant run measured parent peak RSS of **1,353,004 KiB**, child-process peak RSS of **2,178,224 KiB**, and parent CPU time of **95.67 s**. Parent and child peaks are separate measurements and should not be summed as total system memory. Child CPU totals and per-operation resource profiles were not recorded.

### AI tutoring and learner interactions

Saved interaction records include successful local tutor audio generation:

- One Spanish tutor response completed in **28.71 s**, with no review flags and peer isolation recorded as true.
- Another Spanish tutor response completed in **23.78 s**, also with no review flags and peer isolation true.
- An earlier recorded pipeline tutor request took **32.11 s** and included an `unavailable` review flag.

The successful requests appear to use substantially similar Spanish questions about plant roots, so the evidence is not a set of distinct questions. Scripted tests additionally cover tutoring fallbacks, stale-revision rejection, evidence routing, wrong-answer explanation, and fresh-item behavior. The records do not provide correctness scoring over 20 independent questions.

A learner interaction record contains two accepted MCQ answers and one accepted free response, followed by mastery completion. Those answer interactions were scripted. Device playback acknowledgements in these records were simulated.

### Speech recognition

One synthetic speech roundtrip is recorded for each of five languages: English, Spanish, Tamil, Arabic, and Ukrainian. A separate Spanish synthetic question was recognized as “¿Qué hacen las raíces?” during tutoring. These are individual probes, not five independent recordings per language.

The records do not include human reference transcripts or word error rate calculations. Some saved output shows recognition errors, including “Roots taken water from soil” for English and visibly imperfect Tamil and Arabic transcripts. Results are labeled as requiring human quality review.

### Translation

A saved language probe translates one English plant sentence into Spanish, Tamil, Arabic, and Ukrainian, then back-translates it to English. This provides one qualitative example per target language. Additional source translation spot checks exist for the same small topic set.

No scored meaning-preservation rubric or five independent examples per target language is recorded. The notes identify meaning changes in Ukrainian in an earlier five-language run, so these results should not be presented as proof of translation accuracy.

### Offline operation

A network-blocked run is recorded with Python network connections blocked. It ingested one plants document and generated one lesson preview using local inference. Other saved local model generation runs demonstrate offline-capable paths.

This supports the selected workflow on that machine. It is not a complete check of all core features with all network access physically disconnected. Device acknowledgements in relevant app runs were simulated.

## Source ingestion and OCR

The ingestion integration test creates four files: a DOCX, a native-text PDF, a JPEG containing synthetic text, and a mixed PDF with native text and an embedded image. The same synthetic image text is reused in the JPEG and PDF cases. The saved ingestion log reports **5 tests passed**.

These tests check extraction behavior and structure. They do not calculate character or word error rates, and the file set is not five independently authored scanned documents. No OCR accuracy dataset or CER/WER result was found in the saved validation records.

## Seat independence and recovery

A recorded live interaction exercised language switching across English, Spanish, Tamil, Arabic, and Ukrainian while the peer seat remained unchanged. Cold control localization for Tamil, Arabic, and Ukrainian took approximately 8 seconds each in that run. A tutoring response record also reports peer isolation as true.

A separate saved recovery scenario reports both seats restored after restart, revisions matched, and peer state unchanged. Automated tests add coverage for concurrent grading, interleaved seat audio, replay isolation, per-seat sessions, subject switching, and restart progress.

These results are useful functional checks. No 20-interaction study with predefined interference criteria and a counted result log is present.

## Hardware and physical checks

Firmware and laptop-side software tests cover the device protocol, route selection, capture chunk ordering, stale session handling, replay, and simulated playback acknowledgements. A host-compiled mixer harness checks expected sample routing.

Project notes record user-reported successful microphone recognition, tutoring, and audible headphone output. A user single-microphone check established the observed L/R pin-to-seat mapping and prompted a firmware update. Notes also describe a prior speaker output issue corrected at the bench. These are qualitative reports without a counted number of button/audio trials.

The records explicitly state that physical audio verification is incomplete. Full firmware compilation and upload, simultaneous microphone capture after the latest change, final speaker isolation, electrical safety, and repeatable hardware reliability remain unverified. There is no 50-interaction physical trial.

## Additional validation already performed

The available validation extends beyond the proposed metrics:

- Checkpoint and restart recovery, including rejection of corrupt or stale generation state.
- Source grounding, citation checks, arithmetic validation, blind answer review, and rejection of known bad lesson content.
- Device request authentication, stale token/session handling, bounded and ordered audio chunks, and foreign-seat rejection.
- Replay and lesson interruption behavior, audio format conversion, and two-seat capture separation in software.
- Learner mastery, wrong-answer feedback, fresh question behavior after assistance, language switching, and subject resumption.
- Local model preflight and speech synthesis/transcription probes in five configured languages.

## Evidence locations

Development-workspace records reviewed for this summary include:

- `FINAL_READINESS.md` and `OVERNIGHT_REPORT.md`
- `validation/final-readiness/live-results-final.json`, `SUMMARY.json`, `interaction.json`, and `resume.json`
- `validation/competition/pipeline.json` and `tutoring-fixed.json`
- `validation/generation-performance/README.md`, `comparison.json`, and baseline/optimized timing records
- `validation/preview-scope/live-result.json`
- `validation/ingestion/RESULTS.json` and `validation/final-readiness/ingestion-tests.log`
- `HARDWARE_MIC_CHECK.md`, `HARDWARE_AUDIO_DIAGNOSIS.md`, and `PROGRESS.md`
- `tests/` software regression cases, inspected but not run while preparing this document

## Interpretation

Existing results demonstrate selected software paths and local model inference on one development machine. They do not establish broad factual accuracy, translation quality, speech recognition accuracy, cross-platform performance, all-features offline operation, or physical hardware reliability. Treat the evidence as preliminary prototype validation and retain the limitations alongside any public claims.
