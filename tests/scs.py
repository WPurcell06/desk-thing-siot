"""Waveshare SC09 / Feetech SCS-series serial bus servo, half-duplex TTL.
Protocol from Waveshare's Communication Protocol User Manual + SCS memory table:
  packet   FF FF | ID | LEN (=params+2) | INSTR | params... | CHK = ~(ID+LEN+INSTR+params) & 0xFF
  SC09 (potentiometer series) two-byte values are HIGH byte first.
  PING 0x01, READ 0x02 (addr, n), WRITE 0x03 (addr, data...).
  0x05 ID, 0x06 baud code (0 = 1 Mbps), 0x28 torque switch, 0x2A target pos(2) time(2) speed(2),
  0x38 position(2) speed(2) load(2) voltage(1, 0.1 V) temperature(1, C).
The data line is shared TX/RX, so everything we send also comes back as an echo; it is stripped here."""
import os, select, termios, time, tty

PING, READ, WRITE = 0x01, 0x02, 0x03
def _baud(b):
    return getattr(termios, f"B{b}")  # Linux only: B1000000 etc.


def packet(sid, instr, params=()):
    body = [sid, len(params) + 2, instr, *params]
    return bytes([0xFF, 0xFF, *body, (~sum(body)) & 0xFF])


class SCS:
    def __init__(self, port="/dev/serial0", baud=1000000):
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        a = termios.tcgetattr(self.fd)
        a[4] = a[5] = _baud(baud)                         # ispeed, ospeed
        a[2] |= termios.CLOCAL | termios.CREAD
        termios.tcsetattr(self.fd, termios.TCSANOW, a)
        self.echo_seen = None

    def _xfer(self, pkt, timeout=0.04):
        termios.tcflush(self.fd, termios.TCIFLUSH)
        os.write(self.fd, pkt)
        buf, end = b"", time.time() + timeout
        while time.time() < end:
            if select.select([self.fd], [], [], 0.005)[0]:
                try:
                    buf += os.read(self.fd, 256)
                except BlockingIOError:          # select said readable but there was nothing (UART race): just try again
                    continue
                # stop early once we have the echo plus a complete reply
                rest = buf[len(pkt):] if buf.startswith(pkt) else buf
                if rest[:2] == b"\xff\xff" and len(rest) > 3 and len(rest) >= rest[3] + 4:
                    break
        self.echo_seen = buf.startswith(pkt)
        return buf[len(pkt):] if self.echo_seen else buf

    @staticmethod
    def _parse(buf, sid):
        """Return (error_byte, params) for a valid reply from `sid`, else None."""
        i = buf.find(b"\xff\xff")
        while i >= 0 and i + 4 <= len(buf):
            rid, ln = buf[i + 2], buf[i + 3]
            end = i + 4 + ln
            if end <= len(buf) and rid == sid:
                body = buf[i + 2:end - 1]
                if (~sum(body)) & 0xFF == buf[end - 1]:
                    return buf[i + 4], buf[i + 5:end - 1]
            i = buf.find(b"\xff\xff", i + 1)
        return None

    def ping(self, sid):
        r = self._parse(self._xfer(packet(sid, PING), 0.02), sid)
        return r is not None

    def read(self, sid, addr, n):
        r = self._parse(self._xfer(packet(sid, READ, [addr, n])), sid)
        return r[1] if r and len(r[1]) == n else None

    def write(self, sid, addr, data):
        return self._parse(self._xfer(packet(sid, WRITE, [addr, *data])), sid) is not None

    def telemetry(self, sid):
        d = self.read(sid, 0x38, 8)
        if not d: return None
        sgn = lambda v, bit: -(v & (bit - 1)) if v & bit else v
        return {"pos": ((d[0] << 8) | d[1]) & 0x3FF, "speed": sgn((d[2] << 8) | d[3], 0x8000),
                "load": sgn((d[4] << 8) | d[5], 0x400), "volts": d[6] / 10, "temp": d[7]}

    def move(self, sid, pos, speed=100):
        """Torque on, go to `pos` (0-1023) at `speed` steps/s. Holds the current position first so the servo
        can't jump to a stale target when torque comes on."""
        t = self.telemetry(sid)
        if t:
            self.write(sid, 0x2A, [t["pos"] >> 8, t["pos"] & 0xFF, 0, 0, speed >> 8, speed & 0xFF])
        self.write(sid, 0x28, [1])
        return self.write(sid, 0x2A, [pos >> 8, pos & 0xFF, 0, 0, speed >> 8, speed & 0xFF])

    def torque_off(self, sid):
        return self.write(sid, 0x28, [0])

    def release(self, sid, limit=1000, tries=6):
        """Make the servo safe: torque off and the torque limit restored. Retries, because this must not fail silently."""
        ok_t = ok_l = False
        for _ in range(tries):
            try:
                ok_t = ok_t or self.write(sid, 0x28, [0])
                ok_l = ok_l or self.write(sid, 0x10, [(limit >> 8) & 0xFF, limit & 0xFF])
            except OSError:
                pass
            if ok_t and ok_l: break
            time.sleep(0.02)
        return ok_t, ok_l
