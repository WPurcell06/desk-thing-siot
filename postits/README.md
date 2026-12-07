# Post-it pipeline (runs on the NAS / Mac / cloud, never on the Pi)

The Pi only captures: the kiosk's **Post-it camera** page aims the servo and asks the recorder for a full-res still
(`POST /api/cam/snap?tag=postit`). The recorder saves `snaps/YYYYMMDD/snap-<utc>-postit.jpg` plus a `.json` sidecar
(time, size, servo position, saved-position name) in the run folder, and the nightly `scripts/sync_pi_data.sh` copies
them to `data/raw/pi/<run>/snaps/` on the Mac and on to the NAS. Everything below works on those copies.

**Dashboard (start here):** `uv run postits/dashboard.py`, then http://127.0.0.1:8791. It pulls each new post-it
photo from the Pi (SSH tunnel), reads it (baseline and personal), lets you correct it, and shows the learning curve.
"Tune" re-reads every labelled note with the current profile. `POSTITS_MODEL=ollama:<model>` uses a local open model
instead of Claude. Plan for the report: `docs/postit-training-plan.md`.

The individual steps, if you want them by hand:

```
ant auth login                                                 # or set ANTHROPIC_API_KEY
uv run postits/extract.py --print                              # 1. baseline reading of every new photo
uv run postits/label.py                                        # 2. correct readings -> labels  (http://127.0.0.1:8790)
uv run postits/extract.py --arm personal --labelled-only       # 3. personalised arm, each note held out of its own profile
uv run postits/evaluate.py                                     # 4. CER / WER / item scores, baseline vs personal
uv run postits/style_profile.py                                # what has been learned so far (profile.json)
```

**Gesture capture:** `uv run postits/watch.py --pi pi@deskpi.local` (Mac or NAS) watches the low-res
preview through an SSH tunnel, finds the post-it with OpenCV (`detect.py`), and when you hold one up and keep it
still for ~1.2 s it takes the full-res photo (sidecar `trigger: hold` plus the note's corners). Take the note away
before the next one. Second gesture: cover the lens with your hand for ~0.4 s, then take it away; the photo is taken
once the view has settled (`trigger: reveal`), handy for a note stuck where the servo points. `--gesture hold|reveal`
limits it to one. The kiosk page shows each gesture photo as it arrives. `--dry-run` only prints detections;
`--debug-dir out/` saves every preview with the outline drawn.

**Crop:** before Claude reads a photo, `extract.py` finds the note in the full-res still and straightens it
(perspective warp, saved in `data/crops/`), falling back to the gesture's corners, then to the whole photo
(`--no-crop` to always send the whole photo). The result line records which (`crop.source`).

`--snaps <dir>` points at another copy (e.g. the NAS share). Data lives in `postits/data/` (git-ignored):
`results.jsonl` (model readings, one line per photo and arm), `labels.jsonl` (your corrections), `profile.json`,
`eval.csv`. All files are append-only; the latest line for a photo wins.

## How it learns the handwriting (v1)

1. **Baseline**: Claude (vision, `claude-opus-5-5`, structured output `common.PostIt`) reads the photo with a generic
   instruction: verbatim lines with confidence, items (to-do / note / heading, done, due as written + resolved date,
   project, priority), unreadable bits, a phrase on the layout.
2. **Labels**: you fix the transcription and items in `label.py` (prefilled, so it is mostly corrections).
3. **Profile** (`style_profile.py`): from labels and the baseline readings of the same photos it learns words the
   model misreads in this handwriting (`lob -> lab`), the vocabulary and abbreviations actually used, projects,
   and how notes are structured (dash lists, ticks, headings, dates), plus a few true examples.
4. **Personal arm**: the same call with the profile in the prompt. When a photo is labelled, its own label is left out
   of the profile (held out), so `evaluate.py` compares like with like on the same photos.

Labels are also the training set for v2: with ~200 labelled lines, fine-tune a line-level handwriting model
(e.g. TrOCR) on line crops, and compare it with the two arms using the same `evaluate.py`.

Tests (offline, no API): `cd postits && uv run --with pydantic --with opencv-python-headless --with numpy python -m unittest discover -s tests`
