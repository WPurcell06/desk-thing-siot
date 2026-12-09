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

    enum CodingKeys: String, CodingKey {
        case id, title, notes, tags, deadline, source, when, status, priority, order, deleted
        case sourceRef = "source_ref"
        case estimateMin = "estimate_min"
        case createdAt = "created_at"
        case completedAt = "completed_at"
    }

    /// Due day as "YYYY-MM-DD" (the server may send a full timestamp).
    var due: String? { deadline.map { String($0.prefix(10)) } }
    var deadlineDate: Date? { due.flatMap(Day.date) }
    var isDone: Bool { status == "completed" }
    /// Tasks made in this app are editable; deadlines from Canvas, post-its, Granola etc. are shown read-only.
    var isEditable: Bool { (source ?? "app") == "app" }
    var sourceLabel: String {
        if let r = sourceRef, r.hasPrefix("canvas") { return "Canvas" }
        if let r = sourceRef, r.hasPrefix("postit") { return "Post-it" }
        return ["things": "Things", "granola": "Granola", "alexa": "Alexa", "app": "Desk Thing", "api": "Hub"][source ?? "app"] ?? (source ?? "")
    }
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
    var inBlock: Bool?

    enum CodingKeys: String, CodingKey {
        case available, stale
        case computedAt = "computed_at"
        case hazard15m = "hazard_15m"
        case blockLength = "block_length"
        case deepWorkMinutesToday = "deep_work_minutes_today"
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
