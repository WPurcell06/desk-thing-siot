import SwiftUI

// Week layout ported from the GSD app's calendar (apple/GSD/Calendar/CalendarTab.swift: DayStrip, WeekGrid,
// EventBlock): seven day columns on a 24-hour grid, soft-tint event blocks, today's column tinted, a red now line,
// and all-day items (here also tasks and Canvas deadlines due that day) in a strip on top.

enum GridTheme {
    static let separator = Color.primary.opacity(0.12)
    static let todayColumn = Theme.accent.opacity(0.07)
    static let nowLine = Color.red
}

/// M T W T F S S with dates; today in a filled accent circle.
struct DayStrip: View {
    let days: [Date]
    var deskLine: ((Date) -> String?)? = nil

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                Color.clear.frame(width: WeekGrid.gutter, height: 1)
                ForEach(days, id: \.self) { day in
                    let cal = Calendar.current
                    let isToday = cal.isDateInToday(day)
                    VStack(spacing: 4) {
                        Text(day.formatted(.dateTime.weekday(.narrow))).font(.caption2.weight(.medium)).foregroundStyle(.secondary)
                        Text(day.formatted(.dateTime.day()))
                            .font(.title3.weight(isToday ? .bold : .regular))
                            .foregroundStyle(isToday ? .white : (cal.isDateInWeekend(day) ? .secondary : .primary))
                            .frame(width: 34, height: 34)
                            .background(Circle().fill(isToday ? Theme.accent : .clear))
                        if let deskLine {
                            Text(deskLine(day) ?? " ").font(.system(size: 8, weight: .medium)).foregroundStyle(.secondary)
                                .lineLimit(1).minimumScaleFactor(0.7)
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(day.formatted(.dateTime.weekday(.wide).day().month(.wide)) + (isToday ? ", today" : ""))
                }
            }
            .padding(.bottom, 8)
            Rectangle().fill(GridTheme.separator).frame(height: 0.5)
        }
    }
}

/// Seven day columns with events as soft-tint blocks; today's column tinted; a red now line.
struct WeekGrid: View {
    static let gutter: CGFloat = 28
    static let hourHeight: CGFloat = 52
    let days: [Date]
    var onDay: (Date) -> Void = { _ in }
    let items: (Date) -> [AgendaItem]
    var sessions: (Date) -> [DeskSession] = { _ in [] }
    var ticks: (Date) -> [(Date, String)] = { _ in [] }
    var onOpen: (AgendaItem) -> Void = { _ in }
    var onSession: (DeskSession) -> Void = { _ in }

    var body: some View {
        VStack(spacing: 0) {
            allDayStrip
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(0..<24, id: \.self) { hour in Color.clear.frame(height: Self.hourHeight).id(hour) }
                    }
                    .overlay(alignment: .topLeading) {
                        TimelineView(.periodic(from: .now, by: 60)) { context in grid(now: context.date) }
                    }
                    .padding(.top, 8)
                    .padding(.bottom, 110)
                }
                .frame(maxHeight: .infinity)
                .onAppear { Task { @MainActor in proxy.scrollTo(7, anchor: .top) } }
            }
        }
        .frame(maxHeight: .infinity, alignment: .top)
    }

    @ViewBuilder private var allDayStrip: some View {
        let allDay = days.map { items($0).filter(\.allDay) }
        if allDay.contains(where: { !$0.isEmpty }) {
            HStack(alignment: .top, spacing: 2) {
                Color.clear.frame(width: Self.gutter - 2, height: 1)
                ForEach(Array(days.enumerated()), id: \.offset) { i, _ in
                    VStack(spacing: 2) {
                        ForEach(allDay[i].prefix(allDay[i].count > 3 ? 2 : 3)) { e in
                            Button { onOpen(e) } label: {
                                HStack(spacing: 2) {
                                    if e.kind == .deadline { Image(systemName: "flag.fill").font(.system(size: 7)) }
                                    else if e.kind == .task { Image(systemName: "checklist").font(.system(size: 7)) }
                                    Text(e.title).lineLimit(2).minimumScaleFactor(0.85)
                                }
                                .font(.system(size: 9, weight: .semibold))
                                .foregroundStyle(.primary)
                                .padding(.horizontal, 4).padding(.vertical, 2)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(RoundedRectangle(cornerRadius: 4).fill(e.color.opacity(0.18)))
                            }
                            .buttonStyle(.plain)
                        }
                        if allDay[i].count > 3 {
                            Button("+\(allDay[i].count - 2)") { onDay(days[i]) }
                                .font(.system(size: 9, weight: .bold)).foregroundStyle(Theme.accent)
                                .accessibilityLabel("\(allDay[i].count - 2) more, open the day")
                        }
                    }
                    .frame(maxWidth: .infinity)
                }
            }
            .padding(.vertical, 4).padding(.trailing, 2)
            Rectangle().fill(GridTheme.separator).frame(height: 0.5)
        }
    }

    private func grid(now: Date) -> some View {
        GeometryReader { geo in
            let columnWidth = (geo.size.width - Self.gutter) / CGFloat(max(1, days.count))
            ZStack(alignment: .topLeading) {
                if let todayIndex = days.firstIndex(where: { Calendar.current.isDateInToday($0) }) {
                    Rectangle().fill(GridTheme.todayColumn)
                        .frame(width: columnWidth, height: Self.hourHeight * 24)
                        .offset(x: Self.gutter + CGFloat(todayIndex) * columnWidth)
                }
                ForEach(0..<24, id: \.self) { hour in
                    HStack(alignment: .top, spacing: 0) {
                        Text("\(hour)").font(.caption2).foregroundStyle(.secondary)
                            .frame(width: Self.gutter - 6, alignment: .trailing).offset(y: -6).padding(.trailing, 6)
                        Rectangle().fill(GridTheme.separator).frame(height: 0.5)
                    }
                    .offset(y: CGFloat(hour) * Self.hourHeight)
                }
                ForEach(0..<days.count, id: \.self) { i in
                    Rectangle().fill(GridTheme.separator.opacity(0.6)).frame(width: 0.5, height: Self.hourHeight * 24)
                        .offset(x: Self.gutter + CGFloat(i) * columnWidth)
                }
                // Desk sessions (insights overlay), behind the events: a tinted band coloured by focus score
                ForEach(Array(days.enumerated()), id: \.offset) { i, day in
                    ForEach(sessions(day)) { s in
                        let top = CGFloat(Self.minutesIntoDay(s.start, day: day)) / 60 * Self.hourHeight
                        let bottom = CGFloat(Self.minutesIntoDay(s.end, day: day)) / 60 * Self.hourHeight
                        let c = ScoreRing(score: s.focusScore).color
                        Button { onSession(s) } label: {
                            ZStack(alignment: .topTrailing) {
                                RoundedRectangle(cornerRadius: 3).fill(c.opacity(0.12))
                                Rectangle().fill(c).frame(width: 3).frame(maxWidth: .infinity, alignment: .leading)
                                if bottom - top >= 14 {
                                    Text(s.focusScore.map { "\(Int($0.rounded()))" } ?? "–")
                                        .font(.system(size: 8, weight: .bold, design: .rounded)).foregroundStyle(c).padding(2)
                                }
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Desk session, focus \(s.focusScore.map { String(Int($0)) } ?? "unknown")")
                        .frame(width: columnWidth - 2, height: max(4, bottom - top))
                        .offset(x: Self.gutter + CGFloat(i) * columnWidth + 1, y: top)
                    }
                }
                ForEach(Array(days.enumerated()), id: \.offset) { i, day in
                    let timed = items(day).filter { !$0.allDay }
                    ForEach(Self.layout(timed, day: day)) { placed in
                        Button { onOpen(placed.event) } label: {
                            EventBlock(event: placed.event, showTitle: columnWidth / CGFloat(placed.lanes) >= 22)
                        }
                            .buttonStyle(.plain)
                            .frame(width: columnWidth / CGFloat(placed.lanes) - 3, height: max(18, placed.height - 2))
                            .offset(x: Self.gutter + CGFloat(i) * columnWidth + CGFloat(placed.lane) * columnWidth / CGFloat(placed.lanes) + 1.5,
                                    y: placed.top + 1)
                    }
                }
                // Tasks completed: a small tick at the completion time
                ForEach(Array(days.enumerated()), id: \.offset) { i, day in
                    ForEach(Array(ticks(day).enumerated()), id: \.offset) { _, t in
                        Image(systemName: "checkmark.circle.fill").font(.system(size: 10)).foregroundStyle(.green)
                            .background(Circle().fill(.background))
                            .offset(x: Self.gutter + CGFloat(i + 1) * columnWidth - 12,
                                    y: CGFloat(Self.minutesIntoDay(t.0, day: day)) / 60 * Self.hourHeight - 5)
                            .accessibilityLabel("Completed \(t.1)")
                    }
                }
                if days.contains(where: { Calendar.current.isDateInToday($0) }) {
                    let minutes = Self.minutesIntoDay(now, day: now)
                    HStack(spacing: 0) {
                        Circle().fill(GridTheme.nowLine).frame(width: 7, height: 7)
                        Rectangle().fill(GridTheme.nowLine).frame(height: 1)
                    }
                    .offset(x: Self.gutter - 3.5, y: CGFloat(minutes) / 60 * Self.hourHeight - 3.5)
                    .accessibilityHidden(true)
                }
            }
        }
        .frame(height: Self.hourHeight * 24)
    }

    struct Placed: Identifiable {
        var event: AgendaItem
        var top: CGFloat
        var height: CGFloat
        var lane: Int
        var lanes: Int
        var id: String { event.id }
    }

    static func minutesIntoDay(_ date: Date, day: Date) -> Double {
        let start = Calendar.current.startOfDay(for: day)
        return min(24 * 60, max(0, date.timeIntervalSince(start) / 60))
    }

    /// Side-by-side lanes for overlapping events within one day.
    static func layout(_ events: [AgendaItem], day: Date) -> [Placed] {
        var placed: [Placed] = []
        var laneEnds: [Date] = []
        var cluster: [Int] = []
        var clusterEnd = Date.distantPast
        func closeCluster() {
            let lanes = max(1, laneEnds.count)
            for i in cluster { placed[i].lanes = lanes }
            cluster.removeAll(); laneEnds.removeAll()
        }
        for e in events.sorted(by: { $0.start < $1.start }) {
            let end = e.end ?? e.start.addingTimeInterval(1800)
            if e.start >= clusterEnd { closeCluster() }
            let lane = laneEnds.firstIndex(where: { $0 <= e.start }) ?? laneEnds.count
            if lane == laneEnds.count { laneEnds.append(end) } else { laneEnds[lane] = end }
            let top = minutesIntoDay(e.start, day: day) / 60 * hourHeight
            let bottom = minutesIntoDay(end, day: day) / 60 * hourHeight
            placed.append(Placed(event: e, top: top, height: bottom - top, lane: lane, lanes: 1))
            cluster.append(placed.count - 1)
            clusterEnd = max(clusterEnd, end)
        }
        closeCluster()
        return placed
    }
}

struct EventBlock: View {
    let event: AgendaItem
    var showTitle = true

    /// "DESE60017 Lecture: Sensing" -> ("Lecture: Sensing", "DESE60017"): the course code goes under the name.
    static func split(_ title: String) -> (String, String?) {
        // "DESE61006-Robotics …", "DESE60003 Innovation …", "DE Seminar Series" (no code)
        guard let r = title.range(of: #"^[A-Z]{2,6}\d{3,6}[A-Z]?\s*[-–:]?\s*"#, options: .regularExpression) else { return (title, nil) }
        let rest = String(title[r.upperBound...])
        if rest.isEmpty { return (title, nil) }
        let code = title[r].trimmingCharacters(in: CharacterSet(charactersIn: "-–: "))
        return (rest, code)
    }

    var body: some View {
        let (name, code) = Self.split(event.title)
        VStack(alignment: .leading, spacing: 1) {
            if showTitle {
                Text(name).lineLimit(4).minimumScaleFactor(0.8)
                if let code { Text(code).font(.system(size: 7, weight: .medium)).foregroundStyle(.secondary).lineLimit(1) }
                if event.notesURL != nil { Image(systemName: "doc.text").font(.system(size: 8)).foregroundStyle(Theme.accent) }
            }
        }
        .font(.system(size: 9, weight: .semibold))
        .foregroundStyle(.primary)
        .padding(2)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 5, style: .continuous).fill(event.color.opacity(0.18)))
        .contentShape(Rectangle())
        .accessibilityElement()
        .accessibilityLabel(event.title)
        .accessibilityAddTraits(.isButton)
    }
}

/// Tapped item from the week grid: details plus the Meeting notes button.
struct AgendaDetail: View {
    let item: AgendaItem
    var body: some View {
        NavigationStack {
            List { AgendaRow(item: item) }
                .navigationTitle(item.kind == .event ? "Event" : item.kind == .deadline ? "Deadline" : "Task")
                .navigationBarTitleDisplayMode(.inline)
        }
    }
}
