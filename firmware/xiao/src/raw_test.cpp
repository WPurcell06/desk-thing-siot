// Raw sanity test: read the radar UART on D2/D3 at 256000 baud and hex-dump it.
// If no bytes arrive for 3 s, swap which pin is RX and which is TX.
#include <Arduino.h>

static const uint32_t RADAR_BAUD = 256000;
static const uint32_t SWAP_MS = 3000;

static bool d2IsRx = true;  // true: RX=D2, TX=D3
static uint32_t lastRx = 0, lastSwap = 0;
static uint32_t total = 0;
static uint8_t hist[4];
static uint8_t line[96];
static size_t n = 0;

static void openUart() {
  Serial1.end();
  int rx = d2IsRx ? D2 : D3;
  int tx = d2IsRx ? D3 : D2;
  Serial1.begin(RADAR_BAUD, SERIAL_8N1, rx, tx);
  Serial.printf("\n# UART open: RX=%s TX=%s @ %u\n", d2IsRx ? "D2" : "D3",
                d2IsRx ? "D3" : "D2", RADAR_BAUD);
  lastSwap = millis();
  total = 0;
}

static void flush() {
  for (size_t i = 0; i < n; i++) Serial.printf("%02X ", line[i]);
  Serial.println();
  n = 0;
}

void setup() {
  Serial.begin(115200);
  delay(1500);
  Serial.println("# raw radar test (frames: data F4F3F2F1..F8F7F6F5, cmd FDFCFBFA..04030201)");
  openUart();
}

void loop() {
  while (Serial1.available()) {
    uint8_t b = Serial1.read();
    lastRx = millis();
    total++;
    memmove(hist, hist + 1, 3);
    hist[3] = b;
    // a new data frame starts on its header: break the line before it
    if (hist[0] == 0xF4 && hist[1] == 0xF3 && hist[2] == 0xF2 && hist[3] == 0xF1) {
      n = n >= 3 ? n - 3 : 0;
      if (n) flush();
      line[n++] = 0xF4; line[n++] = 0xF3; line[n++] = 0xF2; line[n++] = 0xF1;
      continue;
    }
    line[n++] = b;
    bool tail = (hist[0] == 0xF8 && hist[1] == 0xF7 && hist[2] == 0xF6 && hist[3] == 0xF5) ||
                (hist[0] == 0x04 && hist[1] == 0x03 && hist[2] == 0x02 && hist[3] == 0x01);
    if (tail || n >= sizeof(line) - 1) flush();
  }
  if (total == 0 && millis() - lastSwap > SWAP_MS) {
    Serial.println("# no bytes in 3 s, swapping RX/TX");
    d2IsRx = !d2IsRx;
    openUart();
  }
}
