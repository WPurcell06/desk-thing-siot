import Charts
import SwiftUI

/// Time at the desk per day (radar), the focused part of it, a 7-day average, and every desk session with its focus score.
struct InsightsView: View {
    @Environment(AppModel.self) private var model
    enum Range: String, CaseIterable, Identifiable { case week = "Week", month = "Month", all = "All"; var id: String { rawValue } }
    @State private var range: Range = .month
    @State private var picked: DeskSession?

    private var days: [DeskDay] {
        let all = model.deskDays
        switch range {
        case .week: return Array(all.suffix(7))
        case .month: return Array(all.suffix(30))
        case .all: return all
        }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    if model.demoMode { HStack { SampleDataPill(); Spacer() } }
                    if let e = model.insightsError { EmptyNote(symbol: "chart.bar.xaxis", text: e) }
                    Picker("Range", selection: $range) { ForEach(Range.allCases) { Text($0.rawValue).tag($0) } }
                        .pickerStyle(.segmented)
                    deskTimeCard
                    sessionsCard
                }
                .padding()
            }
            .background(ScreenBackground())
            .navigationTitle("Insights")
            .refreshable { await model.refreshInsights() }
            .task { await model.refreshInsights() }
            .sheet(item: $picked) { s in SessionDetail(session: s).presentationDetents([.medium, .large]) }
        }
    }

    // MARK: Desk time

    /// Trailing 7-day mean over the days with good radar data.
    private func average(at i: Int, in list: [DeskDay]) -> Double? {
        let all = model.deskDays
        guard let j = all.firstIndex(where: { $0.date == list[i].date }) else { return nil }
        let window = all[max(0, j - 6)...j].compactMap { $0.source == "radar" ? $0.presentMinutes : nil }
        return window.count >= 3 ? window.reduce(0, +) / Double(window.count) : nil
    }

    private var deskTimeCard: some View {
        let list = days
        let good = list.compactMap { $0.source == "radar" ? $0.presentMinutes : nil }
        let mean = good.isEmpty ? nil : good.reduce(0, +) / Double(good.count)
        return Card(title: "Time at desk", symbol: "chair.lounge", trailing: mean.map { "avg \(hm($0))/day" }) {
            if list.isEmpty {
                EmptyNote(symbol: "chart.bar", text: "Desk history appears here once the Mac has computed it.")
            } else {
                Chart {
                    ForEach(Array(list.enumerated()), id: \.element.id) { i, d in
                        if d.source == "radar", let p = d.presentMinutes {
                            // stacked: focused at the bottom, the rest of the desk time above it (total = time at desk)
                            let f = min(d.focusedMinutes ?? 0, p)
                            BarMark(x: .value("Day", d.day, unit: .day), yStart: .value("Hours", 0), yEnd: .value("Hours", f / 60))
                                .foregroundStyle(Theme.accent)
                            BarMark(x: .value("Day", d.day, unit: .day), yStart: .value("Hours", f / 60), yEnd: .value("Hours", p / 60))
                                .foregroundStyle(Theme.accent.opacity(0.35))
                        } else {
                            BarMark(x: .value("Day", d.day, unit: .day), yStart: .value("Hours", 0), yEnd: .value("Hours", 0.35))
                                .foregroundStyle(Color.gray.opacity(0.35))
                        }
                        if let a = average(at: i, in: list) {
                            LineMark(x: .value("Day", d.day, unit: .day), y: .value("7-day average", a / 60))
                                .foregroundStyle(.primary).lineStyle(StrokeStyle(lineWidth: 2)).interpolationMethod(.monotone)
                        }
                    }
                }
                .chartYAxisLabel("hours")
                .chartXAxis { AxisMarks(values: .stride(by: .day, count: range == .week ? 1 : 7)) { _ in AxisGridLine(); AxisValueLabel(format: .dateTime.day().month(.abbreviated)) } }
                .frame(height: 210)
                HStack(spacing: 12) {
                    legend(Theme.accent.opacity(0.35), "at desk")
                    legend(Theme.accent, "focused")
                    legend(.primary, "7-day avg", line: true)
                    legend(.gray.opacity(0.35), "no data")
                }
                .font(.caption2).foregroundStyle(.secondary)
                sourceNote(list)
            }
        }
    }

    private func sourceNote(_ list: [DeskDay]) -> some View {
        let art = list.filter { $0.source == "radar_artefact" }.count
        let none = list.filter { $0.source == "no_radar" }.count
        var parts = ["Radar presence, gap-capped; focused = at the desk and working on the Mac."]
        if art > 0 { parts.append("\(art) day\(art == 1 ? "" : "s") left out: the radar's presence flag stuck on.") }
        if none > 0 { parts.append("\(none) day\(none == 1 ? "" : "s") without radar data.") }
        return Text(parts.joined(separator: " ")).font(.caption).foregroundStyle(.secondary)
    }

    private func legend(_ c: Color, _ t: String, line: Bool = false) -> some View {
        HStack(spacing: 4) {
            if line { Capsule().fill(c).frame(width: 12, height: 2) } else { RoundedRectangle(cornerRadius: 2).fill(c).frame(width: 9, height: 9) }
            Text(t)
        }
    }

    // MARK: Sessions

    private var sessionsCard: some View {
        let from = days.first?.date ?? "0000"
        let list = model.deskSessions.filter { Day.string($0.start) >= from }
        return Card(title: "Desk sessions", symbol: "target", trailing: list.isEmpty ? nil : "\(list.count)") {
            if list.isEmpty {
                EmptyNote(symbol: "target", text: "No desk sessions in this range.")
            } else {
                ForEach(list.prefix(60)) { s in
                    Button { picked = s } label: { SessionRow(session: s) }.buttonStyle(.plain)
                    if s.id != list.prefix(60).last?.id { Divider() }
                }
                Text("Tap a session for its focus-score breakdown.").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

func hm(_ minutes: Double) -> String {
    let m = Int(minutes.rounded())
    return m >= 60 ? "\(m / 60)h \(String(format: "%02d", m % 60))m" : "\(m) min"
}

/// A 0-100 score drawn as a ring: red under 50, amber under 70, green above.
struct ScoreRing: View {
    var score: Double?
    var size: CGFloat = 40
    var color: Color { guard let s = score else { return .gray }; return s >= 70 ? .green : s >= 50 ? .orange : .red }
    var body: some View {
        ZStack {
            Circle().stroke(color.opacity(0.18), lineWidth: size / 9)
            Circle().trim(from: 0, to: (score ?? 0) / 100).stroke(color, style: StrokeStyle(lineWidth: size / 9, lineCap: .round)).rotationEffect(.degrees(-90))
            Text(score.map { "\(Int($0.rounded()))" } ?? "–").font(.system(size: size * 0.34, weight: .semibold, design: .rounded))
        }
        .frame(width: size, height: size)
        .accessibilityLabel(score.map { "Focus score \(Int($0))" } ?? "No focus score")
    }
}

struct SessionRow: View {
    let session: DeskSession
    var body: some View {
        HStack(spacing: 12) {
            ScoreRing(score: session.focusScore)
            VStack(alignment: .leading, spacing: 2) {
                Text("\(session.start.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated))) · \(session.start.formatted(date: .omitted, time: .shortened))–\(session.end.formatted(date: .omitted, time: .shortened))")
                    .font(.subheadline.weight(.medium))
                HStack(spacing: 8) {
                    Text(hm(session.minutes))
                    if let t = session.tasksCompleted { Text("\(t.count) task\(t.count == 1 ? "" : "s") done") } else { Text("no task data") }
                    if !session.missing.isEmpty { Text("\(session.missing.count) part\(session.missing.count == 1 ? "" : "s") missing") }
                }
                .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
        }
        .contentShape(Rectangle())
    }
}

/// How one session's score was made: each part, its weight, and the tasks finished during it (context only).
struct SessionDetail: View {
    let session: DeskSession
    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack(spacing: 16) {
                        ScoreRing(score: session.focusScore, size: 72)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(session.start.formatted(.dateTime.weekday(.wide).day().month())).font(.headline)
                            Text("\(session.start.formatted(date: .omitted, time: .shortened))–\(session.end.formatted(date: .omitted, time: .shortened)) · \(hm(session.minutes))")
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                Section {
                    ForEach(DeskSession.parts, id: \.key) { p in
                        let v = session.components[p.key] ?? nil
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(p.name).font(.subheadline.weight(.medium))
                                Spacer()
                                Text(v.map { "\(Int(($0 * 100).rounded()))%" } ?? "missing").foregroundStyle(v == nil ? .secondary : .primary)
                                Text("× \(Int(p.weight * 100))%").font(.caption).foregroundStyle(.secondary).frame(width: 46, alignment: .trailing)
                            }
                            if let v { ProgressView(value: v).tint(v >= 0.7 ? .green : v >= 0.5 ? .orange : .red) }
                            Text(p.explain).font(.caption).foregroundStyle(.secondary)
                        }
                        .opacity(v == nil ? 0.5 : 1)
                    }
                } header: { Text("Focus score") } footer: {
                    Text(session.missing.isEmpty
                         ? "Score = weighted mean of the four parts × 100."
                         : "Score = weighted mean of the parts that were measured × 100; the weights of the missing parts are shared out over the rest.")
                }
                Section {
                    if let tasks = session.tasksCompleted {
                        if tasks.isEmpty { Text("No tasks finished during this session.").foregroundStyle(.secondary) }
                        ForEach(tasks, id: \.self) { t in
                            HStack {
                                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                                Text(t.title)
                                Spacer()
                                if let at = t.completedAt { Text(at.formatted(date: .omitted, time: .shortened)).font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                    } else {
                        Text("No task data: this session is from before task tracking began.").foregroundStyle(.secondary)
                    }
                } header: { Text("Tasks completed") } footer: { Text("Shown for context; not part of the score.") }
            }
            .navigationTitle("Session")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}

#Preview { InsightsView().environment(AppModel.preview) }
