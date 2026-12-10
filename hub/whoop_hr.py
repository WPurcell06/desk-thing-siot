"""Whoop heart-rate logger for the Desk Hub Pi.

Listens to the strap's Heart Rate Broadcast (the standard BLE Heart Rate service 0x180D), and writes every
notification to <data-dir>/<run_id>/whoop-YYYYMMDDHH.jsonl (UTC hour), next to the recorder's radar files, so the
nightly sync picks it up. It is a separate process from the recorder: it never touches the XIAO or the serial port.

Each line is the same envelope the recorder uses (hub/envelope.py), with source "whoop":
  signal "hr"       value {bpm, rr_ms: [...], contact, energy_kj}   one per notification (about 1 Hz)
  signal "battery"  value {pct}                                     on connect, then every 5 minutes
  signal "device"   value {address, name, rssi, model, firmware...} on every connect
  signal "status"   value {state, detail}                           scan / connect / disconnect / adapter errors
ts_sensor is the Pi's clock when the notification arrived (the HR profile carries no timestamp of its own).
rr_ms are the beat-to-beat intervals the strap sent in that notification, in ms (BLE units are 1/1024 s). HRV is
computed off-device from these (analysis/whoop_hrv.py), so the raw intervals stay the record.

It reconnects on its own: scan, connect, subscribe; on a drop or 30 s of silence it goes back to scanning, with a
back-off from 5 s to 60 s. The first strap it finds is remembered in ~/.config/whoop-hr.json and preferred after.

  python whoop_hr.py --run-id week1                 # needs bleak (pip install bleak), talks to BlueZ over D-Bus
  python whoop_hr.py --parse-test                    # decode a few sample packets and exit
"""
import argparse
import asyncio
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone

VERSION = "0.1.0"
HR_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"
DEVICE_INFO = {
    "manufacturer": "00002a29-0000-1000-8000-00805f9b34fb",
    "model": "00002a24-0000-1000-8000-00805f9b34fb",
    "serial": "00002a25-0000-1000-8000-00805f9b34fb",
    "hardware": "00002a27-0000-1000-8000-00805f9b34fb",
    "firmware": "00002a26-0000-1000-8000-00805f9b34fb",
    "software": "00002a28-0000-1000-8000-00805f9b34fb",
}
SILENCE_S = 30.0
BATTERY_EVERY_S = 300.0
STATE_FILE = os.path.expanduser("~/.config/whoop-hr.json")


# ------------------------------------------------------------------ decoding
def parse_hr_measurement(data):
    """Decode a Heart Rate Measurement (0x2A37) payload. Returns {bpm, rr_ms, contact, energy_kj}.

    flags bit0: bpm is uint16 (else uint8); bits1-2: sensor contact (0b10 = no contact, 0b11 = contact,
    0b0x = not supported -> None); bit3: energy expended uint16 present; bit4: RR intervals present
    (uint16 each, units 1/1024 s).
    """
    data = bytes(data)
    if not data:
        raise ValueError("empty payload")
    flags, i = data[0], 1
    if flags & 0x01:
        bpm = int.from_bytes(data[i:i + 2], "little"); i += 2
    else:
        bpm = data[i]; i += 1
    contact = None
    if flags & 0x04:
        contact = bool(flags & 0x02)
    energy = None
    if flags & 0x08:
        energy = int.from_bytes(data[i:i + 2], "little"); i += 2
    rr = []
    if flags & 0x10:
        while i + 1 < len(data):
            rr.append(round(int.from_bytes(data[i:i + 2], "little") * 1000.0 / 1024.0, 1)); i += 2
    return {"bpm": bpm, "rr_ms": rr, "contact": contact, "energy_kj": energy, "flags": flags}


# ------------------------------------------------------------------ files
class HourlyWriter:
    """Append JSONL to <dir>/whoop-YYYYMMDDHH.jsonl (UTC hour), flushed per line, fsync every few seconds."""
    def __init__(self, directory, source="whoop", sync_every=5.0):
        self.dir, self.source, self.sync_every = directory, source, sync_every
        self.fh, self.name, self.last_sync = None, None, time.time()

    def write(self, obj, t):
        name = "%s-%s.jsonl" % (self.source, datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%d%H"))
        if name != self.name:
            self.close()
            self.fh = open(os.path.join(self.dir, name), "a", buffering=1)
            self.name = name
        self.fh.write(json.dumps(obj, separators=(",", ":")) + "\n")
        if time.time() - self.last_sync >= self.sync_every:
            self.sync()

    def sync(self):
        if self.fh:
            self.fh.flush()
            try:
                os.fsync(self.fh.fileno())
            except OSError:
                pass
        self.last_sync = time.time()

    def close(self):
        if self.fh:
            self.sync()
            self.fh.close()
            self.fh = None


def last_seq(directory, source="whoop"):
    try:
        names = sorted(n for n in os.listdir(directory) if n.startswith(source + "-") and n.endswith(".jsonl"))
    except OSError:
        return -1
    for name in reversed(names):
        try:
            with open(os.path.join(directory, name), "rb") as fh:
                fh.seek(0, 2); fh.seek(max(0, fh.tell() - 4096))
                lines = fh.read().splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                return int(json.loads(line)["seq"])
            except (ValueError, KeyError, TypeError):
                continue
    return -1


# ------------------------------------------------------------------ logger
class WhoopLogger:
    def __init__(self, args):
        self.args = args
        self.dir = os.path.join(os.path.expanduser(args.data_dir), args.run_id)
        os.makedirs(self.dir, exist_ok=True)
        self.out = HourlyWriter(self.dir)
        self.seq = last_seq(self.dir)
        self.meta = {"run_id": args.run_id, "logger": "whoop_hr " + VERSION}
        self.stop = asyncio.Event()
        self.last_note = 0.0
        self.counts = {"hr": 0, "rr": 0}
        self.known = self._load_state()

    def _load_state(self):
        try:
            with open(STATE_FILE) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _save_state(self, address, name):
        self.known = {"address": address, "name": name, "saved": time.time()}
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            with open(STATE_FILE, "w") as fh:
                json.dump(self.known, fh)
        except OSError:
            pass

    def emit(self, sig, value, t=None):
        t = time.time() if t is None else t
        self.seq += 1
        self.out.write({"v": 1, "source": "whoop", "signal": sig, "ts_sensor": t, "ts_ingest": None,
                        "seq": self.seq, "value": value, "meta": self.meta,
                        "hops": [{"name": "pi-whoop", "t": time.time()}]}, t)

    def status(self, state, detail=None):
        self.emit("status", {"state": state, "detail": detail})
        print("%s %s %s" % (datetime.now().strftime("%H:%M:%S"), state, detail or ""), flush=True)

    def on_hr(self, _char, data):
        t = time.time()
        self.last_note = t
        try:
            v = parse_hr_measurement(data)
        except (ValueError, IndexError) as e:
            self.emit("status", {"state": "bad_packet", "detail": "%s %s" % (e, bytes(data).hex())}, t)
            return
        self.counts["hr"] += 1
        self.counts["rr"] += len(v["rr_ms"])
        self.emit("hr", v, t)

    async def find(self, BleakScanner):
        """Scan for a strap: the remembered address first, else any device advertising 0x180D named WHOOP*."""
        want = self.args.address or self.known.get("address")
        prefix = self.args.name_prefix.lower()
        found = await BleakScanner.discover(timeout=10.0, return_adv=True)
        best = None
        for addr, (dev, adv) in found.items():
            name = (adv.local_name or dev.name or "")
            hr = HR_SERVICE in [u.lower() for u in (adv.service_uuids or [])]
            if want and addr.upper() == want.upper():
                return dev, adv
            if name.lower().startswith(prefix) and (hr or not self.args.require_hr_uuid):
                if best is None or adv.rssi > best[1].rssi:
                    best = (dev, adv)
        # If the remembered strap is not around but another WHOOP is, take it (strap replaced), unless --address pins one.
        if self.args.address:
            return None, None
        return best if best else (None, None)

    async def session(self, BleakClient, dev, adv):
        disconnected = asyncio.Event()
        client = BleakClient(dev, disconnected_callback=lambda _c: disconnected.set(), timeout=20.0)
        await client.connect()
        try:
            name = adv.local_name or dev.name
            self._save_state(dev.address, name)
            info = {"address": dev.address, "name": name, "rssi": adv.rssi}
            for key, uuid in DEVICE_INFO.items():
                try:
                    info[key] = (await client.read_gatt_char(uuid)).decode("utf-8", "replace").strip("\x00 ")
                except Exception:
                    pass
            info["services"] = sorted(s.uuid for s in client.services)
            self.emit("device", info)
            await self.read_battery(client)
            self.last_note = time.time()
            await client.start_notify(HR_MEASUREMENT, self.on_hr)
            self.status("streaming", dev.address)
            next_batt = time.time() + BATTERY_EVERY_S
            while not self.stop.is_set() and not disconnected.is_set():
                try:
                    await asyncio.wait_for(disconnected.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
                if time.time() - self.last_note > SILENCE_S:
                    self.status("silent", "no HR notification for %.0f s" % SILENCE_S)
                    break
                if time.time() >= next_batt:
                    await self.read_battery(client)
                    next_batt = time.time() + BATTERY_EVERY_S
            if disconnected.is_set():
                self.status("disconnected", dev.address)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
            self.out.sync()

    async def read_battery(self, client):
        try:
            b = await client.read_gatt_char(BATTERY_LEVEL)
            self.emit("battery", {"pct": int(b[0])})
        except Exception:
            pass

    async def run(self):
        from bleak import BleakClient, BleakScanner
        self.status("start", "dir=%s seq=%d" % (self.dir, self.seq + 1))
        backoff = 5.0
        last_scan_note = 0.0
        last_err, last_err_t = None, 0.0
        while not self.stop.is_set():
            try:
                dev, adv = await self.find(BleakScanner)
                if dev is None:
                    # Log "not found" at most every 5 minutes so an absent strap does not fill the file.
                    if time.time() - last_scan_note > 300:
                        self.status("not_found", "no %s* strap advertising heart rate" % self.args.name_prefix)
                        last_scan_note = time.time()
                else:
                    self.status("connecting", "%s %s rssi=%s" % (dev.address, adv.local_name or dev.name, adv.rssi))
                    await self.session(BleakClient, dev, adv)
                    backoff = 5.0
            except Exception as e:  # adapter missing, BlueZ busy, connection refused...
                detail = "%s: %s" % (type(e).__name__, e)
                # Repeat an identical error at most every 5 minutes, so a dead adapter does not fill the file.
                if detail != last_err or time.time() - last_err_t > 300:
                    self.status("error", detail)
                    last_err, last_err_t = detail, time.time()
                backoff = min(60.0, backoff * 2)
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
        self.status("stop", "hr=%d rr=%d" % (self.counts["hr"], self.counts["rr"]))
        self.out.close()


def parse_test():
    samples = {
        "uint8 bpm, contact": "1650",
        "uint8 bpm + 2 RR": "164800040003",
        "uint16 bpm + energy + RR": "1f4800100000040003",
    }
    for label, hexs in samples.items():
        print(label, parse_hr_measurement(bytes.fromhex(hexs)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", default=os.environ.get("RUN_ID", "week1"))
    ap.add_argument("--data-dir", default="~/bench-data")
    ap.add_argument("--address", help="connect only to this MAC (default: remembered strap, else any WHOOP*)")
    ap.add_argument("--name-prefix", default="WHOOP")
    ap.add_argument("--require-hr-uuid", action="store_true",
                    help="only accept straps that list 0x180D in their advert")
    ap.add_argument("--parse-test", action="store_true")
    args = ap.parse_args(argv)
    if args.parse_test:
        parse_test()
        return 0
    lg = WhoopLogger(args)
    loop = asyncio.new_event_loop()
    for s in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(s, lg.stop.set)
    loop.run_until_complete(lg.run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
