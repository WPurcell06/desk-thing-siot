import Charts
import SwiftUI

struct BodyView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    if model.demoMode { HStack { SampleDataPill(); Spacer() } }
                    breathingCard
                    if let e = model.healthError { EmptyNote(symbol: "heart.slash", text: e).padding(.horizontal, 4) }
                    chartCard("Heart rate · last 24 h", "heart.fill", model.heartRate, unit: "bpm", line: true, dayAxis: false)
                    chartCard("HRV (SDNN) · 14 days", "waveform.path.ecg", model.hrv, unit: "ms", line: true)
                    chartCard("Resting heart rate · 14 days", "heart", model.restingHR, unit: "bpm", line: true)
                    chartCard("Sleep · 14 nights", "bed.double.fill", model.sleep, unit: "h", line: false)
                    chartCard("Steps · 7 days", "figure.walk", model.steps, unit: "steps", line: false, format: "%.0f")
                    Text("Heart rate, HRV, resting heart rate, sleep and steps come from Apple Health on this phone. Breathing comes from the desk radar via the Hub.")
                        .font(.caption).foregroundStyle(.secondary).padding(.horizontal, 4)
                }
                .padding()
            }
            .background(ScreenBackground())
            .navigationTitle("Body")
            .refreshable { await model.refreshBody() }
            .task {
                await model.refreshBody()
                guard !model.demoMode else { return }
                while !Task.isCancelled {                       // live vitals every 10 s while on screen
                    try? await Task.sleep(for: .seconds(10))
                    await model.refreshVitals(withSeries: true)
                }
            }
        }
    }

    // MARK: Breathing (Hub)

    private var accepted: [BreathReading] { model.breathSeries.filter { $0.accepted && $0.rateBpm != nil } }

    private var breathingCard: some View {
        Card(title: "Breathing rate · last hour", symbol: "lungs.fill", trailing: model.vitals?.breath?.at.relative) {
            if model.vitalsMissing || (accepted.isEmpty && model.vitals?.breath == nil) {
                EmptyNote(symbol: "lungs", text: "Breathing rate appears here once the desk sensor syncs.")
            } else {
                if let b = model.vitals?.breath, b.accepted, let r = b.rateBpm {
                    Readout(value: String(format: "%.1f", r), unit: "br/min", caption: "desk radar, quality \(Int((b.quality ?? 0) * 100))%")
                } else {
                    Text("Settling… \(model.vitals?.breath?.reason?.replacingOccurrences(of: "_", with: " ") ?? "")")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                if !accepted.isEmpty {
                    Chart(accepted, id: \.at) { p in
                        LineMark(x: .value("Time", p.at), y: .value("br/min", p.rateBpm ?? 0))
                            .interpolationMethod(.catmullRom).foregroundStyle(Theme.accent)
                        PointMark(x: .value("Time", p.at), y: .value("br/min", p.rateBpm ?? 0))
                            .symbolSize(14).foregroundStyle(Theme.accent)
                    }
                    .chartYScale(domain: .automatic(includesZero: false))
                    .frame(height: 140)
                }
                if !model.hrSeries.isEmpty, let last = model.hrSeries.last {
                    Divider()
                    HStack {
                        Label("Whoop HR", systemImage: "heart.fill").font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Text("\(Int(last.bpm)) bpm").font(.subheadline.weight(.semibold).monospacedDigit())
                    }
                    Chart(model.hrSeries, id: \.at) { p in
                        AreaMark(x: .value("Time", p.at), y: .value("bpm", p.bpm))
                            .foregroundStyle(Theme.accent.opacity(0.15).gradient)
                        LineMark(x: .value("Time", p.at), y: .value("bpm", p.bpm)).foregroundStyle(Theme.accent.opacity(0.7))
                    }
                    .chartYScale(domain: .automatic(includesZero: false))
                    .frame(height: 70)
                }
            }
        }
    }

    // MARK: HealthKit charts

    private func chartCard(_ title: String, _ symbol: String, _ points: [ChartPoint], unit: String, line: Bool,
                           dayAxis: Bool = true, format: String = "%.1f") -> some View {
        Card(title: title, symbol: symbol) {
            if points.isEmpty {
                EmptyNote(symbol: "heart.text.square", text: "No data yet. Allow Health access in Settings.")
            } else {
                let avg = points.map(\.value).reduce(0, +) / Double(points.count)
                Readout(value: String(format: format, points.last!.value), unit: unit,
                        caption: "average \(String(format: format, avg))")
                Chart(points) { p in
                    if line {
                        LineMark(x: .value("Date", p.date), y: .value(unit, p.value))
                            .interpolationMethod(.catmullRom).foregroundStyle(Theme.accent)
                        AreaMark(x: .value("Date", p.date), y: .value(unit, p.value))
                            .foregroundStyle(Theme.accent.opacity(0.12).gradient)
                    } else {
                        BarMark(x: .value("Date", p.date, unit: .day), y: .value(unit, p.value))
                            .foregroundStyle(Theme.accent.gradient).cornerRadius(4)
                    }
                    RuleMark(y: .value("Average", avg)).foregroundStyle(.secondary.opacity(0.5))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
                .chartYScale(domain: .automatic(includesZero: !line))
                .chartXAxis {
                    if dayAxis {
                        AxisMarks(values: .stride(by: .day, count: points.count > 8 ? 3 : 1)) {
                            AxisValueLabel(format: .dateTime.day().month(.narrow))
                        }
                    } else {
                        AxisMarks(values: .stride(by: .hour, count: 6)) { AxisValueLabel(format: .dateTime.hour()) }
                    }
                }
                .frame(height: 130)
            }
        }
    }
}

#Preview { BodyView().environment(AppModel.preview) }
