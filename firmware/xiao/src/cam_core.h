// Camera init shared by the Wi-Fi envs (cam_server.h) and the USB streaming in the `bench` env (cam_usb.h).
#pragma once
#include <Arduino.h>
#include "esp_camera.h"

// XIAO ESP32S3 Sense camera connector pins
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 10
#define SIOD_GPIO_NUM 40
#define SIOC_GPIO_NUM 39
#define Y9_GPIO_NUM 48
#define Y8_GPIO_NUM 11
#define Y7_GPIO_NUM 12
#define Y6_GPIO_NUM 14
#define Y5_GPIO_NUM 16
#define Y4_GPIO_NUM 18
#define Y3_GPIO_NUM 17
#define Y2_GPIO_NUM 15
#define VSYNC_GPIO_NUM 38
#define HREF_GPIO_NUM 47
#define PCLK_GPIO_NUM 13

struct Res { const char* name; framesize_t fs; };
static const Res RES[] = {
    {"QVGA", FRAMESIZE_QVGA}, {"VGA", FRAMESIZE_VGA},   {"SVGA", FRAMESIZE_SVGA},
    {"XGA", FRAMESIZE_XGA},   {"HD", FRAMESIZE_HD},     {"SXGA", FRAMESIZE_SXGA},
    {"UXGA", FRAMESIZE_UXGA}, {"FHD", FRAMESIZE_FHD},   {"QXGA", FRAMESIZE_QXGA},
    {"QSXGA", FRAMESIZE_QSXGA},
};

static bool camOk = false;
static const char* sensorName = "?";
static framesize_t maxSize = FRAMESIZE_UXGA;

static bool initCamera(framesize_t size) {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM; c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM; c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM; c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = size;  // buffers are sized for this, so it is the maximum we can later select
  c.jpeg_quality = 10;
  c.fb_count = 2;
  c.fb_location = CAMERA_FB_IN_PSRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;
  if (esp_camera_init(&c) != ESP_OK) return false;
  // Mounted on the drum the image came out upside-down-mirrored (vertical flip): invert the driver's default.
  sensor_t* s = esp_camera_sensor_get();
  if (s) s->set_vflip(s, !s->status.vflip);
  return true;
}

static bool setupCamera() {
  if (!psramFound()) {
    Serial.println("{\"type\":\"error\",\"msg\":\"no PSRAM: check board_build.arduino.memory_type = qio_opi\"}");
    return false;
  }
  if (!initCamera(FRAMESIZE_UXGA)) return false;
  sensor_t* s = esp_camera_sensor_get();
  if (s->id.PID == OV5640_PID || s->id.PID == OV3660_PID) {  // 5 MP / 3 MP: bigger buffers
    bool five = s->id.PID == OV5640_PID;
    esp_camera_deinit();
    maxSize = five ? FRAMESIZE_QSXGA : FRAMESIZE_QXGA;
    if (!initCamera(maxSize)) return false;
    s = esp_camera_sensor_get();
    sensorName = five ? "OV5640" : "OV3660";
  } else {
    sensorName = s->id.PID == OV2640_PID ? "OV2640" : "other";
  }
  s->set_framesize(s, maxSize);  // start at the sensor's full resolution
  return true;
}

