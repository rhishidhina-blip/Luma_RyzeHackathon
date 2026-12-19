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
- A redacted pattern scan examined 88 unique reachable blobs over three commits and two local refs, the current Git index and the corresponding tracked worktree files. No common private-key or token signatures, known private environment paths, or excluded artifact names matched. This scan does not cover external refs, deleted or unreachable objects, all credential formats, or binary metadata.
- This checkout has its own Git history. The original development workspace did not expose usable Git metadata, so its earlier history remains outside this audit. Keep the histories distinct.
- See the [license and credits inventory](LICENSES.md) for direct dependencies, model terms, and media rights still requiring confirmation.

## Verification record

| Check | Result |
| --- | --- |
| `python3 -B -m unittest discover -s tests -q` | 177 discovered, 175 passed, 2 optional pypdf checks skipped on Python 3.14.4. Recorded run completed in 13.741 seconds. |
| `python3 -m ryze simulate` | Passed. Two scripted seats completed their expected clip sequences. |
| `python3 -m ryze simulate --fallback` | Passed. The scripted fallback emitted a review flag. |
| Both firmware configure scripts | Generated temporary test headers with the configured port and mode 0600. Deleted the headers after validation. |
| Browser HTTP smoke | Direct listener smoke was blocked by the execution sandbox. The request-handler tests cover application routes. |
| Live preflight | Passed using the existing configured Linux model stack and an isolated temporary data directory. One LLM probe, a translation probe stage and five synthetic speech round trips passed. This did not exercise a fresh launcher install. |
| ESP32 sketch and hardware | Host mixer regression passed. Full Arduino compilation, flashing, microphone overlap, and electrical and acoustic isolation have no verification in this submission run. |

## Prioritized owner checklist

1. **Publication and rights.** Confirm which repository and branch to submit, whether the event requires an explicit project license, and who can approve the public push. Confirm permission and credit wording for the project logo, fixture lesson text, and five synthesized clips. Supply cleared replacements for any assets whose rights cannot be confirmed. Confirm that the intended translation use fits the upstream NLLB terms.
2. **Final media.** Supply the approved demo link, prototype photos, and CAD exports or renders with creator credits. Confirm which items the event requires. The README includes the final demonstration video, supplementary demonstrations, prototype photographs, wiring diagram, and CAD exports.
3. **Hardware evidence.** Confirm exact installed part variants, quantities and any terminal receipts or vendor quotes. If the submission claims live terminal validation, attach a dated record of firmware build and flash, physical speaker isolation, headphone separation, microphone order and overlapping capture. The BOM omits prices until matched evidence is available.
4. **Installation evidence.** A working configured Linux stack passed the live probes. For a claim of turnkey installation, record a fresh Linux or WSL run of setup and preview generation. Native Windows and macOS are documented launcher targets and remain unverified on clean machines.
5. **Original history.** Provide a read-only checkout of the development history if it will be submitted or needs auditing. The local submission refs have already been scanned. Rotate any credential confirmed to have been exposed.

The source and documentation can be reviewed as a prototype snapshot. Public submission still depends on publishing approval, asset rights and the event's requirements. See [validation evidence](../validation.md) for scope and limitations.
