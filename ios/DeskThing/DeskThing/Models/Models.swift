import Foundation

// Shapes of the Hub API (gsd server, docs/api-contract.md). Every field the app does not need is left out,
// and optional ones stay optional so a missing value never breaks decoding.

struct DeskState: Codable, Equatable {
    var state: String                 // present | away | unknown
    var since: Date?
    var lastFrameAt: Date?
    var distanceCm: Int?

    enum CodingKeys: String, CodingKey {
        case state, since
        case lastFrameAt = "last_frame_at"
        case distanceCm = "distance_cm"
    }
}

struct When: Codable, Equatable {
    var kind: String
    var date: String?
}

struct Todo: Codable, Identifiable, Equatable {
    var id: String
    var title: String
    var notes: String?
    var tags: [String]?
    var deadline: String?             // "YYYY-MM-DD": the task's due date
    var source: String?               // app | things | granola | api | alexa
    var sourceRef: String?            // e.g. canvas:..., postit:...
    var when: When?
    var status: String?               // open | completed | cancelled
    var priority: Int?                // 0 none, 1 low, 2 medium, 3 high
    var estimateMin: Int?
    var order: Double?
    var createdAt: Date?
    var completedAt: Date?
    var deleted: Bool?
    var checklist: [ChecklistItem]?

    enum CodingKeys: String, CodingKey {
        case id, title, notes, tags, deadline, source, when, status, priority, order, deleted, checklist
        case sourceRef = "source_ref"
        case estimateMin = "estimate_min"
        case createdAt = "created_at"
        case completedAt = "completed_at"
    }

    /// Due day as "YYYY-MM-DD" (the server may send a full timestamp).
    var due: String? { deadline.map { String($0.prefix(10)) } }
    var deadlineDate: Date? { due.flatMap(Day.date) }
    var isDone: Bool { status == "completed" }
    /// Only Canvas deadlines are read-only (Canvas owns them). Everything else, post-its included, is yours to edit.
    var isCanvas: Bool { sourceRef?.hasPrefix("canvas:") == true || source == "canvas" }
    var isPostit: Bool { tags?.contains("post-it") == true || sourceRef?.hasPrefix("postit") == true || notes?.hasPrefix("From a post-it") == true }
    /// The kiosk's "Fix on phone" adds this to the notes.
    var needsWordingCheck: Bool { isPostit && notes?.contains("Check the wording.") == true }
    var isEditable: Bool { !isCanvas }
    /// Canvas's course name, from the notes the Canvas sync writes ("SIOT · due Thu 10 Dec 16:00").
    var course: String? { isCanvas ? notes?.components(separatedBy: " · ").first : nil }
    var sourceLabel: String {
        if isCanvas { return "Canvas" }
        if isPostit { return "Post-it" }
        return ["things": "Things", "granola": "Granola", "alexa": "Alexa", "app": "Desk Thing", "api": "Hub"][source ?? "app"] ?? (source ?? "")
    }
}

struct ChecklistItem: Codable, Equatable, Identifiable {
    var id: String
    var title: String
    var done: Bool
}

struct Lamp: Codable, Equatable {
    var on: Bool
    var brightness: Int
    var available: Bool
}

struct NowResponse: Codable, Equatable {
    var desk: DeskState
    var now: [Todo]
    var lamp: Lamp?
}

struct TodoGroup: Codable, Equatable {
    var key: String
    var title: String
    var items: [Todo]
}

struct GroupedResponse: Codable, Equatable {
    var groups: [TodoGroup]
}

// MARK: Vitals (GET /api/vitals, /api/vitals/series)

struct BreathReading: Codable, Equatable {
    var at: Date
    var rateBpm: Double?
    var quality: Double?
    var accepted: Bool
    var reason: String?
    var presenceFrac: Double?

    enum CodingKeys: String, CodingKey {
        case at, quality, accepted, reason
        case rateBpm = "rate_bpm"
        case presenceFrac = "presence_frac"
    }
}

struct HRReading: Codable, Equatable {
    var at: Date
    var bpm: Double
}

struct Vitals: Codable, Equatable {
    var breath: BreathReading?
    var hr: HRReading?
}

struct BreathSeries: Codable, Equatable { var points: [BreathReading] }
struct HRSeries: Codable, Equatable { var points: [HRReading] }

// MARK: Forecast (GET /api/forecast; A3 random forests run on the Mac, pushed to the Hub every 5 min)

struct Forecast: Codable, Equatable {
    struct Range: Codable, Equatable {
        var median: Double; var lo: Double; var hi: Double
        enum CodingKeys: String, CodingKey { case median = "median_min", lo = "lo_min", hi = "hi_min" }
    }
    var available: Bool?
    var stale: Bool?
    var computedAt: Date?
    var hazard15m: Double?               // P(a focus block starts in the next 15 min); null while in a block
    var blockLength: Range?              // current block, or one starting now
    var deepWorkMinutesToday: Int?
    var deskMinutes: Int?                // part of deep work at the desk (radar present)
    var awayMinutes: Int?                // part away from the desk (Mac shows a person at the keyboard)
    var inBlock: Bool?

    enum CodingKeys: String, CodingKey {
        case available, stale
        case computedAt = "computed_at"
        case hazard15m = "hazard_15m"
        case blockLength = "block_length"
        case deepWorkMinutesToday = "deep_work_minutes_today"
        case deskMinutes = "desk_minutes", awayMinutes = "away_minutes"
        case inBlock = "in_block"
    }
}

struct Deadline: Codable, Equatable, Identifiable {
    var title: String
    var due: Date
    var course: String?
    var id: String { title + due.description }
}

// MARK: Health upload (POST /api/health/ingest)

struct HealthSampleDTO: Codable, Equatable {
    var uuid: String
    var type: String
    var start: Date
    var end: Date
    var value: Double
    var unit: String
    var source: String?
}

struct HealthIngestResult: Codable, Equatable {
    var received: Int
    var inserted: Int
    var duplicates: Int
}

/// A point on a local (HealthKit) or Hub chart.
struct ChartPoint: Identifiable, Equatable {
    var date: Date
    var value: Double
    var id: Date { date }
}

// MARK: Insights (GET /api/desk/history, /api/desk/sessions; computed on the Mac by tools/desk_history.py)

struct DeskDay: Codable, Equatable, Identifiable {
    var date: String                    // YYYY-MM-DD (day = 04:00-04:00)
    var presentMinutes: Double?
    var focusedMinutes: Double?
    var source: String                  // radar | radar_artefact | no_radar
    var sessions: Int?
    var id: String { date }
    var day: Date { Day.date(date) ?? .distantPast }
    enum CodingKeys: String, CodingKey {
        case date, source, sessions
        case presentMinutes = "present_minutes"
        case focusedMinutes = "focused_minutes"
    }
}
struct DeskHistory: Codable { var days: [DeskDay] }

struct CompletedTask: Codable, Equatable, Hashable {
    var title: String
    var completedAt: Date?
    var source: String?
    enum CodingKeys: String, CodingKey { case title, source; case completedAt = "completed_at" }
}

struct DeskSession: Codable, Equatable, Identifiable {
    var start: Date
    var end: Date
    var minutes: Double
    var focusScore: Double?
    var components: [String: Double?]
    var missing: [String]
    var tasksCompleted: [CompletedTask]?    // nil = before task tracking began
    var id: Date { start }
    enum CodingKeys: String, CodingKey {
        case start, end, minutes, components, missing
        case focusScore = "focus_score"
        case tasksCompleted = "tasks_completed"
    }

    /// The score's parts, in the same order and weights as tools/desk_history.py.
    static let parts: [(key: String, name: String, weight: Double, explain: String)] = [
        ("working_share", "Working on the Mac", 0.45, "share of logged minutes the Mac was in use for work"),
        ("switches", "Few app switches", 0.20, "1 − (app-category changes per hour ÷ 20)"),
        ("interruptions", "Few interruptions", 0.15, "1 − (times you left and came back per hour ÷ 4)"),
        ("stillness", "Stillness", 0.20, "share of radar frames that saw you sitting still"),
    ]
}
struct DeskSessions: Codable { var sessions: [DeskSession] }
