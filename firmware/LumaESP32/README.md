# ESP32 terminal setup

Use an original ESP32 development board with ESP32-WROOM-32 and Arduino-ESP32 2.x. The sketch uses the legacy I²S API. See [Espressif's 2.x migration notes](https://docs.espressif.com/projects/arduino-esp32/en/latest/migration_guides/2.x_to_3.0.html) and the [BOM and pin map](../../docs/HARDWARE.md).

1. Configure [device.env.example](../../examples/device.env.example) locally as `.env.device`. Set the laptop's LAN address and generate a shared token once. Use the same token when restarting the server or rebuilding firmware.
2. From the repository root, generate the private header and start Luma.

   ```bash
   source ./.env
   source ./.env.device
   python3 firmware/LumaESP32/configure.py
   python3 -m ryze serve --root runtime/live
   ```

3. Open `LumaESP32.ino` in Arduino IDE with its generated `connection.h` in the same sketch directory. Select the installed board and serial port, then build and upload. The example address in the sketch is reserved for documentation.
4. On the laptop, open [Educator studio](http://127.0.0.1:8765/facilitator). Confirm the physical output configuration, approve a lesson and start a seat. Keep the server on a trusted local network and use the physical speaker isolation switch for headphone mode.

The optional network-only diagnostic reuses the generated header settings with the same environment token. Run `python3 firmware/LumaStatusDiagnostic/configure.py`, then open the diagnostic sketch with its own generated header. The diagnostic polls the status endpoint and does not initialize I²S.

Talk records an assessment answer, or interrupts lesson narration for a tutor question. Hold Replay + Next together to record a question explicitly. Standalone Replay repeats a prompt and Next completes or advances the current action as allowed by the host state. The optional mode button indicates intent. The host selects the effective routing. The host's isolation confirmation is an operator input and cannot sense the physical switch.

| Device request | Purpose |
| --- | --- |
| `GET /device/status/{A\|B}` | Poll seat session, playback token and audio mode |
| `POST /device/control` | Dispatch a deduplicated Replay or Next |
| `POST /device/speech/{A\|B}` | Send bounded ordered PCM chunks for a seat |
| `GET /device/play/{A\|B}` | Retrieve the next eligible WAV |
| `POST /device/complete/{A\|B}` | Acknowledge the matching session and playback token |

The bridge expects `X-Luma-Token` for device requests. Headers and response details are in [the firmware](LumaESP32.ino) and [host handler](../../ryze/app.py). Firmware compilation and preliminary physical testing have been completed on the prototype.
