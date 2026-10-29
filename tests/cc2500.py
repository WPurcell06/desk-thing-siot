"""TI CC2500 (2.4 GHz transceiver on the 247geek breakout) over Linux spidev, 4-wire. Stdlib only.

Header byte: bit7 = read, bit6 = burst, bits5..0 = address. Status registers (0x30..0x3D) must be read with the burst bit set.
Strobes are single header bytes (0x30..0x3D). SPI mode 0, the chip returns its status byte while the header is clocked in.
Register defaults are from TI's CC2500 datasheet (SWRS040).

READ-ONLY: nothing here writes a register, sends a strobe or transmits.
"""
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
