// Knock detector on the XIAO ESP32S3 Sense's PDM microphone (fw 0.4.1): a double tap on a post-it on the desk.
//
// The mic (on the camera board: CLK GPIO42, DATA GPIO41) is read at 16 kHz in 5 ms blocks. Per block: remove DC,
// take the peak |sample|. A knock is the ONSET of a loud block: its peak is above an absolute floor (`thr`) and
// `ratio` x the running background (median-ish level of recent quiet blocks), AND `rise` x the previous block's peak
// (a sudden jump), at least `sep` ms after the last knock. 0.4.0 waited for `quiet_ms` of quiet instead, so the
// first knock's ringing swallowed the second one of a quick double tap (tap trial, 7 Dec: 5 of 20 taps lost). Two knocks
// `gap_min`..`gap_max` ms apart are a double tap:
//   {"t":..,"type":"tap","n":2,"gap_ms":..,"peak":..,"bg":..}
// Only the event leaves the device: no audio is stored or sent. With `mic debug on` every single knock is also
// emitted ({"type":"knock",...}) and once a second {"type":"mic","bg":..,"max":..} so thresholds can be tuned.
// Commands: mic on|off | mic? | mic debug on|off | mic thr <peak 100-30000> <ratio x10 15-200> | mic gap <min> <max>
//           | mic rise <x10 12-100> <sep ms 20-300>
#pragma once
#include <I2S.h>

static bool micOn = false, micDebug = false;
static uint16_t micThr = 2500;          // absolute peak floor (16-bit samples)
static uint16_t micRatio10 = 60;        // peak must be > ratio/10 x background
static uint16_t micGapMin = 90, micGapMax = 600;
static uint16_t micRise10 = 20, micSepMs = 60;  // onset: peak > rise/10 x previous block; knocks at least sep ms apart
static int32_t micPrevPeak = 0;
static float micBg = 300.0f, micDc = 0.0f;
static uint32_t micLastKnock = 0, micFirstKnock = 0, micLastReport = 0, micKnocks = 0, micTaps = 0;
static uint16_t micFirstPeak = 0, micMaxSec = 0;
static const int MIC_BLOCK = 80;        // 5 ms at 16 kHz
static int16_t micBuf[MIC_BLOCK];
static int micFill = 0;

static void micStatus(const char* type) {
  Serial.printf("{\"type\":\"%s\",\"on\":%s,\"debug\":%s,\"thr\":%u,\"ratio\":%.1f,\"gap_min\":%u,\"gap_max\":%u,"
                "\"rise\":%.1f,\"sep\":%u,\"bg\":%.0f,\"knocks\":%lu,\"taps\":%lu}\n", type, micOn ? "true" : "false", micDebug ? "true" : "false",
                micThr, micRatio10 / 10.0f, micGapMin, micGapMax, micRise10 / 10.0f, micSepMs, micBg, (unsigned long)micKnocks, (unsigned long)micTaps);
}

static bool micSet(bool on) {
  if (on == micOn) return true;
  if (on) {
    I2S.setAllPins(-1, 42, 41, -1, -1);
    if (!I2S.begin(PDM_MONO_MODE, 16000, 16)) {
      Serial.println("{\"type\":\"ack\",\"cmd\":\"mic\",\"ok\":false,\"msg\":\"I2S PDM start failed\"}");
      return false;
    }
    micFill = 0;
  } else {
    I2S.end();
  }
  micOn = on;
  return true;
}

static void micKnock(uint32_t now, uint16_t peak) {
  micKnocks++;
  if (micDebug) Serial.printf("{\"t\":%lu,\"type\":\"knock\",\"peak\":%u,\"bg\":%.0f}\n", (unsigned long)now, peak, micBg);
  uint32_t gap = now - micFirstKnock;
  if (micFirstKnock && gap >= micGapMin && gap <= micGapMax) {
    micTaps++;
    Serial.printf("{\"t\":%lu,\"type\":\"tap\",\"n\":2,\"gap_ms\":%lu,\"peak\":%u,\"peak1\":%u,\"bg\":%.0f}\n",
                  (unsigned long)now, (unsigned long)gap, peak, micFirstPeak, micBg);
    micFirstKnock = 0;                    // a third knock starts a new pair
  } else {
    micFirstKnock = now;
    micFirstPeak = peak;
  }
}

static void micBlock(uint32_t now) {
  int32_t peak = 0;
  for (int i = 0; i < MIC_BLOCK; i++) {
    micDc += 0.01f * (micBuf[i] - micDc);  // slow DC tracker
    int32_t v = abs((int32_t)(micBuf[i] - micDc));
    if (v > peak) peak = v;
  }
  if (peak > micMaxSec) micMaxSec = peak;
  bool loud = peak > micThr && peak * 10 > micRatio10 * micBg;
  bool onset = loud && peak * 10 > (int32_t)micRise10 * micPrevPeak;   // a sudden jump, not the ringing after it
  if (onset && now - micLastKnock >= micSepMs) {
    micKnock(now, (uint16_t)min<int32_t>(peak, 65535));
    micLastKnock = now;
  }
  if (!loud) micBg += (peak > micBg ? 0.002f : 0.02f) * (peak - micBg);   // follows quiet levels, slow to rise
  micPrevPeak = peak;
  if (micBg < 30) micBg = 30;
  if (micFirstKnock && now - micFirstKnock > micGapMax) micFirstKnock = 0;
  if (micDebug && now - micLastReport >= 1000) {
    Serial.printf("{\"t\":%lu,\"type\":\"mic\",\"bg\":%.0f,\"max\":%u}\n", (unsigned long)now, micBg, micMaxSec);
    micLastReport = now;
    micMaxSec = 0;
  }
}

static void micLoop() {
  if (!micOn) return;
  int n = I2S.available() / 2;
  while (n > 0) {
    int take = min(n, MIC_BLOCK - micFill);
    int got = I2S.read(micBuf + micFill, take * 2) / 2;
    if (got <= 0) break;
    micFill += got;
    n -= got;
    if (micFill == MIC_BLOCK) {
      micBlock(millis());
      micFill = 0;
    }
  }
}

// returns true if the line was a mic command
static bool micCommand(const String& lc) {
  if (lc == "mic on" || lc == "mic off") {
    bool ok = micSet(lc == "mic on");
    if (ok) micStatus("ack");
  } else if (lc == "mic?") {
    micStatus("mic_cfg");
  } else if (lc == "mic debug on" || lc == "mic debug off") {
    micDebug = lc == "mic debug on";
    micStatus("ack");
  } else if (lc.startsWith("mic thr ")) {
    int p = 0, r = 0;
    if (sscanf(lc.c_str() + 8, "%d %d", &p, &r) == 2 && p >= 100 && p <= 30000 && r >= 15 && r <= 200) {
      micThr = p;
      micRatio10 = r;
      micStatus("ack");
    } else Serial.println("{\"type\":\"error\",\"msg\":\"usage: mic thr <peak 100-30000> <ratio x10 15-200>\"}");
  } else if (lc.startsWith("mic gap ")) {
    int a = 0, b = 0;
    if (sscanf(lc.c_str() + 8, "%d %d", &a, &b) == 2 && a >= 40 && b > a && b <= 2000) {
      micGapMin = a;
      micGapMax = b;
      micStatus("ack");
    } else Serial.println("{\"type\":\"error\",\"msg\":\"usage: mic gap <min ms> <max ms>\"}");
  } else if (lc.startsWith("mic rise ")) {
    int r = 0, d = 0;
    if (sscanf(lc.c_str() + 9, "%d %d", &r, &d) == 2 && r >= 12 && r <= 100 && d >= 20 && d <= 300) {
      micRise10 = r;
      micSepMs = d;
      micStatus("ack");
    } else Serial.println("{\"type\":\"error\",\"msg\":\"usage: mic rise <x10 12-100> <sep ms 20-300>\"}");
  } else {
    return false;
  }
  return true;
}
