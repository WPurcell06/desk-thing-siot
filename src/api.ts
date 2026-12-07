// Backend abstraction: Tauri events on the Pi, simulated devices in a browser.
export type Status = "ok" | "warn" | "err" | "off";
export interface Tile { id: string; name: string; status: Status; headline: string }
export interface SysInfo {
  cpu_temp: number; cpu_load: number; ram_used_mb: number; ram_total_mb: number;
  throttled: string; undervolt: boolean; ip: string; ssid: string; rssi: number;
  uptime_s: number; app_rss_mb: number;
}
export interface Radar {
  presence: boolean; state: "none" | "moving" | "still" | "both"; dist_cm: number;
  energy_move: number; energy_still: number; dist_move_cm: number; dist_still_cm: number;
  gate_m: number | null; gate_move?: number[]; gate_still?: number[];
}
export interface Xiao {
  linked: boolean; port: string; fw: string; error: string; radar: Radar | null; radar_age_ms: number;
  cfg: { max_gate?: number; timeout_s?: number; sens_move?: number[]; sens_still?: number[]; gate_m?: number } | null;
  cam_on: boolean | null; frames: number; bad: number; cam_frames: number;
}
export interface Colour {
  enabled: boolean; present: boolean; addr: number; error: string; lux: number;
  x: number | null; y: number | null; cct: number | null; ch: number[]; age_ms: number;
}
export interface Servo {
  enabled: boolean; present: boolean; id: number; error: string; echo: boolean | null; pos: number; speed: number; load: number;
  volts: number; temp: number; armed: boolean; min_pos: number; max_pos: number; max_speed: number;
  scan: number[] | null; presets: Record<string, number>;
  mode: "manual" | "detents" | "teach"; detents: { name: string; pos: number }[]; detent_idx: number;
  detent_state: "locked" | "snap"; detent_err: number; detent_tq: number;
}
export interface LampLog { t: string; payload: string; pid: number; copies: number; ok: boolean; note: string }
export interface LampState { known: boolean; brightness: number | null; colour: number | null; flags: number | null; on: boolean | null; front: boolean | null; back: boolean | null; polls: number; age_s: number; error: string }
export interface Radio {
  enabled: boolean; present: boolean; armed: boolean; busy: boolean; error: string; chip: string; sent: number; pid: number;
  address: string; freq_mhz: number; power_dbm: number; log: LampLog[]; lamp: LampState; b_min: number; b_max: number; ct_min: number; ct_max: number;
}
export interface Snapshot { tiles: Tile[]; sys: SysInfo; logs: string[]; xiao: Xiao; colour: Colour; servo: Servo; radio: Radio }

/** Radio commands. radio_send transmits to the lamp and only works after radio_arm (the UI asks for a hold-to-confirm first); radio_poll just asks the lamp for its state. */
export async function radioCall(op: "radio_arm" | "radio_send" | "radio_poll", args: Record<string, unknown> = {}): Promise<void> {
  if (isTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke(op, args);
  } else {
    mock.onRadio(op, args);
  }
}
type Cb = (s: Snapshot) => void;

export interface Frame { seq: number; w: number; h: number; len: number; src: string }
export interface SnapInfo { path: string; w: number; h: number; len: number }
const frameCbs = new Set<(f: Frame) => void>();
const snapCbs = new Set<(s: SnapInfo) => void>();
export const onFrame = (cb: (f: Frame) => void) => { frameCbs.add(cb); return () => { frameCbs.delete(cb); }; };
export const onSnap = (cb: (s: SnapInfo) => void) => { snapCbs.add(cb); return () => { snapCbs.delete(cb); }; };

type ServoOp = "servo_arm" | "servo_stop" | "servo_scan" | "servo_move" | "servo_preset" | "servo_detents" | "servo_teach" | "servo_save" | "servo_goto_detent";
/** Servo commands. The backend refuses moves until armed and clamps to the soft limits in bench.toml. */
export async function servoCall(op: ServoOp, args: Record<string, unknown> = {}): Promise<void> {
  if (isTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke(op, args);
  } else {
    mock.onServo(op, args);
  }
}

/** Send a command line to the XIAO (backend allow-lists nothing: the firmware validates). */
export async function xiaoCmd(cmd: string): Promise<void> {
  if (isTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("xiao_cmd", { cmd });
  } else {
    mock.onCmd(cmd);
  }
}

// Simulated XIAO for browser dev: a target walking in and out, pausing now and then.
const mock = {
  camOn: false, camRes: "qvga", seq: 0, res: 0.75, maxGate: 8, timeout: 5, sens: 40, logs: ["mock mode: simulated devices"],
  onCmd(c: string) {
    this.logs.push(`xiao: ${c}`);
    let m;
    if (c === "cam on" || c === "cam off") this.camOn = c === "cam on";
    else if ((m = c.match(/^cam res (\w+)/))) this.camRes = m[1];
    else if (c === "snap" && this.camOn) setTimeout(() => {
      const info = { path: "~/bench-logs/snap-mock.jpg", w: 2048, h: 1536, len: 183000 };
      this.logs.push(`camera: saved ${info.path}`); snapCbs.forEach((cb) => cb(info));
    }, 400);
    else if (c === "res 0.2") this.res = 0.2; else if (c === "res 0.75") this.res = 0.75;
    else if ((m = c.match(/^set maxgate (\d+) (\d+)/))) { this.maxGate = +m[1]; this.timeout = +m[2]; }
    else if ((m = c.match(/^set sens all (\d+)/))) this.sens = +m[1];
  },
  // Simulated lamp: CCT drifts between warm and cool, with a "cover the sensor" gap every 30 s.
  colour(t: number): Colour {
    const covered = t % 30 > 24, k = 4200 + 2300 * Math.sin(t / 7);
    const x = 0.3127 + (k < 6500 ? 0.12 : 0.0) * (6500 - k) / 2300 * 0.9, y = 0.329 + (x - 0.3127) * 0.25;
    const lux = covered ? 0.2 : 250 + 120 * Math.sin(t / 3);
    return { enabled: true, present: true, addr: 0x44, error: "", lux, x: covered ? null : x, y: covered ? null : y,
      cct: covered ? null : k, ch: [lux * 40, lux / 2.15e-3, lux * 30, lux * 90], age_ms: 0 };
  },
  sv: {
    pos: 520, target: 520, speed: 100, armed: false, scan: null as number[] | null, presets: { desk: 300, user: 520, parked: 100 } as Record<string, number>,
    mode: "manual" as "manual" | "detents" | "teach", detents: [{ name: "forward", pos: 205 }, { name: "down", pos: 512 }, { name: "back", pos: 819 }],
    idx: 1, snap: false,
  },
  onServo(op: string, a: Record<string, unknown>) {
    const v = this.sv; this.logs.push(`servo: ${op} ${JSON.stringify(a)}`);
    if (op === "servo_arm") v.armed = true;
    else if (op === "servo_stop") { v.armed = false; v.target = v.pos; v.mode = "manual"; v.snap = false; }
    else if (op === "servo_detents") {
      if (a.on && v.armed) { v.mode = "detents"; v.snap = false; v.idx = v.detents.reduce((b, d, i) => (Math.abs(d.pos - v.pos) < Math.abs(v.detents[b].pos - v.pos) ? i : b), 0); v.target = v.detents[v.idx].pos; v.speed = 300; v.snap = Math.abs(v.pos - v.target) > 30; }
      else v.mode = "manual";
    }
    else if (op === "servo_teach") v.mode = a.on && v.armed ? "teach" : "manual";
    else if (op === "servo_save" && v.mode === "teach") { const d = v.detents.find((x) => x.name === a.name); if (d) { d.pos = Math.round(v.pos); v.detents.sort((x, y) => x.pos - y.pos); } }
    else if (op === "servo_goto_detent" && v.mode === "detents") { v.idx = a.idx as number; v.target = v.detents[v.idx].pos; v.speed = v.target > v.pos ? 600 : 1000; v.snap = true; }
    else if (op === "servo_scan") setTimeout(() => (v.scan = [1]), 800);
    else if (op === "servo_move" && v.armed) { v.target = Math.max(200, Math.min(800, a.pos as number)); v.speed = a.speed as number; }
    else if (op === "servo_preset") v.presets[a.name as string] = a.pos as number;
  },
  /** Browser-only: stands in for a hand nodding the horn. */
  nod(pos: number) { this.sv.pos = pos; },
  servo(): Servo {
    const v = this.sv;
    if (v.mode === "detents") {                                   // a tiny model of the detent loop: lock, nod past 10 steps, snap to the neighbour
      const det = v.detents[v.idx].pos, err = v.pos - det;
      if (!v.snap && Math.abs(err) >= 10) {
        const ni = v.idx + (err > 0 ? 1 : -1);
        if (ni >= 0 && ni < v.detents.length) { v.idx = ni; v.target = v.detents[ni].pos; v.speed = ni > 0 && v.target > v.pos ? 700 : 500; v.snap = true; }
      } else if (!v.snap) { v.target = det; v.speed = 300; }
    }
    const d = v.target - v.pos, step = v.speed * 0.1;
    v.pos = Math.abs(d) <= step ? v.target : v.pos + Math.sign(d) * step;
    if (v.snap && Math.abs(v.target - v.pos) <= 3) v.snap = false;
    return { enabled: true, present: true, id: 1, error: "", echo: true, pos: Math.round(v.pos), speed: Math.abs(d) > step ? v.speed : 0,
      load: Math.abs(d) > step ? 180 : 12, volts: 5.0, temp: 31, armed: v.armed, min_pos: 200, max_pos: 800, max_speed: 300, scan: v.scan, presets: v.presets,
      mode: v.mode, detents: v.detents, detent_idx: v.idx, detent_state: v.snap ? "snap" : "locked", detent_err: Math.round(v.pos - v.detents[v.idx].pos), detent_tq: v.snap ? 1000 : 450 };
  },
  rd: { armed: false, sent: 0, pid: 0, log: [] as LampLog[], t0: Date.now(), b: 0xfe, c: 0x32, flags: 0xf8, on: true, front: true, back: true, at: Date.now(), polls: 1 },
  onRadio(op: string, a: Record<string, unknown>) {
    if (op === "radio_arm") { this.rd.armed = a.on as boolean; return; }
    if (op === "radio_poll") { this.rd.at = Date.now(); this.rd.polls++; return; }
    if (!this.rd.armed) throw "transmit is not armed: hold the Arm button first";
    const p = a.payload as number[];
    if (p[0] === 0xc5 || p[0] === 0xc4 || p[0] === 0xc6) this.rd.b = p[1];                       // brightness frames
    else if (p[0] === 0xc2 || p[0] === 0xc3 || p[0] === 0x83) this.rd.c = p[1];                  // light-select frames carry the colour
    if (p[0] === 0x43) this.rd.on = false;                                                      // light-select frames: 43 off, C2 front, 83 back, C3 both
    else if (p[0] === 0xc2) { this.rd.on = true; this.rd.front = true; this.rd.back = false; }
    else if (p[0] === 0x83) { this.rd.on = true; this.rd.front = false; this.rd.back = true; }
    else if (p[0] === 0xc3) { this.rd.on = true; this.rd.front = true; this.rd.back = true; }
    this.rd.at = Date.now();
    const payload = p.map((b) => b.toString(16).toUpperCase().padStart(2, "0")).join(" ");
    this.rd.pid = (this.rd.pid + 1) & 3; this.rd.sent++;
    this.rd.log = [{ t: ((Date.now() - this.rd.t0) / 1000).toFixed(1) + "s", payload, pid: this.rd.pid, copies: 3, ok: true, note: "" }, ...this.rd.log].slice(0, 14);
  },
  radio(): Radio {
    return { enabled: true, present: true, armed: this.rd.armed, busy: false, error: "", chip: "CC2500 v03 (mock)", sent: this.rd.sent, pid: this.rd.pid, address: "32 96 48 B0",
      freq_mhz: 2405, power_dbm: -20, log: this.rd.log, b_min: 0x4c, b_max: 0xfe, ct_min: 0x00, ct_max: 0x64,
      lamp: { known: true, brightness: this.rd.b, colour: this.rd.c, flags: this.rd.flags, on: this.rd.on, front: this.rd.front, back: this.rd.back, polls: this.rd.polls, age_s: (Date.now() - this.rd.at) / 1000, error: "" } };
  },
  radar(t: number): Radar {
    const maxM = 9 * this.res, phase = t % 40;
    const walking = phase < 14 || (phase > 22 && phase < 34);
    const dist = Math.min(maxM - 0.1, Math.max(0.4, maxM * (0.5 + 0.4 * Math.sin(t / 4.5))));
    const away = phase >= 34;
    const gates = (e: number) => Array.from({ length: 9 }, (_, i) => away ? 0 : Math.max(0, Math.round(e * Math.exp(-Math.pow(i * this.res - dist, 2) / 0.3) + Math.random() * 3)));
    return {
      presence: !away, state: away ? "none" : walking ? "moving" : "still", dist_cm: away ? 0 : Math.round(dist * 100),
      energy_move: walking ? 80 : 0, energy_still: away ? 0 : 60, dist_move_cm: Math.round(dist * 100), dist_still_cm: Math.round(dist * 100),
      gate_m: this.res, gate_move: gates(walking ? 90 : 5), gate_still: gates(60),
    };
  },
};

export const isTauri = "__TAURI_INTERNALS__" in window;

/** The physical dial (rotary encoder on the Pi's GPIO): turn = clicks (+ clockwise), press = the knob pushed. */
export interface EncoderEv { turn?: number; press?: boolean }
const encoderCbs = new Set<(e: EncoderEv) => void>();
export function onEncoder(cb: (e: EncoderEv) => void): () => void { encoderCbs.add(cb); return () => encoderCbs.delete(cb); }

export async function subscribe(cb: Cb): Promise<void> {
  if (isTauri) {
    const { listen } = await import("@tauri-apps/api/event");
    await listen<Snapshot>("bench://snapshot", (e) => cb(e.payload));
    await listen<{ seq: number; w: number; h: number; len: number; b64: string }>("bench://frame", (e) => {
      const p = e.payload; const f = { seq: p.seq, w: p.w, h: p.h, len: p.len, src: "data:image/jpeg;base64," + p.b64 };
      frameCbs.forEach((cb) => cb(f));
    });
    await listen<SnapInfo>("bench://snap", (e) => snapCbs.forEach((cb) => cb(e.payload)));
    await listen<EncoderEv>("bench://encoder", (e) => encoderCbs.forEach((cb) => cb(e.payload)));
    return;
  }
  document.body.classList.add("dev");
  const t0 = performance.now();
  // Mock camera: a moving test card, JPEG-encoded like the real thing, ~8 fps while "on".
  const cv = document.createElement("canvas");
  setInterval(() => {
    if (!mock.camOn) return;
    const [w, h] = mock.camRes === "svga" ? [800, 600] : mock.camRes === "vga" ? [640, 480] : [320, 240];
    cv.width = w; cv.height = h; const c = cv.getContext("2d")!, t = performance.now() / 1000;
    const bars = ["#fff", "#ff0", "#0ff", "#0f0", "#f0f", "#f00", "#00f", "#000"];
    bars.forEach((col, i) => { c.fillStyle = col; c.fillRect((i * w) / 8, 0, w / 8 + 1, h * 0.7); });
    c.fillStyle = "#222"; c.fillRect(0, h * 0.7, w, h * 0.3);
    c.fillStyle = "#4da3ff"; c.fillRect(((t * 90) % (w + 60)) - 60, h * 0.78, 60, h * 0.14);
    c.fillStyle = "#fff"; c.font = `${h / 12}px monospace`; c.fillText(`TEST CARD ${w}x${h}  ${t.toFixed(1)}s`, 8, h * 0.7 - 8);
    const src = cv.toDataURL("image/jpeg", 0.7);
    const f: Frame = { seq: ++mock.seq, w, h, len: Math.round(src.length * 0.75), src };
    frameCbs.forEach((cb) => cb(f));
  }, 125);
  setInterval(() => {
    const t = (performance.now() - t0) / 1000;
    const radar = mock.radar(t);
    const dist = radar.dist_cm / 100;
    const sys: SysInfo = {
      cpu_temp: 52 + Math.sin(t / 5) * 4, cpu_load: 0.3 + Math.abs(Math.sin(t / 7)) * 0.4,
      ram_used_mb: 240 + Math.sin(t) * 5, ram_total_mb: 906, throttled: "0x0", undervolt: false,
      ip: "192.0.2.10", ssid: "mock-wifi", rssi: -55, uptime_s: t + 3600, app_rss_mb: 95,
    };
    const tiles: Tile[] = [
      { id: "xiao", name: "XIAO link", status: "ok", headline: "xiao-bench 0.2.0 (mock)" },
      { id: "radar", name: "Radar", status: "ok", headline: radar.presence ? `${radar.state} ${dist.toFixed(1)} m` : "Away" },
      { id: "camera", name: "Camera", status: mock.camOn ? "ok" : "off", headline: mock.camOn ? "Live" : "Off" },
      { id: "colour", name: "Colour sensor", status: "ok", headline: `${mock.colour(t).lux.toFixed(0)} lx (mock)` },
      { id: "servo", name: "Servo", status: "ok", headline: `${Math.round(mock.sv.pos)} · 5.0 V (mock)` },
      { id: "radio", name: "Radio", status: "ok", headline: "CC2500 v03 (mock)" },
      { id: "touch", name: "Touch", status: "ok", headline: "Multi-touch test" },
      { id: "system", name: "System", status: "ok", headline: `${sys.cpu_temp.toFixed(0)} °C` },
    ];
    const xiao: Xiao = {
      linked: true, port: "/dev/xiao (mock)", fw: "xiao-bench 0.2.0", error: "", radar, radar_age_ms: 0,
      cfg: { max_gate: mock.maxGate, timeout_s: mock.timeout, sens_move: Array(9).fill(mock.sens), sens_still: Array(9).fill(mock.sens), gate_m: mock.res },
      cam_on: mock.camOn, frames: Math.floor(t * 10), bad: 0, cam_frames: 0,
    };
    while (mock.logs.length > 30) mock.logs.shift();
    cb({ tiles, sys, logs: [...mock.logs], xiao, colour: mock.colour(t), servo: mock.servo(), radio: mock.radio() });
  }, 100);
}

/** Browser mock only: simulate a hand nudging the horn to this position. */
export const mockNod = (pos: number) => { if (!isTauri) mock.nod(pos); };
