// Network-only diagnostic: no I2S, DAC, microphone or audio initialization.
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClient.h>
#include "connection.h"
static const int LED = 18;
static uint32_t lastRequest = 0;
static uint32_t patternStart = 0;
static int mode = 0; // 0 connecting, 1 pending, 2 authenticated, 3 unreachable, 4 unauthorized
static bool wasConnected = false;

static void updateLed() {
  uint32_t elapsed = millis() - patternStart;
  bool on = false;
  if (mode == 0) on = (millis() / 600) % 2 == 0;
  else if (mode == 1) on = true;
  else if (mode == 2) on = (elapsed / 100) % 2 == 0;
  else {
    uint32_t phase = elapsed % 2000;
    unsigned count = mode == 4 ? 3 : 2;
    on = phase < count * 300 && phase % 300 < 150;
  }
  digitalWrite(LED, on ? HIGH : LOW);
}
void setup() {
  Serial.begin(115200);
  pinMode(LED, OUTPUT);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.println("Luma network diagnostic; connecting to Wi-Fi. Token hidden.");
}
void loop() {
  bool connected = WiFi.status() == WL_CONNECTED;
  if (!connected) {
    if (wasConnected) Serial.println("Wi-Fi disconnected");
    wasConnected = false; mode = 0; updateLed(); delay(10); return;
  }
  if (!wasConnected) {
    wasConnected = true; mode = 1; updateLed();
    Serial.printf("Connected: IP=%s RSSI=%d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    lastRequest = millis() - 2000;
  }
  updateLed();
  if (millis() - lastRequest >= 2000) {
    lastRequest = millis();
    WiFiClient client;
    HTTPClient http;
    http.setConnectTimeout(1000); http.setTimeout(1000);
    String url = String("http://") + HOST_ADDRESS + ":" + HOST_PORT + "/device/status/A";
    int code = -1;
    if (http.begin(client, url)) {
      http.addHeader("X-Luma-Token", DEVICE_TOKEN);
      code = http.GET();
      Serial.printf("HTTP=%d RSSI=%d dBm\n", code, WiFi.RSSI());
      if (code < 0) Serial.printf("Connection error: %s\n", HTTPClient::errorToString(code).c_str());
      http.end();
    } else Serial.println("HTTP setup failed");
    mode = code == 200 ? 2 : (code == 401 || code == 403 ? 4 : 3);
    patternStart = millis(); updateLed();
  }
  delay(10);
}
