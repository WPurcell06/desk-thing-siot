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
