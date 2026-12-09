import Foundation
import Observation

/// The task list, kept on the phone so it works offline. Edits show at once (optimistic) and are queued;
/// `sync()` sends the queue to the Hub (idempotent upserts by the phone-made id, then deletes) and pulls
/// whatever changed on the Hub since the last cursor. A queued local edit wins over the Hub's copy until it is sent.
@MainActor @Observable
final class TaskStore {
    struct Saved: Codable { var todos: [Todo] = []; var dirty: Set<String> = []; var deletes: Set<String> = []; var cursor = 0 }

    private(set) var todos: [Todo] = []
    private(set) var dirty: Set<String> = []
    private(set) var deletes: Set<String> = []
    private var cursor = 0
    var syncing = false
    var lastSynced: Date?
    var error: String?
    var pending: Int { dirty.count + deletes.count }

    private let url: URL? = {
        guard let dir = try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true) else { return nil }
        return dir.appendingPathComponent("tasks.json")
    }()
    private let persist: Bool

    init(persist: Bool = true) {
        self.persist = persist
        guard persist, let url, let data = try? Data(contentsOf: url),
              let s = try? JSONDecoder.hub.decode(Saved.self, from: data) else { return }
        todos = s.todos; dirty = s.dirty; deletes = s.deletes; cursor = s.cursor
    }

    private func save() {
        guard persist, let url else { return }
        if let data = try? JSONEncoder.hub.encode(Saved(todos: todos, dirty: dirty, deletes: deletes, cursor: cursor)) {
            try? data.write(to: url, options: .atomic)
        }
    }

    func replaceAll(_ list: [Todo]) { todos = list }   // sample data

    // MARK: Groups

    enum Group: String, CaseIterable, Identifiable { case today = "Today", upcoming = "Upcoming", someday = "Someday", done = "Done"; var id: String { rawValue } }

    func group(of t: Todo) -> Group {
        if t.isDone { return .done }
        let today = Day.today
        if let d = t.due { return d <= today ? .today : .upcoming }
        if t.when?.kind == "date", let d = t.when?.date?.prefix(10) { return d <= today ? .today : .upcoming }
        if t.when?.kind == "evening" || t.when?.kind == "context" { return .today }
        // a post-it you just wrote at the desk belongs on today's list, even when the kiosk files it undated
        if t.isPostit, let c = t.createdAt, Calendar.current.isDateInToday(c) { return .today }
        return .someday
    }

    /// Highest priority first, then soonest due, then shortest.
    static func ranked(_ a: Todo, _ b: Todo) -> Bool {
        if (a.priority ?? 0) != (b.priority ?? 0) { return (a.priority ?? 0) > (b.priority ?? 0) }
        if a.due != b.due { return (a.due ?? "9999") < (b.due ?? "9999") }
        if (a.estimateMin ?? 9999) != (b.estimateMin ?? 9999) { return (a.estimateMin ?? 9999) < (b.estimateMin ?? 9999) }
        return (a.createdAt ?? .distantPast) < (b.createdAt ?? .distantPast)
    }

    func items(_ g: Group) -> [Todo] {
        let list = todos.filter { $0.deleted != true && group(of: $0) == g }
        if g == .done {
            let cutoff = Date().addingTimeInterval(-7 * 86400)
            return list.filter { ($0.completedAt ?? .now) > cutoff }.sorted { ($0.completedAt ?? .now) > ($1.completedAt ?? .now) }
        }
        return list.sorted(by: Self.ranked)
    }

    /// The task the Now card suggests: the best open task due today (else upcoming, else someday) that fits the
    /// likely block length (estimate <= upper end of the forecast range) when one fits.
    func suggestion(blockHi: Double?) -> Todo? {
        for g in [Group.today, .upcoming, .someday] {
            let list = items(g)
            if list.isEmpty { continue }
            if let hi = blockHi, let fit = list.first(where: { ($0.estimateMin ?? 0) <= Int(hi) }) { return fit }
            return list.first
        }
        return nil
    }

    // MARK: Edits (optimistic)

    func add(title: String, notes: String, due: Date?, estimate: Int?, priority: Int) {
        let t = Todo(id: "dt-" + UUID().uuidString.lowercased(), title: title, notes: notes, tags: [],
                     deadline: due.map(Day.string), source: "app", when: When(kind: "none"), status: "open",
                     priority: priority, estimateMin: estimate, order: Date().timeIntervalSince1970, createdAt: Date())
        todos.append(t); dirty.insert(t.id); save()
    }

    func update(_ t: Todo) {
        guard t.isEditable, let i = todos.firstIndex(where: { $0.id == t.id }) else { return }
        todos[i] = t; dirty.insert(t.id); save()
    }

    func toggleChecklist(_ t: Todo, _ itemID: String) {
        guard t.isEditable, let i = todos.firstIndex(where: { $0.id == t.id }),
              let j = todos[i].checklist?.firstIndex(where: { $0.id == itemID }) else { return }
        todos[i].checklist![j].done.toggle(); dirty.insert(t.id); save()
    }

    /// Anything can be ticked, Canvas deadlines included (Canvas owns their title and date, you own whether they're done).
    func toggleDone(_ t: Todo) {
        guard let i = todos.firstIndex(where: { $0.id == t.id }) else { return }
        todos[i].status = t.isDone ? "open" : "completed"
        todos[i].completedAt = t.isDone ? nil : Date()
        dirty.insert(t.id); save()
    }

    func delete(_ t: Todo) {
        guard t.isEditable else { return }
        todos.removeAll { $0.id == t.id }
        dirty.remove(t.id); deletes.insert(t.id); save()
    }

    func setPriority(_ t: Todo, _ p: Int) { var c = t; c.priority = p; update(c) }

    // MARK: Sync

    func sync(_ client: HubClient?) async {
        guard let client, !syncing else { return }
        syncing = true; defer { syncing = false }
        var failed: [String] = []
        do {
            // one bad item must not hold up the rest: try each, keep the failures queued, say why
            for id in dirty {
                guard let t = todos.first(where: { $0.id == id }) else { dirty.remove(id); continue }
                do {
                    let back = try await client.upsert(t)
                    if let i = todos.firstIndex(where: { $0.id == id }) { todos[i].createdAt = back.createdAt; todos[i].completedAt = back.completedAt }
                    dirty.remove(id); save()
                } catch { failed.append("“\(t.title)”: \(error.localizedDescription)") }
            }
            for id in deletes {
                do { try await client.deleteTodo(id: id); deletes.remove(id); save() }
                catch { failed.append("delete: \(error.localizedDescription)") }
            }
            let r = try await client.sync(since: cursor)
            for t in r.todos where !dirty.contains(t.id) && !deletes.contains(t.id) {
                todos.removeAll { $0.id == t.id }
                if t.deleted != true { todos.append(t) }
            }
            cursor = r.cursor
            lastSynced = Date(); error = failed.isEmpty ? nil : "Not sent: " + failed.joined(separator: " · "); save()
        } catch {
            self.error = "Offline: \(pending) change\(pending == 1 ? "" : "s") waiting. \(error.localizedDescription)"
            save()
        }
    }
}
