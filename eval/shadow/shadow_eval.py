"""Shadow vs hand over the note, per saved tap decision (postits/data/fingers/taps/*).

The tap check's "hand shape" evidence is the share of the note that differs from the background by > 40 on any channel:
an arm's shadow (reaching for the dial) passes. A shadow scales R, G, B together, so the chromaticity (r, g, b) / (r+g+b)
barely moves; skin over a coloured note moves it a lot. Per decision: the max over the tap window of the share of the
note's outline whose chromaticity is more than CHROMA_T from the note's own (median over all saved frames; no background
frame needed, which matters when the hand was already over the note before the tap).
Writes results.csv and a contact sheet (frame with the highest lum in the window) for labelling by eye.

    uv run --with opencv-python-headless --with numpy python eval/shadow/shadow_eval.py [glob]
"""
import csv, glob, json, os, sys
import cv2
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "postits"))
import detect  # noqa: E402

CHROMA_T = 0.06
HERE = os.path.dirname(os.path.abspath(__file__))
TAPS = os.path.join(HERE, "..", "..", "postits", "data", "fingers", "taps")


def chroma(img):
    f = img.astype(np.float32) + 1.0
    return f / f.sum(axis=2, keepdims=True)


def measures(img, bg, mask):
    n = np.count_nonzero(mask)
    lum = cv2.absdiff(cv2.GaussianBlur(img, (7, 7), 0), bg).max(axis=2) > 40
    dc = np.abs(chroma(cv2.GaussianBlur(img, (7, 7), 0)) - chroma(bg)).sum(axis=2) > CHROMA_T
    return np.count_nonzero(lum & mask) / n, np.count_nonzero(dc & mask) / n


def note_poly(frames):
    """The note outline: detect.find on every frame, keep the largest find (the hand often hides part of it)."""
    best = None
    for im in frames:
        d = detect.find(im)
        if d:
            a = cv2.contourArea(np.float32(d["corners"]))
            if best is None or a > best[0]:
                best = (a, d["corners"])
    return best and best[1]


def main():
    pat = sys.argv[1] if len(sys.argv) > 1 else "*"
    rows, tiles = [], []
    for d in sorted(glob.glob(os.path.join(TAPS, pat))):
        try:
            at = json.load(open(os.path.join(d, "decision.json")))["at"]
        except (OSError, ValueError, KeyError):
            continue
        fs = sorted(glob.glob(os.path.join(d, "*.jpg")), key=lambda f: int(os.path.basename(f)[:-4]))
        fr = [(int(os.path.basename(f)[:-4]) / 1000, cv2.imread(f)) for f in fs]
        fr = [(t, im) for t, im in fr if im is not None]
        if len(fr) < 4:
            continue
        shape = max((im.shape for _, im in fr), key=lambda s: sum(1 for _, i in fr if i.shape == s))
        fr = [(t, im) for t, im in fr if im.shape == shape]
        corners = note_poly([im for _, im in fr])
        if corners is None:
            continue
        mask = np.zeros(shape[:2], np.uint8)
        cv2.fillPoly(mask, [np.int32(corners)], 255)
        mask = mask > 0
        # the note's own colour: median chromaticity of the outline over every frame (the note is most of it)
        ref = np.median(np.concatenate([chroma(cv2.GaussianBlur(im, (7, 7), 0))[mask] for _, im in fr]), axis=0)
        # background like the live watcher's (an average of clear frames): the 3 frames where the most of the outline
        # has the note's colour, then per pixel: did the chromaticity move from the background? (a shadow: hardly)
        cs = [chroma(cv2.GaussianBlur(im, (7, 7), 0)) for _, im in fr]
        clear = [float((np.abs(c[mask] - ref).sum(axis=1) <= CHROMA_T).mean()) for c in cs]
        top = np.argsort(clear)[-3:]
        # outline again, from the clearest frames only (like the watcher's remembered note, found while nothing covers it)
        c2 = note_poly([fr[i][1] for i in top])
        if c2 is not None:
            corners = c2
            mask = np.zeros(shape[:2], np.uint8)
            cv2.fillPoly(mask, [np.int32(corners)], 255)
            mask = mask > 0
        bgc = np.mean([cs[i] for i in top], axis=0)
        win = [(i, t, im) for i, (t, im) in enumerate(fr) if at - 1.8 <= t <= at + 0.05] or [(i, t, im) for i, (t, im) in enumerate(fr)][-6:]
        vals = []
        for i, t, im in win:
            vals.append((float((np.abs(cs[i][mask] - bgc[mask]).sum(axis=1) > CHROMA_T).mean()), im))
        cmax, im_best = max(vals, key=lambda v: v[0])
        name = os.path.basename(d)
        rows.append({"decision": name, "result": name.rsplit("-", 1)[1], "colour_max": round(cmax, 3), "frames": len(win)})
        tile = cv2.resize(im_best, (240, 180))
        cv2.polylines(tile, [np.int32(np.array(corners) * [240 / shape[1], 180 / shape[0]])], True, (0, 255, 255), 1)
        cv2.putText(tile, name[2:], (3, 13), 0, 0.42, (0, 255, 255), 1)
        cv2.putText(tile, "colour %.2f" % cmax, (3, 175), 0, 0.5, (255, 255, 0), 1)
        tiles.append((cmax, tile))
    tiles = [t for _, t in sorted(tiles, key=lambda x: x[0])]
    with open(os.path.join(HERE, "results_%s.csv" % pat.replace("*", "all")), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    per = 8
    while len(tiles) % per:
        tiles.append(np.zeros((180, 240, 3), np.uint8))
    sheet = np.vstack([np.hstack(tiles[i:i + per]) for i in range(0, len(tiles), per)])
    cv2.imwrite(os.path.join(HERE, "sheet_%s.jpg" % pat.replace("*", "all")), sheet)
    for r in sorted(rows, key=lambda r: r["colour_max"]):
        print(r["decision"], r["colour_max"])


if __name__ == "__main__":
    main()
