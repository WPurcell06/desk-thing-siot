"""TI CC2500 (2.4 GHz transceiver on the 247geek breakout) over Linux spidev, 4-wire. Stdlib only.

Header byte: bit7 = read, bit6 = burst, bits5..0 = address. Status registers (0x30..0x3D) must be read with the burst bit set.
Strobes are single header bytes (0x30..0x3D). SPI mode 0, the chip returns its status byte while the header is clocked in.
Register defaults are from TI's CC2500 datasheet (SWRS040).

Reads are free. write_config() and strobe() exist for the receive-only sniffer; the strobe whitelist has no STX/SFSTXON and nothing
here ever loads the TX FIFO, so this module cannot transmit.
"""
import collections
from bc5602 import BC5602 as _Spi

PARTNUM, VERSION, RSSI, MARCSTATE = 0x30, 0x31, 0x34, 0x35
SNOP = 0x3D

# config register -> (name, power-on value). Only registers that are the same on every CC2500 and CC1101 are listed.
DEFAULTS = {0x00: ("IOCFG2", 0x29), 0x01: ("IOCFG1", 0x2E), 0x02: ("IOCFG0", 0x3F), 0x03: ("FIFOTHR", 0x07),
            0x04: ("SYNC1", 0xD3), 0x05: ("SYNC0", 0x91), 0x06: ("PKTLEN", 0xFF), 0x07: ("PKTCTRL1", 0x04),
            0x08: ("PKTCTRL0", 0x45), 0x09: ("ADDR", 0x00), 0x0A: ("CHANNR", 0x00)}

STATES = ["IDLE", "RX", "TX", "FSTXON", "CALIBRATE", "SETTLING", "RXFIFO_OVERFLOW", "TXFIFO_UNDERFLOW"]


class CC2500(_Spi):
    def __init__(self, bus=0, cs=0, speed_hz=500_000):
        super().__init__(bus, cs, three_wire=False, speed_hz=speed_hz)

    def read_config(self, addr): return self._msg([0x80 | addr], 1)[0]
    def read_status(self, addr): return self._msg([0xC0 | addr], 1)[0]          # status registers need the burst bit
    def status_byte(self): return self._msg([0x80 | SNOP], 1)[0]                # SNOP: no-op, returns the chip status byte

    def write_config(self, addr, val):
        if not 0x00 <= addr <= 0x2E: raise ValueError(f"not a config register: 0x{addr:02X}")
        self._msg([addr, val & 0xFF], 0)

    def strobe(self, name): self._msg([STROBES[name]], 0)
    def rxbytes(self): return self.read_status(RXBYTES)
    def read_fifo(self, n): return self._msg([0xFF], n)                         # burst read of the RX FIFO


RXBYTES = 0x3B
STROBES = {"reset": 0x30, "cal": 0x33, "rx": 0x34, "idle": 0x36, "flush_rx": 0x3A}   # deliberately no TX strobes


def rssi_dbm(raw):
    v = raw - 256 if raw >= 128 else raw
    return v / 2 - 72


def bits_of(data): return "".join(f"{x:08b}" for x in data)


def find_addresses(data, skip_bits=16):
    """Packet starts hiding in a captured byte stream: a preamble (10101010 or 01010101) followed by 32 address bits whose first
    bit continues the alternation. The stream is bit- not byte-aligned after any gap, so search every bit offset.
    Returns hex strings (4 bytes, in on-air order). Noise produces some; a real address repeats across captures."""
    bits, out = bits_of(data), []
    for p in range(skip_bits, len(bits) - 39):
        pre = bits[p:p + 8]
        if pre in ("10101010", "01010101") and bits[p + 8] != pre[-1]:
            out.append(int(bits[p + 8:p + 40], 2).to_bytes(4, "big").hex())
    return out


def tally(captures, skip_bits=16):
    c = collections.Counter()
    for d in captures: c.update(set(find_addresses(d, skip_bits)))                  # once per capture
    return c.most_common(5)


def decode_burst(data, pattern=bytes([0x0A, 0x0F, 0x55]), pattern_offset_bits=40, tolerate=0):
    """Software sync on a raw demodulated burst. Look for the known payload stretch (default 0A 0F 55 = back 10% then 3925 K, which
    starts 40 bits into the 10-byte payload) at every bit offset, in both polarities. A packet is preamble(8) address(32) PCF(9)
    payload(80) CRC(16), so the address sits 81..49 bits before the stretch. A hit is 'valid' when the 8 bits before the address
    alternate and the address then continues the alternation. Returns a list of dicts."""
    want = bits_of(pattern); n = len(want); hits = []
    for inverted in (False, True):
        s = bits_of(data)
        if inverted: s = "".join("1" if c == "0" else "0" for c in s)
        for k in range(0, len(s) - n + 1):
            if sum(a != b for a, b in zip(s[k:k + n], want)) > tolerate: continue
            h = {"bit": k, "inverted": inverted, "valid": False, "addr": None, "pcf": None}
            a0 = k - pattern_offset_bits - 9 - 32
            if a0 >= 8:
                pre, addr = s[a0 - 8:a0], s[a0:a0 + 32]
                h["valid"] = pre in ("10101010", "01010101") and addr[0] != pre[-1]
                h["addr"] = int(addr, 2).to_bytes(4, "big").hex()
                h["pcf"] = s[a0 + 32:a0 + 41]
                h["pre"] = pre
            hits.append(h)
    return hits


def longest_alternation(data):
    s, best, run = bits_of(data), 1, 1
    for i in range(1, len(s)):
        run = run + 1 if s[i] != s[i - 1] else 1
        best = max(best, run)
    return best
