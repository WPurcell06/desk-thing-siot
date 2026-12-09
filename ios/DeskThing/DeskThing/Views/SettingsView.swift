import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @State private var url = ""
    @State private var token = ""
    @State private var accessId = ""
    @State private var accessSecret = ""
    @State private var status: String?
    @State private var healthStatus: String?

    var body: some View {
        @Bindable var model = model
        NavigationStack {
            Form {
                Section {
                    TextField("Hub address (https://…)", text: $url)
                        .textContentType(.URL).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("Bearer token", text: $token)
                    SecureField("Cloudflare Access client id", text: $accessId)
                    SecureField("Cloudflare Access client secret", text: $accessSecret)
                    Button("Save") { status = model.save(url: url, token: token, accessId: accessId, accessSecret: accessSecret) ?? "Saved." }
                    Button("Test connection") { Task { status = await model.testConnection() } }
                        .disabled(model.config == nil)
                    if let status { Text(status).font(.footnote).foregroundStyle(.secondary) }
                } header: {
                    Text("Hub")
                } footer: {
                    Text("Stored in the Keychain on this phone. Every request sends the token as a Bearer header; the Access id and secret are only needed through the public tunnel.")
                }

                Section {
                    Button { Task { await requestHealth() } } label: { Label("Allow Health access", systemImage: "heart.circle") }
                    if let healthStatus { Text(healthStatus).font(.footnote).foregroundStyle(.secondary) }
                    Button {
                        Task { await model.syncHealth() }
                    } label: {
                        HStack {
                            Label("Sync health now", systemImage: "arrow.triangle.2.circlepath")
                            if model.syncing { Spacer(); ProgressView() }
                        }
                    }
                    .disabled(model.syncing || model.config == nil || model.demoMode)
                    if let s = model.syncStatus { Text(s).font(.footnote).foregroundStyle(.secondary) }
                    if let d = model.lastSync { LabeledContent("Last sync", value: d.formatted(date: .abbreviated, time: .shortened)) }
                } header: {
                    Text("Apple Health")
                } footer: {
                    Text("Sends the last 7 days of heart rate, HRV, resting heart rate, breathing rate, steps and sleep to your Hub (POST /api/health/ingest). Later syncs only send what's new; the Hub ignores anything it already has.")
                }

                Section {
                    Toggle("Sample data", isOn: $model.demoMode)
                        .onChange(of: model.demoMode) { _, on in
                            if on { model.loadMock() } else { Task { await model.refreshToday(); await model.refreshBody() } }
                        }
                } footer: {
                    Text("Shows made-up numbers so the screens can be shown without the Hub. Screens are marked \"Sample data\" while it's on.")
                }

                Section {
                    LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "–")
                }
            }
            .scrollContentBackground(.hidden)
            .background(ScreenBackground())
            .navigationTitle("Settings")
            .onAppear(perform: load)
        }
    }

    private func load() {
        guard let c = model.config else { return }
        url = c.baseURL.absoluteString; token = c.token; accessId = c.accessClientId; accessSecret = c.accessClientSecret
    }

    private func requestHealth() async {
        guard HealthService.isAvailable else { healthStatus = "Health isn't available on this device."; return }
        do {
            try await HealthService.shared.requestAuthorization()
            healthStatus = "Done. If charts stay empty, check Settings → Health → Data Access → Desk Thing."
            await model.refreshBody()
        } catch {
            healthStatus = error.localizedDescription
        }
    }
}

#Preview { SettingsView().environment(AppModel.preview) }
