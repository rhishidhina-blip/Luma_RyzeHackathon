# Architecture

```mermaid
flowchart LR
    Source["Local lesson source"] --> Intake["Source extraction and review"]
    Educator["Educator studio · browser"] --> Intake
    Intake --> Preview["Evidence-grounded generation and validation"]
    Preview --> Approval["Educator approval"]
    Approval --> Store[("Local lesson packs and progress")]
    Store --> A["Learner seat A"]
    Store --> B["Learner seat B"]
    Preview <--> Models["Local LLM, translation and TTS"]
    A <--> Speech["Local recognition, tutoring and synthesis"]
    B <--> Speech
    A <--> Bridge["Token-authenticated device HTTP bridge"]
    B <--> Bridge
    Bridge <-->|"PCM uploads, WAV playback and controls"| ESP["ESP32 terminal"]
    Mic["Two I²S microphones"] --> ESP
    ESP --> DAC["I²S DAC and headphone amplifiers"]
    ESP --> Speaker["Group amplifier and physical speaker isolation"]
```

- The Python HTTP application serves the static browser UI, handles uploads and approval, owns the seat sessions, and translates device requests into learner actions. See [app.py](../ryze/app.py).
- Ingestion and the source library extract and index local evidence. Generation produces structured lesson data and validates it before the educator can publish a preview to a local lesson pack. See [ingestion.py](../ryze/ingestion.py), [generation.py](../ryze/generation.py), and [source_library.py](../ryze/source_library.py).
- The runtime adapts local inference, synthesis and translation. The learner and tutor modules own progression, assessment and follow-up behavior. See [local_services.py](../ryze/local_services.py), [learner.py](../ryze/learner.py), and [tutor.py](../ryze/tutor.py).
- The device polls status, sends controls and ordered mono PCM chunks, fetches seat-specific WAV clips, and acknowledges completion. The host checks session and playback identifiers. The terminal transmits separate channels in headphone mode and duplicates A into both channels in host-selected speaker mode. See [firmware](../firmware/LumaESP32/LumaESP32.ino).
- Fixture mode substitutes scripted services. Local runtime directories can contain uploaded source, generated lesson material, derived audio and learner state. Keep these directories private.

The browser-only runtime binds loopback by default. Enabling the ESP32 bridge adds a LAN listener with a shared device token and plain HTTP. The token authorizes requests but does not encrypt the network traffic. See [submission audit](SUBMISSION.md).
