import EventKit
import Foundation

/// EventKit on the phone. Reads events for the Calendar tab and pushes today .. +7 days to the Hub
/// (PUT /api/calendar/events: titles, times, calendar name, location, attendee count) for the desk kiosk.
@MainActor
final class CalendarService {
    static let shared = CalendarService()
    let store = EKEventStore()

    var hasAccess: Bool { EKEventStore.authorizationStatus(for: .event) == .fullAccess }

    func requestAccess() async -> Bool {
        if hasAccess { return true }
        return (try? await store.requestFullAccessToEvents()) ?? false
    }

    func events(from start: Date, to end: Date) -> [EKEvent] {
        guard hasAccess else { return [] }
        return store.events(matching: store.predicateForEvents(withStart: start, end: end, calendars: nil))
            .sorted { $0.startDate < $1.startDate }
    }

    static func eventID(_ e: EKEvent) -> String {
        // occurrence date keeps each instance of a repeating event distinct
        "\(e.calendarItemExternalIdentifier ?? e.eventIdentifier ?? UUID().uuidString)@\(ISODate.string(e.occurrenceDate ?? e.startDate))"
    }

    /// Push today .. +7 days. Returns a short status line.
    @discardableResult
    func push(_ client: HubClient?) async -> String {
        guard let client else { return HubError.notConfigured.localizedDescription }
        guard hasAccess else { return "Calendar access is off." }
        let start = Calendar.current.startOfDay(for: Date())
        let end = Calendar.current.date(byAdding: .day, value: 8, to: start)!
        let list = events(from: start, to: end).map { e in
            CalendarEventDTO(event_id: Self.eventID(e), calendar: e.calendar?.title ?? "", title: e.title ?? "",
                             start: e.startDate, end: e.endDate, all_day: e.isAllDay, location: e.location ?? "",
                             attendees: e.attendees?.count ?? 0)
        }
        do {
            let r = try await client.putCalendar(CalendarPutDTO(window_start: start, window_end: end, events: list))
            UserDefaults.standard.set(Date(), forKey: "lastCalendarPush")
            return "Sent \(r.received) events (\(r.changed) changed, \(r.removed) removed)."
        } catch {
            return error.localizedDescription
        }
    }
}

struct CalendarEventDTO: Encodable {
    var event_id: String, calendar: String, title: String, start: Date, end: Date, all_day: Bool, location: String, attendees: Int
}
struct CalendarPutDTO: Encodable { var window_start: Date; var window_end: Date; var events: [CalendarEventDTO] }
struct CalendarPutResult: Decodable { var received: Int; var changed: Int; var removed: Int }

extension HubClient {
    func putCalendar(_ body: CalendarPutDTO) async throws -> CalendarPutResult {
        try await send(CalendarPutResult.self, "PUT", "/api/calendar/events", body: try JSONEncoder.hub.encode(body))
    }
}
