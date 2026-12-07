# /// script
# requires-python = ">=3.10"
# dependencies = ["opencv-python-headless>=4.9", "numpy>=1.26"]
# ///
"""Find a post-it in a photo with OpenCV, and crop it square-on. Runs off the Pi (Mac / NAS / cloud).

Post-its are flat, saturated colour (yellow, pink, orange, green, blue) on a duller desk, so:
  1. HSV threshold on saturation and brightness (paper-white notes: a second, edge-based pass),
  2. close small gaps (handwriting cuts holes in the mask), take the largest blob,
  3. fit a four-corner outline (approxPolyDP, else the minimum-area rectangle),
  4. accept it if it is a plausible note: big enough, convex, aspect 0.4-2.5, fills its outline.
`warp` then maps the four corners to an upright rectangle (perspective transform) for reading.

    uv run postits/detect.py photo.jpg [--out crop.jpg] [--debug overlay.jpg]
"""
import argparse
import json
import sys

import cv2
import numpy as np

MIN_AREA = 0.02      # of the frame
MAX_AREA = 0.95


def order(pts):
    """Corners as top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s, d = pts.sum(1), np.diff(pts, axis=1).ravel()
    return np.array([pts[s.argmin()], pts[d.argmin()], pts[s.argmax()], pts[d.argmax()]], dtype=np.float32)


def _quad(cnt):
    peri = cv2.arcLength(cnt, True)
    for eps in (0.02, 0.03, 0.05, 0.08):
        ap = cv2.approxPolyDP(cnt, eps * peri, True)
        if len(ap) == 4 and cv2.isContourConvex(ap):
            return order(ap)
    return order(cv2.boxPoints(cv2.minAreaRect(cnt)))


def _masks(img):
    """Candidate masks. The note is a minority of the frame, so the frame's median colour stands for the desk and the
    note is what differs from it most (in Lab, after a blur so sensor noise and pen strokes do not count)."""
    blur = cv2.GaussianBlur(img, (0, 0), max(1.0, img.shape[1] / 320.0))
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(blur, cv2.COLOR_BGR2LAB).astype(np.float32)
    med = np.median(lab.reshape(-1, 3), axis=0)
    dist = np.linalg.norm(lab - med, axis=2)
    d8 = np.clip(dist * 2, 0, 255).astype(np.uint8)
    otsu, _ = cv2.threshold(d8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    far = dist >= max(20.0, otsu / 2.0)
    s, v = hsv[..., 1], hsv[..., 2]
    colour = (far & (s >= 60) & (v >= 90)).astype(np.uint8) * 255
    pale = (far & (s < 50) & (v >= 170)).astype(np.uint8) * 255   # white / pastel notes
    # a big note can be most of the frame, so it IS the median colour and differs from nothing: also take any strongly
    # coloured, bright region on its own
    vivid = ((s >= 70) & (v >= 140)).astype(np.uint8) * 255
    # the note's own hue, at any brightness: a shadow across part of the note (a monitor, a hand) darkens it but keeps
    # the hue, so this keeps the shaded strip that the brightness tests cut off
    masks = []
    if vivid.any():
        hh = hsv[..., 0].astype(np.int16)
        note_h = int(np.median(hh[vivid > 0]))
        dh = np.minimum(np.abs(hh - note_h), 180 - np.abs(hh - note_h))
        masks.append(("hue", ((dh <= 8) & (s >= 60) & (v >= 60)).astype(np.uint8) * 255))
    return masks + [("colour", colour), ("pale", pale), ("vivid", vivid)]


def find(img):
    """Best post-it in a BGR image: {"corners": [[x, y] x4], "score": 0-1, "area": fraction, "kind": ...} or None."""
    h, w = img.shape[:2]
    k = max(3, int(round(min(h, w) / 40)) | 1)
    best = None
    for kind, m in _masks(img):
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)), iterations=2)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
        cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(cnts, key=cv2.contourArea, reverse=True)[:3]:
            area = cv2.contourArea(c) / float(w * h)
            if not (MIN_AREA <= area <= MAX_AREA):
                continue
            q = _quad(c)
            qa = cv2.contourArea(q) / float(w * h)
            if qa <= 0:
                continue
            fill = min(1.0, area / qa)                   # how much of the outline the blob fills
            sides = [np.linalg.norm(q[i] - q[(i + 1) % 4]) for i in range(4)]
            aspect = (sides[0] + sides[2]) / max(1e-6, sides[1] + sides[3])
            if fill < 0.75 or not (0.4 <= aspect <= 2.5):
                continue
            touches = sum(1 for x, y in q if x < 2 or y < 2 or x > w - 3 or y > h - 3)
            score = fill * min(1.0, area / 0.08) * (0.6 if touches >= 2 else 1.0) * (0.8 if kind == "pale" else 1.0)
            if best is None or score > best["score"]:
                best = {"corners": q.round(1).tolist(), "score": round(float(score), 3), "area": round(area, 4), "kind": kind}
    return best


def warp(img, corners, long_side=1400):
    """Crop the note square-on. Output keeps the note's own aspect ratio."""
    q = order(corners)
    wa = max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3]))
    ha = max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1]))
    sc = long_side / max(wa, ha, 1)
    W, H = max(1, int(wa * sc)), max(1, int(ha * sc))
    M = cv2.getPerspectiveTransform(q, np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype=np.float32))
    return cv2.warpPerspective(img, M, (W, H), flags=cv2.INTER_CUBIC)


def _ink(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, (600, max(1, int(600 * g.shape[0] / g.shape[1]))), interpolation=cv2.INTER_AREA)
    b = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 15)
    m = int(0.04 * min(b.shape))                     # ignore the note's own edge
    b[:m] = 0
    b[-m:] = 0
    b[:, :m] = 0
    b[:, -m:] = 0
    return b


def _banding(b):
    """How strongly the ink falls into horizontal lines (spread of the smoothed row profile)."""
    p = cv2.GaussianBlur(b.mean(axis=1).astype(np.float32).reshape(-1, 1), (1, 9), 0).ravel()
    return float(p.std() / (p.mean() + 1e-6))


def _left_aligned(b):
    """> 0 when lines start at a steady left margin and end raggedly (upright Latin writing); < 0 when upside down."""
    rows = np.where(b.mean(axis=1) > 0.02 * 255)[0]
    if len(rows) < 5:
        return 0.0
    bands, cur = [], [rows[0]]
    for r in rows[1:]:
        if r - cur[-1] > 3:
            bands.append(cur)
            cur = [r]
        else:
            cur.append(r)
    bands.append(cur)
    st, en = [], []
    for bd in bands:
        if len(bd) < 6:
            continue
        cols = np.where(b[bd[0]:bd[-1] + 1].sum(axis=0) > 0)[0]
        if len(cols):
            st.append(cols[0])
            en.append(cols[-1])
    if len(st) < 2:
        return 0.0
    W = b.shape[1]
    return float((np.std(en) - np.std(st)) / W + (W - np.mean(en) - np.mean(st)) / W)


def upright(img, min_conf=0.08):
    """Turn a straightened note so its writing reads left to right. Returns (image, degrees turned clockwise, info).
    Lines of writing make the ink band horizontally (picks 0/180 vs 90/270). Which way up: a steady left margin, plus
    writing that starts at the top of the note (blank space at the bottom). Leaves the image alone when the cue is weak."""
    turned = 0
    h_band, v_band = _banding(_ink(img)), _banding(_ink(cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)))
    if v_band > 1.2 * h_band:
        img, turned = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE), 90
    b = _ink(img)
    left = _left_aligned(b)
    ys = np.where(b > 0)[0]
    top = (0.5 - ys.mean() / b.shape[0]) if len(ys) else 0.0   # notes are written from the top: blank space is at the bottom
    up = left + 2.5 * top
    if up < -min_conf:
        img, turned = cv2.rotate(img, cv2.ROTATE_180), (turned + 180) % 360
    return img, turned, {"banding": round(max(h_band, v_band) / max(1e-6, min(h_band, v_band)), 2), "left": round(left, 2),
                         "top": round(float(top), 2)}


def scale_corners(corners, from_wh, to_wh):
    fx, fy = to_wh[0] / float(from_wh[0]), to_wh[1] / float(from_wh[1])
    return [[x * fx, y * fy] for x, y in corners]


def overlay(img, det):
    out = img.copy()
    if det:
        cv2.polylines(out, [np.int32(det["corners"])], True, (0, 255, 0), max(2, img.shape[1] // 300))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("--out", help="write the straightened crop here")
    ap.add_argument("--debug", help="write the photo with the detected outline here")
    a = ap.parse_args()
    img = cv2.imread(a.image)
    if img is None:
        sys.exit("cannot read %s" % a.image)
    det = find(img)
    print(json.dumps(det))
    if a.debug:
        cv2.imwrite(a.debug, overlay(img, det))
    if a.out and det:
        cv2.imwrite(a.out, warp(img, det["corners"]))


if __name__ == "__main__":
    main()
