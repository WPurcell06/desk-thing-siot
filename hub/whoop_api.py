"""Nightly pull from the WHOOP developer API (v2), standard library only.

The strap's Bluetooth broadcast carries heart rate only, so the overnight physiology comes from the API:
  recovery  hrv_rmssd_milli, resting_heart_rate, spo2_percentage, skin_temp_celsius (+ WHOOP's recovery_score)
  sleep     stage durations, respiratory_rate, sleep_efficiency, disturbances
  cycle     day strain, average / max heart rate, kilojoules
  workout   per-workout HR zones and strain
  body      height, weight, max heart rate
Records are written verbatim, one per line, to <data-dir>/<run_id>/whoop_api/<kind>.jsonl, de-duplicated by id
(a re-scored record replaces the old line), so the nightly rsync to the Mac picks them up.

  python whoop_api.py auth --client-id ...      # once (prompts for the secret), on a machine with a browser
  python whoop_api.py pull --days 3                               # nightly (systemd timer on the Pi)
  python whoop_api.py pull --since 2026-11-15                     # backfill

Tokens live in ~/.config/whoop-api.json (mode 600). WHOOP rotates the refresh token on every use, so only one
machine should run `pull`.
"""
import argparse
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

AUTH_URL = "https://api.prod.whoop.com/oauth/oauth2/auth"
TOKEN_URL = "https://api.prod.whoop.com/oauth/oauth2/token"
API = "https://api.prod.whoop.com/developer"
SCOPES = "offline read:recovery read:sleep read:cycles read:workout read:body_measurement read:profile"
REDIRECT = "http://localhost:8787/callback"
TOKEN_FILE = os.path.expanduser("~/.config/whoop-api.json")
# WHOOP's edge rejects urllib's default "Python-urllib/x.y" agent with 403, so name the client.
UA = "desk-hub-whoop/0.1 (+personal data logger)"
KINDS = {"recovery": "/v2/recovery", "sleep": "/v2/activity/sleep", "cycle": "/v2/cycle",
         "workout": "/v2/activity/workout"}


# ------------------------------------------------------------------ tokens
def load_tokens():
    with open(TOKEN_FILE) as fh:
        return json.load(fh)


def save_tokens(tok):
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    tmp = TOKEN_FILE + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
        json.dump(tok, fh)
    os.replace(tmp, TOKEN_FILE)


def token_request(fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(TOKEN_URL, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read()[:500].decode("utf-8", "replace")
        sys.exit("token request failed: HTTP %d %s" % (e.code, body))


def store(tok, got):
    tok.update(access_token=got["access_token"], expires_at=time.time() + int(got.get("expires_in", 3600)) - 60)
    if got.get("refresh_token"):
        tok["refresh_token"] = got["refresh_token"]
    save_tokens(tok)
    return tok


def access_token():
    tok = load_tokens()
    if tok.get("access_token") and time.time() < tok.get("expires_at", 0):
        return tok["access_token"]
    got = token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                         "client_id": tok["client_id"], "client_secret": tok["client_secret"], "scope": "offline"})
    return store(tok, got)["access_token"]


def cmd_auth(a):
    if not a.client_secret:
        import getpass
        a.client_secret = getpass.getpass("WHOOP client secret (paste, hidden): ").strip()
    state = secrets.token_urlsafe(12)
    url = AUTH_URL + "?" + urllib.parse.urlencode({"response_type": "code", "client_id": a.client_id,
                                                   "redirect_uri": REDIRECT, "scope": SCOPES, "state": state})
    box = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            box.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"WHOOP sign-in received. You can close this tab.")

        def log_message(self, *x):
            pass

    srv = HTTPServer(("127.0.0.1", 8787), H)
    print("Open this URL and approve:\n" + url, flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    while "code" not in box and "error" not in box:
        srv.handle_request()
    if box.get("error") or box.get("state") != state:
        sys.exit("sign-in failed: %s" % (box.get("error_description") or box.get("error") or "state mismatch"))
    got = token_request({"grant_type": "authorization_code", "code": box["code"], "redirect_uri": REDIRECT,
                         "client_id": a.client_id, "client_secret": a.client_secret})
    store({"client_id": a.client_id, "client_secret": a.client_secret}, got)
    print("saved tokens to %s (refresh token: %s)" % (TOKEN_FILE, "yes" if load_tokens().get("refresh_token") else "NO"))


# ------------------------------------------------------------------ data
def get(path, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(5):
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + access_token(), "User-Agent": UA,
                                                  "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(int(e.headers.get("Retry-After") or 5 * (attempt + 1)))
                continue
            raise
    raise RuntimeError("gave up on " + path)


def collection(path, start, end):
    params = {"start": start, "end": end, "limit": 25}
    while True:
        page = get(path, params)
        for rec in page.get("records", []):
            yield rec
        nxt = page.get("next_token")
        if not nxt:
            return
        params["nextToken"] = nxt


def merge(path, recs, key):
    rows = {}
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    rows[str(r[key])] = r
                except (ValueError, KeyError):
                    pass
    new = 0
    for r in recs:
        k = str(r[key])
        new += k not in rows
        rows[k] = r
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        for r in sorted(rows.values(), key=lambda r: r.get("created_at") or r.get("start") or ""):
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")
    os.replace(tmp, path)
    return len(rows), new


def cmd_pull(a):
    out = os.path.join(os.path.expanduser(a.data_dir), a.run_id, "whoop_api")
    os.makedirs(out, exist_ok=True)
    now = datetime.now(timezone.utc)
    start = (datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since
             else now - timedelta(days=a.days))
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    pulled = {}
    for kind, path in KINDS.items():
        recs = list(collection(path, iso(start), iso(now)))
        key = "sleep_id" if kind == "recovery" else "id"
        for r in recs:
            r["_pulled_at"] = iso(now)
        total, new = merge(os.path.join(out, kind + ".jsonl"), recs, key)
        pulled[kind] = (len(recs), new, total)
    body = get("/v2/user/measurement/body")
    body["_pulled_at"] = iso(now)
    merge(os.path.join(out, "body.jsonl"), [body], "_pulled_at")
    print("%s pulled since %s: %s" % (iso(now), iso(start),
          ", ".join("%s %d (new %d, total %d)" % ((k,) + v) for k, v in pulled.items())), flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    au = sub.add_parser("auth")
    au.add_argument("--client-id", required=True)
    au.add_argument("--client-secret", help="omit to be prompted (keeps it out of shell history)")
    au.add_argument("--no-browser", action="store_true")
    pu = sub.add_parser("pull")
    pu.add_argument("--run-id", default=os.environ.get("RUN_ID", "week1"))
    pu.add_argument("--data-dir", default="~/bench-data")
    pu.add_argument("--days", type=int, default=3)
    pu.add_argument("--since", help="YYYY-MM-DD backfill start (UTC)")
    a = ap.parse_args(argv)
    return cmd_auth(a) if a.cmd == "auth" else cmd_pull(a)


if __name__ == "__main__":
    sys.exit(main())
