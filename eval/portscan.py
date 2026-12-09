#!/usr/bin/env python3
"""TCP connect scan of the Pi and the NAS from the Mac on the LAN, plus a check of the router's UPnP port mappings.

    python3 eval/portscan.py            # all 65535 TCP ports on both hosts, ~2 min
    python3 eval/portscan.py --top      # 1-10000 only

nmap is not installed on the Mac (and the agent may not brew-install), so this is a plain connect() scan with a
short banner/HTTP probe per open port. It finds every TCP port reachable from the LAN, which is the question for
exposure; it does not do UDP or nmap's version fingerprinting. Output: eval/portscan.json. No credentials are sent.
"""
import argparse
import concurrent.futures as cf
import json
import re
import socket
import ssl
import time
import urllib.request
from pathlib import Path

HOSTS = {"pi": "deskpi.local", "nas": "192.0.2.10"}
OUT = Path(__file__).resolve().parent / "portscan.json"


def is_open(host, port, to=0.5):
    s = socket.socket(); s.settimeout(to)
    try:
        s.connect((host, port)); return True
    except OSError:
        return False
    finally:
        s.close()


def probe(host, port):
    info = {"port": port}
    try:  # banner first (ssh, mqtt is silent)
        s = socket.create_connection((host, port), 1.5); s.settimeout(1.0)
        try:
            b = s.recv(120)
            if b:
                info["banner"] = b.decode("latin1").strip()[:100]
        except OSError:
            pass
        s.close()
    except OSError:
        pass
    for scheme in ("http", "https"):
        try:
            ctx = ssl._create_unverified_context() if scheme == "https" else None
            req = urllib.request.Request(f"{scheme}://{host}:{port}/", headers={"User-Agent": "desk-eval-scan"})
            try:
                r = urllib.request.urlopen(req, timeout=2.5, context=ctx); code = r.status; body = r.read(4000)
                hdr = r.headers
            except urllib.error.HTTPError as e:
                code = e.code; body = e.read(4000); hdr = e.headers
            t = re.search(rb"<title>([^<]{0,80})</title>", body, re.I)
            info[scheme] = {"status": code, "server": hdr.get("Server"), "title": t.group(1).decode("utf-8", "replace") if t else None,
                            "www_auth": hdr.get("WWW-Authenticate")}
            break
        except Exception:
            continue
    return info


def upnp_mappings():
    """Ask the router (UPnP IGD) for its port-forward table. Read-only SOAP calls."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
           "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3)
    s.sendto(msg, ("239.255.255.250", 1900))
    locs = set()
    try:
        while True:
            d, _ = s.recvfrom(4000)
            m = re.search(rb"(?i)location:\s*(\S+)", d)
            if m:
                locs.add(m.group(1).decode())
    except socket.timeout:
        pass
    if not locs:
        return {"upnp": "no IGD answered SSDP (UPnP off or not exposed)"}
    res = {"igd": sorted(locs), "mappings": []}
    for loc in locs:
        try:
            xml = urllib.request.urlopen(loc, timeout=3).read().decode("utf-8", "replace")
            base = re.match(r"(https?://[^/]+)", loc).group(1)
            for st in ("WANIPConnection", "WANPPPConnection"):
                m = re.search(rf"urn:schemas-upnp-org:service:{st}:\d</serviceType>.*?<controlURL>([^<]+)</controlURL>", xml, re.S)
                if not m:
                    continue
                ctl = base + m.group(1)
                for i in range(64):
                    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                            f'<u:GetGenericPortMappingEntry xmlns:u="urn:schemas-upnp-org:service:{st}:1">'
                            f'<NewPortMappingIndex>{i}</NewPortMappingIndex></u:GetGenericPortMappingEntry></s:Body></s:Envelope>')
                    req = urllib.request.Request(ctl, data=body.encode(), headers={
                        "Content-Type": 'text/xml; charset="utf-8"',
                        "SOAPAction": f'"urn:schemas-upnp-org:service:{st}:1#GetGenericPortMappingEntry"'})
                    try:
                        r = urllib.request.urlopen(req, timeout=3).read().decode()
                    except Exception:
                        break
                    g = lambda k: (re.search(rf"<{k}>([^<]*)</{k}>", r) or [None, None])[1]
                    res["mappings"].append({"ext": g("NewExternalPort"), "proto": g("NewProtocol"), "int_host": g("NewInternalClient"),
                                            "int_port": g("NewInternalPort"), "desc": g("NewPortMappingDescription"),
                                            "enabled": g("NewEnabled")})
        except Exception as e:
            res.setdefault("errors", []).append(type(e).__name__)
    return res


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--top", action="store_true"); a = ap.parse_args()
    ports = range(1, 10001) if a.top else range(1, 65536)
    result = {"scanned_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "ports": f"1-{ports[-1]}", "hosts": {}}
    for name, host in HOSTS.items():
        ip = socket.gethostbyname(host)
        t0 = time.time()
        with cf.ThreadPoolExecutor(500) as ex:
            open_ports = sorted(p for p, ok in zip(ports, ex.map(lambda p: is_open(ip, p), ports)) if ok)
        result["hosts"][name] = {"host": host, "ip": ip, "open": [probe(ip, p) for p in open_ports],
                                 "scan_s": round(time.time() - t0, 1)}
        print(name, ip, open_ports)
    result["router_upnp"] = upnp_mappings()
    print(json.dumps(result["router_upnp"], indent=1)[:1500])
    OUT.write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
