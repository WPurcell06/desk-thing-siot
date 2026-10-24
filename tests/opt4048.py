"""OPT4048 tristimulus colour sensor (I2C 0x44). Register map and CIE matrix verified against
Adafruit_OPT4048 (https://github.com/adafruit/Adafruit_OPT4048); device ID 0x0821 confirmed on this bench.
Needs python3-smbus2 (apt) on the Pi."""
import time
from smbus2 import SMBus, i2c_msg

REG_CH0, REG_CONFIG, REG_STATUS, REG_ID = 0x00, 0x0A, 0x0C, 0x11
DEVICE_ID = 0x0821
# range 12 = auto, conversion time 8 = 100 ms, mode 3 = continuous
CONFIG = (12 << 10) | (8 << 6) | (3 << 4)
M = [(2.34892992e-04, -1.89652390e-05, 1.20811684e-05),   # ch0 -> X, Y, Z
     (4.07467441e-05, 1.98958202e-04, -1.58848115e-05),   # ch1
     (9.28619404e-05, -1.69739553e-05, 6.74021520e-04),   # ch2
     (0.0, 0.0, 0.0)]                                     # ch3 (broadband W, not used for XYZ)
LUX_FROM_CH1 = 2.15e-3


class OPT4048:
    def __init__(self, bus=1, addr=0x44):
        self.bus, self.addr = SMBus(bus), addr

    def _rd16(self, reg):
        d = self.bus.read_i2c_block_data(self.addr, reg, 2)
        return (d[0] << 8) | d[1]          # device sends MSB first

    def _wr16(self, reg, v):
        self.bus.write_i2c_block_data(self.addr, reg, [v >> 8, v & 0xFF])

    def device_id(self):
        return self._rd16(REG_ID) & 0x0FFF

    def begin(self):
        self._wr16(REG_CONFIG, CONFIG)

    def raw_channels(self):
        b = self.bus.read_i2c_block_data(self.addr, REG_CH0, 16)
        ch = []
        for i in range(4):
            e = b[4 * i] >> 4
            mant = (((b[4 * i] & 0xF) << 8 | b[4 * i + 1]) << 8) | b[4 * i + 2]
            ch.append(mant << e)
        return ch

    def read(self):
        """One reading: raw ADC codes, lux, CIE x/y and CCT (McCamy). x/y/cct are None in the dark."""
        ch = self.raw_channels()
        X, Y, Z = (sum(ch[i] * M[i][k] for i in range(4)) for k in range(3))
        s = X + Y + Z
        r = {"ch": ch, "lux": ch[1] * LUX_FROM_CH1, "x": None, "y": None, "cct": None}
        if s > 0:
            x, y = X / s, Y / s
            r["x"], r["y"] = x, y
            if 0.1858 - y != 0:
                n = (x - 0.3320) / (0.1858 - y)
                r["cct"] = 437 * n ** 3 + 3601 * n ** 2 + 6861 * n + 5517
        return r
