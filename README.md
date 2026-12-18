# Luma

**An offline lesson studio and two-seat audio tutor.**

Luma helps an educator turn a local lesson source into a reviewed audio lesson. The educator approves a preview and assigns learners to two independent sessions. Each learner can hear a lesson at their own pace, answer practice questions, and ask for help. A laptop runs the local models and keeps the lesson state. An optional ESP32 terminal provides physical controls and audio on a local Wi-Fi network.

| Submission media | Status |
| --- | --- |
| Final demo video | Placeholder for the approved video link |
| Prototype photographs | Placeholder for approved photos |
| CAD renders | Placeholder for approved renders |

See the consolidated [validation record](validation.md) for saved model runs, software coverage, hardware evidence, sample counts, and limitations. No tests are run when preparing that report.

## Run Luma with local AI

Install 64-bit Python 3.12 and the [platform prerequisites](docs/SETUP.md#live-runtime). From the repository root on Linux, WSL, or macOS, run:

```bash
python3.12 luma.py setup
python3.12 luma.py start
```

On Windows PowerShell, run:

```powershell
py -3.12 luma.py setup
py -3.12 luma.py start
```

Setup installs the live runtime, downloads model weights, and probes lesson generation, translation, speech synthesis, and recognition. Review the [model sources and terms](docs/SETUP.md#models-and-licenses) before setup. After setup, inference runs offline on your computer. Open the [Educator studio](http://127.0.0.1:8765/facilitator) and [Learner sessions](http://127.0.0.1:8765/learner) once the launcher prints the listening address. The default voice models support English and Spanish audio. The platform installers still need clean-machine acceptance testing.

## Try the browser demo

From the repository root with Python 3.14, run:

```bash
python3 -m ryze serve --fixture --root runtime/fixture
```

Open [Educator studio](http://127.0.0.1:8765/facilitator) and [Learner sessions](http://127.0.0.1:8765/learner). Use the studio to create a preview using a bundled fixture source such as [Fractions](fixtures/fractions.txt), review and approve it, and start a learner seat. Fixture mode uses scripted model responses and silent lesson audio so judges can explore the interaction without installing weights or connecting hardware. Keep fixture and live data in separate directories.

```bash
python3 -m ryze simulate
python3 -m ryze simulate --fallback
```

The simulations exercise both seats and the fallback review path with scripted inputs.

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

[Setup and models](docs/SETUP.md) · [Architecture](docs/ARCHITECTURE.md) · [Hardware BOM](docs/HARDWARE.md) · [ESP32 configuration](firmware/LumaESP32/README.md) · [Submission audit and blockers](docs/SUBMISSION.md)
