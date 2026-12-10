import EventKit
import SwiftUI

/// One row of the agenda: a calendar event from the phone, or a task / deadline with that due day.
struct AgendaItem: Identifiable, Equatable {
    enum Kind { case event, task, deadline }
    var id: String
    var kind: Kind
    var title: String
    var start: Date
    var end: Date?
    var allDay: Bool
    var calendar: String?
    var color: Color
    var location: String?
    var notesURL: URL?       // a Granola note link on the event, if there is one
    var task: Todo?
}

/// Day / week agenda: the phone's calendars (EventKit), plus tasks with due dates and Canvas deadlines.
struct CalendarView: View {
    @Environment(AppModel.self) private var model
    enum Span: String, CaseIterable, Identifiable { case day = "Day", week = "Week"; var id: String { rawValue } }
    @State private var span: Span = .week
    @State private var anchor = Calendar.current.startOfDay(for: Date())
    @State private var events: [AgendaItem] = []
    @State private var access = CalendarService.shared.hasAccess
    @State private var meetings: [MeetingLink] = []

    private var days: [Date] {
        let cal = Calendar.current
        if span == .day { return [anchor] }
        let start = cal.dateInterval(of: .weekOfYear, for: anchor)?.start ?? anchor
        return (0..<7).compactMap { cal.date(byAdding: .day, value: $0, to: start) }
    }

    @State private var opened: AgendaItem?
    @State private var openedSession: DeskSession?
    @AppStorage("calendarInsights") private var showInsights = true

    var body: some View {
        NavigationStack {
            Group {
                if span == .week && (access || model.demoMode) { weekLayout } else { agendaList }
            }
            .safeAreaInset(edge: .top, spacing: 0) { controls }
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { load(); await loadMeetings(); await model.pushCalendar(); await model.refreshTasks(); await model.refreshInsights() }
            .task { load(); await loadMeetings() }
            .onChange(of: anchor) { _, _ in load(); Task { await loadMeetings() } }
            .onChange(of: span) { _, _ in load(); Task { await loadMeetings() } }
            .sheet(item: $opened) { AgendaDetail(item: $0).presentationDetents([.fraction(0.3), .medium]) }
            .sheet(item: $openedSession) { SessionDetail(session: $0).presentationDetents([.medium, .large]) }
        }
    }

    /// One row of controls in the content, not the toolbar: on iOS 26 toolbar items get a glass capsule of their own,
    /// which doubled up around the segmented picker.
    private var controls: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Picker("Span", selection: $span) { ForEach(Span.allCases) { Text($0.rawValue).tag($0) } }
                    .pickerStyle(.segmented).frame(width: 130)
                Spacer()
                Button { showInsights.toggle() } label: { Image(systemName: showInsights ? "target" : "circle.dashed") }
                    .accessibilityLabel(showInsights ? "Hide desk sessions" : "Show desk sessions")
                Button { move(-1) } label: { Image(systemName: "chevron.left") }.accessibilityLabel("Previous")
                Button("Today") { anchor = Calendar.current.startOfDay(for: Date()) }
                    .fontWeight(showsToday ? .regular : .semibold).disabled(showsToday)
                Button { move(1) } label: { Image(systemName: "chevron.right") }.accessibilityLabel("Next")
            }
            .buttonStyle(.borderless).controlSize(.regular)
            Text(rangeTitle).font(.title3.weight(.bold))
        }
        .padding(.horizontal).padding(.top, 4).padding(.bottom, 6)
        .background(.bar)
    }

    private var showsToday: Bool { days.contains { Calendar.current.isDateInToday($0) } }

    /// "This week" / "Today" only when that's what's shown; otherwise the dates.
    private var rangeTitle: String {
        if span == .day {
            return Calendar.current.isDateInToday(anchor) ? "Today · " + anchor.formatted(.dateTime.weekday(.wide).day().month())
                : anchor.formatted(.dateTime.weekday(.wide).day().month().year())
        }
        guard let f = days.first, let l = days.last else { return "" }
        let r = f.formatted(.dateTime.day().month(.abbreviated)) + " – " + l.formatted(.dateTime.day().month(.abbreviated))
        return showsToday ? "This week · " + r : r
    }

    private var weekLayout: some View {
        VStack(spacing: 0) {
            DayStrip(days: days, deskLine: showInsights ? { deskLine($0) } : nil)
            WeekGrid(days: days, onDay: { anchor = $0; span = .day }, items: { agenda(on: $0) },
                     sessions: { d in showInsights ? sessions(on: d) : [] },
                     ticks: { d in showInsights ? ticks(on: d) : [] },
                     onOpen: { item in if let t = item.task { model.openTaskID = t.id } else { opened = item } }, onSession: { openedSession = $0 })
        }
    }

    /// Desk sessions that start on this calendar day (from the Hub; computed on the Mac).
    private func sessions(on day: Date) -> [DeskSession] {
        model.deskSessions.filter { Calendar.current.isDate($0.start, inSameDayAs: day) }
    }

    /// Tasks completed on this day, as small ticks at their completion time.
    private func ticks(on day: Date) -> [(Date, String)] {
        model.tasks.todos.compactMap { t in
            guard t.isDone, let c = t.completedAt, Calendar.current.isDate(c, inSameDayAs: day) else { return nil }
            return (c, t.title)
        }
    }

    /// "5h12 · 3h40" under the date: time at the desk and focused time that day.
    private func deskLine(_ day: Date) -> String? {
        guard let d = model.deskDays.first(where: { $0.date == Day.string(day) }), d.source == "radar",
              let p = d.presentMinutes else { return nil }
        return compactHM(p) + (d.focusedMinutes.map { "·" + compactHM($0) } ?? "")
    }

    private func compactHM(_ m: Double) -> String { let i = Int(m.rounded()); return i >= 60 ? "\(i / 60)h\(String(format: "%02d", i % 60))" : "\(i)m" }

    private var agendaList: some View {
        List {
            if model.demoMode { SampleDataPill().listRowBackground(Color.clear) }
            if !access && !model.demoMode {
                Section {
                    EmptyNote(symbol: "calendar.badge.exclamationmark", text: "Allow calendar access to see your events next to your tasks.")
                    Button("Allow calendar access") { Task { access = await CalendarService.shared.requestAccess(); load(); await model.pushCalendar() } }
                }
            }
            ForEach(days, id: \.self) { d in
                let items = agenda(on: d)
                Section {
                    if items.isEmpty { Text("Nothing scheduled.").font(.subheadline).foregroundStyle(.secondary) }
                    ForEach(items) { item in
                        AgendaRow(item: item).contentShape(Rectangle())
                            .onTapGesture { if let t = item.task { model.openTaskID = t.id } }
                    }
                    if showInsights {
                        ForEach(sessions(on: d)) { s in
                            Button { openedSession = s } label: { SessionRow(session: s) }.buttonStyle(.plain)
                        }
                    }
                } header: {
                    Text(header(d)).foregroundStyle(Calendar.current.isDateInToday(d) ? Theme.accent : .secondary)
                }
            }
            if let s = model.calendarStatus, !model.demoMode {
                Text("Desk display: \(s)").font(.caption).foregroundStyle(.secondary).listRowBackground(Color.clear)
            }
        }
    }

    private func move(_ n: Int) {
        anchor = Calendar.current.date(byAdding: .day, value: n * (span == .day ? 1 : 7), to: anchor) ?? anchor
    }

    private func header(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return "Today · " + d.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated)) }
        if Calendar.current.isDateInTomorrow(d) { return "Tomorrow · " + d.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated)) }
        return d.formatted(.dateTime.weekday(.wide).day().month(.abbreviated))
    }

    private func load() {
        access = CalendarService.shared.hasAccess
        if model.demoMode { events = Self.mockEvents(); return }
        guard let first = days.first, let last = days.last,
              let end = Calendar.current.date(byAdding: .day, value: 1, to: last) else { return }
        events = CalendarService.shared.events(from: first, to: end).map { e in
            AgendaItem(id: CalendarService.eventID(e), kind: .event, title: e.title ?? "(no title)", start: e.startDate, end: e.endDate,
                       allDay: e.isAllDay, calendar: e.calendar?.title, color: Color(cgColor: e.calendar?.cgColor ?? CGColor(gray: 0.5, alpha: 1)),
                       location: e.location, notesURL: Self.granolaLink(e))
        }
    }

    /// Granola meeting links from the Hub (title, times, URL only), for the days shown.
    private func loadMeetings() async {
        guard !model.demoMode, let c = model.client, let first = days.first, let last = days.last,
              let end = Calendar.current.date(byAdding: .day, value: 1, to: last) else { return }
        meetings = (try? await c.meetings(from: first, to: end)) ?? []
    }

    /// The meeting link for an event: the recording whose time overlaps the event most (at least 5 minutes),
    /// or one that started within 10 minutes of the event's start.
    private func meetingLink(for e: AgendaItem) -> URL? {
        guard e.kind == .event, !e.allDay, let end = e.end else { return nil }
        var best: (URL, TimeInterval)?
        for m in meetings {
            let mEnd = m.end ?? m.start.addingTimeInterval(30 * 60)
            let overlap = min(end, mEnd).timeIntervalSince(max(e.start, m.start))
            let near = abs(m.start.timeIntervalSince(e.start)) <= 600
            if (overlap >= 300 || near), overlap > (best?.1 ?? -.infinity) { best = (m.url, overlap) }
        }
        return best?.0
    }

    /// A Granola note linked from the event (its URL field or notes), if any. Only the link is used, never the note.
    static func granolaLink(_ e: EKEvent) -> URL? {
        if let u = e.url, u.host?.contains("granola") == true { return u }
        guard let notes = e.notes, let r = notes.range(of: #"https://[^\s]*granola\.ai[^\s]*"#, options: .regularExpression) else { return nil }
        return URL(string: String(notes[r]))
    }

    private func agenda(on day: Date) -> [AgendaItem] {
        let cal = Calendar.current
        let ev = events.filter { e in
            let end = e.end ?? e.start
            let dayEnd = cal.date(byAdding: .day, value: 1, to: day)!
            return e.start < dayEnd && end > day || cal.isDate(e.start, inSameDayAs: day)
        }
        let key = Day.string(day)
        let due = model.tasks.todos.filter { $0.deleted != true && !$0.isDone && $0.due == key }.map { t in
            AgendaItem(id: "task-" + t.id, kind: t.sourceLabel == "Canvas" ? .deadline : .task, title: t.title, start: day, end: nil,
                       allDay: true, calendar: t.sourceLabel, color: t.sourceLabel == "Canvas" ? .red : priorityColor(t.priority ?? 0),
                       location: nil, notesURL: nil, task: t)
        }
        let timed = ev.filter { !$0.allDay }.sorted { $0.start < $1.start }.map { e -> AgendaItem in
            var e = e
            if e.notesURL == nil { e.notesURL = meetingLink(for: e) }
            return e
        }
        return (due + ev.filter(\.allDay)).sorted { $0.kind == .deadline && $1.kind != .deadline } + timed
    }

    static func mockEvents() -> [AgendaItem] {
        let d = Calendar.current.startOfDay(for: Date())
        let at: (Double) -> Date = { d.addingTimeInterval($0 * 3600) }
        return [
            AgendaItem(id: "e1", kind: .event, title: "SIOT lab", start: at(10), end: at(12), allDay: false, calendar: "Imperial", color: .blue, location: "Dyson Building", notesURL: nil),
            AgendaItem(id: "e2", kind: .event, title: "Project sync with supervisor", start: at(14), end: at(14.5), allDay: false, calendar: "Imperial", color: .blue, location: "Teams", notesURL: URL(string: "https://notes.granola.ai/d/example")),
            AgendaItem(id: "e3", kind: .event, title: "Gym", start: at(18), end: at(19), allDay: false, calendar: "Personal", color: .green, location: nil, notesURL: nil),
        ]
    }
}

struct AgendaRow: View {
    let item: AgendaItem
    @Environment(\.openURL) private var openURL

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            RoundedRectangle(cornerRadius: 2).fill(item.color).frame(width: 4).padding(.vertical, 2)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    if item.kind != .event { Image(systemName: item.kind == .deadline ? "flag.fill" : "checklist").foregroundStyle(item.color).font(.caption) }
                    Text(item.title).font(.subheadline.weight(.medium))
                }
                HStack(spacing: 8) {
                    if item.allDay { Text(item.kind == .event ? "All day" : "Due") }
                    else if let end = item.end { Text("\(item.start.formatted(date: .omitted, time: .shortened))–\(end.formatted(date: .omitted, time: .shortened))") }
                    if let c = item.calendar { Text(c) }
                    if let l = item.location, !l.isEmpty { Label(l, systemImage: "mappin").labelStyle(CompactLabel()) }
                }
                .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if let u = item.notesURL {
                    Button { openURL(u) } label: { Label("Meeting notes", systemImage: "doc.text") }
                        .buttonStyle(.bordered).controlSize(.small).padding(.top, 2)
                }
            }
        }
    }
}

#Preview { CalendarView().environment(AppModel.preview) }
