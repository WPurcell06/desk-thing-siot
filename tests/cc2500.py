"""TI CC2500 (2.4 GHz transceiver on the 247geek breakout) over Linux spidev, 4-wire. Stdlib only.

Header byte: bit7 = read, bit6 = burst, bits5..0 = address. Status registers (0x30..0x3D) must be read with the burst bit set.
Strobes are single header bytes (0x30..0x3D). SPI mode 0, the chip returns its status byte while the header is clocked in.
Register defaults are from TI's CC2500 datasheet (SWRS040).

Reads are free. write_config() and strobe() serve the receive-only sniffer; the strobe whitelist has no STX/SFSTXON. Transmitting needs the
separate Transmitter helpers at the bottom (write_tx_fifo, start_tx), which only halo2_tx.py calls, after a typed confirmation.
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
STROBES = {"reset": 0x30, "cal": 0x33, "rx": 0x34, "idle": 0x36, "flush_rx": 0x3A, "flush_tx": 0x3B}   # deliberately no TX strobe: see start_tx()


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


# ---- BC5602 packet frames (the ScreenBar Halo link): preamble(8) address(32) PCF(9 = length 6, PID 2, NO_ACK 1) payload CRC(16)
# CRC-CCITT, polynomial 0x1021, start value 0xFFFF, over address + PCF + payload bits (BC5602 datasheet Rev 1.20; confirmed on 27 of 28 captured frames).

def crc16_ccitt(bits, init=0xFFFF):
    c = init
    for b in bits:
        top = ((c >> 15) & 1) ^ int(b)
        c = (c << 1) & 0xFFFF
        if top: c ^= 0x1021
    return c


def _preamble(address): return "01010101" if address[0] & 0x80 == 0 else "10101010"      # picked by the first transmitted address bit


def build_frame_bits(address, pid, no_ack, payload):
    if not 0 <= len(payload) <= 32: raise ValueError("payload is 0..32 bytes")
    body = bits_of(address) + f"{len(payload):06b}{pid & 3:02b}{1 if no_ack else 0}" + bits_of(payload)
    return _preamble(address) + body + f"{crc16_ccitt(body):016b}"


def parse_frames(data, address, need_preamble=True):
    """Find complete frames for `address` anywhere in a raw bit stream (bytes), at every bit offset. Returns dicts with crc_ok.
    need_preamble=False matches the 32 address bits alone: the first bits of a reply are often damaged while the receiver settles, and the CRC
    (over address + PCF + payload) vouches for the frame anyway. That is how the lamp's state replies were finally found."""
    s, a = bits_of(data), bits_of(address)
    pat, out = (_preamble(address) + a) if need_preamble else a, []
    skip = 8 if need_preamble else 0
    i = s.find(pat)
    while i != -1:
        j = i + skip + 32
        if len(s) >= j + 9:
            n = int(s[j:j + 6], 2)
            end = j + 9 + 8 * n + 16
            if n <= 32 and end <= len(s):
                body = s[i + skip:j + 9 + 8 * n]
                out.append({"bit": i, "len": n, "pid": int(s[j + 6:j + 8], 2), "no_ack": s[j + 8] == "1",
                            "payload": int(s[j + 9:j + 9 + 8 * n], 2).to_bytes(n, "big") if n else b"", "crc_ok": crc16_ccitt(body) == int(s[end - 16:end], 2)})
        i = s.find(pat, i + 1)
    return out


def pack_for_tx(frame_bits):
    """CC2500 sends its own 0xAA preamble, a 16-bit sync word, then whole bytes. Use the frame's first 16 bits (preamble + address byte 0)
    as the sync word, so what follows the 0xAA fill is exactly the BC5602 frame (and the same sync word catches the lamp's ACK)."""
    rest = frame_bits[16:]; rest += "0" * (-len(rest) % 8)
    return int(frame_bits[:16], 2), int(rest, 2).to_bytes(len(rest) // 8, "big")


class Transmitter:
    """The only place a transmission can start. Mix this into a CC2500 and call start_tx() after the user has confirmed."""
    def write_patable(self, value): self._msg([0x3E, value & 0xFF], 0)
    def write_tx_fifo(self, data):
        if not 1 <= len(data) <= 63: raise ValueError("TX FIFO is 1..63 bytes")
        self._msg([0x7F, *data], 0)
    def start_tx(self): self._msg([0x35], 0)


def bits_to_bytes(bits):
    bits = bits + "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""
