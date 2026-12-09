import SwiftUI

/// Desk Thing's own task list: Today / Upcoming / Someday (+ recently done). Works offline; edits sync when the Hub is reachable.
/// Canvas deadlines are read-only (Canvas owns them); post-its and everything else can be edited.
struct TasksView: View {
    @Environment(AppModel.self) private var model
    @State private var editing: Todo?
    @State private var adding = false
    @State private var showDone = false

    private var store: TaskStore { model.tasks }

    var body: some View {
        NavigationStack {
            List {
                if model.demoMode { SampleDataPill().listRowBackground(Color.clear) }
                if let e = store.error { Label(e, systemImage: "icloud.slash").font(.footnote).foregroundStyle(.secondary) }
                ForEach([TaskStore.Group.today, .upcoming, .someday]) { g in
                    let items = store.items(g)
                    Section {
                        if items.isEmpty {
                            Text(emptyText(g)).font(.subheadline).foregroundStyle(.secondary)
                        }
                        ForEach(items) { t in row(t) }
                    } header: {
                        HStack { Text(g.rawValue); Spacer(); Text(minutesLabel(items)).textCase(nil) }
                    }
                }
                let done = store.items(.done)
                if let e = store.error {
                    Section {
                        Label(e, systemImage: "exclamationmark.icloud").font(.caption).foregroundStyle(.orange)
                            .textSelection(.enabled)
                    }
                }
                if !done.isEmpty {
                    Section {
                        if showDone { ForEach(done) { t in row(t) } }
                    } header: {
                        Button { withAnimation { showDone.toggle() } } label: {
                            HStack { Text("Done this week (\(done.count))"); Spacer(); Image(systemName: showDone ? "chevron.up" : "chevron.down") }
                        }
                    }
                }
            }
            .navigationTitle("Tasks")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    if store.pending > 0 { Label("\(store.pending) to sync", systemImage: "arrow.triangle.2.circlepath").font(.caption) }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { adding = true } label: { Image(systemName: "plus.circle.fill").font(.title2) }
                        .accessibilityLabel("Add task")
                }
            }
            .refreshable { await model.refreshTasks() }
            .task { await model.refreshTasks() }
            .sheet(isPresented: $adding) { TaskEditor(task: nil) }
            .sheet(item: $editing) { t in TaskEditor(task: t) }
        }
    }

    private func emptyText(_ g: TaskStore.Group) -> String {
        switch g {
        case .today: "Nothing due today. Tap + to add a task."
        case .upcoming: "Nothing with a date coming up."
        default: "No undated tasks."
        }
    }

    private func minutesLabel(_ items: [Todo]) -> String {
        let m = items.compactMap(\.estimateMin).reduce(0, +)
        return m == 0 ? "" : m >= 60 ? String(format: "%.1f h", Double(m) / 60) : "\(m) min"
    }

    @ViewBuilder private func row(_ t: Todo) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Button { withAnimation { store.toggleDone(t) } } label: {
                Image(systemName: t.isDone ? "checkmark.circle.fill" : "circle")
                    .font(.title3).foregroundStyle(t.isDone ? Color.green : priorityColor(t.priority ?? 0))
            }
            .buttonStyle(.plain)
            .disabled(!t.isEditable)
            VStack(alignment: .leading, spacing: 3) {
                Text(t.title).strikethrough(t.isDone).foregroundStyle(t.isDone ? .secondary : .primary)
                HStack(spacing: 8) {
                    if let d = t.deadlineDate { Label(dueText(d), systemImage: "calendar").foregroundStyle(isOverdue(t) ? .red : .secondary) }
                    if let e = t.estimateMin { Label("\(e) min", systemImage: "timer") }
                    if (t.priority ?? 0) > 0 { Text(String(repeating: "!", count: t.priority ?? 0)).bold().foregroundStyle(priorityColor(t.priority ?? 0)) }
                    if t.isCanvas { Label(t.sourceLabel, systemImage: "lock").foregroundStyle(.secondary) }
                    else if t.isPostit { Label(t.needsWordingCheck ? "Post-it · check wording" : "Post-it", systemImage: "note.text").foregroundStyle(t.needsWordingCheck ? .orange : .secondary) }
                }
                .font(.caption).foregroundStyle(.secondary).labelStyle(CompactLabel())
            }
            Spacer(minLength: 0)
        }
        .contentShape(Rectangle())
        .onTapGesture { model.openTaskID = t.id }
        .swipeActions(edge: .leading) {
            if t.isEditable {
                Button { withAnimation { store.toggleDone(t) } } label: { Label(t.isDone ? "Reopen" : "Done", systemImage: t.isDone ? "arrow.uturn.backward" : "checkmark") }
                    .tint(.green)
            }
        }
        .swipeActions(edge: .trailing) {
            if t.isEditable {
                Button(role: .destructive) { withAnimation { store.delete(t) } } label: { Label("Delete", systemImage: "trash") }
            }
        }
        .contextMenu {
            if t.isEditable {
                Picker("Priority", selection: Binding(get: { t.priority ?? 0 }, set: { p in withAnimation { store.setPriority(t, p) } })) {
                    ForEach(TaskEditor.priorities, id: \.0) { Text($0.1).tag($0.0) }
                }
            }
        }
    }

    private func isOverdue(_ t: Todo) -> Bool { !t.isDone && (t.due ?? "9999") < Day.today }
    private func dueText(_ d: Date) -> String {
        let cal = Calendar.current
        if cal.isDateInToday(d) { return "Today" }
        if cal.isDateInTomorrow(d) { return "Tomorrow" }
        if cal.isDateInYesterday(d) { return "Yesterday" }
        return d.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated))
    }
}

func priorityColor(_ p: Int) -> Color { [Color.secondary, .blue, .orange, .red][max(0, min(3, p))] }

/// Add or edit one task: title, notes, due date, estimated length, priority.
struct TaskEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let task: Todo?
    static let priorities: [(Int, String)] = [(0, "None"), (1, "Low"), (2, "Medium"), (3, "High")]

    @State private var title = ""
    @State private var notes = ""
    @State private var hasDue = false
    @State private var due = Date()
    @State private var hasEstimate = false
    @State private var estimate = 25
    @State private var priority = 0

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Title", text: $title)
                    TextField("Notes", text: $notes, axis: .vertical).lineLimit(2...6)
                }
                Section {
                    Toggle("Due date", isOn: $hasDue.animation())
                    if hasDue { DatePicker("Due", selection: $due, displayedComponents: .date) }
                    Toggle("Estimated length", isOn: $hasEstimate.animation())
                    if hasEstimate { Stepper("\(estimate) min", value: $estimate, in: 5...480, step: 5) }
                    Picker("Priority", selection: $priority) { ForEach(Self.priorities, id: \.0) { Text($0.1).tag($0.0) } }
                }
                if let t = task {
                    Section {
                        Button(t.isDone ? "Reopen" : "Mark done") { model.tasks.toggleDone(t); finish() }
                        Button("Delete", role: .destructive) { model.tasks.delete(t); finish() }
                    }
                }
            }
            .navigationTitle(task == nil ? "New task" : "Edit task")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save() }.disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .onAppear(perform: load)
        }
    }

    private func load() {
        guard let t = task else { return }
        title = t.title; notes = t.notes ?? ""; priority = t.priority ?? 0
        if let d = t.deadlineDate { hasDue = true; due = d }
        if let e = t.estimateMin { hasEstimate = true; estimate = e }
    }

    private func save() {
        let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if var t = task {
            t.title = clean; t.notes = notes; t.priority = priority
            t.deadline = hasDue ? Day.string(due) : nil
            t.estimateMin = hasEstimate ? estimate : nil
            model.tasks.update(t)
        } else {
            model.tasks.add(title: clean, notes: notes, due: hasDue ? due : nil, estimate: hasEstimate ? estimate : nil, priority: priority)
        }
        finish()
    }

    private func finish() {
        dismiss()
        Task { await model.refreshTasks() }
    }
}

#Preview { TasksView().environment(AppModel.preview) }
