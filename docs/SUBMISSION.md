# Submission audit

## Repository contents

| Path | Contents |
| --- | --- |
| `ryze/` | Python web app, source extraction, local model adapters, lesson generation and learner runtime |
| `static/` | Browser UI, project logo, and five fixed landing-page audio samples used by the application |
| `firmware/` | Main ESP32 terminal and status-only sketch, with local header generators |
| `fixtures/`, `tests/` | Bundled sample lesson sources, test input, and software and firmware host checks |
| `tools/` | Connection, microphone and playback diagnostics |
| `examples/`, `docs/` | Placeholder configuration and public setup, architecture and hardware documentation |

The snapshot excludes the original Git directory, local configuration headers, model weights, private runtime and source data, video projects and raw footage, exports, generated caches, and internal planning and validation artifacts. The fixed landing-page WAVs and logo are included because the shipped browser loads them and its tests exercise the WAVs. Confirm their redistribution rights before publishing.

## Dependencies and security

- Fixture mode needs Python's standard library. Live mode adds the local tools and models listed in [setup](SETUP.md). PDF import has a declared pypdf version range. Other optional Python and executable dependencies lack a verified cross-platform lockfile and clean-machine compatibility matrix. The firmware targets Arduino-ESP32 2.x. Dependency and model-license review is pending for the exact versions used in a live deployment.
- The host compares the device token in constant time and checks session identifiers, capture ordering and bounded input sizes. Browser-only mode binds loopback by default. In device mode, browser routes check HTTP Host and Origin but do not verify the client source address. Restrict LAN access for demos and fix or isolate this route boundary before exposing the listener outside the demo network. Use a trusted local network for devices, as plain HTTP carries both tokens and audio and a shared token grants access to both seats. Keep the service off public networks. The software isolation flag is an operator confirmation and cannot detect the physical switch.
- Treat uploaded files, runtime output, models, and voice artifacts as separate data. Upload processing has size bounds and a subprocess for native extraction, but the subprocess is not a full sandbox for untrusted files. Use authorized sources and trusted local dependencies.
- Pattern scans of the exported text found no matches for common private-key and access-token signatures or known original machine paths and LAN addresses. Local firmware connection headers are generated with owner-only permissions and ignored. This is a targeted source scan, with no guarantee for all credential formats.
- Original Git history was unavailable. Git could not resolve the original directory as a repository inside the inspection environment. No credential-history result can be reported until the actual repository metadata is available for read-only scanning.

## Verification record

| Check | Result |
| --- | --- |
| `python3 -m unittest discover -s tests -v` | 176 discovered, 174 passed, 2 skipped on Python 3.14.4 after adding the live launcher. Both skips were optional pypdf checks. |
| `python3 -m ryze simulate` | Passed. Two scripted seats completed their expected clip sequences. |
| `python3 -m ryze simulate --fallback` | Passed. The scripted fallback emitted a review flag. |
| Both firmware configure scripts | Generated temporary test headers with the configured port and mode 0600. Deleted the headers after validation. |
| Browser HTTP smoke | Direct listener smoke was blocked by the execution sandbox. The request-handler tests cover application routes. |
| Live preflight | Storage was writable. Preflight stopped at absent model.bin and tokenizer.json in the local translation model directory. |
| ESP32 sketch and hardware | Host mixer regression passed. Full Arduino compilation, flashing, microphone overlap, and electrical and acoustic isolation have no verification in this submission run. |

## Remaining submission blockers

1. Audit all accessible original Git refs and history for credentials. If any valid credential was exposed, rotate it before sharing a repository.
2. Confirm code licensing and permission to redistribute the logo, bundled lesson text, and five audio samples. Confirm model, voice, and dependency terms for any assets distributed separately. This package has no license declaration selected on the project's behalf.
3. Complete a clean live-machine setup and repeat the full preflight, a representative source-to-approved-lesson run, and the optional PDF import checks. The fixture path can be reviewed independently.
4. Build and flash on the intended ESP32, confirm the as-built BOM, verify microphone ordering and overlap, and measure physical speaker isolation and headphone channel separation before claiming live two-seat hardware validation.
5. Replace the video, photo, and CAD placeholders with approved public materials. Confirm final hackathon submission requirements before publication.

No inferred benchmark, price, or physical test result is used as evidence.

The live launcher pins the main Python dependencies, release binaries, and model versions. Its local command line checks and simulated launcher tests ran on Linux. This environment lacked Python 3.12 and a preinstalled live model stack, so setup, real inference, and native Windows, WSL, and macOS execution remain unverified. See the [live installation instructions](SETUP.md#live-runtime).
