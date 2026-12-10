# Desk Thing (iPhone app)

SwiftUI, iOS 17+, no third-party packages. Project: `ios/DeskThing/DeskThing.xcodeproj` (made from `project.yml` with `xcodegen generate`). Scheme `DeskThing`, bundle id `uk.wpurcell.deskthing`, HealthKit entitlement on.

- **Today**: Now card (current task and its source), desk state, live breathing + heart rate (polls `/api/vitals` every 10 s), and upcoming deadlines (to-dos with a deadline). The RF block-length range, the 15-min block-start chance and deep-work minutes come from `GET /api/forecast`, which the Hub does not serve yet. Until it does, those cards say so.
- **Body**: breathing (radar) and Whoop HR from the Hub (`/api/vitals/series`). Heart rate, HRV (SDNN), resting HR, sleep and steps come from Apple Health on the phone (Swift Charts).
- **Settings**: Hub URL, bearer token, Cloudflare Access id and secret (all in the Keychain), Allow Health access, Sync health now (the last 7 days, then only new samples, via anchored queries; the Hub de-duplicates on the sample UUID), and a Sample data switch for showing the screens without the Hub.

## Steps for Will

1. Open `ios/DeskThing/DeskThing.xcodeproj`. Under Signing & Capabilities, check the Team. It is preset to the GSD app's team (W56LF758WF); change it if needed. HealthKit must stay in the capabilities.
2. Plug in the iPhone, pick it as the run target, and press ⌘R. The first time, trust the developer under Settings → General → VPN & Device Management.
3. Credentials: a Debug build to the phone copies the Hub URL, `~/.config/gsd/tokens/iphone` and `~/.config/gsd/cf-access.env` into the app, so there's nothing to type. Otherwise, paste them in Settings → Save → Test connection.
4. In Settings, tap Allow Health access and allow every type, then tap Sync health now.
5. Hub: the merged server (branch `deploy/ios-vitals` in ~/dev/gsd) was copied to the NAS, and the previous version was backed up to `stack-backups/gsd-20261209-202044`. In Dockge, open stack `gsd`, then **Edit → Deploy**, to make `/api/vitals` and `/api/health/ingest` live.

## Screenshots (sample data)

`ios/screenshots/today.png`, `body.png`, `settings.png`. To make them again: build for a simulator, then `xcrun simctl launch <sim> uk.wpurcell.deskthing -demoMode YES -tab body`.

## Live forecast (A3 models)

`tools/forecast_live.py` fits the A3 random forests (hazard: block starts in the next 15 min; block length with a 10th–90th percentile range) on the cleaned analysis data. Every 5 min it rebuilds today's focus blocks from the Mac activity log and PUTs the result to the Hub (`PUT /api/forecast`, mac-agent token). The app reads `GET /api/forecast`; a forecast older than 30 min is served with the predictions blanked.

- Runs as a launchd agent `uk.wpurcell.desk-forecaster` (plist next to the script). Log: `~/Library/Logs/desk-forecaster.log`.
- Remove it: `launchctl bootout gui/$(id -u)/uk.wpurcell.desk-forecaster && rm ~/Library/LaunchAgents/uk.wpurcell.desk-forecaster.plist`
- Retrain: `cd ~/dev/bench/analysis && DESK_REPO=~/dev/bench .venv/bin/python ~/dev/bench-ios/tools/forecast_live.py train`
- The live block-length model drops two features the Mac log can't give at block start (desk-at-start, app category). Its test-week MAE is 41.0 min, against 43.7 for the median baseline; the report's full model scores 40.

## Tabs (9 Dec 2026)
- **Today**: Now card suggests the best open task for the next block (priority, then due date; estimate must fit the forecast's upper range), forecast range, desk state, today's desk sessions. "In a block" needs the desk radar to say *present*. Settings: gear at the top right.
- **Tasks**: Today / Upcoming / Someday / Done. Add, edit, swipe to complete or delete, long-press for priority. Kept on the phone (Application Support/tasks.json) and synced to the Hub: idempotent upserts by phone-made id, then `GET /api/sync`. Canvas deadlines (`tools/canvas_to_hub.py`) and other non-app sources are read-only.
- **Calendar**: day/week agenda from the phone's calendars, plus tasks due that day and Canvas deadlines. Events whose URL or notes hold a Granola link get a *Meeting notes* button (link only; Granola's local cache is encrypted, so nothing is read from it). The app pushes today..+7 days to `PUT /api/calendar/events` for the desk kiosk on launch, foreground, pull-to-refresh and a background refresh (needs the Hub's `calendar:write` grant for the `iphone` token).
- **Insights**: time at the desk per day (focused part, 7-day average, days without good radar shown grey), Week/Month/All, every desk session with its focus score ring and breakdown. Data from `tools/desk_history.py` (run by hand: `DESK_REPO=~/dev/bench ~/dev/bench/analysis/.venv/bin/python tools/desk_history.py`), which also writes `ios/desk_time_history.csv` and `ios/desk_sessions.csv`.

### Focus score (0-100), per desk session
Weighted mean × 100 of the parts that were measured (the weights renormalise over those present; missing parts are listed):
working_share 0.45 (share of Mac-logged minutes in "working"), switches 0.20 (1 − category changes per hour ÷ 20),
interruptions 0.15 (1 − absences per hour ÷ 4), stillness 0.20 (share of radar frames "still"). Breathing and heart rate are not used.
Tasks completed in the session are listed for context only. Sessions before task tracking began (9 Dec evening) show "no task data".
