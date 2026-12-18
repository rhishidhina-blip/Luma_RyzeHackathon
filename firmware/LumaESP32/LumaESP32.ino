/*
 * Luma two-seat ESP32 audio terminal.
 *
 * Transport: Wi-Fi HTTP device bridge (see README.md in this sketch folder).
 * Install Arduino-ESP32 2.x for the legacy I2S driver API used here.
 * This sketch is a bring-up implementation; GPIO 16/17 and module analog
 * behavior remain hardware dependent. No speaker/private-mode guarantee exists.
 */
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClient.h>
#include "driver/i2s.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include <atomic>
#include <algorithm>

// Prefer the generated private header. Keep original settings as a compatibility
// path for existing Arduino folders; configure.py never prints credentials.
#if __has_include("connection.h")
#include "connection.h"
#else
// Configure these for the laptop Wi-Fi and the laptop's LAN address.
static const char *WIFI_SSID = "LUMA_WIFI_SSID";
static const char *WIFI_PASSWORD = "LUMA_WIFI_PASSWORD";
static const char *HOST_ADDRESS = "192.0.2.10";
static const uint16_t HOST_PORT = 8765;
static const char *DEVICE_TOKEN = "replace-with-a-random-shared-token";

#endif


// Proposed pin alternatives are compile-time settings, not assumed wiring.
#ifndef LUMA_SEAT2_LED_PIN
#define LUMA_SEAT2_LED_PIN 17
#endif
#ifndef LUMA_MODE_BUTTON_PIN
#define LUMA_MODE_BUTTON_PIN 16
#endif
#ifndef LUMA_MODE_BUTTON_EXTERNAL_PULLUP
#define LUMA_MODE_BUTTON_EXTERNAL_PULLUP 0
#endif
#ifndef LUMA_TX_SLOT_BITS
#define LUMA_TX_SLOT_BITS 16
#endif
static_assert(LUMA_TX_SLOT_BITS == 16 || LUMA_TX_SLOT_BITS == 32, "Use 16- or 32-bit I2S TX slots");

static constexpr int RX_BCLK = 26, RX_WS = 25, RX_DATA = 34;
static constexpr int TX_BCLK = 14, TX_WS = 13, TX_DATA = 22;
static constexpr int LED_A = 18, LED_B = LUMA_SEAT2_LED_PIN;
static constexpr int BUTTONS[2][3] = {{32, 27, 23}, {33, 21, 19}};
static constexpr int MODE_BUTTON = LUMA_MODE_BUTTON_PIN;
static constexpr uint32_t RATE = 16000;
static constexpr size_t CHUNK_FRAMES = 320;
static constexpr uint32_t DEBOUNCE_MS = 35;
static constexpr size_t CAPTURE_LIMIT_FRAMES = RATE * 12;
static constexpr size_t PCM_CHUNK_BYTES = (RATE / 10) * sizeof(int16_t);
static constexpr size_t CHUNK_QUEUE_DEPTH = 8;
static constexpr size_t ID_BYTES = 33; // 32 lowercase hexadecimal characters plus NUL
static constexpr uint16_t HTTP_TIMEOUT_MS = 750;
static constexpr uint32_t POLL_MS = 500;
static constexpr uint32_t PLAYBACK_STATUS_MS = 1500;
static constexpr uint32_t STATUS_OUTAGE_MS = 5000;
static constexpr size_t TX_DMA_BUFFERS = 4;
static constexpr uint32_t TX_DRAIN_MS = (TX_DMA_BUFFERS + 1) * CHUNK_FRAMES * 1000 / RATE;
static constexpr uint32_t MAX_PLAYBACK_BYTES = RATE * 2 * 60;

// Keep initial DAC output about 30 dB below full scale for bench bring-up.
static constexpr int PLAYBACK_ATTENUATION = 32;

// Buttons: talk=PTT, replay=repeat, next=advance.
struct Button { bool stable, raw; uint32_t changedAt; };
Button buttons[2][3];
struct SpeechChunk {
  char session[ID_BYTES];
  char capture[ID_BYTES];
  uint16_t sequence;
  uint16_t bytes;
  bool final;
  bool question;
  uint8_t pcm[PCM_CHUNK_BYTES];
};
struct Capture {
  SpeechChunk chunk;
  size_t frames;
  bool active;
};
struct Control {
  int seat;
  bool replay;
  char session[ID_BYTES];
  char event[ID_BYTES];
};

struct PlaybackChunk {
  uint32_t generation;
  size_t frames;
  bool final;
  uint8_t pcm[CHUNK_FRAMES * sizeof(int16_t)];
};
struct HostStatus {
  bool valid = false;
  bool denied = false;
  String session;
  String playbackToken;
};

static Capture captures[2];
static bool questionChord[2] = {};
static QueueHandle_t speechQueues[2];
static QueueHandle_t controlQueues[2];
static QueueHandle_t playbackQueues[2];
static char sessions[2][ID_BYTES];
static portMUX_TYPE sessionLock = portMUX_INITIALIZER_UNLOCKED;
static std::atomic<uint32_t> errorAt[2];
static std::atomic<bool> playing[2];
static std::atomic<bool> sending[2];
static std::atomic<uint32_t> playbackGeneration[2];
static std::atomic<uint32_t> finalWritten[2];
static std::atomic<bool> groupIntent{false};
static std::atomic<bool> speakerMode{false};

static String baseUrl() { return String("http://") + HOST_ADDRESS + ":" + HOST_PORT; }
static bool connected() { return WiFi.status() == WL_CONNECTED; }

static void configureI2S() {
  i2s_config_t rx = {};
  rx.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  rx.sample_rate = RATE;
  rx.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  rx.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  rx.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  rx.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  rx.dma_buf_count = 8;
  rx.dma_buf_len = CHUNK_FRAMES;
  rx.use_apll = false;
  rx.tx_desc_auto_clear = false;
  rx.fixed_mclk = 0;
  i2s_pin_config_t rxPins = {};
  rxPins.mck_io_num = I2S_PIN_NO_CHANGE;
  rxPins.bck_io_num = RX_BCLK;
  rxPins.ws_io_num = RX_WS;
  rxPins.data_out_num = I2S_PIN_NO_CHANGE;
  rxPins.data_in_num = RX_DATA;
  if (i2s_driver_install(I2S_NUM_0, &rx, 0, nullptr) != ESP_OK ||
      i2s_set_pin(I2S_NUM_0, &rxPins) != ESP_OK) {
    Serial.println("I2S0 RX initialization failed");
    while (true) delay(1000);
  }

  i2s_config_t tx = {};
  tx.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
  tx.sample_rate = RATE;
  tx.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
  tx.bits_per_chan = LUMA_TX_SLOT_BITS == 32 ? I2S_BITS_PER_CHAN_32BIT : I2S_BITS_PER_CHAN_16BIT;
  tx.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  tx.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  tx.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  tx.dma_buf_count = TX_DMA_BUFFERS;
  tx.dma_buf_len = CHUNK_FRAMES;
  tx.use_apll = false;
  tx.tx_desc_auto_clear = true;
  tx.fixed_mclk = 0;
  i2s_pin_config_t txPins = {};
  txPins.mck_io_num = I2S_PIN_NO_CHANGE;
  txPins.bck_io_num = TX_BCLK;
  txPins.ws_io_num = TX_WS;
  txPins.data_out_num = TX_DATA;
  txPins.data_in_num = I2S_PIN_NO_CHANGE;
  if (i2s_driver_install(I2S_NUM_1, &tx, 0, nullptr) != ESP_OK ||
      i2s_set_pin(I2S_NUM_1, &txPins) != ESP_OK) {
    Serial.println("I2S1 TX initialization failed");
    while (true) delay(1000);
  }
  i2s_zero_dma_buffer(I2S_NUM_1);
}

// INMP441 data is 24-bit signed audio in 32-bit slots. The common Philips
// alignment is right-shifted 8 bits; verify with recorded samples on the bench.
static int16_t microphonePcm16(int32_t slot) {
  int32_t sample24 = slot >> 8;
  return (int16_t)std::max<int32_t>(-32768, std::min<int32_t>(32767, sample24 >> 8));
}

static void writeLe16(uint8_t *p, uint16_t v) { p[0] = v; p[1] = v >> 8; }

static void makeId(char *id) {
  snprintf(id, ID_BYTES, "%08lx%08lx%08lx%08lx",
    (unsigned long)esp_random(), (unsigned long)esp_random(),
    (unsigned long)esp_random(), (unsigned long)esp_random());
}

static void reportError(int seat) {
  errorAt[seat].store(millis());
  Serial.printf("Seat %c device operation failed\n", seat ? 'B' : 'A');
}

static void copySession(int seat, char *destination) {
  portENTER_CRITICAL(&sessionLock);
  memcpy(destination, sessions[seat], ID_BYTES);
  portEXIT_CRITICAL(&sessionLock);
}

static void rememberSession(int seat, const String &session) {
  portENTER_CRITICAL(&sessionLock);
  memset(sessions[seat], 0, ID_BYTES);
  if (session.length() == ID_BYTES - 1) memcpy(sessions[seat], session.c_str(), ID_BYTES);
  portEXIT_CRITICAL(&sessionLock);
}

static bool beginRequest(HTTPClient &http, WiFiClient &client, const String &path) {
  if (!connected() || !http.begin(client, baseUrl() + path)) return false;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("X-Luma-Token", DEVICE_TOKEN);
  return true;
}

static bool postControl(const Control &control) {
  WiFiClient client;
  HTTPClient http;
  if (!beginRequest(http, client, "/device/control")) return false;
  http.addHeader("Content-Type", "application/json");
  String body = String("{\"seat\":\"") + (control.seat ? "B" : "A") +
    "\",\"session_id\":\"" + control.session + "\",\"event_id\":\"" + control.event +
    "\",\"action\":\"" + (control.replay ? "replay" : "next") + "\"}";
  int code = http.POST(body);
  http.end();
  return code >= 200 && code < 300;
}

static bool sendSpeechChunk(int seat, SpeechChunk &chunk) {
  WiFiClient client;
  HTTPClient http;
  if (!beginRequest(http, client, String("/device/speech/") + (seat ? "B" : "A"))) return false;
  http.addHeader("Content-Type", "application/octet-stream");
  http.addHeader("X-Luma-Session", chunk.session);
  http.addHeader("X-Luma-Capture", chunk.capture);
  http.addHeader("X-Luma-Sequence", String(chunk.sequence));
  http.addHeader("X-Luma-Final", chunk.final ? "1" : "0");
  http.addHeader("X-Luma-Intent", chunk.question ? "question" : "answer");
  int result = http.sendRequest("POST", chunk.pcm, chunk.bytes);
  http.end();
  return result >= 200 && result < 300;
}

// Each seat sends its queue in order. A failed chunk invalidates that capture.
static void uploadSpeech(void *arg) {
  const int seat = (int)(intptr_t)arg;
  SpeechChunk chunk;
  char failed[ID_BYTES] = {};
  for (;;) {
    if (xQueueReceive(speechQueues[seat], &chunk, portMAX_DELAY) != pdTRUE) continue;
    if (strcmp(failed, chunk.capture) != 0) {
      sending[seat].store(true);
      if (!sendSpeechChunk(seat, chunk)) {
        memcpy(failed, chunk.capture, ID_BYTES);
        reportError(seat);
      }
      sending[seat].store(false);
    }
  }
}

static bool enqueueChunk(int seat, bool final) {
  Capture &capture = captures[seat];
  capture.chunk.final = final;
  if (xQueueSend(speechQueues[seat], &capture.chunk, 0) != pdTRUE) {
    capture.active = false;
    reportError(seat);
    return false;
  }
  ++capture.chunk.sequence;
  capture.chunk.bytes = 0;
  return true;
}

static void startCapture(int seat) {
  Capture &capture = captures[seat];
  copySession(seat, capture.chunk.session);
  if (!capture.chunk.session[0] || !connected()) {
    reportError(seat);
    return;
  }
  makeId(capture.chunk.capture);
  capture.chunk.sequence = 0;
  capture.chunk.question = digitalRead(BUTTONS[seat][1]) == LOW;
  if (capture.chunk.question) questionChord[seat] = true;
  capture.chunk.bytes = 0;
  capture.frames = 0;
  capture.active = true;
  playbackGeneration[seat].fetch_add(1);
}

static void stopCapture(int seat) {
  Capture &capture = captures[seat];
  if (!capture.active) return;
  capture.active = false;
  if (capture.chunk.bytes) enqueueChunk(seat, true);
}

static void captureAudio() {
  // Drain the shared receiver even when idle so a new press starts on fresh audio.
  static int32_t stereoSlots[CHUNK_FRAMES * 2];
  size_t received = 0;
  if (i2s_read(I2S_NUM_0, stereoSlots, sizeof(stereoSlots), &received, pdMS_TO_TICKS(30)) != ESP_OK) {
    for (int seat = 0; seat < 2; ++seat) {
      if (!captures[seat].active) continue;
      captures[seat].active = false;
      reportError(seat);
    }
    return;
  }
  const size_t frames = received / (sizeof(int32_t) * 2);
  for (int seat = 0; seat < 2; ++seat) {
    Capture &capture = captures[seat];
    for (size_t i = 0; capture.active && i < frames; ++i) {
      auto &chunk = capture.chunk;
      if (chunk.bytes == sizeof(chunk.pcm) && !enqueueChunk(seat, false)) break;
      writeLe16(chunk.pcm + chunk.bytes, (uint16_t)microphonePcm16(stereoSlots[i * 2 + seat]));
      chunk.bytes += sizeof(int16_t);
      if (++capture.frames == CAPTURE_LIMIT_FRAMES) stopCapture(seat);
    }
  }
}

static String jsonString(const String &body, const char *field) {
  const String key = String("\"") + field + "\":\"";
  int start = body.indexOf(key);
  if (start < 0) return "";
  start += key.length();
  int end = body.indexOf('"', start);
  return end < 0 ? String() : body.substring(start, end);
}

static HostStatus fetchStatus(int seat) {
  WiFiClient client;
  HTTPClient http;
  HostStatus status;
  uint32_t requestAt = millis();
  String path = String("/device/status/") + (seat ? "B" : "A");
  if (beginRequest(http, client, path)) {
    int code = http.GET();
    Serial.printf("GET %s -> HTTP %d, RSSI=%d dBm\n", path.c_str(), code, WiFi.RSSI());
    if (code < 0)
      Serial.printf("Status seat %c failed after %lu ms: %s\n", seat ? 'B' : 'A',
        (unsigned long)(millis() - requestAt), HTTPClient::errorToString(code).c_str());
    status.denied = code == 401 || code == 403;
    if (code == 200) {
      String body = http.getString();
      status.valid = body.indexOf("\"session_id\"") >= 0 && body.indexOf("\"playback_token\"") >= 0;
      if (!status.valid) Serial.println("Status response missing session/playback fields");
      speakerMode.store(jsonString(body, "audio_mode") == "speaker");
      status.session = jsonString(body, "session_id");
      status.playbackToken = jsonString(body, "playback_token");
      if (!status.session.isEmpty() && !status.playbackToken.isEmpty())
        Serial.printf("Seat %c has audio queued\n", seat ? 'B' : 'A');
    }
    http.end();
  } else Serial.printf("GET %s connection setup failed\n", path.c_str());
  if (status.valid || status.denied) rememberSession(seat, status.session);
  return status;
}

static bool serviceControls(int seat) {
  Control control;
  bool accepted = false;
  while (xQueueReceive(controlQueues[seat], &control, 0) == pdTRUE) {
    if (postControl(control)) accepted = true;
    else reportError(seat);
  }
  return accepted;
}

static uint32_t lastPlaybackStatusAt[2] = {};

static bool clipStillActive(int seat, const HostStatus &expected, uint32_t &checkedAt) {
  if (serviceControls(seat)) {
    Serial.printf("Seat %c playback interrupted by control\n", seat ? 'B' : 'A');
    return false;
  }
  if (!lastPlaybackStatusAt[seat]) lastPlaybackStatusAt[seat] = millis();
  if (millis() - checkedAt < PLAYBACK_STATUS_MS) return true;
  HostStatus actual = fetchStatus(seat);
  checkedAt = millis();
  if (actual.denied) {
    Serial.println("Playback stopped: authorization rejected");
    return false;
  }
  if (!actual.valid) {
    bool keepPlaying = millis() - lastPlaybackStatusAt[seat] < STATUS_OUTAGE_MS;
    Serial.printf("Seat %c status unavailable: %s\n", seat ? 'B' : 'A',
      keepPlaying ? "retaining current playback" : "outage limit reached; stopping");
    return keepPlaying;
  }
  lastPlaybackStatusAt[seat] = millis();
  bool same = actual.session == expected.session && actual.playbackToken == expected.playbackToken;
  if (!same) Serial.println("Playback stopped: confirmed session or playback change");
  return same;
}

static uint32_t readLe32(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t readLe16(const uint8_t *p) { return p[0] | (p[1] << 8); }

static bool readNetwork(WiFiClient &stream, uint8_t *destination, size_t length) {
  uint32_t lastByteAt = millis();
  while (length) {
    int count = stream.read(destination, length);
    if (count > 0) {
      destination += count;
      length -= count;
      lastByteAt = millis();
    } else if (!stream.connected() || millis() - lastByteAt >= HTTP_TIMEOUT_MS) {
      Serial.println("Playback network read failed: disconnect or byte timeout");
      return false;
    } else {
      delay(1);
    }
  }
  return true;
}

static bool streamClip(int seat, HTTPClient &http, const HostStatus &status, uint32_t generation) {
  WiFiClient *stream = http.getStreamPtr();
  uint8_t wavHeader[44];
  if (!stream || !readNetwork(*stream, wavHeader, sizeof(wavHeader))) return false;
  uint32_t remaining = readLe32(wavHeader + 40);
  if (memcmp(wavHeader, "RIFF", 4) || memcmp(wavHeader + 8, "WAVEfmt ", 8) ||
      readLe32(wavHeader + 16) != 16 || readLe16(wavHeader + 20) != 1 ||
      readLe16(wavHeader + 22) != 1 || readLe32(wavHeader + 24) != RATE ||
      readLe16(wavHeader + 34) != 16 || memcmp(wavHeader + 36, "data", 4) ||
      !remaining || remaining > MAX_PLAYBACK_BYTES || remaining % 2 ||
      http.getSize() != (int)(sizeof(wavHeader) + remaining)) return false;

  PlaybackChunk chunk;
  chunk.generation = generation;
  uint32_t checkedAt = millis();
  lastPlaybackStatusAt[seat] = checkedAt;
  while (remaining) {
    if (playbackGeneration[seat].load() != generation) return false;
    size_t bytes = std::min<size_t>(remaining, sizeof(chunk.pcm));
    if (!readNetwork(*stream, chunk.pcm, bytes)) return false;
    remaining -= bytes;
    chunk.frames = bytes / sizeof(int16_t);
    chunk.final = remaining == 0;
    do {
      if (!clipStillActive(seat, status, checkedAt)) return false;
    } while (xQueueSend(playbackQueues[seat], &chunk, pdMS_TO_TICKS(20)) != pdTRUE);
  }

  // The mixer signals when the last sample reaches DMA. Leave time for the
  // queued DMA buffers to reach the DAC before acknowledging the clip.
  uint32_t waitingAt = millis();
  while (finalWritten[seat].load() != generation) {
    if (millis() - waitingAt > 1000 || !clipStillActive(seat, status, checkedAt)) return false;
    delay(10);
  }
  delay(TX_DRAIN_MS);
  return clipStillActive(seat, status, checkedAt);
}

static bool completePlayback(int seat, const HostStatus &status) {
  WiFiClient client;
  HTTPClient http;
  if (!beginRequest(http, client, String("/device/complete/") + (seat ? "B" : "A"))) return false;
  http.addHeader("Content-Type", "application/json");
  String body = String("{\"session_id\":\"") + status.session +
    "\",\"playback_token\":\"" + status.playbackToken + "\"}";
  int code = http.POST(body);
  http.end();
  return code >= 200 && code < 300;
}

static void pollPlayback(int seat, const HostStatus &status) {
  if (status.session.isEmpty() || status.playbackToken.isEmpty()) return;
  WiFiClient client;
  HTTPClient http;
  String path = String("/device/play/") + (seat ? "B" : "A") + "?session_id=" + status.session;
  if (!beginRequest(http, client, path)) return;
  // Some prompts are synthesized on request by the laptop.
  http.setTimeout(10000);
  const char *headers[] = {"X-Luma-Playback-Token", "X-Luma-Session", "X-Luma-Speaker-Isolated", "X-Luma-Audio-Mode"};
  http.collectHeaders(headers, 4);
  int playbackCode = http.GET();
  if (playbackCode == 200 && http.header(headers[0]) == status.playbackToken &&
      http.header(headers[1]) == status.session &&
      (http.header(headers[2]) == "1" || http.header(headers[3]) == "speaker")) {
    Serial.printf("Seat %c received WAV response; validating and playing\n", seat ? 'B' : 'A');
    uint32_t generation = playbackGeneration[seat].fetch_add(1) + 1;
    playing[seat].store(true);
    bool finished = streamClip(seat, http, status, generation);
    playbackGeneration[seat].fetch_add(1);
    playing[seat].store(false);
    http.end();
    if (finished) {
      bool acknowledged = completePlayback(seat, status);
      Serial.printf("Seat %c playback %s; completion HTTP %s\n", seat ? 'B' : 'A',
                    acknowledged ? "finished" : "failed", acknowledged ? "2xx" : "error");
      if (!acknowledged) reportError(seat);
    } else Serial.printf("Seat %c playback stopped or WAV invalid\n", seat ? 'B' : 'A');
  } else {
    Serial.printf("Seat %c playback request returned HTTP %d or required headers did not match\n",
                  seat ? 'B' : 'A', playbackCode);
    http.end();
  }
}

static void seatPlayback(void *arg) {
  const int seat = (int)(intptr_t)arg;
  for (;;) {
    serviceControls(seat);
    pollPlayback(seat, fetchStatus(seat));
    delay(POLL_MS);
  }
}

static void mixPlayback(void *) {
  int16_t stereo[CHUNK_FRAMES * 2];
  PlaybackChunk chunk;
  for (;;) {
    memset(stereo, 0, sizeof(stereo));
    uint32_t final[2] = {};
    for (int seat = 0; seat < 2; ++seat) {
      while (xQueueReceive(playbackQueues[seat], &chunk, 0) == pdTRUE) {
        if (chunk.generation != playbackGeneration[seat].load()) continue;
        for (size_t i = 0; i < chunk.frames; ++i) {
          int16_t sample = (int16_t)readLe16(chunk.pcm + 2 * i);
          stereo[2 * i + seat] = sample / (speakerMode.load() ? 4 : PLAYBACK_ATTENUATION);
        }
        if (chunk.final) final[seat] = chunk.generation;
        break;
      }
    }
    if (speakerMode.load()) {
      for (size_t i = 0; i < CHUNK_FRAMES; ++i) stereo[2 * i + 1] = stereo[2 * i];
    }
    size_t written = 0;
    if (i2s_write(I2S_NUM_1, stereo, sizeof(stereo), &written, pdMS_TO_TICKS(30)) == ESP_OK &&
        written == sizeof(stereo)) {
      for (int seat = 0; seat < 2; ++seat) {
        if (final[seat]) finalWritten[seat].store(final[seat]);
      }
    } else {
      delay(1);
    }
  }
}

static void updateLeds(uint32_t now) {
  for (int seat = 0; seat < 2; ++seat) {
    uint32_t failure = errorAt[seat].load();
    uint32_t elapsed = now - failure;
    bool on = false;
    if (captures[seat].active) on = captures[seat].chunk.question ? now % 300 < 150 : true;
    else if (failure && elapsed < 900) on = elapsed % 300 < 150;
    else if (sending[seat].load()) on = now % 300 < 150;
    else if (playing[seat].load()) on = now % 1000 < 500;
    digitalWrite(seat ? LED_B : LED_A, on ? HIGH : LOW);
  }
}

static void setupButtonInputs() {
  for (int seat = 0; seat < 2; ++seat) for (int b = 0; b < 3; ++b) {
    pinMode(BUTTONS[seat][b], INPUT_PULLUP);
    bool state = digitalRead(BUTTONS[seat][b]);
    buttons[seat][b] = {state, state, millis()};
  }
#if LUMA_MODE_BUTTON_EXTERNAL_PULLUP
  pinMode(MODE_BUTTON, INPUT);
#else
  pinMode(MODE_BUTTON, INPUT_PULLUP);
#endif
}

static void setupWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) delay(250);
  if (connected()) {
    Serial.printf("Luma Wi-Fi connected: ESP32 IP=%s RSSI=%d dBm; server=%s:%u\n",
      WiFi.localIP().toString().c_str(), WiFi.RSSI(), HOST_ADDRESS, HOST_PORT);
  }
  else Serial.println("Wi-Fi unavailable; retrying in loop");
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_A, OUTPUT); pinMode(LED_B, OUTPUT);
  digitalWrite(LED_A, LOW); digitalWrite(LED_B, LOW);
  setupButtonInputs();
  configureI2S();
  setupWifi();

  for (int seat = 0; seat < 2; ++seat) {
    speechQueues[seat] = xQueueCreate(CHUNK_QUEUE_DEPTH, sizeof(SpeechChunk));
    controlQueues[seat] = xQueueCreate(4, sizeof(Control));
    playbackQueues[seat] = xQueueCreate(6, sizeof(PlaybackChunk));
    if (!speechQueues[seat] || !controlQueues[seat] || !playbackQueues[seat]) {
      Serial.println("Could not allocate seat queues");
      while (true) delay(1000);
    }
  }
  for (int seat = 0; seat < 2; ++seat) {
    void *arg = (void *)(intptr_t)seat;
    if (xTaskCreate(uploadSpeech, "speech-upload", 7500, arg, 1, nullptr) != pdPASS ||
        xTaskCreate(seatPlayback, "seat-playback", 6500, arg, 1, nullptr) != pdPASS) {
      Serial.println("Could not start seat network tasks");
      while (true) delay(1000);
    }
  }
  if (xTaskCreate(mixPlayback, "i2s-playback", 4000, nullptr, 2, nullptr) != pdPASS) {
    Serial.println("Could not start I2S playback task");
    while (true) delay(1000);
  }
}

static bool updateButton(Button &button, int pin, uint32_t now) {
  bool sample = digitalRead(pin);
  if (sample != button.raw) {
    button.raw = sample;
    button.changedAt = now;
  }
  if (sample == button.stable || now - button.changedAt < DEBOUNCE_MS) return false;
  button.stable = sample;
  return true;
}

void loop() {
  const uint32_t now = millis();
  for (int seat = 0; seat < 2; ++seat) {
    for (int b = 0; b < 3; ++b) {
      Button &button = buttons[seat][b];
      if (!updateButton(button, BUTTONS[seat][b], now)) continue;
      if (b == 0) {
        if (button.stable == LOW) startCapture(seat);
        else stopCapture(seat);
      } else if (((b == 1 && button.stable == HIGH && !questionChord[seat]) ||
                  (b == 2 && button.stable == LOW)) && !captures[seat].active) {
        Control control = {};
        control.seat = seat;
        control.replay = b == 1;
        copySession(seat, control.session);
        makeId(control.event);
        if (!control.session[0] || xQueueSend(controlQueues[seat], &control, 0) != pdTRUE) {
          reportError(seat);
        }
      }
      if (b == 1 && button.stable == HIGH) questionChord[seat] = false;
    }
  }
  static Button modeButton = {true, true, 0};
  if (updateButton(modeButton, MODE_BUTTON, now) && modeButton.stable == LOW) {
    bool enabled = !groupIntent.load();
    groupIntent.store(enabled);
    Serial.printf("Group playback intent: %s (physical switch still controls speaker isolation)\n",
      enabled ? "on" : "off");
  }
  updateLeds(now);
  captureAudio();
  if (!connected()) {
    static uint32_t retryAt = 0;
    if (now - retryAt > 5000) {
      retryAt = now;
      WiFi.reconnect();
    }
  }
  delay(1);
}
