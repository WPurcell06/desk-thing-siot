# Post-it to-dos: what the kiosk gets (contract v1, 9 Dec 2026)

The server now decides which to-dos come from a post-it. The reader is `postits/dashboard.py`, which runs on the NAS (or on the Mac until the move). It uses `postits/todos.py`.
The kiosk only shows those to-dos and saves them. It no longer works out a title from `out.items`: drop `draft()`.

## Where it comes from
`GET /api/postit/reads?since=<seq>` is unchanged: `{"seq", "reads": [...]}`. Each read keeps its existing fields (`file, out, seconds, model, arm, meta, at, seq, received`) and gains a new one:

```json
"todos": {
  "version": 1,
  "note_id": "pn_9e50e133b4ce",          // same writing gives the same id (a re-photo of an unchanged note)
  "snap": "snap-20261209-212814-postit.jpg",
  "model": "claude-sonnet-5-5",
  "purpose": "todo_list",                 // todo_list | schedule | reminder | notes | scratch | other | null
  "for_date": null,
  "summary": "…one sentence…",
  "todos": [                              // reading order; [] means nothing to add
    {"id": "pn_9e50e133b4ce-1", "title": "Software Section", "due": null, "time": null,
     "priority": null, "project": null, "kind": "task", "checklist": [], "source_items": [1]}
  ],
  "skipped": [{"text": "Test", "reason": "done", "source_item": 0}]   // reason: done | info | scratch | heading
}
```
JSON Schema: `postits/todos.schema.json`.

Field notes:
- `due` is `YYYY-MM-DD` or null. It's set only when a date is written on the note: on the line, in a day heading above it, or for the whole note. Never default it to today.
- `time` is as written, lower case (`5pm`, `10:30`), or null.
- `priority` is `high`, `low` or null.
- `kind` is `task` or `event` (an event is something at a set time). Both are to-dos.
- `checklist` lists the open sub-items as plain strings. Done sub-items are already removed.

## What the kiosk should do
1. If `todos` is missing (a reader older than this contract), fall back to today's behaviour. This applies only during the switch-over.
2. If `todos.todos` is empty, show "Nothing to add" (plus `summary` if you like). Don't auto-add and don't create a to-do.
3. With one to-do, the card works as now: its title, due and checklist; Add / Fix / Discard; and the 8 s auto-add.
4. With several to-dos, show one card with every title listed (e.g. "3 to-dos: gym 5pm · Oat milk · laundry"). Add and the auto-add create all of them, one Hub `createTodo` per entry, each with its own `due`, `checklist` and `project`. Discard drops them all. Fix on phone opens the note.
5. Detect "same note again" by `note_id`, not by title. Keep the 2-min memory, keyed by `note_id`.
6. Never show or add anything that appears in `skipped`.
7. Use each entry's `id` as the Hub to-do's source key, if the Hub has one, so a retry can't add the same item twice.

## Examples (from the 35 labelled notes plus 9 Dec)
| on the note | `todos` |
|---|---|
| ~~Test~~ / Software Section | 1: "Software Section" (Test skipped: done) |
| Mon / gym 5pm / Oat milk / laundry. | 3, each due Mon 14 Dec; the first has time 5pm |
| Groceries: / eggs / rice / coffee | 1: "Groceries", checklist [eggs, rice, coffee] |
| Ethics form / ref… / deadline Fri / sign it / send to David | 2 ("sign it", "send to David."), project "Ethics form", due Fri 11 Dec |
| all items ticked or struck out | [] (Nothing to add) |
| notes page (Product management …) | [] |

Overall, the 35 labelled notes give 66 to-dos, and 8 of the notes add nothing.
