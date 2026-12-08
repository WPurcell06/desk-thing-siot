// XIAO ESP32S3 Sense bench firmware: 24GHz mmWave radar (LD2410-family) -> NDJSON over USB.
//
// Protocol source: "24GHz mmWave Sensor for XIAO - Human Static Presence User Manual V1.00"
//   https://files.seeedstudio.com/wiki/mmwave-for-xiao/24GHz_mmWave_for_XIAO-Usermanual-V1.00.pdf
//   data frames   F4 F3 F2 F1 | len(2, LE) | body | F8 F7 F6 F5
//   command/ACK   FD FC FB FA | len(2, LE) | body | 04 03 02 01
// UART: 256000 8N1. Verified on this board: XIAO RX = D2, XIAO TX = D3.
//
// No Wi-Fi and no Bluetooth: neither stack is ever initialised. USB CDC only.
#include <Arduino.h>
#ifdef WITH_CAM
#include "cam_server.h"  // env `combo` only: adds the Wi-Fi camera. `bench` never includes it.
#endif
#ifdef WITH_USBCAM
#include "cam_usb.h"  // env `bench`: camera over USB for the Pi, off until `cam on`
#include "mic.h"      // env `bench`: double-tap (knock) detector on the camera board's PDM mic, events only
#endif

#define FW_NAME "xiao-bench"
#define FW_VERSION "0.5.0"

static const uint32_t RADAR_BAUD = 256000;
static const uint32_t EMIT_MIN_MS = 100;  // cap JSON output at 10 Hz
static const int RADAR_RX = D2;
static const int RADAR_TX = D3;

static const uint8_t HDR_DATA[4] = {0xF4, 0xF3, 0xF2, 0xF1};
static const uint8_t TAIL_DATA[4] = {0xF8, 0xF7, 0xF6, 0xF5};
static const uint8_t HDR_CMD[4] = {0xFD, 0xFC, 0xFB, 0xFA};
static const uint8_t TAIL_CMD[4] = {0x04, 0x03, 0x02, 0x01};

// ---- frame parser -----------------------------------------------------------

static const size_t MAX_BODY = 80;  // longest real frame is 35 bytes
static uint8_t fbuf[4 + 2 + MAX_BODY + 4];

enum ParseState { SYNC, LEN, BODY, TAIL };
static ParseState st = SYNC;
static bool frameIsCmd = false;
static size_t fidx = 0, flen = 0;
static uint8_t win[4];

static bool rawOn = false;
static uint32_t badFrames = 0, goodFrames = 0, lastEmit = 0;

// last command ACK (word & status filled by handleCmdFrame)
static volatile bool ackReady = false;
static uint16_t ackWord = 0;
static uint8_t ackBody[MAX_BODY];
static size_t ackLen = 0;

static bool match4(const uint8_t* a, const uint8_t* b) { return memcmp(a, b, 4) == 0; }

static void printHex(const uint8_t* p, size_t n) {
  for (size_t i = 0; i < n; i++) Serial.printf("%02X", p[i]);
}

// ---- output filter -----------------------------------------------------------------------------
// Raw radar frames flicker for a person sitting still and typing: distance spikes, and "moving"/"both"
// flips on hand motion. Per radar frame (~10 Hz) we apply:
//   distance: median of the last `taps` per-target distances (kills spikes) -> EMA (damping)
//             -> deadband (output only changes when it moves by more than `deadband` cm)
//   state:    "moving" needs a smoothed motion score above moveOn AND the shown distance to have travelled at
//             least `travel` cm within ~2 s (walking changes distance, typing does not); it drops back to
//             "still" when the score falls below moveOff or travel shrinks. "both" is folded into still/moving.
//   presence: lost only after `absent` consecutive empty frames (the radar's own timeout is separate).
// Raw values stay available as state_raw / dist_raw_cm. `filt off` bypasses everything.
struct FiltCfg { uint8_t taps = 15, alphaPct = 20, deadband = 8, moveOn = 60, moveOff = 35, travel = 40, absent = 15; };
static FiltCfg fc;
static bool filtOn = true;
static const int MAX_TAPS = 31, TRAVEL_WIN = 20;
static uint16_t dwin[MAX_TAPS], thist[TRAVEL_WIN];
static int dcount = 0, dpos = 0, tcount = 0, tpos = 0, noneRun = 0;
static float emaD = 0, mscore = 0;
static bool movingF = false;
static int shownD = 0;
static const char* fState = "none";
static bool fPresent = false;
static int curRes = -1;           // radar gate resolution index: 0 = 0.75 m, 1 = 0.2 m, -1 unknown
static uint32_t holdUntil = 0;    // after a radar restart, ignore its empty frames until this time (ms)

static void filterReset() {
  dcount = dpos = tcount = tpos = 0;
  emaD = mscore = 0;
  movingF = false;
  shownD = 0;
}

static uint16_t medianOf(const uint16_t* a, int n) {
  uint16_t t[MAX_TAPS];
  for (int i = 0; i < n; i++) {
    int j = i;
    uint16_t v = a[i];
    while (j > 0 && t[j - 1] > v) { t[j] = t[j - 1]; j--; }
    t[j] = v;
  }
  return t[n / 2];
}

static void filterStep(const uint8_t* b) {
  uint8_t status = b[2];
  if (!status && millis() < holdUntil) return;  // radar just restarted: keep the previous presence/state
  uint16_t mvCm = b[3] | (b[4] << 8), stCm = b[6] | (b[7] << 8), detCm = b[9] | (b[10] << 8);
  uint8_t mvEn = b[5];
  noneRun = status ? 0 : noneRun + 1;
  if (noneRun >= fc.absent) {
    if (fPresent) filterReset();
    fPresent = false;
    fState = "none";
    return;
  }
  fPresent = true;
  if (status) {
    // torso = still target when there is one; otherwise the moving target; detect distance as last resort
    uint16_t d = (status & 2) ? stCm : (status & 1) ? mvCm : detCm;
    if (d == 0) d = detCm;
    int taps = min<int>(fc.taps, MAX_TAPS);
    dwin[dpos] = d;
    dpos = (dpos + 1) % taps;
    if (dcount < taps) dcount++;
    float med = medianOf(dwin, dcount);
    emaD = dcount == 1 && shownD == 0 ? med : emaD + (fc.alphaPct / 100.0f) * (med - emaD);
    if (shownD == 0 || abs((int)emaD - shownD) > fc.deadband) shownD = (int)(emaD + 0.5f);
  }
  thist[tpos] = shownD;
  tpos = (tpos + 1) % TRAVEL_WIN;
  if (tcount < TRAVEL_WIN) tcount++;
  uint16_t lo = 0xFFFF, hi = 0;
  for (int i = 0; i < tcount; i++) { lo = min(lo, thist[i]); hi = max(hi, thist[i]); }
  int trav = hi - lo;
  mscore += 0.3f * (((status & 1) ? mvEn : 0) - mscore);
  if (!movingF && mscore >= fc.moveOn && trav >= fc.travel) movingF = true;
  else if (movingF && (mscore <= fc.moveOff || trav < fc.travel / 2)) movingF = false;
  fState = movingF ? "moving" : "still";
}

static void printFilt() {
  Serial.printf("{\"type\":\"filt\",\"on\":%s,\"taps\":%u,\"alpha_pct\":%u,\"deadband_cm\":%u,\"move_on\":%u,\"move_off\":%u,\"travel_cm\":%u,\"absent_frames\":%u}\n",
                filtOn ? "true" : "false", fc.taps, fc.alphaPct, fc.deadband, fc.moveOn, fc.moveOff, fc.travel, fc.absent);
}

static void emitRadar(const uint8_t* b, size_t len, bool eng) {
  uint8_t status = b[2];
  uint16_t mvCm = b[3] | (b[4] << 8);
  uint8_t mvEn = b[5];
  uint16_t stCm = b[6] | (b[7] << 8);
  uint8_t stEn = b[8];
  uint16_t detCm = b[9] | (b[10] << 8);

  const char* state = status == 0 ? "none" : status == 1 ? "moving" : status == 2 ? "still" : "both";
  // The "detection distance" field is often 0 even with a target, so fall back to the
  // per-target distances (moving wins when both are present).
  uint16_t dist = detCm;
  if (dist == 0 && (status & 1)) dist = mvCm;
  if (dist == 0 && (status & 2)) dist = stCm;

  // state / presence / dist_cm are the filtered values (or the raw ones with `filt off`).
  bool outPresent = filtOn ? fPresent : status != 0;
  const char* outState = filtOn ? fState : state;
  unsigned outDist = filtOn ? (fPresent ? shownD : 0) : dist;

  Serial.printf(
      "{\"t\":%lu,\"type\":\"radar\",\"presence\":%s,\"state\":\"%s\",\"dist_cm\":%u,"
      "\"energy_move\":%u,\"energy_still\":%u,\"dist_move_cm\":%u,\"dist_still_cm\":%u,"
      "\"detect_cm\":%u,\"state_raw\":\"%s\",\"dist_raw_cm\":%u,\"gate_m\":%s",
      millis(), outPresent ? "true" : "false", outState, outDist, mvEn, stEn, mvCm, stCm, detCm, state, dist,
      curRes == 1 ? "0.2" : curRes == 0 ? "0.75" : "null");
  if (eng && len >= 31) {
    Serial.printf(",\"gate_move\":[");
    for (int i = 0; i < 9; i++) Serial.printf(i ? ",%u" : "%u", b[13 + i]);
    Serial.printf("],\"gate_still\":[");
    for (int i = 0; i < 9; i++) Serial.printf(i ? ",%u" : "%u", b[22 + i]);
    Serial.printf("]");
  }
  Serial.println("}");
}

static void handleDataFrame(const uint8_t* body, size_t len) {
  // body: type, 0xAA, <target data>, 0x55, 0x00
  if (len < 13 || body[1] != 0xAA || body[len - 2] != 0x55) { badFrames++; return; }
  bool eng = body[0] == 0x01;
  if (!eng && body[0] != 0x02) { badFrames++; return; }
  goodFrames++;
  filterStep(body);  // every frame, so the filter keeps its timing even when output is throttled
  uint32_t now = millis();
  if (now - lastEmit < EMIT_MIN_MS) return;
  lastEmit = now;
  emitRadar(body, len, eng);
}

static void handleCmdFrame(const uint8_t* body, size_t len) {
  if (len < 4) { badFrames++; return; }
  ackWord = body[0] | (body[1] << 8);
  ackLen = len;
  memcpy(ackBody, body, len);
  ackReady = true;
}

static void feed(uint8_t b) {
  switch (st) {
    case SYNC:
      memmove(win, win + 1, 3);
      win[3] = b;
      if (match4(win, HDR_DATA) || match4(win, HDR_CMD)) {
        frameIsCmd = match4(win, HDR_CMD);
        memcpy(fbuf, win, 4);
        fidx = 4;
        st = LEN;
      }
      break;
    case LEN:
      fbuf[fidx++] = b;
      if (fidx == 6) {
        flen = fbuf[4] | (fbuf[5] << 8);
        if (flen < 2 || flen > MAX_BODY) { badFrames++; st = SYNC; memset(win, 0, 4); }
        else st = BODY;
      }
      break;
    case BODY:
      fbuf[fidx++] = b;
      if (fidx == 6 + flen) st = TAIL;
      break;
    case TAIL:
      fbuf[fidx++] = b;
      if (fidx == 6 + flen + 4) {
        const uint8_t* tail = frameIsCmd ? TAIL_CMD : TAIL_DATA;
        if (match4(fbuf + 6 + flen, tail)) {
          if (rawOn) {
            Serial.printf("{\"t\":%lu,\"type\":\"raw\",\"hex\":\"", millis());
            printHex(fbuf, fidx);
            Serial.println("\"}");
          }
          if (frameIsCmd) handleCmdFrame(fbuf + 6, flen);
          else handleDataFrame(fbuf + 6, flen);
        } else {
          badFrames++;
        }
        st = SYNC;
        memset(win, 0, 4);
      }
      break;
  }
}

static void pumpRadar() {
  while (Serial1.available()) feed((uint8_t)Serial1.read());
}

// ---- radar commands (manual section 2.2) ----------------------------------------

static void sendCmd(uint16_t word, const uint8_t* val, size_t n) {
  uint16_t len = 2 + n;
  Serial1.write(HDR_CMD, 4);
  Serial1.write((uint8_t)(len & 0xFF));
  Serial1.write((uint8_t)(len >> 8));
  Serial1.write((uint8_t)(word & 0xFF));
  Serial1.write((uint8_t)(word >> 8));
  if (n) Serial1.write(val, n);
  Serial1.write(TAIL_CMD, 4);
  Serial1.flush();
}

// Send a command and wait for its ACK. Returns true if the radar ACKed with status 0.
static bool cmd(uint16_t word, const uint8_t* val = nullptr, size_t n = 0, uint32_t waitMs = 400) {
  ackReady = false;
  sendCmd(word, val, n);
  uint32_t t0 = millis();
  while (millis() - t0 < waitMs) {
    pumpRadar();
    if (ackReady && ackWord == (word | 0x0100)) return ackLen >= 4 && ackBody[2] == 0 && ackBody[3] == 0;
    if (ackReady) ackReady = false;  // stale ACK for another word
  }
  return false;
}

static bool cfgBegin() {
  const uint8_t v[2] = {0x01, 0x00};
  return cmd(0x00FF, v, 2);
}
static bool cfgEnd() { return cmd(0x00FE); }

static void printCfg() {
  if (!cfgBegin()) {
    Serial.println("{\"type\":\"cfg\",\"ok\":false,\"error\":\"no ACK to enable-config (radar busy or not responding)\"}");
    return;
  }
  Serial.printf("{\"t\":%lu,\"type\":\"cfg\",\"ok\":true", millis());

  if (cmd(0x00A0) && ackLen >= 12) {  // body: word(2) status(2) fwtype(2) major(2) minor(4)
    uint32_t minor = ackBody[8] | (ackBody[9] << 8) | (ackBody[10] << 16) | ((uint32_t)ackBody[11] << 24);
    Serial.printf(",\"radar_fw\":\"V%X.%02X.%08lX\"", ackBody[7], ackBody[6], (unsigned long)minor);
  }
  if (cmd(0x0061) && ackLen >= 28) {  // status(2) 0xAA N maxMove maxStill moveSens[9] stillSens[9] dur(2)
    const uint8_t* p = ackBody + 4;
    if (p[0] == 0xAA) {
      Serial.printf(",\"max_gate\":%u,\"max_move_gate\":%u,\"max_still_gate\":%u", p[1], p[2], p[3]);
      Serial.print(",\"sens_move\":[");
      for (int i = 0; i < 9; i++) Serial.printf(i ? ",%u" : "%u", p[4 + i]);
      Serial.print("],\"sens_still\":[");
      for (int i = 0; i < 9; i++) Serial.printf(i ? ",%u" : "%u", p[13 + i]);
      Serial.printf("],\"timeout_s\":%u", p[22] | (p[23] << 8));
    }
  }
  if (cmd(0x00AB) && ackLen >= 6) {
    uint16_t r = ackBody[4] | (ackBody[5] << 8);
    Serial.printf(",\"resolution_idx\":%u,\"gate_m\":%s", r, r == 1 ? "0.2" : "0.75");
  }
  Serial.println("}");
  cfgEnd();
}

// Engineering mode adds per-gate energies to every frame (needed for the radar visualisation).
static bool engOn = false;  // remembered so it can be restored after the radar reboots

static void setEngineering(bool on) {
  bool ok = cfgBegin() && cmd(on ? 0x0062 : 0x0063);
  cfgEnd();
  if (ok) engOn = on;
  Serial.printf("{\"type\":\"ack\",\"cmd\":\"eng\",\"ok\":%s,\"on\":%s}\n", ok ? "true" : "false", on ? "true" : "false");
}

// res? / res 0.2 / res 0.75: distance resolution per gate (manual 2.2.16/2.2.17: index 0 = 0.75 m, 1 = 0.2 m).
// Stored in the radar; takes effect after a radar restart, which this does for you. Engineering mode is lost on
// restart, so it is switched back on afterwards. Per-gate thresholds are not touched but should be re-calibrated.
static int readRes() {
  if (!cfgBegin()) return -1;
  int r = (cmd(0x00AB) && ackLen >= 6) ? (ackBody[4] | (ackBody[5] << 8)) : -1;
  cfgEnd();
  return r;
}

static void setRes(int idx) {
  bool ok = false;
  if (cfgBegin()) {
    uint8_t v[2] = {(uint8_t)idx, 0x00};
    ok = cmd(0x00AA, v, 2);
    if (ok) cmd(0x00A3);  // restart so it takes effect (the radar ACKs, then reboots)
    else cfgEnd();
  }
  if (ok) {
    uint32_t t0 = millis();
    while (millis() - t0 < 2500) pumpRadar();  // let it reboot
    if (engOn) setEngineering(true);
  }
  int now = ok ? readRes() : -1;
  if (now >= 0) curRes = now;
  Serial.printf("{\"type\":\"ack\",\"cmd\":\"res\",\"ok\":%s,\"resolution_idx\":%d,\"gate_m\":%s}\n", ok ? "true" : "false", now,
                now == 1 ? "0.2" : now == 0 ? "0.75" : "null");
}

// ---- adaptive resolution ---------------------------------------------------------------------------
// Start wide (0.75 m gates, sees the whole room) and switch to fine (0.2 m gates, 0-1.8 m, good at the desk) once
// someone has been closer than enterCm for 1.5 s. Go back to wide after leaveS seconds with nobody detected (fine mode
// cannot see past 1.8 m, so "absent" there can also mean "across the room"). Every switch restarts the radar and
// rewrites its flash, so: at least dwellS between switches and at most 20 switches per hour.
struct AutoRes { bool on = true; uint16_t enterCm = 160, leaveS = 20, dwellS = 30; };
static AutoRes ar;
static uint32_t arLastSwitch = 0, arEnterSince = 0, arAbsentSince = 0, arTimes[20];
static int arSwitches = 0;

static void autoResTick() {
  static uint32_t lastRun = 0;
  uint32_t now = millis();
  if (now - lastRun < 500) return;
  lastRun = now;
  if (!ar.on || now < 4000) return;
  if (curRes < 0) { curRes = readRes(); return; }
  bool close = fPresent && shownD > 0 && shownD < ar.enterCm;
  arEnterSince = close ? (arEnterSince ? arEnterSince : now) : 0;
  arAbsentSince = !fPresent ? (arAbsentSince ? arAbsentSince : now) : 0;
  if (arLastSwitch && now - arLastSwitch < ar.dwellS * 1000UL) return;
  if (arSwitches >= 20 && now - arTimes[arSwitches % 20] < 3600000UL) return;  // flash wear guard
  int want = -1;
  if (curRes == 0 && arEnterSince && now - arEnterSince > 1500) want = 1;
  else if (curRes == 1 && arAbsentSince && now - arAbsentSince > ar.leaveS * 1000UL) want = 0;
  if (want < 0) return;
  setRes(want);
  arLastSwitch = millis();
  arTimes[arSwitches % 20] = arLastSwitch;
  arSwitches++;
  arEnterSince = arAbsentSince = 0;
  holdUntil = millis() + 4000;
  noneRun = 0;
}

static void printAres() {
  Serial.printf("{\"type\":\"ares\",\"on\":%s,\"enter_cm\":%u,\"leave_s\":%u,\"dwell_s\":%u,\"switches\":%d,\"gate_m\":%s}\n",
                ar.on ? "true" : "false", ar.enterCm, ar.leaveS, ar.dwellS, arSwitches,
                curRes == 1 ? "0.2" : curRes == 0 ? "0.75" : "null");
}

// set maxgate <2-8> <timeout_s>
static void setMaxGate(int gate, uint32_t timeoutS) {
  uint8_t v[18] = {0x00, 0x00, (uint8_t)gate, 0, 0, 0, 0x01, 0x00, (uint8_t)gate, 0, 0, 0,
                   0x02, 0x00, (uint8_t)timeoutS, (uint8_t)(timeoutS >> 8), 0, 0};
  bool ok = cfgBegin() && cmd(0x0060, v, sizeof v);
  cfgEnd();
  Serial.printf("{\"type\":\"ack\",\"cmd\":\"set maxgate\",\"ok\":%s}\n", ok ? "true" : "false");
}

// set sens <gate 0-8|all> <move 0-100> <still 0-100>
static void setSens(int gate, int mv, int st2) {
  uint32_t g = gate < 0 ? 0xFFFF : gate;
  uint8_t v[18] = {0x00, 0x00, (uint8_t)g, (uint8_t)(g >> 8), 0, 0, 0x01, 0x00, (uint8_t)mv, 0, 0, 0,
                   0x02, 0x00, (uint8_t)st2, 0, 0, 0};
  bool ok = cfgBegin() && cmd(0x0064, v, sizeof v);
  cfgEnd();
  Serial.printf("{\"type\":\"ack\",\"cmd\":\"set sens\",\"ok\":%s}\n", ok ? "true" : "false");
}

// ---- USB serial commands ------------------------------------------------------------

static void hello() {
  Serial.printf("{\"type\":\"hello\",\"fw\":\"%s\",\"version\":\"%s\"}\n", FW_NAME, FW_VERSION);
}

static const char* camState() {
#ifdef WITH_USBCAM
  return usbCamOn ? "true" : "false";
#else
  return "null";
#endif
}

static void handleLine(String line) {
  line.trim();
  if (!line.length()) return;
  String lc = line;
  lc.toLowerCase();
  if (lc.startsWith("radar ")) lc = lc.substring(6);  // "radar raw on", "radar cfg?" aliases

  if (lc == "ping") {
    Serial.printf("{\"type\":\"pong\",\"t\":%lu,\"frames\":%lu,\"bad\":%lu,\"cam\":%s}\n", millis(),
                  (unsigned long)goodFrames, (unsigned long)badFrames, camState());
  } else if (lc == "hello") {
    hello();
  } else if (lc == "raw on" || lc == "raw off") {
    rawOn = lc == "raw on";
    Serial.printf("{\"type\":\"ack\",\"cmd\":\"raw\",\"on\":%s}\n", rawOn ? "true" : "false");
  } else if (lc == "filt?") {
    printFilt();
  } else if (lc == "filt on" || lc == "filt off") {
    filtOn = lc == "filt on";
    filterReset();
    printFilt();
  } else if (lc.startsWith("filt ")) {
    // filt <taps 1-31> <alpha% 1-100> <deadband cm> <move_on 0-100> <move_off 0-100> <travel cm> [absent frames]
    int t, a, d, on, off, tr, ab = fc.absent;
    int n = sscanf(lc.c_str(), "filt %d %d %d %d %d %d %d", &t, &a, &d, &on, &off, &tr, &ab);
    if (n >= 6 && t >= 1 && t <= MAX_TAPS && a >= 1 && a <= 100 && d >= 0 && d <= 100 && on >= 0 && on <= 100 &&
        off >= 0 && off <= 100 && tr >= 0 && tr <= 500 && ab >= 1 && ab <= 255) {
      fc.taps = t; fc.alphaPct = a; fc.deadband = d; fc.moveOn = on; fc.moveOff = off; fc.travel = tr; fc.absent = ab;
      filterReset();
      printFilt();
    } else {
      Serial.println("{\"type\":\"error\",\"msg\":\"usage: filt <taps 1-31> <alpha% 1-100> <deadband cm> <move_on> <move_off> <travel cm> [absent frames] | filt on|off | filt?\"}");
    }
  } else if (lc == "ares?") {
    printAres();
  } else if (lc == "ares on" || lc == "ares off") {
    ar.on = lc == "ares on";
    arEnterSince = arAbsentSince = 0;
    printAres();
  } else if (lc.startsWith("ares ")) {
    // ares <enter_cm 50-400> <leave_s 5-600> <dwell_s 10-3600>
    int e, l, d;
    if (sscanf(lc.c_str(), "ares %d %d %d", &e, &l, &d) == 3 && e >= 50 && e <= 400 && l >= 5 && l <= 600 && d >= 10 && d <= 3600) {
      ar.enterCm = e; ar.leaveS = l; ar.dwellS = d;
      printAres();
    } else {
      Serial.println("{\"type\":\"error\",\"msg\":\"usage: ares on|off | ares <enter_cm 50-400> <leave_s 5-600> <dwell_s 10-3600> | ares?\"}");
    }
  } else if (lc == "res?") {
    int r = readRes();
    if (r >= 0) curRes = r;
    Serial.printf("{\"type\":\"res\",\"resolution_idx\":%d,\"gate_m\":%s}\n", r, r == 1 ? "0.2" : r == 0 ? "0.75" : "null");
  } else if (lc == "res 0.2" || lc == "res 0.75") {
    ar.on = false;  // a manual choice switches adaptive resolution off ("ares on" turns it back on)
    setRes(lc == "res 0.2" ? 1 : 0);
  } else if (lc == "cfg?") {
    printCfg();
  } else if (lc == "eng on" || lc == "eng off") {
    setEngineering(lc == "eng on");
  } else if (lc.startsWith("set maxgate ")) {
    int g = 0; unsigned long s = 0;
    if (sscanf(lc.c_str(), "set maxgate %d %lu", &g, &s) == 2 && g >= 2 && g <= 8) setMaxGate(g, s);
    else Serial.println("{\"type\":\"error\",\"msg\":\"usage: set maxgate <2-8> <timeout_s>\"}");
  } else if (lc.startsWith("set sens ")) {
    char gs[8]; int m = 0, s = 0;
    if (sscanf(lc.c_str(), "set sens %7s %d %d", gs, &m, &s) == 3 && m >= 0 && m <= 100 && s >= 0 && s <= 100) {
      int g = strcmp(gs, "all") == 0 ? -1 : atoi(gs);
      if (g >= -1 && g <= 8) { setSens(g, m, s); return; }
    }
    Serial.println("{\"type\":\"error\",\"msg\":\"usage: set sens <0-8|all> <move 0-100> <still 0-100>\"}");
  } else if (lc == "wifi?") {
#ifdef WITH_CAM
    printWifi();
#else
    Serial.println("{\"type\":\"wifi\",\"ok\":false,\"msg\":\"this firmware has no Wi-Fi\"}");
#endif
#ifdef WITH_USBCAM
  } else if (lc == "cam on" || lc == "cam off") {
    usbCamSet(lc == "cam on");
  } else if (lc.startsWith("cam res ")) {
    usbCamRes(lc.substring(8));
  } else if (lc.startsWith("cam ") && usbCamTune(lc)) {
  } else if (lc == "snap chunk") {
    usbSnapChunked();
  } else if (lc == "snap") {
    usbSnap();
  } else if (micCommand(lc)) {
#else
  } else if (lc == "snap") {
    Serial.println("{\"type\":\"error\",\"msg\":\"no USB camera in this firmware\"}");
#endif
  } else {
    Serial.printf("{\"type\":\"error\",\"msg\":\"unknown command\",\"help\":\"ping|hello|raw on|raw off|cfg?|eng on|eng off|set maxgate N S|set sens G M S|res?|res 0.2|res 0.75|ares?|ares on|off|ares ENTER LEAVE DWELL|filt?|filt on|off|filt T A D ON OFF TRAVEL|wifi?|cam on|cam off|cam res qvga|vga|svga|cam fps N|cam q N|cam bright N|cam contrast N|snap|snap chunk|mic on|off|mic?|mic debug on|off|mic thr P R|mic gap MIN MAX|mic rise R10 SEP|mic stream on|off\"}\n");
  }
}

void setup() {
  Serial.begin(115200);  // USB CDC; baud is ignored
  uint32_t t0 = millis();
  while (!Serial && millis() - t0 < 2000) delay(10);
  Serial1.setRxBufferSize(1024);
  Serial1.begin(RADAR_BAUD, SERIAL_8N1, RADAR_RX, RADAR_TX);
  Serial.setTxTimeoutMs(200);  // never wedge the radar loop if the host stops reading
  hello();
#ifdef WITH_CAM
  camBegin();
#endif
#ifdef WITH_USBCAM
  micSet(true);  // knock detector runs from boot; only {"type":"tap"} events leave the device
#endif
}

void loop() {
  pumpRadar();
  autoResTick();
#ifdef WITH_USBCAM
  usbCamLoop();
  micLoop();
#endif
#ifdef WITH_CAM
  camLoop();
#endif
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') { handleLine(line); line = ""; }
    else if (line.length() < 80) line += c;
  }
}
