import SwiftUI

@main
struct DeskThingApp: App {
    @State private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView().environment(model)
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var model
    @State private var tab = Self.initialTab

    // `-tab body` / `-tab settings` on launch picks the first tab (used for simulator screenshots)
    static var initialTab: Int {
        switch UserDefaults.standard.string(forKey: "tab") { case "body": 1; case "settings": 2; default: 0 }
    }

    var body: some View {
        TabView(selection: $tab) {
            TodayView().tabItem { Label("Today", systemImage: "rectangle.on.rectangle.angled") }.tag(0)
            BodyView().tabItem { Label("Body", systemImage: "heart.text.square") }.tag(1)
            SettingsView().tabItem { Label("Settings", systemImage: "gearshape") }.tag(2)
        }
    }
}
