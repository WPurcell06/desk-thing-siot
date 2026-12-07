# Post-it handwriting: training and evaluation plan (outline for the report)

Internal working notes. Structure and numbers only: the report prose is Will's. Fits objective **O5** and experiment
**E7** in `report/main.tex`, and adds two new experiments (**E8**, personalisation; **E9**, interpretation).

## What is being tested

| | Hypothesis | Varied | Measured | Baseline and controls |
|---|---|---|---|---|
| E7 | A local open model approaches cloud vision on post-its | Reader: Claude vision vs local model (e.g. Qwen2.5-VL 7B on the Mac via Ollama) | CER, WER, item accuracy, latency, cost | Same photos, same crop, same prompt (p1), same labels |
| E9 (new) | Reading a note is not the same as understanding it: the system can work out what a note means (which day, which lines are tasks vs events vs info) | Reader and arm, as in E7/E8; prompt p2 | Plan F1 (tasks and events the system would add, with the right day), date accuracy, action accuracy, note purpose | Same labels; compare against CER to show where misreading does and does not change the meaning |
| E8 (new) | Learning the writer's style lowers the error rate as labels accumulate | Profile size: 0, 2, 5, 10, 15, 20 labelled notes | CER/WER of the personal arm vs number of labels (learning curve) | Baseline arm on the same photos; each note held out of its own profile |

## Data collection protocol

- **Capture:** kiosk Post-it camera page (servo at the calibrated *down* position, 15°), full-res 2048×1536 still,
  JPEG plus a sidecar with time, servo position and trigger (button, hold gesture or cover/reveal).
- **Sample:** 10 to 20 notes to start, added over time (not all on one day), so the set includes different pens,
  sizes, colours of note, light (daylight, ceiling light, lamp only) and layouts (list, heading + list, scribbles,
  crossed-out items).
- **Freeze:** firmware 0.3.1 (image flip fixed), prompt version `p1`, model id and effort recorded per reading.
  Photos taken before fw 0.3.1 are flipped back in software (`extract.FLIP_BEFORE`).
- **Ethics:** notes may name other people (e.g. a name on the first test note). Agree with Dr Boyle what is allowed;
  option: label such notes `not_postit`, or blur names before any figure.

## Labelling (ground truth)

- Dashboard (`uv run postits/dashboard.py`, http://127.0.0.1:8791): each photo arrives from the Pi, is read, and is
  prefilled; correct the transcription line by line and the item list (`[ ]` to-do, `[x]` done, `- note`,
  `# heading`, `#project`, `@due`, `!high`).
- Log time spent labelling per note (it is the human cost of personalisation).

## How "training" works here (state it precisely)

- No model weights change. The personal arm adds a **style profile** to the prompt: words this writer's hand is
  misread as (from label vs baseline diffs), their vocabulary and abbreviations, projects, how notes are structured,
  and a few corrected examples. This is in-context personalisation, not fine-tuning.
- **Leakage control:** the profile used for a note is always rebuilt without that note's label (leave-one-out), so a
  note is never read with its own answer in the prompt.
- Optional extension if time allows: a small LoRA fine-tune of the local model on the labelled crops. Only worth it
  with well over 20 labels: say so as future work rather than claim it.

## Interpretation (E9): what the note means for the system

- Prompt p2 asks the reader, besides the text, for: the note's **purpose** (to-do list, schedule, reminder, notes,
  scratch), the **day it is for** (a heading such as "Mon" applies to every line under it), and an **action** per item
  (task = to-do list, event = calendar, info = keep, ignore = headings/filler), plus a one-line summary.
- Ground truth: in the dashboard, items take `@2026-12-14` for a resolved date and `>event` when the action is not the
  default; the note's purpose and day are set under the items box.
- Headline metric: **plan F1**, the overlap between the tasks/events the system would add from the model's reading and
  from the label. A task counts if its kind and date match and its text is within 25 % CER, so a single misread
  letter does not change the meaning but a wrong day does.
- Discussion point: plot plan F1 against CER per note. Notes with high CER but full plan F1 show misreads that do not
  matter; low CER with low plan F1 shows the reader read it right but understood it wrong (e.g. missed that "Mon"
  applied to the whole list).

## Model benchmark (E7)

- `uv run postits/bench.py <reader> ...` reads every labelled note with each reader (same crop, prompt p2, baseline
  arm) and prints one row per reader: CER, WER, item/date/action/section accuracy, plan F1, median seconds, output tokens.
- Candidates: local on the Mac (Qwen2.5-VL 7B and 3B, Llama 3.2 Vision 11B via Ollama), Claude (Opus/Sonnet/Haiku 5.5,
  needs `ant auth login`), Cloudflare Workers AI (Llama 3.2 11B Vision, needs an account token). Llama 3.2 Vision run
  locally is the same model Cloudflare hosts, so its accuracy row stands for the Cloudflare option; only latency differs.
- Rerun as labels accumulate; report the table at the final n with per-note paired differences.

## Metrics

- CER and WER on the transcription (case and spacing normalised).
- Exact-line rate, item count error, item kind accuracy, done-state accuracy.
- Due-date resolution accuracy, action accuracy, note purpose, plan F1 (E9; ties to the deadline part of O5).
- Latency per note and cost per note (tokens for Claude; seconds on the Mac for the local model).
- Report means with bootstrap 95% CIs (small n), plus the paired difference personal minus baseline per note.

## Figures and tables to produce

1. Learning curve: personal-arm CER vs number of labels in the profile, baseline as a flat dashed line, CI band.
2. Table: reader × arm (Claude baseline, Claude personal, local baseline, local personal) with CER, WER, item
   accuracy, latency, cost.
3. Example figure: one note, raw photo → straightened crop → baseline reading → personal reading, misreads highlighted.
4. Error breakdown: which mistakes the profile fixed (word swaps such as abbreviations) and which it did not
   (illegible words, layout).

## Threats to validity (for the discussion)

- One writer, small n: results say nothing about other people's handwriting.
- The profile is built from the same model's baseline mistakes, so it is tied to that model.
- Labels are written by the writer, who knows what they meant: ground truth can be "what I meant", not "what is
  legible". Keep labels to what is written.
- Light and camera focus vary: record the condition per photo and check the error does not just track it.

## Order of work

1. Get a reader running (Claude sign-in on the Mac, or a local model).
2. Photograph and label 10 notes; check the dashboard numbers by hand on two of them.
3. Run tune; record the learning curve at 5 and 10 labels.
4. Add notes over the following days up to about 20; rerun tune at each step.
5. Repeat the readings with the second reader (E7) on the same photos.
