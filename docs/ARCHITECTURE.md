# Architecture

```mermaid
flowchart LR
    Source["Local lesson source"]
    Browser["Educator and learner browser pages"]
    subgraph Host["Laptop · Python HTTP application"]
        Intake["Source extraction"]
        Preview["Generate and validate preview"]
        Approval["Educator approval"]
        Store[("Local lesson packs, audio and progress")]
        A["Seat A state"]
        B["Seat B state"]
        Bridge["Token-authenticated device HTTP bridge"]
        Models["Local LLM, translation, Whisper and Piper"]
        Intake --> Preview --> Approval --> Store
        Store <--> A
        Store <--> B
        Preview <--> Models
        A <--> Models
        B <--> Models
        A <--> Bridge
        B <--> Bridge
    end
    Source --> Intake
    Browser <--> Intake
    Browser --> Approval
    Browser <--> A
    Browser <--> B
    Bridge <-->|"Local Wi-Fi · PCM, WAV and controls"| ESP["ESP32 terminal"]
    Mic["Two I²S microphone slots"] --> ESP
    ESP --> DAC["Stereo DAC and headphone amplifiers"]
    ESP --> Speaker["Group amplifier and physical speaker isolation"]
```

- The Python HTTP application serves the static browser UI, handles uploads and approval, owns the seat sessions, and translates device requests into learner actions. See [app.py](../ryze/app.py).
- Ingestion and the source library extract and index local evidence. Generation produces structured lesson data and validates it before the educator can publish a preview to a local lesson pack. See [ingestion.py](../ryze/ingestion.py), [generation.py](../ryze/generation.py), and [source_library.py](../ryze/source_library.py).
- The runtime adapts local inference, synthesis and translation. The learner and tutor modules own progression, assessment and follow-up behavior. See [local_services.py](../ryze/local_services.py), [learner.py](../ryze/learner.py), and [tutor.py](../ryze/tutor.py).
- The device polls status, sends controls and ordered mono PCM chunks, fetches seat-specific WAV clips, and acknowledges completion. The host checks session and playback identifiers. The terminal transmits separate channels in headphone mode and duplicates A into both channels in host-selected speaker mode. See [firmware](../firmware/LumaESP32/LumaESP32.ino).
- Fixture mode substitutes scripted services. Local runtime directories can contain uploaded source, generated lesson material, derived audio and learner state. Keep these directories private.

The browser-only runtime binds loopback by default. With device mode enabled, the same HTTP server defaults to listening on all interfaces and serves both browser and ESP32 routes. The device sends its token and audio over plain HTTP. See the [submission audit](SUBMISSION.md).

## What has been shown

Recorded local inference produced lesson previews and tutor audio. Scripted interactions and host tests exercised seat independence and progress recovery. Physical audio isolation, repeatable hardware reliability, and serving multiple terminals from one host need separate validation. [Validation record](../validation.md)
