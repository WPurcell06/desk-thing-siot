import Foundation

enum HubError: Error, LocalizedError {
    case notConfigured
    case unreachable(String)
    case http(status: Int, message: String)
    case decoding(String)

    var errorDescription: String? {
        switch self {
        case .notConfigured: return "Add your Hub in Settings."
        case .unreachable(let why): return "Can't reach the Hub (\(why))."
        case .http(401, _): return "The Hub didn't accept the token. Check it in Settings."
        case .http(403, _): return "Refused (403). Check the Cloudflare Access id and secret in Settings."
        case .http(let s, let m): return m.isEmpty ? "The Hub said \(s)." : "The Hub said \(s): \(m)"
        case .decoding(let why): return "Unexpected reply from the Hub (\(why))."
        }
    }

    var isNotFound: Bool { if case .http(404, _) = self { return true }; return false }
}

/// async/await client for the Hub API. Every request carries `Authorization: Bearer <token>`, plus the
/// Cloudflare Access service-token headers when they are set (needed on the public tunnel hostname).
struct HubClient: Sendable {
    let config: HubConfig
    var session: URLSession = .shared

    private struct ErrorBody: Decodable { struct E: Decodable { var message: String? }; var error: E }

    func request(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil) -> URLRequest {
        var c = URLComponents(url: config.baseURL, resolvingAgainstBaseURL: false)!
        c.path = (c.path.hasSuffix("/") ? String(c.path.dropLast()) : c.path) + path
        if !query.isEmpty { c.queryItems = query }
        var r = URLRequest(url: c.url!)
        r.httpMethod = method
        r.timeoutInterval = 15
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        r.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        if !config.accessClientId.isEmpty {
            r.setValue(config.accessClientId, forHTTPHeaderField: "CF-Access-Client-Id")
            r.setValue(config.accessClientSecret, forHTTPHeaderField: "CF-Access-Client-Secret")
        }
        if let body {
            r.httpBody = body
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return r
    }

    func send<T: Decodable>(_ type: T.Type, _ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil) async throws -> T {
        let data: Data, response: URLResponse
        do {
            (data, response) = try await session.data(for: request(method, path, query: query, body: body))
        } catch {
            throw HubError.unreachable(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else { throw HubError.unreachable("no HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let msg = (try? JSONDecoder().decode(ErrorBody.self, from: data))?.error.message ?? ""
            throw HubError.http(status: http.statusCode, message: msg)
        }
        do { return try JSONDecoder.hub.decode(T.self, from: data) } catch { throw HubError.decoding(String(describing: error)) }
    }

    // MARK: Routes

    func now() async throws -> NowResponse { try await send(NowResponse.self, "GET", "/api/now") }
    func desk() async throws -> DeskState { try await send(DeskState.self, "GET", "/api/desk") }
    func todos(view: String) async throws -> GroupedResponse {
        try await send(GroupedResponse.self, "GET", "/api/todos", query: [.init(name: "view", value: view)])
    }
    func vitals() async throws -> Vitals { try await send(Vitals.self, "GET", "/api/vitals") }
    func breathSeries(minutes: Int) async throws -> [BreathReading] {
        try await send(BreathSeries.self, "GET", "/api/vitals/series",
                       query: [.init(name: "signal", value: "breath"), .init(name: "minutes", value: String(minutes))]).points
    }
    func hrSeries(minutes: Int) async throws -> [HRReading] {
        try await send(HRSeries.self, "GET", "/api/vitals/series",
                       query: [.init(name: "signal", value: "hr"), .init(name: "minutes", value: String(minutes))]).points
    }
    func forecast() async throws -> Forecast { try await send(Forecast.self, "GET", "/api/forecast") }
    func ingest(_ samples: [HealthSampleDTO]) async throws -> HealthIngestResult {
        struct Body: Encodable { var samples: [HealthSampleDTO] }
        return try await send(HealthIngestResult.self, "POST", "/api/health/ingest", body: try JSONEncoder.hub.encode(Body(samples: samples)))
    }
}

// MARK: Tasks

struct SyncResponse: Decodable {
    var cursor: Int
    var todos: [Todo]
}

extension HubClient {
    func sync(since: Int) async throws -> SyncResponse {
        try await send(SyncResponse.self, "GET", "/api/sync", query: [.init(name: "since", value: String(since))])
    }
    /// Create or replace a to-do (idempotent: the id is made on the phone, so a retry is the same to-do).
    func upsert(_ t: Todo) async throws -> Todo {
        try await send(Todo.self, "POST", "/api/todos", body: try JSONEncoder.hub.encode(TodoUpsert(t)))
    }
    func deleteTodo(id: String) async throws {
        do { _ = try await send(Todo.self, "DELETE", "/api/todos/\(id)") }
        catch let e as HubError where e.isNotFound { }   // already gone
    }
}

/// Body of POST /api/todos: only the fields the server accepts.
struct TodoUpsert: Encodable {
    var id: String, title: String, notes: String, tags: [String], when: When, deadline: String?
    var status: String, order: Double, source: String, source_ref: String?, priority: Int, estimate_min: Int?
    var checklist: [ChecklistItem]          // sent back as-is: the upsert replaces the whole to-do
    init(_ t: Todo) {
        checklist = t.checklist ?? []
        id = t.id; title = t.title; notes = t.notes ?? ""; tags = t.tags ?? []; when = t.when ?? When(kind: "none")
        deadline = t.deadline; status = t.status ?? "open"; order = t.order ?? 0; source = t.source ?? "app"
        source_ref = t.sourceRef; priority = t.priority ?? 0; estimate_min = t.estimateMin
    }
}

extension HubClient {
    func deskHistory(from: String, to: String) async throws -> [DeskDay] {
        try await send(DeskHistory.self, "GET", "/api/desk/history", query: [.init(name: "from", value: from), .init(name: "to", value: to)]).days
    }
    func deskSessions(from: String, to: String) async throws -> [DeskSession] {
        try await send(DeskSessions.self, "GET", "/api/desk/sessions", query: [.init(name: "from", value: from), .init(name: "to", value: to)]).sessions
    }
}

// MARK: Meeting links (GET /api/meetings: title, times, URL only)

struct MeetingLink: Decodable, Equatable {
    var meetingId: String
    var title: String
    var start: Date
    var end: Date?
    var url: URL
    enum CodingKeys: String, CodingKey { case title, start, end, url; case meetingId = "meeting_id" }
}
private struct MeetingsResponse: Decodable { var meetings: [MeetingLink] }

extension HubClient {
    func meetings(from: Date, to: Date) async throws -> [MeetingLink] {
        try await send(MeetingsResponse.self, "GET", "/api/meetings",
                       query: [.init(name: "from", value: ISODate.string(from)), .init(name: "to", value: ISODate.string(to))]).meetings
    }
}
