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
        """A register WRITE. Callers must have asked the user first."""
        self._msg([CMD_WRITE | (addr & 0x3F), value & 0xFF], 0)

    def dump(self):
        return {a: self.read_reg(a) for a in REGS}


def signature(dump):
    """(matches, total, mismatches): compare the non-volatile registers with their datasheet power-on values."""
    bad = [(a, REGS[a][0], v, REGS[a][1]) for a, v in dump.items() if a not in VOLATILE and v != REGS[a][1]]
    total = sum(1 for a in dump if a not in VOLATILE)
    return total - len(bad), total, bad
