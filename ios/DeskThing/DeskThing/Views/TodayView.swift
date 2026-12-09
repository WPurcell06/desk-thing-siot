import SwiftUI

struct TodayView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    if model.demoMode { HStack { SampleDataPill(); Spacer() } }
                    if !model.demoMode && model.config == nil { connectPrompt }
                    if let e = model.todayError { EmptyNote(symbol: "wifi.exclamationmark", text: e).padding(.horizontal, 4) }
                    nowCard
                    upNextCard
                    HStack(alignment: .top, spacing: 14) { deskCard; likelihoodCard }.fixedSize(horizontal: false, vertical: true)
                    VitalsCard()
                    deepWorkCard
                    todaySessionsCard
                    deadlinesCard
                }
                .padding()
            }
            .background(ScreenBackground())
            .navigationTitle("Desk Thing")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink { SettingsView() } label: { Image(systemName: "gearshape") }.accessibilityLabel("Settings")
                }
            }
            .refreshable { await model.refreshToday() }
            .task { await model.refreshToday() }
        }
    }

    private var connectPrompt: some View {
        Card(title: "Connect", symbol: "link") {
            Text("Desk Thing works with your Desk Hub. Add its address and token to start, or look around with sample data.")
                .font(.subheadline).foregroundStyle(.secondary)
            NavigationLink { SettingsView() } label: { Label("Set up the Hub", systemImage: "gearshape") }
                .buttonStyle(.bordered)
            Button("Use sample data") { model.demoMode = true; model.loadMock() }
                .buttonStyle(.borderedProminent)
        }
    }

    // MARK: Up next

    /// Due today; when nothing is, the next few days (so tomorrow's deadline is never hidden).
    private var upNext: (title: String, items: [Todo]) {
        let today = model.tasks.items(.today).filter { $0.id != nowTask?.id }
        if !today.isEmpty { return ("Also due today", Array(today.prefix(4))) }
        let horizon = Day.string(Date().addingTimeInterval(3 * 86400))
        let soon = model.tasks.items(.upcoming).filter { ($0.due ?? "9999") <= horizon && $0.id != nowTask?.id }
            .sorted { ($0.due ?? "") < ($1.due ?? "") }
        return ("Up next", Array(soon.prefix(4)))
    }

    @ViewBuilder private var upNextCard: some View {
        let u = upNext
        if !u.items.isEmpty {
            Card(title: u.title, symbol: "list.bullet", trailing: model.tasks.items(.today).isEmpty ? "nothing due today" : nil) {
                ForEach(u.items) { t in
                    Button { model.openTaskID = t.id } label: { HStack(spacing: 10) {
                        Image(systemName: t.isCanvas ? "flag.fill" : t.isPostit ? "note.text" : "circle").foregroundStyle(priorityColor(t.priority ?? 0))
                        VStack(alignment: .leading, spacing: 2) {
                            Text(t.title).font(.subheadline.weight(.medium))
                            HStack(spacing: 8) {
                                if let d = t.deadlineDate { Text(dueWord(d)) }
                                if let e = t.estimateMin { Text("\(e) min") }
                                if t.isCanvas || t.isPostit { Text(t.sourceLabel) }
                            }
                            .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                    }.contentShape(Rectangle()) }.buttonStyle(.plain)
                }
            }
        }
    }

    private func dueWord(_ d: Date) -> String {
        let cal = Calendar.current
        if cal.isDateInToday(d) { return "due today" }
        if cal.isDateInTomorrow(d) { return "due tomorrow" }
        return "due " + d.formatted(.dateTime.weekday(.wide))
    }

    // MARK: Today's sessions

    @State private var pickedSession: DeskSession?

    private var todaySessionsCard: some View {
        let list = model.todaySessions
        return Card(title: "Today's desk sessions", symbol: "target",
                    trailing: list.isEmpty ? nil : hm(list.map(\.minutes).reduce(0, +))) {
            if list.isEmpty {
                EmptyNote(symbol: "target", text: "Sessions show here once you've been at the desk a while (updated from the Mac).")
            } else {
                ForEach(list) { s in
                    Button { pickedSession = s } label: { SessionRow(session: s) }.buttonStyle(.plain)
                }
            }
        }
        .sheet(item: $pickedSession) { s in SessionDetail(session: s).presentationDetents([.medium, .large]) }
    }

    // MARK: Now

    private var nowTask: Todo? { model.suggestedTask ?? model.now?.now.first }

    private var nowCard: some View {
        Card(title: "Now", symbol: "scope", trailing: nowTask.map { "from \($0.sourceLabel)" }) {
            if let t = nowTask {
                Button { model.openTaskID = t.id } label: {
                    HStack(alignment: .firstTextBaseline) {
                        Text(t.title).font(.title2.weight(.semibold)).fixedSize(horizontal: false, vertical: true).multilineTextAlignment(.leading)
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.right").font(.subheadline).foregroundStyle(.tertiary)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if model.focusTaskID == t.id, let st = model.focusStartedAt {
                    Label { Text(st, style: .timer).monospacedDigit() } icon: { Image(systemName: "record.circle").foregroundStyle(.red) }
                        .font(.subheadline.weight(.medium))
                }
                HStack(spacing: 10) {
                    if let e = t.estimateMin { Label("\(e) min", systemImage: "timer") }
                    if let d = t.deadlineDate { Label(dueWord(d), systemImage: "calendar") }
                    if (t.priority ?? 0) > 0 { Text(["", "Low", "Medium", "High"][t.priority ?? 0] + " priority").foregroundStyle(priorityColor(t.priority ?? 0)) }
                    if t.isEditable {
                        Spacer()
                        Button { withAnimation { model.tasks.toggleDone(t) }; Task { await model.refreshTasks() } } label: {
                            Label("Done", systemImage: "checkmark.circle")
                        }.buttonStyle(.bordered).controlSize(.small)
                    }
                }
                .font(.caption).foregroundStyle(.secondary).lineLimit(1).labelStyle(CompactLabel())
            } else {
                EmptyNote(symbol: "checkmark.circle", text: "No open tasks. Add one in Tasks and the best fit for the next block shows here.")
            }
            if let r = model.forecast?.blockLength {
                HStack(spacing: 8) {
                    Image(systemName: "timer").foregroundStyle(Theme.accent)
                    (Text(model.inBlockNow ? "This block likely " : "Next block likely ")
                        + Text("\(Int(r.median)) min").bold()).font(.subheadline)
                    Text("(\(Int(r.lo))–\(Int(r.hi)))").font(.subheadline).foregroundStyle(.secondary)
                }
                BlockRangeBar(range: r).frame(height: 10)
                Text("Random-forest estimate of the block's length, with its likely range.")
                    .font(.caption).foregroundStyle(.secondary)
            } else if model.forecastMissing {
                Text("No block-length forecast yet.").font(.caption).foregroundStyle(.secondary)
            }
        }
    }


    // MARK: Desk + likelihood

    private var deskState: (String, String, Color) {
        if model.inBlockNow { return ("Working", "laptopcomputer", Theme.accent) }
        switch model.now?.desk.state {
        case "present": return ("Present", "person.fill", .green)
        case "away": return ("Away", "figure.walk", .secondary)
        default: return ("Unknown", "questionmark.circle", .secondary)
        }
    }

    private var deskCard: some View {
        let (label, symbol, tint) = deskState
        return Card(title: "Desk", symbol: "lamp.desk") {
            HStack(spacing: 8) {
                Image(systemName: symbol).font(.title2).foregroundStyle(tint)
                Text(label).font(.title3.weight(.semibold))
            }
            Text(model.now?.desk.since.map { "since \($0.formatted(date: .omitted, time: .shortened))" } ?? "no sensor data")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    private var likelihoodCard: some View {
        Card(title: "Next 15 min", symbol: "chart.line.uptrend.xyaxis") {
            if let p = model.forecast?.hazard15m {
                Gauge(value: p) { EmptyView() } currentValueLabel: {
                    Text("\(Int((p * 100).rounded()))%").font(.headline.monospacedDigit())
                }
                .gaugeStyle(.accessoryCircularCapacity).tint(Theme.accent)
                Text("chance a focus block starts").font(.caption).foregroundStyle(.secondary)
            } else {
                Text(model.inBlockNow ? "In a block" : "—").font(.title3.weight(.semibold))
                Text(model.inBlockNow ? "asked again when this block ends" : "no forecast yet")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    // MARK: Deep work + deadlines

    private var deepWorkCard: some View {
        Card(title: "Deep work today", symbol: "brain.head.profile") {
            if let m = model.forecast?.deepWorkMinutesToday {
                Readout(value: "\(m / 60)h \(m % 60)m", unit: "", caption: "focus blocks of 15 min or more")
                if let a = model.forecast?.awayMinutes, a > 0 {
                    Text("at desk \(hmShort(model.forecast?.deskMinutes ?? m - a)) · elsewhere \(hmShort(a))")
                        .font(.caption.weight(.medium)).foregroundStyle(.secondary)
                }
                ProgressView(value: min(Double(m) / 240, 1)).tint(Theme.accent)
            } else {
                EmptyNote(symbol: "hourglass", text: "Deep-work minutes appear once the Hub serves the focus-block summary.")
            }
        }
    }

    private func hmShort(_ m: Int) -> String { m >= 60 ? "\(m / 60)h \(m % 60)m" : "\(m)m" }

    private var deadlinesCard: some View {
        Card(title: "Upcoming deadlines", symbol: "calendar.badge.exclamationmark") {
            if model.deadlines.isEmpty {
                EmptyNote(symbol: "calendar", text: "No deadlines in the next two weeks.")
            } else {
                ForEach(model.deadlines) { d in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(d.title).font(.subheadline.weight(.medium))
                            if let c = d.course { Text(c).font(.caption).foregroundStyle(.secondary) }
                        }
                        Spacer()
                        Text(d.due, format: .dateTime.weekday(.abbreviated).day().month(.abbreviated))
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(d.due.timeIntervalSinceNow < 2 * 86400 ? Theme.accent : .secondary)
                    }
                    if d != model.deadlines.last { Divider() }
                }
            }
        }
    }
}

/// The forecast range drawn as a bar: light band lo–hi, a dot at the median, on a 0–120 min scale.
struct BlockRangeBar: View {
    var range: Forecast.Range
    var scale: Double = 120
    var body: some View {
        GeometryReader { g in
            let w = g.size.width
            let x: (Double) -> CGFloat = { CGFloat(min($0, scale) / scale) * w }
            ZStack(alignment: .leading) {
                Capsule().fill(.quaternary)
                Capsule().fill(Theme.accent.opacity(0.35)).frame(width: max(4, x(range.hi) - x(range.lo))).offset(x: x(range.lo))
                Circle().fill(Theme.accent).frame(width: 10, height: 10).offset(x: x(range.median) - 5)
            }
        }
    }
}

#Preview { TodayView().environment(AppModel.preview) }

/// Icon + title with a tight gap, for one-line metadata rows.
struct CompactLabel: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 3) { configuration.icon; configuration.title }
    }
}
