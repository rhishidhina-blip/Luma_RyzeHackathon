# Luma

**An offline lesson studio and two-seat audio tutor.**

An educator imports a lesson source, reviews the generated narration and practice questions, and approves a lesson pack. Two learners can then take the lesson at their own pace, answer questions and ask for help. A laptop stores progress and runs the models. An optional ESP32 terminal provides physical controls and audio over local Wi-Fi.

- **Explore the workflow** with the browser fixture below. It needs no device or model downloads.
- **Hear the narration** in five prepared clips with transcripts and voice credits. [Audio showcase](docs/AUDIO.md)
- **Review the evidence** for local inference, two-seat software behavior and the remaining bench checks. [Validation report](validation.md)

| Submission media | Status |
| --- | --- |
| Final demo video | Placeholder for the approved video link |
| Prototype photographs | Placeholder for approved photos |
| CAD renders | Placeholder for approved renders |

## Try the browser demo

From the repository root with Python 3.14, run:

```bash
python3 -m ryze serve --fixture --root runtime/fixture
```

1. Open [Educator studio](http://127.0.0.1:8765/facilitator) and load the bundled [fractions source](fixtures/fractions.txt) into **Lesson source**.
2. Choose **Preview**, inspect the lesson and questions, then select **Approve validated preview**.
3. Return to the studio, start a seat, and open [Learner sessions](http://127.0.0.1:8765/learner).

Fixture mode uses scripted responses and silent lesson audio. For audible narration without installing models, open the [prepared language samples](docs/AUDIO.md). Keep fixture and live data in separate directories.

```bash
python3 -m ryze simulate
python3 -m ryze simulate --fallback
```

The simulations exercise both seats and the fallback review path with scripted inputs.

## Run Luma with local AI

On Linux or Windows WSL, install 64-bit Python 3.12 and the system prerequisites, then run from the repository root. [Installation guide](docs/SETUP.md#live-runtime)

```bash
python3.12 luma.py setup
python3.12 luma.py start
```

The first setup downloads models and runs service probes. The launcher provisions English and Spanish voices. See the setup guide for manual reuse of an existing installation, other target platforms and verification status.

## What to look for

- **Educator in control.** Source intake, preview validation, and approval are separate steps before delivery.
- **Two independent learner sessions.** The host tracks seat-specific prompts, answers, progress, and playback acknowledgements.
- **Local inference.** Live mode uses local generation, speech recognition, synthesis, and translation assets. Install them separately before running live.
- **Physical interaction.** The ESP32 sketch maps Talk, Replay, and Next to each seat. Hardware audio routing and physical isolation require bench acceptance.

| Capability | Evidence |
| --- | --- |
| Preview, approval, lesson delivery and learner progression | Implemented in the Python app. Scripted simulations and automated tests cover software paths. |
| Local model adapters and document import | Implemented. Automated adapter and import tests cover selected behaviors. A fresh live inference run requires separately installed tools and weights. |
| ESP32 bridge, controls and audio mixing | Implemented. Host tests cover the device protocol and mixer. Board flashing, dual-seat analog isolation and simultaneous microphone capture require verification. |
| Finished enclosure and repeatable assembly | Proposed. Final CAD and as-built parts verification are pending. |

[Setup and models](docs/SETUP.md) · [Architecture](docs/ARCHITECTURE.md) · [Hardware BOM](docs/HARDWARE.md) · [ESP32 configuration](firmware/LumaESP32/README.md) · [FAQ](docs/FAQ.md) · [Submission audit and blockers](docs/SUBMISSION.md)
