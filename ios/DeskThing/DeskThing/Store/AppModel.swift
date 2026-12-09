import Foundation
import Observation

/// Everything the screens show. Loads from the Hub, from HealthKit, or from sample data in demo mode.
@MainActor @Observable
final class AppModel {
    /// A block counts as in progress only when the desk radar says someone is there:
    /// Mac activity alone (agents, builds) must never show "In a block".
    var inBlockNow: Bool { forecast?.inBlock == true && now?.desk.state == "present" }

    // connection
    var config: HubConfig? = Keychain.loadConfig()
    var demoMode: Bool = UserDefaults.standard.bool(forKey: "demoMode") {
        didSet { UserDefaults.standard.set(demoMode, forKey: "demoMode") }
    }
    var client: HubClient? { config.map { HubClient(config: $0) } }
    var isLive: Bool { !demoMode && config != nil }

    // Tasks (kept on the phone, synced with the Hub)
    var tasks = TaskStore(persist: !UserDefaults.standard.bool(forKey: "demoMode"))

    // Focus timer on one task (kept across launches)
    var focusTaskID: String? = UserDefaults.standard.string(forKey: "focusTaskID")
    var focusStartedAt: Date? = UserDefaults.standard.object(forKey: "focusStartedAt") as? Date
    /// The task whose full-screen view is open (shared by Today, Tasks and Calendar).
    var openTaskID: String?
    var openTaskEditing = false

    /// deskthing://task/<id> opens the task; deskthing://task/<id>/edit opens it straight in the edit form.
    func handle(url: URL) {
        guard url.scheme == "deskthing", url.host == "task" else { return }
        let parts = url.pathComponents.filter { $0 != "/" }
        guard let id = parts.first else { return }
        openTaskEditing = parts.dropFirst().first == "edit"
        openTaskID = id
        Task { await refreshTasks() }     // a post-it added on the kiosk a moment ago may not be here yet
    }

    func startFocus(_ id: String) {
        focusTaskID = id; focusStartedAt = Date()
        UserDefaults.standard.set(id, forKey: "focusTaskID"); UserDefaults.standard.set(focusStartedAt, forKey: "focusStartedAt")
    }

    func stopFocus() {
        focusTaskID = nil; focusStartedAt = nil
        UserDefaults.standard.removeObject(forKey: "focusTaskID"); UserDefaults.standard.removeObject(forKey: "focusStartedAt")
    }

    // Insights
    var deskDays: [DeskDay] = []
    var deskSessions: [DeskSession] = []
    var insightsError: String?
    var todaySessions: [DeskSession] {
        let start = Calendar.current.startOfDay(for: Date()).addingTimeInterval(4 * 3600)
        let dayStart = Date() < start ? start.addingTimeInterval(-86400) : start
        return deskSessions.filter { $0.start >= dayStart }.sorted { $0.start < $1.start }
    }

    // Today
    var now: NowResponse?
    var forecast: Forecast?
    var forecastMissing = false          // the Hub has no /api/forecast yet
    var deadlines: [Deadline] = []
    var todayError: String?
    var todayLoadedAt: Date?

    // vitals (radar breathing + Whoop HR via the Pi)
    var vitals: Vitals?
    var vitalsMissing = false            // /api/vitals not deployed yet
    var breathSeries: [BreathReading] = []
    var hrSeries: [HRReading] = []

    // Body (HealthKit on this phone)
    var heartRate: [ChartPoint] = []
    var hrv: [ChartPoint] = []
    var restingHR: [ChartPoint] = []
    var sleep: [ChartPoint] = []
    var steps: [ChartPoint] = []
    var healthError: String?

    // Settings
    var syncStatus: String?
    var syncing = false
    var lastSync: Date? = UserDefaults.standard.object(forKey: "lastHealthSync") as? Date

    init(demo: Bool? = nil) {
        if let demo { demoMode = demo }
        if demoMode { loadMock() }
    }

    // MARK: Today

    func refreshToday() async {
        if demoMode || config == nil { if demoMode { loadMock() }; return }
        guard let c = client else { return }
        do {
            now = try await c.now()
            todayError = nil
            todayLoadedAt = Date()
        } catch {
            todayError = error.localizedDescription
        }
        do {
            let f = try await c.forecast()
            forecast = f
            forecastMissing = f.available != true
        } catch {
            forecast = nil; forecastMissing = true    // 404 (older Hub) or offline
        }
        await tasks.sync(client)
        await pushCalendar()
        await refreshInsights()
        var found: [Deadline] = []
        let today = Calendar.current.startOfDay(for: Date())
        for view in ["today", "upcoming"] {
            if let groups = try? await c.todos(view: view).groups {
                for t in groups.flatMap(\.items) {
                    if let d = t.deadlineDate, d >= today, !found.contains(where: { $0.title == t.title }) {
                        found.append(Deadline(title: t.title, due: d, course: t.tags?.first))
                    }
                }
            }
        }
        deadlines = found.sorted { $0.due < $1.due }.prefix(5).map { $0 }
        await refreshVitals()
    }

    // MARK: Launch, foreground, calendar

    var calendarStatus: String?

    func onLaunch() async {
        if demoMode { return }
        _ = await CalendarService.shared.requestAccess()
        await onForeground()
    }

    func onForeground() async {
        if demoMode || config == nil { return }
        await pushCalendar()
        await tasks.sync(client)
    }

    func pushCalendar() async {
        // `-noCalendarPush YES`: simulator screenshots against the real Hub must not replace its calendar with the sim's empty one
        if demoMode || config == nil || UserDefaults.standard.bool(forKey: "noCalendarPush") { return }
        calendarStatus = await CalendarService.shared.push(client)
    }

    func refreshInsights() async {
        if demoMode { return }
        guard let c = client else { return }
        let to = Day.string(Date().addingTimeInterval(86400))
        do {
            deskDays = try await c.deskHistory(from: "2026-01-01", to: to).sorted { $0.date < $1.date }
            deskSessions = try await c.deskSessions(from: "2026-01-01", to: to).sorted { $0.start > $1.start }
            insightsError = nil
        } catch {
            insightsError = (error as? HubError)?.isNotFound == true ? "Desk history isn't on this Hub yet." : error.localizedDescription
        }
    }

    func refreshTasks() async {
        if demoMode { return }
        await tasks.sync(client)
    }

    /// What the Now card suggests: the best open task that fits the likely block.
    var suggestedTask: Todo? {
        if let id = focusTaskID, let t = tasks.todos.first(where: { $0.id == id && !$0.isDone }) { return t }   // the task being worked on
        return tasks.suggestion(blockHi: forecast?.blockLength?.hi)
    }

    // MARK: Vitals

    func refreshVitals(withSeries: Bool = false) async {
        if demoMode { return }
        guard let c = client else { return }
        do {
            vitals = try await c.vitals()
            vitalsMissing = false
            if withSeries {
                breathSeries = (try? await c.breathSeries(minutes: 60)) ?? []
                hrSeries = (try? await c.hrSeries(minutes: 60)) ?? []
            }
        } catch {
            // 404 (route not deployed) or offline: the cards show a calm empty state, not an error
            vitals = nil
            vitalsMissing = true
        }
    }

    // MARK: Body

    func refreshBody() async {
        await refreshVitals(withSeries: true)
        if demoMode { return }
        guard HealthService.isAvailable else { healthError = "Health data isn't available on this device."; return }
        let h = HealthService.shared
        do {
            heartRate = try await h.series(.heartRate, unit: HealthService.bpm, days: 1, interval: DateComponents(hour: 1))
            hrv = try await h.series(.heartRateVariabilitySDNN, unit: HealthService.ms, days: 14, interval: DateComponents(day: 1))
            restingHR = try await h.series(.restingHeartRate, unit: HealthService.bpm, days: 14, interval: DateComponents(day: 1))
            steps = try await h.series(.stepCount, unit: .count(), days: 7, interval: DateComponents(day: 1), sum: true)
            sleep = try await h.sleepHours(days: 14)
            healthError = nil
        } catch {
            healthError = error.localizedDescription
        }
    }

    // MARK: Settings

    func save(url: String, token: String, accessId: String, accessSecret: String) -> String? {
        guard let u = HubConfig.normalisedBaseURL(url) else { return "That doesn't look like a web address." }
        let c = HubConfig(baseURL: u, token: token.trimmingCharacters(in: .whitespacesAndNewlines),
                          accessClientId: accessId.trimmingCharacters(in: .whitespacesAndNewlines),
                          accessClientSecret: accessSecret.trimmingCharacters(in: .whitespacesAndNewlines))
        Keychain.save(c)
        config = c
        return nil
    }

    func testConnection() async -> String {
        guard let c = client else { return HubError.notConfigured.localizedDescription }
        do {
            let d = try await c.desk()
            return "Connected. Desk is \(d.state)."
        } catch {
            return error.localizedDescription
        }
    }

    func syncHealth() async {
        guard let c = client else { syncStatus = HubError.notConfigured.localizedDescription; return }
        syncing = true
        defer { syncing = false }
        do {
            try await HealthService.shared.requestAuthorization()
            let r = try await HealthService.shared.sync(to: c) { msg in
                Task { @MainActor in self.syncStatus = msg }
            }
            lastSync = Date()
            UserDefaults.standard.set(lastSync, forKey: "lastHealthSync")
            syncStatus = r.received == 0 ? "Up to date: nothing new since the last sync."
                : "Sent \(r.received) samples: \(r.inserted) new, \(r.duplicates) already on the Hub."
        } catch {
            syncStatus = error.localizedDescription
        }
    }
}
