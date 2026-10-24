// Camera over USB CDC for the Pi. No Wi-Fi involved.
//
// The camera is OFF (not even initialised, XCLK stopped) until `cam on`.
// Frames are binary, interleaved with the NDJSON lines:
//   "BNCH" | kind u8 (1 live, 2 snapshot) | width u16 LE | height u16 LE | len u32 LE | JPEG bytes
// The host finds frames by magic and reads exactly `len` bytes, so JPEG contents can't confuse it.
#pragma once
#include "cam_core.h"

static bool usbCamOn = false;
static framesize_t usbRes = FRAMESIZE_QVGA;
static uint32_t usbFrameGapMs = 100;  // 10 fps default
static uint32_t usbLastFrame = 0, usbFramesSent = 0, usbDropped = 0;

static void sendFrame(uint8_t kind, camera_fb_t* fb) {
  uint8_t h[13] = {'B', 'N', 'C', 'H', kind, (uint8_t)fb->width, (uint8_t)(fb->width >> 8), (uint8_t)fb->height,
                   (uint8_t)(fb->height >> 8), (uint8_t)fb->len, (uint8_t)(fb->len >> 8), (uint8_t)(fb->len >> 16),
                   (uint8_t)(fb->len >> 24)};
  size_t w = Serial.write(h, sizeof h);
  if (w == sizeof h) w = Serial.write(fb->buf, fb->len);
  else w = 0;
  if (w == fb->len) usbFramesSent++; else usbDropped++;
}

static void usbCamAck(const char* cmd, bool ok, const char* msg = nullptr) {
  Serial.printf("{\"type\":\"ack\",\"cmd\":\"%s\",\"ok\":%s,\"cam_on\":%s", cmd, ok ? "true" : "false", usbCamOn ? "true" : "false");
  if (usbCamOn) Serial.printf(",\"sensor\":\"%s\",\"fps\":%u", sensorName, (unsigned)(1000 / usbFrameGapMs));
  if (msg) Serial.printf(",\"msg\":\"%s\"", msg);
  Serial.println("}");
}

static void usbCamSet(bool on) {
  if (on == usbCamOn) { usbCamAck("cam", true); return; }
  if (on) {
    if (!setupCamera()) { usbCamAck("cam", false, "camera init failed: check the camera board is seated"); return; }
    esp_camera_sensor_get()->set_framesize(esp_camera_sensor_get(), usbRes);
    usbCamOn = true;
  } else {
    esp_camera_deinit();  // stops XCLK: sensor is genuinely idle
    usbCamOn = false;
  }
  usbCamAck("cam", true);
}

static bool usbCamRes(const String& name) {
  if (!usbCamOn) { usbCamAck("cam res", false, "cam is off"); return false; }
  for (const Res& r : RES) {
    String n = r.name; n.toLowerCase();
    if (name == n && (name == "qvga" || name == "vga" || name == "svga")) {
      usbRes = r.fs;
      bool ok = esp_camera_sensor_get()->set_framesize(esp_camera_sensor_get(), r.fs) == 0;
      usbCamAck("cam res", ok);
      return ok;
    }
  }
  usbCamAck("cam res", false, "usage: cam res qvga|vga|svga");
  return false;
}

// Full-resolution still. Only allowed while the camera is on (privacy: snap never wakes it).
static void usbSnap() {
  if (!usbCamOn) { usbCamAck("snap", false, "cam is off: turn it on first"); return; }
  sensor_t* s = esp_camera_sensor_get();
  s->set_framesize(s, maxSize);
  for (int i = 0; i < 3; i++) { camera_fb_t* d = esp_camera_fb_get(); if (d) esp_camera_fb_return(d); }  // let AEC settle
  camera_fb_t* fb = esp_camera_fb_get();
  if (fb) { sendFrame(2, fb); esp_camera_fb_return(fb); }
  s->set_framesize(s, usbRes);
  usbCamAck("snap", fb != nullptr);
}

// cam fps N | cam q N | cam bright N | cam contrast N
static bool usbCamTune(const String& lc) {
  int v;
  sensor_t* s = usbCamOn ? esp_camera_sensor_get() : nullptr;
  if (sscanf(lc.c_str(), "cam fps %d", &v) == 1 && v >= 1 && v <= 30) { usbFrameGapMs = 1000 / v; usbCamAck("cam fps", true); return true; }
  if (!s) { usbCamAck("cam", false, "cam is off"); return true; }
  if (sscanf(lc.c_str(), "cam q %d", &v) == 1 && v >= 4 && v <= 63) { usbCamAck("cam q", s->set_quality(s, v) == 0); return true; }
  if (sscanf(lc.c_str(), "cam bright %d", &v) == 1 && v >= -2 && v <= 2) { usbCamAck("cam bright", s->set_brightness(s, v) == 0); return true; }
  if (sscanf(lc.c_str(), "cam contrast %d", &v) == 1 && v >= -2 && v <= 2) { usbCamAck("cam contrast", s->set_contrast(s, v) == 0); return true; }
  return false;
}

static void usbCamLoop() {
  if (!usbCamOn || millis() - usbLastFrame < usbFrameGapMs) return;
  usbLastFrame = millis();
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return;
  sendFrame(1, fb);
  esp_camera_fb_return(fb);
}
