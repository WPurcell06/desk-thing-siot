// Camera + Wi-Fi MJPEG server, shared by the `cam` (camera only) and `combo` (radar + camera) envs.
// Never included by the `bench` env, which stays Wi-Fi-free.
#pragma once
//   http://<ip>/            page with live stream, resolution picker, snapshot
//   http://<ip>/capture     one full-resolution JPEG
//   http://<ip>:81/stream   MJPEG stream
//   http://<ip>/control?var=framesize&val=UXGA | var=quality&val=4..63 (lower = better)
// Status is printed over USB serial as NDJSON. There is NO authentication: anyone on the
// same Wi-Fi network can view the camera, so only run it on a network you trust.
#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include "esp_wifi.h"
#include "esp_camera.h"
#include "esp_http_server.h"
#include "wifi_secrets.h"

#include "cam_core.h"

static httpd_handle_t mainHttpd = nullptr, streamHttpd = nullptr;

static esp_err_t pageHandler(httpd_req_t* req) {
  static const char* html =
      "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
      "<title>XIAO cam</title><style>body{margin:0;background:#111;color:#ddd;font:14px system-ui}"
      "header{padding:8px 12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}"
      "img{width:100%;max-height:calc(100vh - 52px);object-fit:contain;display:block}"
      "select,button,a{font:inherit}</style>"
      "<header><b>XIAO cam</b><select id=r onchange=\"fetch('/control?var=framesize&val='+this.value)\"></select>"
      "<a href=/capture target=_blank style=color:#9cf>snapshot (full-res JPEG)</a></header>"
      "<img id=v><script>"
      "const L=['QVGA','VGA','SVGA','XGA','HD','SXGA','UXGA','FHD','QXGA','QSXGA'],s=document.getElementById('r');"
      "L.forEach(n=>s.add(new Option(n,n)));s.value='QXGA';  // OV3660 full res; OV2640 tops out at UXGA, OV5640 at QSXGA"
      "document.getElementById('v').src='http://'+location.hostname+':81/stream';</script>";
  httpd_resp_set_type(req, "text/html");
  return httpd_resp_send(req, html, HTTPD_RESP_USE_STRLEN);
}

static esp_err_t captureHandler(httpd_req_t* req) {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) { httpd_resp_send_500(req); return ESP_FAIL; }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Content-Disposition", "inline; filename=capture.jpg");
  esp_err_t r = httpd_resp_send(req, (const char*)fb->buf, fb->len);
  esp_camera_fb_return(fb);
  return r;
}

static esp_err_t controlHandler(httpd_req_t* req) {
  char q[64], var[16] = {0}, val[16] = {0};
  if (httpd_req_get_url_query_str(req, q, sizeof q) != ESP_OK ||
      httpd_query_key_value(q, "var", var, sizeof var) != ESP_OK ||
      httpd_query_key_value(q, "val", val, sizeof val) != ESP_OK) {
    httpd_resp_send_404(req);
    return ESP_FAIL;
  }
  sensor_t* s = esp_camera_sensor_get();
  bool ok = false;
  if (!strcmp(var, "framesize")) {
    for (const Res& r : RES)
      if (!strcmp(val, r.name) && r.fs <= maxSize) ok = s->set_framesize(s, r.fs) == 0;
  } else if (!strcmp(var, "quality")) {
    int v = atoi(val);
    if (v >= 4 && v <= 63) ok = s->set_quality(s, v) == 0;
  }
  return httpd_resp_send(req, ok ? "ok" : "bad", HTTPD_RESP_USE_STRLEN);
}

static esp_err_t streamHandler(httpd_req_t* req) {
  httpd_resp_set_type(req, "multipart/x-mixed-replace;boundary=frame");
  esp_err_t r = ESP_OK;
  while (r == ESP_OK) {
    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb) { r = ESP_FAIL; break; }
    char hdr[80];
    int n = snprintf(hdr, sizeof hdr, "\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", (unsigned)fb->len);
    r = httpd_resp_send_chunk(req, hdr, n);
    if (r == ESP_OK) r = httpd_resp_send_chunk(req, (const char*)fb->buf, fb->len);
    esp_camera_fb_return(fb);
  }
  return r;
}

static void startServers() {
  httpd_config_t c = HTTPD_DEFAULT_CONFIG();
  c.server_port = 80;
  httpd_uri_t page = {"/", HTTP_GET, pageHandler, nullptr};
  httpd_uri_t cap = {"/capture", HTTP_GET, captureHandler, nullptr};
  httpd_uri_t ctl = {"/control", HTTP_GET, controlHandler, nullptr};
  if (httpd_start(&mainHttpd, &c) == ESP_OK) {
    httpd_register_uri_handler(mainHttpd, &page);
    httpd_register_uri_handler(mainHttpd, &cap);
    httpd_register_uri_handler(mainHttpd, &ctl);
  }
  c.server_port = 81;
  c.ctrl_port += 1;  // second server needs its own control socket
  httpd_uri_t str = {"/stream", HTTP_GET, streamHandler, nullptr};
  if (httpd_start(&streamHttpd, &c) == ESP_OK) httpd_register_uri_handler(streamHttpd, &str);
}

static void printWifi() {
  if (WiFi.status() == WL_CONNECTED)
    Serial.printf("{\"type\":\"wifi\",\"ok\":true,\"ip\":\"%s\",\"rssi\":%d,\"url\":\"http://%s/\",\"mdns\":\"http://%s.local/\"}\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI(), WiFi.localIP().toString().c_str(), CAM_HOSTNAME);
  else
    Serial.println("{\"type\":\"wifi\",\"ok\":false}");
}

static void connectWifi() {
  if (!strcmp(WIFI_SSID, "YOUR_SSID")) {
    Serial.println("{\"type\":\"error\",\"msg\":\"edit firmware/xiao/include/wifi_secrets.h with your Wi-Fi details, then re-flash\"}");
    return;
  }
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(CAM_HOSTNAME);
  WiFi.setSleep(false);  // power-save adds latency and drops stream frames
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) delay(250);
  if (WiFi.status() == WL_CONNECTED) {
    // WiFi.begin() can re-enable modem sleep, so switch power-save off again once associated.
    // With it on the board answers only while traffic is flowing and goes silent when idle.
    WiFi.setSleep(false);
    esp_wifi_set_ps(WIFI_PS_NONE);
    MDNS.begin(CAM_HOSTNAME);
    printWifi();
  } else {
    Serial.println("{\"type\":\"wifi\",\"ok\":false,\"msg\":\"could not join (2.4 GHz only; check SSID/password)\"}");
  }
}

// Call once from setup() after Serial is up.
static void camBegin() {
  camOk = setupCamera();
  if (!camOk) {
    Serial.println("{\"type\":\"cam\",\"ok\":false,\"msg\":\"camera init failed: check the camera board is seated on the XIAO's B2B connector\"}");
  } else {
    camera_fb_t* fb = esp_camera_fb_get();  // one test frame so the USB log proves the sensor works
    Serial.printf("{\"type\":\"cam\",\"ok\":true,\"sensor\":\"%s\",\"pid\":\"0x%04X\",\"test_frame\":\"%ux%u\",\"bytes\":%u,\"psram_free\":%u}\n",
                  sensorName, esp_camera_sensor_get()->id.PID, fb ? fb->width : 0, fb ? fb->height : 0, fb ? (unsigned)fb->len : 0, (unsigned)ESP.getFreePsram());
    if (fb) esp_camera_fb_return(fb);
  }
  connectWifi();
  if (camOk && WiFi.status() == WL_CONNECTED) startServers();
}

// Call regularly from loop(): re-joins Wi-Fi if it drops.
static bool wifiPsFixed = true;
static void camLoop() {
  static uint32_t lastCheck = 0;
  if (millis() - lastCheck > 10000) {
    lastCheck = millis();
    if (strcmp(WIFI_SSID, "YOUR_SSID") && WiFi.status() != WL_CONNECTED) { WiFi.reconnect(); wifiPsFixed = false; }
    else if (!wifiPsFixed && WiFi.status() == WL_CONNECTED) { esp_wifi_set_ps(WIFI_PS_NONE); wifiPsFixed = true; }
  }
}
