import BackgroundTasks
import SwiftUI

@main
struct DeskThingApp: App {
    @State private var model = AppModel()
    @Environment(\.scenePhase) private var phase
    nonisolated static let calendarTask = "uk.wpurcell.deskthing.calendar"

    var body: some Scene {
        WindowGroup {
            RootView().environment(model)
                .task { await model.onLaunch() }
        }
        .onChange(of: phase) { _, p in
            if p == .active { Task { await model.onForeground() } }
            if p == .background { Self.scheduleRefresh() }
        }
        .backgroundTask(.appRefresh(Self.calendarTask)) {
            Self.scheduleRefresh()
            await Self.backgroundRefresh()
        }
    }

    @MainActor static func backgroundRefresh() async {
        let m = AppModel()
        await m.pushCalendar()
        await m.tasks.sync(m.client)
    }

    /// Ask iOS to wake the app about every 30 min to push the calendar (iOS decides when, if at all).
    nonisolated static func scheduleRefresh() {
        let r = BGAppRefreshTaskRequest(identifier: calendarTask)
        r.earliestBeginDate = Date().addingTimeInterval(30 * 60)
        try? BGTaskScheduler.shared.submit(r)
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var model
    @State private var tab = Self.initialTab

    // `-tab tasks|calendar|insights|body|settings` on launch picks the first tab (used for simulator screenshots)
    static var initialTab: Int {
        ["today": 0, "tasks": 1, "calendar": 2, "insights": 3, "body": 4, "settings": 5][UserDefaults.standard.string(forKey: "tab") ?? "today"] ?? 0
    }

    var body: some View {
        @Bindable var m = model
        Group { if tab == 5 { NavigationStack { SettingsView() } } else { tabs } }
            .onAppear { if let id = UserDefaults.standard.string(forKey: "openTask"), model.demoMode { model.openTaskID = id } }   // `-openTask m3` for screenshots
            .fullScreenCover(item: Binding(get: { m.openTaskID.map(OpenTask.init) }, set: { m.openTaskID = $0?.id })) {
                TaskFocusView(taskID: $0.id, editing: m.openTaskEditing).environment(model)
                    .onDisappear { m.openTaskEditing = false }
            }
            .onOpenURL { model.handle(url: $0) }
    }

    private var tabs: some View {
        TabView(selection: $tab) {
            TodayView().tabItem { Label("Today", systemImage: "rectangle.on.rectangle.angled") }.tag(0)
            TasksView().tabItem { Label("Tasks", systemImage: "checklist") }.tag(1)
            CalendarView().tabItem { Label("Calendar", systemImage: "calendar") }.tag(2)
            InsightsView().tabItem { Label("Insights", systemImage: "chart.bar.xaxis") }.tag(3)
            BodyView().tabItem { Label("Body", systemImage: "heart.text.square") }.tag(4)
        }
    }
}

struct OpenTask: Identifiable { let id: String }
