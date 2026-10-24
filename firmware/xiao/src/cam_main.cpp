// XIAO ESP32S3 Sense camera preview over Wi-Fi, camera only (env `cam`). See cam_server.h.
#include "cam_server.h"

void setup() {
  Serial.begin(115200);
  uint32_t t0 = millis();
  while (!Serial && millis() - t0 < 2000) delay(10);
  Serial.println("{\"type\":\"hello\",\"fw\":\"xiao-cam\",\"version\":\"0.1.0\"}");
  camBegin();
}

void loop() {
  camLoop();
  delay(100);
}
