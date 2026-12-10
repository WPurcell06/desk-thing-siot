import SwiftUI

/// Full-screen view of one task: title, due date with countdown, source, notes, estimate against the forecast
/// block length, and a focus timer. Read-only items (Canvas deadlines etc.) get "Open in Canvas" instead of Done/Edit.
struct TaskFocusView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    let taskID: String
    @State private var editing: Bool
    init(taskID: String, editing: Bool = false) { self.taskID = taskID; _editing = State(initialValue: editing) }

    private var task: Todo? { model.tasks.todos.first { $0.id == taskID } }
    private var isCurrent: Bool { model.focusTaskID == taskID && model.focusStartedAt != nil }

    var body: some View {
        NavigationStack {
            ScrollView {
                if let t = task { content(t).padding(20) }
                else { EmptyNote(symbol: "questionmark.circle", text: "This task is no longer on the list.").padding() }
            }
            .background(ScreenBackground())
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { dismiss() } label: { Image(systemName: "xmark.circle.fill").font(.title2).symbolRenderingMode(.hierarchical) }
                        .accessibilityLabel("Close")
                }
                if let t = task, t.isEditable {
                    ToolbarItem(placement: .primaryAction) { Button("Edit") { editing = true } }
                }
            }
            .sheet(isPresented: $editing) { if let t = task { TaskEditor(task: t) } }
        }
    }

    @ViewBuilder private func content(_ t: Todo) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack(spacing: 8) {
                Label(t.sourceLabel, systemImage: t.isCanvas ? "lock.fill" : t.isPostit ? "note.text" : "checklist")
                if let course = t.course { Text("· \(course)") }
                if (t.priority ?? 0) > 0 { Text("· " + ["", "Low", "Medium", "High"][t.priority ?? 0] + " priority").foregroundStyle(priorityColor(t.priority ?? 0)) }
            }
            .font(.subheadline.weight(.medium)).foregroundStyle(.secondary)

            Text(t.title).font(.largeTitle.weight(.bold)).fixedSize(horizontal: false, vertical: true)
                .strikethrough(t.isDone)

            if let d = t.deadlineDate { dueBlock(d, t) }

            if t.needsWordingCheck {
                Button { editing = true } label: {
                    Label("You asked to fix this post-it's wording on the phone. Tap to edit.", systemImage: "pencil.and.scribble")
                        .font(.subheadline.weight(.medium)).frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.bordered).tint(.orange)
            }

            if let items = t.checklist, !items.isEmpty {
                Card(title: "Checklist", symbol: "checklist") {
                    ForEach(items) { c in
                        Button { model.tasks.toggleChecklist(t, c.id) } label: {
                            Label(c.title, systemImage: c.done ? "checkmark.circle.fill" : "circle")
                                .strikethrough(c.done).foregroundStyle(c.done ? .secondary : .primary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            if let n = t.notes, !n.isEmpty {
                Card(title: "Notes", symbol: "text.alignleft") { Text(n).font(.body) }
            }

            estimateCard(t)
            focusCard(t)

            do {
                Button { withAnimation { model.tasks.toggleDone(t) }; if isCurrent { model.stopFocus() }
                    Task { await model.refreshTasks() }; if !t.isDone { dismiss() } } label: {
                    Label(t.isDone ? "Reopen" : "Mark done", systemImage: t.isDone ? "arrow.uturn.backward" : "checkmark.circle.fill")
                        .frame(maxWidth: .infinity).padding(.vertical, 6)
                }
                .buttonStyle(.bordered).controlSize(.large).tint(.green)
            }
            if t.isCanvas {
                Button { openCanvas() } label: {
                    Label("Open in Canvas", systemImage: "arrow.up.forward.app").frame(maxWidth: .infinity).padding(.vertical, 6)
                }
                .buttonStyle(.bordered).controlSize(.large)
                Text("Title and due date come from Canvas, so they can't be edited here. Ticking it off here doesn't submit anything; do that in Canvas.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func dueBlock(_ d: Date, _ t: Todo) -> some View {
        // Canvas notes carry the exact due time ("… due Thu 10 Dec 16:00"); otherwise the end of the due day
        let dueAt = Self.dueTime(t) ?? Calendar.current.date(bySettingHour: 23, minute: 59, second: 0, of: d) ?? d
        return TimelineView(.periodic(from: .now, by: 60)) { ctx in
            HStack(spacing: 10) {
                Image(systemName: "calendar.badge.clock").font(.title2).foregroundStyle(Theme.accent)
                VStack(alignment: .leading, spacing: 2) {
                    Text(dueAt.formatted(.dateTime.weekday(.wide).day().month().hour().minute())).font(.headline)
                    Text(countdown(to: dueAt, now: ctx.date)).font(.subheadline).foregroundStyle(dueAt < ctx.date ? .red : .secondary)
                }
            }
        }
    }

    static func dueTime(_ t: Todo) -> Date? {
        guard let notes = t.notes, let r = notes.range(of: #"\d{1,2}:\d{2}"#, options: .regularExpression), let d = t.deadlineDate else { return nil }
        let p = notes[r].split(separator: ":").compactMap { Int($0) }
        return Calendar.current.date(bySettingHour: p[0], minute: p[1], second: 0, of: d)
    }

    private func countdown(to due: Date, now: Date) -> String {
        let s = Int(due.timeIntervalSince(now))
        let a = abs(s), d = a / 86400, h = (a % 86400) / 3600, m = (a % 3600) / 60
        let txt = d > 0 ? "\(d)d \(h)h" : h > 0 ? "\(h)h \(m)m" : "\(m) min"
        return s >= 0 ? "in \(txt)" : "\(txt) overdue"
    }

    @ViewBuilder private func estimateCard(_ t: Todo) -> some View {
        let r = model.forecast?.blockLength
        if t.estimateMin != nil || r != nil {
            Card(title: "Fit", symbol: "timer") {
                if let e = t.estimateMin {
                    (Text("Estimated ") + Text("\(e) min").bold()).font(.subheadline)
                }
                if let r {
                    (Text(model.inBlockNow ? "This block likely " : "Next block likely ") + Text("\(Int(r.median)) min").bold()
                        + Text(" (\(Int(r.lo))–\(Int(r.hi)))").foregroundColor(.secondary)).font(.subheadline)
                    BlockRangeBar(range: r).frame(height: 10)
                    if let e = t.estimateMin {
                        Text(Double(e) <= r.median ? "Likely fits in one block." : Double(e) <= r.hi ? "May fit if the block runs long." : "Probably needs more than one block.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private func focusCard(_ t: Todo) -> some View {
        Card(title: "Focus", symbol: "scope") {
            if isCurrent, let start = model.focusStartedAt {
                TimelineView(.periodic(from: .now, by: 1)) { ctx in
                    let s = Int(ctx.date.timeIntervalSince(start))
                    Text(String(format: "%d:%02d:%02d", s / 3600, (s % 3600) / 60, s % 60))
                        .font(.system(size: 54, weight: .semibold, design: .rounded)).monospacedDigit()
                        .frame(maxWidth: .infinity)
                    if let e = t.estimateMin {
                        ProgressView(value: min(1, Double(s) / Double(e * 60))).tint(Double(s) > Double(e * 60) ? .orange : Theme.accent)
                    }
                }
                Button { model.stopFocus() } label: { Label("Stop", systemImage: "stop.fill").frame(maxWidth: .infinity).padding(.vertical, 6) }
                    .buttonStyle(.bordered).controlSize(.large).tint(.red)
            } else {
                Text(model.focusTaskID != nil && model.focusTaskID != taskID ? "Starting here stops the other task's timer." : "Start a timer and make this your current task.")
                    .font(.caption).foregroundStyle(.secondary)
                Button { model.startFocus(taskID) } label: {
                    Label("Start focus", systemImage: "play.fill").font(.headline).frame(maxWidth: .infinity).padding(.vertical, 8)
                }
                .buttonStyle(.borderedProminent).controlSize(.large)
            }
        }
    }

    /// The Canvas Student app if it's installed, otherwise Canvas in Safari.
    private func openCanvas() {
        let app = URL(string: "canvas-courses://")!
        let web = URL(string: UserDefaults.standard.string(forKey: "canvasURL") ?? "https://canvas.instructure.com/")!
        openURL(app) { ok in if !ok { openURL(web) } }
    }
}
