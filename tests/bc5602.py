"""Holtek BC5602 (inside the BM5602-60-1 module) over Linux spidev. Stdlib only (fcntl + ctypes), no extra packages.

Protocol and register map are from Holtek's BC5602 datasheet Rev 1.20 (https://www.holtek.com/webapi/116711/BC5602v120.pdf):
  command byte  01 A5..A0 write control register | 11 A5..A0 read control register | 0x9F read chip version (3 bytes)
  SPI mode 0 (write data latched on the rising SCK edge, read data changes on the falling edge), up to 8 Mbps.
  3-wire: CSN, SCK, SDIO (bidirectional). 4-wire: data out on a GIO pin once IO1/IO2 select SDO.
Approach credit: the BenQ ScreenBar Halo 2 project (github.com/kuzmin-no/BenQ_ScreenBar_HALO_2_HA_integration) showed that a
Pico/ESP32 drives this chip with SDO on a GIO pin; this file is written from the datasheet, not copied from it (that
project has no licence).

READ-ONLY by default. write_reg() exists but only the callers that ask for confirmation use it. Nothing here transmits.
"""
import ctypes, fcntl, os, struct

SPI_IOC_WR_MODE, SPI_IOC_WR_MAX_SPEED_HZ, SPI_IOC_WR_BITS = 0x40016B01, 0x40046B04, 0x40016B03
SPI_MODE_0, SPI_3WIRE = 0x00, 0x10
CMD_WRITE, CMD_READ, CMD_CHIP_VERSION = 0x40, 0xC0, 0x9F

# Common-bank registers and their power-on (reset) values, straight from the datasheet register tables.
REGS = {
    0x00: ("CFG1", 0x00), 0x01: ("RC1", 0x90), 0x03: ("MASK", 0x00), 0x04: ("IRQ1", 0x0E), 0x05: ("STATUS", 0x11),
    0x06: ("IO1", 0x40), 0x07: ("IO2", 0x00), 0x08: ("IO3", 0x7F), 0x09: ("PKT1", 0x20), 0x0A: ("PKT2", 0x36),
    0x0B: ("PKT3", 0x00), 0x0C: ("PKT4", 0x00), 0x10: ("RFCH", 0x02), 0x11: ("DM1", 0xC0), 0x13: ("RT1", 0x03),
    0x14: ("RT2", 0x00), 0x15: ("CE", 0x00),
}
# Volatile registers that legitimately change on their own: do not judge the signature on these.
VOLATILE = {0x01, 0x04, 0x05, 0x0C, 0x14}


class XFER(ctypes.Structure):                  # struct spi_ioc_transfer (32 bytes)
    _fields_ = [("tx_buf", ctypes.c_uint64), ("rx_buf", ctypes.c_uint64), ("len", ctypes.c_uint32), ("speed_hz", ctypes.c_uint32),
                ("delay_usecs", ctypes.c_uint16), ("bits_per_word", ctypes.c_uint8), ("cs_change", ctypes.c_uint8),
                ("tx_nbits", ctypes.c_uint8), ("rx_nbits", ctypes.c_uint8), ("word_delay_usecs", ctypes.c_uint8), ("pad", ctypes.c_uint8)]


class BC5602:
    def __init__(self, bus=0, cs=0, three_wire=True, speed_hz=1_000_000):
        self.fd = os.open(f"/dev/spidev{bus}.{cs}", os.O_RDWR)
        self.speed, self.three_wire = speed_hz, three_wire
        fcntl.ioctl(self.fd, SPI_IOC_WR_MODE, struct.pack("B", SPI_MODE_0 | (SPI_3WIRE if three_wire else 0)))
        fcntl.ioctl(self.fd, SPI_IOC_WR_BITS, struct.pack("B", 8))
        fcntl.ioctl(self.fd, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("I", speed_hz))

    def _msg(self, tx, nread):
        """One chip-select cycle: send `tx`, then read `nread` bytes. 3-wire = two half-duplex transfers; 4-wire = one full-duplex."""
        txb = ctypes.create_string_buffer(bytes(tx) + (b"\0" * (0 if self.three_wire else nread)), len(tx) + (0 if self.three_wire else nread))
        rxb = ctypes.create_string_buffer(max(1, len(tx) + nread))
        if self.three_wire:
            x = (XFER * (2 if nread else 1))()
            x[0].tx_buf, x[0].len, x[0].speed_hz = ctypes.addressof(txb), len(tx), self.speed
            if nread: x[1].rx_buf, x[1].len, x[1].speed_hz = ctypes.addressof(rxb), nread, self.speed
            n = len(x)
        else:
            x = (XFER * 1)(); x[0].tx_buf, x[0].rx_buf, x[0].len, x[0].speed_hz = ctypes.addressof(txb), ctypes.addressof(rxb), len(tx) + nread, self.speed; n = 1
        fcntl.ioctl(self.fd, (1 << 30) | ((32 * n) << 16) | (0x6B << 8) | 0, x)
        raw = rxb.raw
        return raw[:nread] if self.three_wire else raw[len(tx):len(tx) + nread]

    def chip_version(self):
        return self._msg([CMD_CHIP_VERSION], 3)          # 3 bytes; the datasheet gives no expected value

    def read_reg(self, addr):
        return self._msg([CMD_READ | (addr & 0x3F)], 1)[0]

    def write_reg(self, addr, value):
        """A register WRITE. Callers must have asked the user first.
        RC1 bit 0 is RSTLL (core logic reset). Setting it leaves the analog side needing a full power cycle (found the hard way:
        calibration and RX stop working), so it can never be written from here."""
        if addr == 0x01 and (value & 0x01):
            raise ValueError("refusing to set RC1 bit 0 (RSTLL, core logic reset): it needs a full power cycle to recover")
        self._msg([CMD_WRITE | (addr & 0x3F), value & 0xFF], 0)

    def dump(self):
        return {a: self.read_reg(a) for a in REGS}


def signature(dump):
    """(matches, total, mismatches): compare the non-volatile registers with their datasheet power-on values."""
    bad = [(a, REGS[a][0], v, REGS[a][1]) for a, v in dump.items() if a not in VOLATILE and v != REGS[a][1]]
    total = sum(1 for a in dump if a not in VOLATILE)
    return total - len(bad), total, bad


# ---- radio bring-up (datasheet Rev 1.20): strobes, banks, recommended RF settings, address, FIFOs --------------------------
STROBE = dict(reset=0x08, flush_tx=0x09, deep_sleep=0x0A, middle_sleep=0x0B, light_sleep=0x0C, standby=0x0D, tx=0x0E, rx=0x8E, flush_rx=0x89)
# Recommended initial values (datasheet): common bank 0Dh/0Fh/16h-18h, bank 1, bank 2. Bank registers share addresses 20h-3Fh.
REC_COMMON = {0x0D: 0x20, 0x0F: 0x14, 0x16: 0x66, 0x17: 0xAA, 0x18: 0x45}
REC_BANK1 = {0x20: 0x0C, 0x21: 0x03, 0x23: 0x10, 0x25: 0xCC, 0x26: 0x4C, 0x27: 0x80}
REC_BANK2 = {0x28: 0xA0, 0x2D: 0x18, 0x2E: 0xEC, 0x36: 0x03, 0x38: 0x0A, 0x39: 0x12, 0x3B: 0x94, 0x3C: 0x43}
# bank 0 control registers
R_CFG1, R_MASK, R_IRQ1, R_STATUS, R_IO1, R_PKT1, R_RFCH, R_DM1, R_RT1, R_CE = 0x00, 0x03, 0x04, 0x05, 0x06, 0x09, 0x10, 0x11, 0x13, 0x15
B0_OM, B0_CFO1, B0_STA1, B0_RSSI1, B0_RSSI2, B0_RSSI3, B0_DPL1, B0_DPL2, B0_RXPW0, B0_ENAA, B0_PEN = 0x20, 0x21, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2B, 0x2C, 0x32, 0x37


class NoAnswer(Exception):
    """A read came back as all ones: the chip is not driving the data line (4-wire without IO1 set, or no power)."""


def _rmw(self, addr, clear=0, setb=0):
    """Read-modify-write that refuses to write junk back if the read did not come from the chip."""
    v = self.read_reg(addr)
    if v == 0xFF and addr not in (R_CE,) and self.read_reg(addr) == 0xFF and self.read_reg(R_CFG1 if addr != R_CFG1 else R_PKT1) == 0xFF:
        raise NoAnswer(f"register 0x{addr:02X} reads 0xFF three times: the chip is not answering")
    self.write_reg(addr, (v & ~clear) | setb)
    return v


def _strobe(self, name): self._msg([STROBE[name]], 0)
def _set_bank(self, n): self.rmw(R_CFG1, clear=0x03, setb=n & 3)
def _wake(self, timeout=0.3):
    """Light Sleep strobe, then wait for the crystal-ready flag (RC1 bit 5). Coming out of Deep Sleep the crystal can take a while,
    and VCO calibration silently does nothing until it is up."""
    import time
    self.strobe("light_sleep")
    t0 = time.time()
    while time.time() - t0 < timeout:
        if (self.read_reg(0x01) >> 5) & 1: return time.time() - t0
    return None
def _init_rf(self):
    """Datasheet recommended settings. Leaves bank 0 selected and the chip in Light Sleep. Writes configuration only; never transmits."""
    self.wake()
    for a, v in REC_COMMON.items(): self.write_reg(a, v)
    self.set_bank(1)
    for a, v in REC_BANK1.items(): self.write_reg(a, v)
    self.set_bank(2)
    for a, v in REC_BANK2.items(): self.write_reg(a, v)
    self.set_bank(0)
def _calibrate(self, timeout=0.05, tries=6):
    """VCO calibration (Light Sleep only, crystal must be ready): set ACAL_EN and wait for hardware to clear it; retry if it hangs."""
    import time
    for _ in range(tries):
        if self.wake() is None: continue
        self.write_reg(B0_OM, 0x08)
        end = time.time() + timeout
        while time.time() < end:
            if not self.read_reg(B0_OM) & 0x08: return True
        self.write_reg(B0_OM, 0x00)
    return False
def _write_addr(self, lsb_first):
    """Sync word / PTX address (3-5 bytes). The datasheet transmits the address MSByte first; bytes are written LSByte first."""
    self._msg([0x10] + list(lsb_first), 0)
def _read_addr(self):
    return self._msg([0x90], 5)
def _rssi_db(self):
    """Real-time RSSI as a negative dB-ish value (RSSI_NEGDB): smaller number = stronger signal."""
    return self.read_reg(B0_RSSI2)
def _read_rx_fifo(self, n): return self._msg([0xBF], n)

BC5602.rmw = _rmw
BC5602.wake = _wake
BC5602.strobe, BC5602.set_bank, BC5602.init_rf, BC5602.calibrate = _strobe, _set_bank, _init_rf, _calibrate
BC5602.write_addr, BC5602.read_addr, BC5602.rssi, BC5602.read_rx_fifo = _write_addr, _read_addr, _rssi_db, _read_rx_fifo


def setup_rx(r, channel=5, sync_lsb_first=(0x55, 0x0F, 0x0A), static_len=14, rate="125k"):
    """RECEIVE-only configuration: PRM_RX=1 (receiver role), Auto-ACK off (so nothing is ever sent back), dynamic payload off,
    CRC off, static payload length. 3-byte sync (AW=01). Then Standby -> RX strobe. This cannot transmit."""
    r.init_rf()
    r.write_reg(R_RFCH, channel)
    r.calibrate()
    sdr = {"500k": 0b000, "250k": 0b001, "125k": 0b010}[rate]
    r.write_reg(R_DM1, (0b01 << 6) | sdr)                       # AW=01 -> 3-byte sync word
    r.rmw(R_MASK, setb=0x01)                                     # PRM_RX = 1: receiver role
    r.write_reg(R_PKT1, 0x00)                                    # CRC off
    r.set_bank(0)
    r.write_reg(B0_ENAA, 0x00)                                   # no Auto-ACK on any pipe: the radio never answers
    r.write_reg(B0_DPL1, 0x00); r.write_reg(B0_DPL2, 0x00)       # static payload length
    r.write_reg(B0_RXPW0, static_len & 0x3F)
    r.write_reg(B0_PEN, 0x01)                                    # pipe 0 only
    r.write_addr(sync_lsb_first)
    r.strobe("flush_rx")
    r.strobe("rx")                                               # RX mode (sets CE automatically)
