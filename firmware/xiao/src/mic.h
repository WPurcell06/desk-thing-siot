// Knock detector on the XIAO ESP32S3 Sense's PDM microphone (fw 0.6.0): a double tap on a post-it on the desk.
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
// Stream mode (fw 0.5.0, for labelling and training a tap model): `mic stream on` sends, for 60 s per command, a coarse
// spectrogram: per 5 ms block the peak and 8 log-spaced band levels (64-point FFT, Hann, 250 Hz .. 8 kHz) as one byte
// each, 4 blocks per line: {"type":"ms","t":<ms of the last block>,"p":[4 peaks],"b":"<64 hex chars>"}.
// 8 bands at 200 Hz show knocks clearly but carry no intelligible speech; raw audio still never leaves the device.
// Learned detector (fw 0.6.0, default on): knock candidates are local maxima of spectral flux, kept if the model in
// tapmodel.h (trained on marked taps by postits/tapmodel.py) says tap; `mic model off` goes back to the onset rule.
// Commands: mic model on|off | mic accept <p x100> | mic floor <flux> | mic on|off | mic? | mic debug on|off | mic stream on|off | mic thr <peak 100-30000> <ratio x10 15-200> | mic gap <min> <max>
//           | mic rise <x10 12-100> <sep ms 20-300>
#pragma once
#include <I2S.h>
#include "tapmodel.h"

static bool micOn = false, micDebug = false;
static uint16_t micThr = 2500;          // absolute peak floor (16-bit samples)
static uint16_t micRatio10 = 60;        // peak must be > ratio/10 x background
static uint16_t micGapMin = 90, micGapMax = 600;
static uint16_t micRise10 = 20, micSepMs = 60;  // onset: peak > rise/10 x previous block; knocks at least sep ms apart
static int32_t micPrevPeak = 0;
static float micBg = 300.0f, micDc = 0.0f;
static uint32_t micLastKnock = 0, micFirstKnock = 0, micLastReport = 0, micKnocks = 0, micTaps = 0;
static uint16_t micFirstPeak = 0, micMaxSec = 0, micBlocksSec = 0;
static const int MIC_BLOCK = 80;        // 5 ms at 16 kHz
static int16_t micBuf[MIC_BLOCK];
static int micFill = 0;

static uint32_t micStreamUntil = 0;
static uint8_t micStreamBands[4][8];
static uint16_t micStreamPeaks[4];
static int micStreamN = 0;
// 8 bands as FFT bin ranges [lo, hi) of a 64-point FFT at 16 kHz (250 Hz per bin)
static const uint8_t MIC_BAND_LO[8] = {1, 2, 3, 5, 7, 10, 14, 20};
static const uint8_t MIC_BAND_HI[8] = {2, 3, 5, 7, 10, 14, 20, 32};

static void micFft64(float* re, float* im) {
  for (int i = 1, j = 0; i < 64; i++) {                       // bit reversal
    int bit = 32;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
  }
  for (int len = 2; len <= 64; len <<= 1) {
    float a = -2.0f * PI / len, wr = cosf(a), wi = sinf(a);
    for (int i = 0; i < 64; i += len) {
      float cr = 1, ci = 0;
      for (int k = 0; k < len / 2; k++) {
        int u = i + k, v = i + k + len / 2;
        float xr = re[v] * cr - im[v] * ci, xi = re[v] * ci + im[v] * cr;
        re[v] = re[u] - xr; im[v] = im[u] - xi; re[u] += xr; im[u] += xi;
        float nr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = nr;
      }
    }
  }
}

static void micBands(uint8_t* out) {                         // 8 log band levels of the newest 64 samples
  static float re[64], im[64], hann[64];
  static bool init = false;
  if (!init) { for (int i = 0; i < 64; i++) hann[i] = 0.5f - 0.5f * cosf(2 * PI * i / 63); init = true; }
  for (int i = 0; i < 64; i++) { re[i] = (micBuf[MIC_BLOCK - 64 + i] - micDc) * hann[i]; im[i] = 0; }
  micFft64(re, im);
  for (int b = 0; b < 8; b++) {
    float e = 0;
    for (int k = MIC_BAND_LO[b]; k < MIC_BAND_HI[b]; k++) e += re[k] * re[k] + im[k] * im[k];
    e /= (MIC_BAND_HI[b] - MIC_BAND_LO[b]);
    float db = 10.0f * log10f(e + 1.0f);                       // 0 .. ~170 dB-ish
    out[b] = (uint8_t)constrain((int)(db * 1.5f), 0, 255);
  }
}

static void micStreamBlock(uint32_t now, int32_t peak, const uint8_t* bands) {
  memcpy(micStreamBands[micStreamN], bands, 8);
  micStreamPeaks[micStreamN] = (uint16_t)min<int32_t>(peak, 65535);
  if (++micStreamN == 4) {
    char hex[65];
    for (int f = 0; f < 4; f++) for (int b = 0; b < 8; b++) sprintf(hex + (f * 8 + b) * 2, "%02x", micStreamBands[f][b]);
    hex[64] = 0;
    Serial.printf("{\"type\":\"ms\",\"t\":%lu,\"p\":[%u,%u,%u,%u],\"b\":\"%s\"}\n", (unsigned long)now,
                  micStreamPeaks[0], micStreamPeaks[1], micStreamPeaks[2], micStreamPeaks[3], hex);
    micStreamN = 0;
  }
}

// ---- learned knock detector (fw 0.6.0, postits/tapmodel.py): spectral flux candidates + logistic regression
static bool micModel = true;
static float micAccept = TAP_ACCEPT, micFloor = TAP_FLOOR;
static int micMinPeak = TAP_MINPEAK;
static const int MH = 8;                                      // history ring: the newest block and 7 before it
static uint8_t micHB[MH][8];
static uint16_t micHP[MH];
static float micHF[MH];
static uint32_t micHT[MH];
static uint32_t micHN = 0, micLastCand = 0;

static void micPre(uint32_t i, float* pre) {                  // mean bands of blocks i-6..i-3
  for (int b = 0; b < 8; b++) pre[b] = 0;
  for (uint32_t k = i - 6; k <= i - 3; k++) for (int b = 0; b < 8; b++) pre[b] += micHB[k % MH][b];
  for (int b = 0; b < 8; b++) pre[b] /= 4;
}

static void micKnock(uint32_t now, uint16_t peak);

static void micModelBlock(uint32_t now, int32_t peak, const uint8_t* bands) {
  uint32_t i = micHN++;
  memcpy(micHB[i % MH], bands, 8);
  micHP[i % MH] = (uint16_t)min<int32_t>(peak, 65535);
  micHT[i % MH] = now;
  if (i < 8) { micHF[i % MH] = 0; return; }
  float pre[8], f = 0;
  micPre(i, pre);
  for (int b = 0; b < 8; b++) f += max(0.0f, bands[b] - pre[b]);
  micHF[i % MH] = f;
  uint32_t j = i - 1;                                          // block j is a local max once block i is known
  float fj = micHF[j % MH];
  if (fj < micFloor || fj < micHF[(j - 1) % MH] || fj < f || micHT[j % MH] - micLastCand < micSepMs) return;
  micLastCand = micHT[j % MH];
  float x[TAP_NF], pj[8];
  micPre(j, pj);
  for (int b = 0; b < 8; b++) { x[b] = micHB[j % MH][b]; x[8 + b] = micHB[j % MH][b] - pj[b]; }
  x[16] = fj;
  x[17] = log10f(max(1.0f, (float)micHP[j % MH]));
  float z = TAP_B;
  for (int k = 0; k < TAP_NF; k++) z += TAP_W[k] * (x[k] - TAP_MU[k]) / TAP_SD[k];
  float p = 1.0f / (1.0f + expf(-z));
  if (micDebug) Serial.printf("{\"t\":%lu,\"type\":\"cand\",\"flux\":%.0f,\"p\":%.2f,\"peak\":%u}\n", (unsigned long)micHT[j % MH], fj, p, micHP[j % MH]);
  if (p >= micAccept && micHP[j % MH] > micMinPeak) {
    micKnock(micHT[j % MH], micHP[j % MH]);
    micLastKnock = micHT[j % MH];
  }
}

static void micStatus(const char* type) {
  Serial.printf("{\"type\":\"%s\",\"on\":%s,\"debug\":%s,\"thr\":%u,\"ratio\":%.1f,\"gap_min\":%u,\"gap_max\":%u,"
                "\"rise\":%.1f,\"sep\":%u,\"bg\":%.0f,\"knocks\":%lu,\"taps\":%lu,\"model\":%s,\"accept\":%.2f,\"floor\":%.0f}\n", type, micOn ? "true" : "false", micDebug ? "true" : "false",
                micThr, micRatio10 / 10.0f, micGapMin, micGapMax, micRise10 / 10.0f, micSepMs, micBg, (unsigned long)micKnocks, (unsigned long)micTaps,
                micModel ? "true" : "false", micAccept, micFloor, micMinPeak);
}

static bool micSet(bool on) {
  if (on == micOn) return true;
  if (on) {
    I2S.setAllPins(-1, 42, 41, -1, -1);
    I2S.setBufferSize(1024);   // fw 0.5.1: 1024-frame DMA buffers -> 8 KB ring (256 ms). The default 128 (32 ms) overflowed
                               // whenever loop() was busy sending a camera frame, and about half the audio was lost.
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
  micBlocksSec++;
  bool streaming = micStreamUntil && (int32_t)(micStreamUntil - now) > 0;
  if (!streaming && micStreamUntil) { micStreamUntil = 0; micStreamN = 0; }
  if (micModel || streaming) {
    uint8_t bands[8];
    micBands(bands);
    if (streaming) micStreamBlock(now, peak, bands);
    if (micModel) micModelBlock(now, peak, bands);
  }
  bool loud = peak > micThr && peak * 10 > micRatio10 * micBg;
  bool onset = loud && peak * 10 > (int32_t)micRise10 * micPrevPeak;   // a sudden jump, not the ringing after it
  if (!micModel && onset && now - micLastKnock >= micSepMs) {
    micKnock(now, (uint16_t)min<int32_t>(peak, 65535));
    micLastKnock = now;
  }
  if (!loud) micBg += (peak > micBg ? 0.002f : 0.02f) * (peak - micBg);   // follows quiet levels, slow to rise
  micPrevPeak = peak;
  if (micBg < 30) micBg = 30;
  if (micFirstKnock && now - micFirstKnock > micGapMax) micFirstKnock = 0;
  if (micDebug && now - micLastReport >= 1000) {
    Serial.printf("{\"t\":%lu,\"type\":\"mic\",\"bg\":%.0f,\"max\":%u,\"blocks\":%u}\n", (unsigned long)now, micBg, micMaxSec, micBlocksSec);
    micLastReport = now;
    micMaxSec = 0;
    micBlocksSec = 0;                     // 200 a second when no audio is lost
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
  } else if (lc == "mic stream on" || lc == "mic stream off") {
    micStreamUntil = lc == "mic stream on" ? millis() + 60000 : 0;   // renew within 60 s to keep it going
    micStreamN = 0;
    Serial.printf("{\"type\":\"ack\",\"cmd\":\"mic stream\",\"on\":%s}\n", micStreamUntil ? "true" : "false");
  } else if (lc == "mic model on" || lc == "mic model off") {
    micModel = lc == "mic model on";
    micStatus("ack");
  } else if (lc.startsWith("mic accept ")) {                  // x100, 5-99
    int a = atoi(lc.c_str() + 11);
    if (a >= 5 && a <= 99) { micAccept = a / 100.0f; micStatus("ack"); }
    else Serial.println("{\"type\":\"error\",\"msg\":\"usage: mic accept <prob x100 5-99>\"}");
  } else if (lc.startsWith("mic floor ")) {
    int a = atoi(lc.c_str() + 10);
    int mp = -1;
    sscanf(lc.c_str() + 10, "%d %d", &a, &mp);
    if (a >= 20 && a <= 600) { micFloor = a; if (mp >= 0 && mp <= 5000) micMinPeak = mp; micStatus("ack"); }
    else Serial.println("{\"type\":\"error\",\"msg\":\"usage: mic floor <flux 20-600> [min peak 0-5000]\"}");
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
