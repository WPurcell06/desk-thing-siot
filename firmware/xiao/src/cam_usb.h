// Camera over USB CDC for the Pi. No Wi-Fi involved.
//
// The camera is OFF (not even initialised, XCLK stopped) until `cam on`.
// Frames are binary, interleaved with the NDJSON lines:
//   "BNCH" | kind u8 (1 live, 2 snapshot) | width u16 LE | height u16 LE | len u32 LE | JPEG bytes
// The host finds frames by magic and reads exactly `len` bytes, so JPEG contents can't confuse it.
//
// Chunked snapshot (`snap chunk`, fw 0.3.0): a full-res still is ~400 KB, which as one write blocks the loop for
// seconds and starves the radar. Instead the still is sent in pieces, one per loop() pass, with radar parsing and
// radar JSON lines in between, so the host gets an unbroken radar stream while the photo arrives:
//   "BNCS" | id u16 | width u16 | height u16 | total u32                     start   (14 bytes)
//   "BNCK" | id u16 | offset u32 | n u16 | n bytes                           chunk   (12 + n bytes)
//   "BNCE" | id u16 | total u32 | sum u32 (byte sum of the JPEG, mod 2^32)    end     (14 bytes)
// then an ack line {"type":"ack","cmd":"snap","ok":true,"id":..,"bytes":..,"ms":..}. On a failed write the
// transfer is abandoned with {"type":"ack","cmd":"snap","ok":false,"id":..,"msg":"..."} and no BNCE.
// The device only captures and forwards the JPEG: no processing happens here.
#pragma once
#include "cam_core.h"

static bool usbCamOn = false;
static framesize_t usbRes = FRAMESIZE_QVGA;
static uint32_t usbFrameGapMs = 100;  // 10 fps default
static uint32_t usbLastFrame = 0, usbFramesSent = 0, usbDropped = 0;
static camera_fb_t* snapFb = nullptr;  // non-null while a chunked snapshot is being sent
static void snapFinish(bool ok, const char* msg);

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
    if (snapFb) snapFinish(false, "cam turned off");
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
  if (snapFb) { usbCamAck("snap", false, "a snapshot is already being sent"); return; }
  if (!usbCamOn) { usbCamAck("snap", false, "cam is off: turn it on first"); return; }
  sensor_t* s = esp_camera_sensor_get();
  s->set_framesize(s, maxSize);
  for (int i = 0; i < 3; i++) { camera_fb_t* d = esp_camera_fb_get(); if (d) esp_camera_fb_return(d); }  // let AEC settle
  camera_fb_t* fb = esp_camera_fb_get();
  if (fb) { sendFrame(2, fb); esp_camera_fb_return(fb); }
  s->set_framesize(s, usbRes);
  usbCamAck("snap", fb != nullptr);
}

// ---- chunked snapshot state ----
static const size_t SNAP_CHUNK = 4096;       // ~4 ms of USB time per chunk at full speed
static size_t snapOff = 0;
static uint16_t snapId = 0;
static uint32_t snapSum = 0, snapT0 = 0;

static void put16(uint8_t* p, uint16_t v) { p[0] = v; p[1] = v >> 8; }
static void put32(uint8_t* p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }

static void snapFinish(bool ok, const char* msg) {
  if (snapFb) esp_camera_fb_return(snapFb);
  snapFb = nullptr;
  sensor_t* s = esp_camera_sensor_get();
  if (s) s->set_framesize(s, usbRes);  // back to the live size
  if (ok) Serial.printf("{\"type\":\"ack\",\"cmd\":\"snap\",\"ok\":true,\"id\":%u,\"bytes\":%u,\"ms\":%lu}\n",
                        snapId, (unsigned)snapOff, (unsigned long)(millis() - snapT0));
  else Serial.printf("{\"type\":\"ack\",\"cmd\":\"snap\",\"ok\":false,\"id\":%u,\"msg\":\"%s\"}\n", snapId, msg);
}

static bool snapBusy() { return snapFb != nullptr; }

// Capture now, send later (snapPump). Same privacy rule as `snap`: only while the camera is on.
static void usbSnapChunked() {
  if (!usbCamOn) { usbCamAck("snap", false, "cam is off: turn it on first"); return; }
  if (snapFb) { usbCamAck("snap", false, "a snapshot is already being sent"); return; }
  snapT0 = millis();
  sensor_t* s = esp_camera_sensor_get();
  s->set_framesize(s, maxSize);
  for (int i = 0; i < 3; i++) { camera_fb_t* d = esp_camera_fb_get(); if (d) esp_camera_fb_return(d); }  // let AEC settle
  snapFb = esp_camera_fb_get();
  snapId++;
  if (!snapFb) { snapOff = 0; snapFinish(false, "capture failed"); return; }
  snapOff = 0; snapSum = 0;
  uint8_t h[14] = {'B', 'N', 'C', 'S'};
  put16(h + 4, snapId); put16(h + 6, snapFb->width); put16(h + 8, snapFb->height); put32(h + 10, snapFb->len);
  if (Serial.write(h, sizeof h) != sizeof h) snapFinish(false, "usb write failed");
}

// One chunk per call. Called from loop(), so radar frames are parsed and emitted between chunks.
static void snapPump() {
  if (!snapFb) return;
  size_t n = snapFb->len - snapOff;
  if (n > SNAP_CHUNK) n = SNAP_CHUNK;
  if (n) {
    uint8_t h[12] = {'B', 'N', 'C', 'K'};
    put16(h + 4, snapId); put32(h + 6, snapOff); put16(h + 10, n);
    if (Serial.write(h, sizeof h) != sizeof h || Serial.write(snapFb->buf + snapOff, n) != n) {
      snapFinish(false, "usb write timed out: host not reading");  // host must discard the partial frame
      return;
    }
    for (size_t i = 0; i < n; i++) snapSum += snapFb->buf[snapOff + i];
    snapOff += n;
    return;
  }
  uint8_t e[14] = {'B', 'N', 'C', 'E'};
  put16(e + 4, snapId); put32(e + 6, snapOff); put32(e + 10, snapSum);
  bool ok = Serial.write(e, sizeof e) == sizeof e;
  snapFinish(ok, "usb write failed");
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
  if (snapFb) { snapPump(); return; }  // a still is going out: no live frames until it is done
  if (!usbCamOn || millis() - usbLastFrame < usbFrameGapMs) return;
  usbLastFrame = millis();
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return;
  sendFrame(1, fb);
  esp_camera_fb_return(fb);
}
