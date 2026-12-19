<div align="center">

<img src="static/luma-logo.png" alt="Luma Logo" width="180">

# Luma: Bringing Education to Communities Left Behind

**An offline-first, screenless, multilingual AI learning terminal designed to restore interactive education in conflict-affected and under-resourced communities.**

Built for the **Ryze Hackathon | Accessibility in Education**

[Watch the Demo](https://www.youtube.com/watch?v=i51VRslA2OY) · [Try Luma](#try-luma) · [Hardware](#hardware-prototype) · [Documentation](#documentation) · [Validation](#preliminary-validation)

</div>

---

## Inspiration

For millions of children affected by conflict, displacement, and limited infrastructure, access to education is not guaranteed. Beyond losing educational resources, these children lose one of the most important aspects of a classroom: interaction.

Many existing educational technologies depend on reliable internet connectivity, individual computing devices, or curated educational content.

Luma was built to overcome these barriers and restore access to personalized, interactive education.

## What is Luma?

Luma transforms educator-provided materials into interactive learning experiences using locally hosted artificial intelligence.

By separating the learner interface from computational infrastructure, Luma enables two students to independently access personalized education through a low-cost, screenless hardware terminal.

### Key Features

- **Offline-first:** Core AI services operate locally after initial installation.
- **Screenless:** Learners interact through physical controls, microphones, and headphones.
- **Multilingual:** Functionality demonstrated in English, Spanish, Tamil, Arabic, and Ukrainian.
- **Personalized:** Placement assessments and independent learner progression.
- **Interactive:** Conversational tutoring, comprehension questions, and corrective feedback.
- **Educator-controlled:** Document import, lesson generation, review, and approval.
- **Resource-efficient:** Shared computational infrastructure with a target hardware cost of approximately $45 per two-learner terminal, excluding the host computer.

---

## Demonstration

<div align="center">

[![Watch the Luma Demonstration](https://img.youtube.com/vi/i51VRslA2OY/maxresdefault.jpg)](https://www.youtube.com/watch?v=i51VRslA2OY)

*Click the thumbnail to watch the full demonstration.*

</div>

---

## Hardware Prototype

<div align="center">

<img src="docs/images/prototype-1.jpg" alt="Luma physical prototype" width="48%">
<img src="docs/images/prototype-2.jpg" alt="Luma hardware components and controls" width="48%">

<p><i>The assembled two-learner Luma prototype.</i></p>

</div>

Luma's physical terminal provides an accessible interface between learners and a shared local AI host. Each learner interacts with the system through dedicated physical controls, microphone input, and headphone output.

### Hardware Components

| Component | Function |
|---|---|
| ESP32-WROOM | Embedded device control and local network communication |
| INMP441 | Digital microphone input |
| PCM5102A | Digital-to-analog audio conversion |
| TPA6132 | Headphone amplification |
| NS4168 | Speaker amplification |
| Tactile push buttons | Lesson navigation and learner interaction |
| Wired headphones | Individual learner audio delivery |
| Status LEDs | Visual device status feedback |

[Explore the Hardware Documentation and Bill of Materials](docs/HARDWARE.md)

### Wiring and Pinout Map

<div align="center">

<a href="docs/hardware/Luma_Wiring_Diagram.png">
  <img src="docs/hardware/Luma_Wiring_Diagram.png" alt="Luma hardware wiring and pinout diagram" width="95%">
</a>

<p><i>Hardware wiring and component pinout map. Click the diagram to view it at full resolution.</i></p>

</div>

[View Full-Resolution Wiring Diagram](docs/hardware/Luma_Wiring_Diagram.png) · [ESP32 Firmware Documentation](firmware/LumaESP32/README.md)

### Enclosure Design

<div align="center">

<a href="docs/cad/luma-enclosure.stl">
  <img src="docs/images/cad-render.png" alt="Luma enclosure design" width="650">
</a>

<p><i>Custom enclosure design featuring dedicated learner control stations, removable microphone mounts, and headphone cable holders.</i></p>

</div>

[View Interactive 3D Model](docs/cad/luma-enclosure.stl) · [Download STL](docs/cad/luma-enclosure.stl?raw=true)

---

## How It Works

1. An educator imports educational materials.
2. Local document extraction and OCR process the source content.
3. A local language model generates structured lessons and comprehension questions.
4. The educator reviews and approves the generated material.
5. Two learners independently progress through lessons using the physical terminal.
6. Learners ask questions and receive spoken, contextual explanations through local AI inference.

### Technology Stack

| Technology | Purpose |
|---|---|
| Qwen | Lesson generation, comprehension questions, and contextual tutoring |
| Whisper | Multilingual speech recognition |
| NLLB-200 | Machine translation |
| Piper | Local text-to-speech synthesis |
| Python | Backend, AI orchestration, and learner state management |
| HTML, CSS, JavaScript | Educator Studio and browser-based learner interface |
| ESP32 / Arduino C++ | Embedded hardware interface |
| Authenticated HTTP | Local communication between the terminal and host |

Luma maintains independent learner sessions, including language preferences, placement results, active lessons, and educational progression.

Its translation architecture can be configured for approximately 200 languages through NLLB-200. Complete spoken interaction in additional languages depends on compatible speech recognition and speech synthesis support.

For a detailed explanation, see the [System Architecture](docs/ARCHITECTURE.md) and [Hardware Documentation](docs/HARDWARE.md).

---

## Try Luma

### Option 1: Browser Demonstration

Explore the educational workflow without downloading AI models or connecting physical hardware.

Clone the repository:

```bash
git clone https://github.com/rhishidhina-blip/Luma_RyzeHackathon.git
cd Luma_RyzeHackathon
```

From the repository root, using Python 3.14:

```bash
python3 -m ryze serve --fixture --root runtime/fixture
```

Open the displayed local address and use the Educator Studio to preview and approve a lesson before starting a learner session.

Fixture mode uses scripted responses and silent lesson audio. It demonstrates the software workflow rather than live AI inference.

### Option 2: Local AI Deployment

On Linux or Windows WSL, install Python 3.12 and the necessary system prerequisites, then run:

```bash
python3.12 luma.py setup
python3.12 luma.py start
```

The initial setup requires internet access to download model assets. Core learning functions are designed to operate locally afterward.

See the [Installation Guide](docs/SETUP.md) for detailed instructions.

### Option 3: Multilingual Audio Showcase

Listen to prepared educational narration in five languages without installing the AI models.

[Explore the Multilingual Audio Showcase](docs/AUDIO.md)

---

## Preliminary Validation

Luma's preliminary evaluation includes automated software tests, local AI service probes, multilingual demonstrations, and physical prototype testing.

The evaluation focuses on:

- Educational document import and OCR extraction.
- Structured lesson generation and delivery.
- Interactive comprehension assessments.
- Multilingual speech-based tutoring.
- Independent learner session management.
- Physical hardware and local network communication.

These results demonstrate early-stage functionality rather than comprehensive educational effectiveness or deployment readiness.

[Read the Preliminary Validation Report](validation.md)

### Supplementary Demonstrations

The following recordings provide additional evidence of Luma's software and hardware functionality beyond the main project demonstration.

| Demonstration | Description | Video |
|---|---|---|
| Dual-Seat Independent Learning Sessions | Separate learner states and language preferences | [Watch](https://youtu.be/8PQoZf0wbhw) |
| English Interactive Comprehension Assessment | Spoken answers, assessment, and corrective feedback | [Watch](https://youtu.be/UkKlHlV9-Q4) |
| Spanish Conversational AI Tutoring | Contextual clarification and spoken explanations in Spanish | [Watch](https://youtu.be/Wsu8T6mTlpE) |
| Tamil Conversational AI Tutoring | Spoken clarification question and response excerpt in Tamil | [Watch](https://youtu.be/6LJFYWtnho0) |
| Educator Document Upload and OCR Extraction | PDF import, content extraction, and OCR warning review | [Watch](https://youtu.be/R1pCfDalCwc) |

Some supplementary demonstrations reuse footage from the main demonstration. Selected recordings have been condensed for presentation purposes and are not intended as processing or inference latency benchmarks.

The dual-seat screen recording demonstrates independent software session management rather than acoustic isolation between the two learner stations.

---

## Documentation

| Document | Description |
|---|---|
| [System Architecture](docs/ARCHITECTURE.md) | Software architecture, AI infrastructure, and device communication |
| [Hardware Design](docs/HARDWARE.md) | Components, hardware implementation, and bill of materials |
| [Hardware Wiring and Pinout Map](docs/hardware/Luma_Wiring_Diagram.png) | Electrical connections and component pinout mapping |
| [3D Enclosure Model](docs/cad/luma-enclosure.stl) | Interactive and downloadable enclosure design |
| [Installation Guide](docs/SETUP.md) | Local deployment, dependencies, and model configuration |
| [ESP32 Firmware](firmware/LumaESP32/README.md) | Microcontroller configuration and hardware integration |
| [Multilingual Audio Showcase](docs/AUDIO.md) | Prepared audio samples, transcripts, and voice credits |
| [Preliminary Validation](validation.md) | Functional testing, evidence, and limitations |
| [Frequently Asked Questions](docs/FAQ.md) | Common questions about Luma |
| [Engineering Decisions](DECISIONS.md) | Development and implementation decisions |
| [Development Progress](PROGRESS.md) | Project development history |

---

## What's Next?

Luma's next stage of development focuses on transitioning from a functional prototype toward practical educational deployment.

- Expand and validate multilingual support.
- Optimize local inference latency.
- Develop a compact, integrated PCB.
- Improve enclosure durability and hardware reliability.
- Scale the architecture to support additional learner terminals.
- Evaluate educational effectiveness through real-world studies.
- Collaborate with educators and humanitarian organizations.

The long-term goal is to make interactive, personalized education accessible to communities where conventional educational infrastructure is unavailable or disrupted.

---

<div align="center">

**Luma**

*Because learning should never have to stop.*

</div>
