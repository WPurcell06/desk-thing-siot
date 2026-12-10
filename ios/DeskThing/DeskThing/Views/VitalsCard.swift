import SwiftUI

/// Live breathing rate (desk radar) and heart rate (Whoop via the Pi), from GET /api/vitals.
/// Polls every 10 s while on screen. A missing route or no data shows a calm empty state.
struct VitalsCard: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        Card(title: "Live at the desk", symbol: "waveform.path.ecg", trailing: updated) {
            if model.vitalsMissing || (model.vitals?.breath == nil && model.vitals?.hr == nil) {
                EmptyNote(symbol: "lungs",
                          text: "Breathing rate appears here once the desk sensor syncs. Sit at the desk for a minute and it fills in.")
            } else {
                HStack(alignment: .top) {
                    breath.frame(maxWidth: .infinity, alignment: .leading)
                    heart.frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
        .task {
            guard !model.demoMode else { return }
            while !Task.isCancelled {
                await model.refreshVitals()
                try? await Task.sleep(for: .seconds(10))
            }
        }
    }

    private var updated: String? {
        let t = [model.vitals?.breath?.at, model.vitals?.hr?.at].compactMap { $0 }.max()
        return t?.relative
    }

    @ViewBuilder private var breath: some View {
        if let b = model.vitals?.breath, b.accepted, let r = b.rateBpm {
            Readout(value: String(format: "%.1f", r), unit: "br/min", caption: "Breathing · radar")
        } else {
            VStack(alignment: .leading, spacing: 4) {
                Text("Settling…").font(.title3.weight(.semibold))
                Text(model.vitals?.breath?.reason.map { "Breathing: \($0.replacingOccurrences(of: "_", with: " "))" }
                     ?? "Breathing · keep still").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private var heart: some View {
        if let h = model.vitals?.hr {
            Readout(value: String(format: "%.0f", h.bpm), unit: "bpm", caption: "Heart rate · Whoop")
        } else {
            VStack(alignment: .leading, spacing: 4) {
                Text("—").font(.title3.weight(.semibold))
                Text("Heart rate · strap not connected").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

#Preview {
    VitalsCard().environment(AppModel.preview).padding()
}
