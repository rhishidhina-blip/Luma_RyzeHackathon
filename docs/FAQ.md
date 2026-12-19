# Frequently asked questions

## Can I try it without the terminal or model downloads?

Yes. Start the browser fixture to explore source preview, approval and learner sessions with scripted responses and silent lesson audio. The prepared narration clips are available separately. [Browser demo](../README.md#try-the-browser-demo) · [Audio showcase](AUDIO.md)

## What runs on the laptop and what runs on the ESP32?

The laptop extracts source text, runs local models, stores lessons and learner progress, and coordinates the two seats. The ESP32 captures speech, sends button actions and plays the audio returned by the laptop. [Architecture](ARCHITECTURE.md)

## Does live mode need internet?

The packaged setup downloads tools and models. The locally configured model pipeline can run without internet afterward. The optional ESP32 needs local Wi-Fi access to the laptop. The team has saved offline inference results for selected workflows. [Setup](SETUP.md) · [Validation](../validation.md)

## Which languages can judges try?

The live installer provisions English and Spanish voices. The showcase has five prepared languages. Translation-model coverage is broader than the app’s verified speech coverage. See the audio page for the exact scope and review status. [Languages and evidence](AUDIO.md)

## What does the terminal cost?

No verified as-built price is recorded. The hardware list identifies terminal parts and distinguishes them from the laptop, local network and other deployment expenses. [Hardware BOM](HARDWARE.md)

## Can I connect the device on a shared network?

Use a trusted local network for device mode. The device bridge uses a shared token over HTTP, and the physical speaker switch affects audio isolation. Browser-only mode binds to loopback. Read the device setup and audit before enabling the bridge. [ESP32 setup](../firmware/LumaESP32/README.md) · [Submission audit](SUBMISSION.md)
