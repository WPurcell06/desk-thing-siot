"""Shared helpers for the bench test scripts (stdlib only, no GUI)."""
import atexit, glob, json, os, select, struct, subprocess, sys, termios, time, tty, tomllib

BOLD, GREEN, RED, AMBER, DIM, END = "\033[1m", "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    BOLD = GREEN = RED = AMBER = DIM = END = ""


def config():
    path = os.environ.get("BENCH_CONFIG") or next(
        (p for p in (os.path.expanduser("~/bench/bench.toml"), os.path.join(os.path.dirname(__file__), "..", "bench.toml")) if os.path.exists(p)), None)
    return tomllib.load(open(path, "rb")) if path else {}


def passed(msg):
    print(f"{GREEN}PASS{END} {msg}")
    return True
def info(msg): print(f"{DIM}     {msg}{END}")
def warn(msg): print(f"{AMBER}WARN{END} {msg}")


def failed(msg, fix=None):
    print(f"{RED}FAIL{END} {msg}")
    if fix: print(f"     {BOLD}Likely fix:{END} {fix}")
    return False


def stop_app():
    """The XIAO has one owner. Stop the kiosk app while testing and restart it afterwards."""
    if subprocess.run(["systemctl", "is-active", "--quiet", "bench"]).returncode == 0:
        if subprocess.run(["sudo", "-n", "systemctl", "stop", "bench"]).returncode == 0:
            info("stopped the bench app to free the serial ports (restarts when this script ends)")
            atexit.register(lambda: subprocess.run(["sudo", "-n", "systemctl", "start", "bench"]))
        else:
            warn("bench app is running and could not be stopped (sudo); readings may be split with the app")


class Xiao:
    MAGIC = b"BNCH"

    def __init__(self, port):
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(self.fd)
        self.buf = b""

    def send(self, cmd):
        os.write(self.fd, (cmd + "\n").encode())

    def events(self, timeout):
        """Yield ('json', dict) or ('frame', kind, w, h, jpeg) for up to `timeout` seconds."""
        end = time.time() + timeout
        while True:
            ev = self._next()
            if ev: yield ev; continue
            left = end - time.time()
            if left <= 0: return
            if select.select([self.fd], [], [], min(left, 0.1))[0]:
                self.buf += os.read(self.fd, 65536)

    def _next(self):
        nl, m = self.buf.find(b"\n"), self.buf.find(self.MAGIC)
        if nl >= 0 and (m < 0 or nl < m):
            line, self.buf = self.buf[:nl], self.buf[nl + 1:]
            try: return ("json", json.loads(line))
            except ValueError: return self._next() if self.buf else None
        if m >= 0 and len(self.buf) >= m + 13:
            kind, w, h, ln = struct.unpack("<BHHI", self.buf[m + 4:m + 13])
            if len(self.buf) >= m + 13 + ln:
                jpg = self.buf[m + 13:m + 13 + ln]
                self.buf = self.buf[m + 13 + ln:]
                return ("frame", kind, w, h, jpg)
        return None

    def request(self, cmd, want_type, timeout=2.0, ack_cmd=None):
        """Send a command and wait for the first JSON reply of `want_type`.
        For acks the reply must carry the same cmd name (older acks may still be queued)."""
        self.send(cmd)
        ack_cmd = ack_cmd or (cmd if want_type == "ack" else None)
        for ev in self.events(timeout):
            if ev[0] == "json" and ev[1].get("type") == want_type and (ack_cmd is None or ev[1].get("cmd") == ack_cmd):
                return ev[1]
        return None


def open_xiao(port=None):
    """Find and open the XIAO, printing PASS/FAIL for each stage. Returns Xiao or None."""
    port = port or config().get("xiao", {}).get("port", "/dev/xiao")
    if not os.path.exists(port):
        acm = glob.glob("/dev/ttyACM*")
        usb = subprocess.run(["lsusb"], capture_output=True, text=True).stdout
        if acm:
            failed(f"{port} missing but {acm[0]} exists", "install the udev rule: sudo cp pi/98-xiao.rules /etc/udev/rules.d/ && sudo udevadm trigger")
        elif "303a" in usb:
            failed(f"{port} missing; the XIAO is on USB but has no serial port", "re-flash with ./scripts/flash-xiao.sh (firmware must have USB CDC on boot)")
        else:
            failed(f"{port} missing and no Espressif USB device found", "plug the XIAO into a Pi USB port; try another cable (data, not charge-only) or port")
        return None
    stop_app()
    try:
        x = Xiao(port)
    except OSError as e:
        failed(f"cannot open {port}: {e}", "add your user to the dialout group (then log in again) or stop other programs using the port")
        return None
    passed(f"{port} -> {os.path.realpath(port)} opened")
    return x
