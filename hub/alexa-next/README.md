# "Alexa, what's next?" (custom skill "Desk Thing")

Answers with the Hub's Now pick, e.g. "Next up: Software Section, about 45 minutes. SIOT Coursework Submission is due
tomorrow at 4 pm." If nothing is on the list it gives the next deadline. Read-only: it never changes a to-do.

Separate from the lamp's Smart Home skill in `hub/alexa/`, which is unchanged.

```
"Alexa, what's next?" -> Alexa routine -> "open desk planner" -> custom skill Desk Thing (amzn1.ask.skill.7e3c1fdb-259b-4be0-8eb6-effebf794764)
  -> AWS Lambda desk-thing-whats-next (eu-west-1, Python)
  -> https://gsd.example.com/api/todos?view=today | view=upcoming | /api/forecast
     (Cloudflare Access service token gsd-iphone + Hub bearer token, through the existing tunnel route 4)
```

No Hub deploy was needed: the public route and endpoints already exist.

## Files

| File | What |
|---|---|
| `lambda_function.py` | skill code, no secrets (reads HUB_TOKEN, CF_ACCESS_CLIENT_ID, CF_ACCESS_CLIENT_SECRET from the Lambda environment), standard library only |
| `interaction-model.json` | invocation "desk planner", `WhatsNextIntent` and the built-ins |
| `make_paste.py` | writes `lambda_function.paste.py` (git-ignored, mode 600) with the secrets filled in |

The Now rule copies the kiosk's (`src/v2/views.ts`, `rankedTodos`): Today's open tasks plus anything due in 48 h,
Canvas deadlines excluded, sorted by fits `block_length.hi_min`, then priority, then soonest due. A task pinned on the
kiosk is kept in the kiosk's local storage, so Alexa does not see it.

## Console steps (about 10 minutes)

Copy commands (run on the Mac):

```bash
pbcopy < ~/dev/bench/hub/alexa-next/interaction-model.json
```

```bash
pbcopy < ~/dev/bench/hub/alexa-next/lambda_function.paste.py
```

1. https://developer.amazon.com/alexa/console/ask → **Create skill**. Name `Desk Thing`, language **English (UK)**
   (the same as the Echo). Type **Custom**, hosting **Alexa-hosted (Python)**, region **EU (Ireland)**. Template
   **Start from scratch** → **Create skill**. Wait about a minute while it sets up.
2. **Build** tab → Interaction Model → **JSON Editor**. Copy the model (first command), select all in the editor, paste,
   **Save**, then **Build skill**.
3. **Code** tab → `lambda_function.py`. Copy the code (second command), select all, paste, **Deploy**.
4. **Test** tab → set the dropdown to **Development** → type `open desk planner`. Alexa should answer.
5. Alexa app → **More → Routines → +**. When: **Voice** → `what's next`. Action: **Custom** → `open desk planner`.
   "From" / device: your Echo. **Save**.

Now "Alexa, what's next?" works. "Alexa, ask desk planner what's next" works without the routine.

## Secrets

The paste file contains the Hub `hub`-scope token (shared with the kiosk) and the Cloudflare Access service token. It
lives in Amazon's private code store for the skill. Better later: make a separate token
(`uv run gsd-token create --name alexa --scope hub`, see `~/dev/gsd/docs/deploy.md`), run
`python3 make_paste.py ~/.config/gsd/tokens/alexa`, paste and Deploy again. Then it can be revoked on its own.

## Undo

Delete the skill in the developer console and the routine in the Alexa app.

## Note, 9 Dec 2026

Amazon stopped allowing new Alexa-hosted skills on 8 Dec 2026, so the steps above (Alexa-hosted) no longer work. The
skill was created with "Provision your own" and the code runs as an AWS Lambda in eu-west-1, like the lamp skill:
trigger "Alexa Skills Kit" with the skill ID, the Lambda ARN as the skill's default endpoint, and the three secrets as
Lambda environment variables (values in ~/.config/gsd/tokens/hub and ~/.config/gsd/cf-access.env).
