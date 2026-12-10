"""PUT Granola meeting links (title, start, end, URL only; never notes or transcripts) to the Hub's /api/meetings.
The meeting list comes from the Granola connector as JSON (Granola's own files on the Mac are encrypted):
    [{"id": "not_...", "title": "...", "meeting_at": "ISO", "end": "ISO"|null, "folders": ["Folder title", ...]|null}, ...]
Meetings in an excluded folder (default: Complaint), or whose folders are unknown (null), are left out.
    python3 tools/granola_links.py meetings.json --from 2026-11-16 --to 2026-12-31 [--exclude Complaint] [--dry-run]
"""
import argparse, json, os, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("file"); ap.add_argument("--from", dest="start", required=True); ap.add_argument("--to", dest="end", required=True)
ap.add_argument("--exclude", action="append", default=None); ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()
exclude = set(a.exclude or ["Complaint"])
keep = []
for m in json.load(open(a.file)):
    folders = m.get("folders")
    if folders is None or exclude & set(folders):
        continue
    keep.append({"meeting_id": m["id"], "title": m.get("title", ""), "start": m["meeting_at"], "end": m.get("end"),
                 "url": f"https://notes.granola.ai/d/{m['id']}", "source": "granola"})
body = {"window_start": a.start + "T00:00:00Z", "window_end": a.end + "T00:00:00Z", "meetings": keep}
print(f"{len(keep)} meeting links to send (excluded folders: {sorted(exclude)}; unknown-folder meetings skipped)")
if not a.dry_run:
    tok = open(os.path.expanduser("~/.config/gsd/tokens/mac-agent")).read().strip()
    req = urllib.request.Request(os.environ.get("HUB_URL", "http://nas.local:8787") + "/api/meetings", method="PUT",
                                 data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    print(urllib.request.urlopen(req, timeout=20).read().decode())
