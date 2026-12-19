# Prototype hardware BOM

Quantities describe the design represented by the firmware and bench notes. PCB or breakout markings, installed quantities, and wiring need as-built confirmation. This is a design BOM for one two-seat terminal. Electrical acceptance is pending.

| Design quantity | Component | Function and evidence |
| --- | --- | --- |
| 1 | Original ESP32 board with ESP32-WROOM-32 module | Wi-Fi and I²S controller. Check the development board revision and pin exposure. [Espressif module datasheet](https://www.espressif.com/sites/default/files/documentation/esp32-wroom-32_datasheet_en.pdf) |
| 2 | INMP441 I²S microphone breakouts | Separate input slots on shared SCK, WS and SD. TDK lists the part as obsolete. [TDK part information](https://product.tdk.com/en/search/sw_piezo/mic/mems-mic/info?part_no=INMP441) · [InvenSense datasheet](https://invensense.tdk.com/wp-content/uploads/2015/02/INMP441.pdf) |
| 1 | PCM5102A stereo I²S DAC breakout | Line-level outputs for the two headphone amplifier paths. [Texas Instruments product and datasheet](https://www.ti.com/product/PCM5102A) |
| 1 | NS4168 I²S amplifier breakout | Mono group-speaker path on the shared TX bus. Exact breakout and slot compatibility require confirmation. [Nsiway part listing and datasheet](https://www.lcsc.com/product-detail/audio-amplifiers_shenzhen-nsiway-tech-ns4168_C910588.html) |
| 2 paths | Headphone amplifier, jack and headphones | Separate analog seat output paths. Amplifier and headphone models and ratings are unverified. |
| 1 each | Group speaker and physical isolation switch | Group audio hardware. Speaker load, switch wiring and installed models are unverified. |
| 6 plus 1 optional | Momentary switches | Talk, Replay and Next per seat, plus optional output intent. See [firmware](../firmware/LumaESP32/LumaESP32.ino). |
| 2 | LEDs with suitable current limiting | Seat indicators. Installed resistors and LEDs are unverified. |
| 1 planned | 100 kΩ SD pull-down | Shared microphone data line. See the [INMP441 datasheet, figure 7](https://invensense.tdk.com/wp-content/uploads/2015/02/INMP441.pdf#page=11). |
| As needed | Power, interconnects, mounting and enclosure | Verify as built before documenting exact parts. CAD placeholder is in the README. |

## Cost scope

| Cost category | Included items | Price evidence |
| --- | --- | --- |
| One two-seat terminal | Board, microphones, DAC, amplifiers, controls, audio outputs, power, wiring and enclosure | Pending exact board and breakout identifiers, quantities and receipts or supplier quotes. A chip quote does not price its breakout. |
| Total deployment | Terminal hardware plus a shared host computer, the local network, power, installation and replacements | Pending deployment size, host specification and measured capacity. One two-seat terminal does not establish how many terminals a host can serve. |

For an itemized total, record the supplier, exact part, quote date and currency, quantity, unit price, and whether shipping and tax are included. A reused laptop can reduce cash expenditure while remaining part of the deployment.

## Firmware GPIO map

| Function | GPIO |
| --- | --- |
| I²S RX BCLK / WS / data | 26 / 25 / 34 |
| I²S TX BCLK / WS / data | 14 / 13 / 22 |
| A Talk / Replay / Next | 32 / 27 / 23 |
| B Talk / Replay / Next | 33 / 21 / 19 |
| A / B indicator | 18 / 17 |
| Optional output intent | 16 |

Buttons are active low. The default RX format is 16 kHz stereo with 32-bit slots, and TX uses 16 kHz stereo with 16-bit slots. The code maps seat A to RX slot 1 and B to slot 0. Confirm slot assignment on the actual board. The sketch has build options for alternative pins and TX slot width. Verify breakout straps, signal levels, common grounds, amplifier loads, and headphone levels against the exact installed parts before use.

The speaker amplifier shares the TX digital bus with the DAC. The host chooses whether seat A is duplicated to both channels. The optional mode button cannot confirm the analog switch position. The PCM5102A supplies a line-level signal to the headphone amplifier stages. [Firmware mixer](../firmware/LumaESP32/LumaESP32.ino) · [Host audio-mode controls](../ryze/app.py) · [Texas Instruments PCM5102A](https://www.ti.com/product/PCM5102A)

## Bench acceptance pending

Physically isolate the speaker, begin with low output levels, and verify each headphone path with the other path silent. Repeat with both seats playing different audio and while replaying one seat. Exercise simultaneous microphone capture with different phrases and both release orders, then check that the matching host seats receive independent clips. Switch to group output only after ending sessions and disconnecting headphones. Confirm that the server and physical output configuration agree before starting a new session.
