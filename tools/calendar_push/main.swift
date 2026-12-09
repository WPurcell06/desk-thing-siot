// desk-calendar-push: reads the Mac's calendars (EventKit) and PUTs today .. +7 days to the Hub's /api/calendar/events.
// Only titles, times, calendar name, location and attendee count leave the Mac (the Hub route's fields). Runs every
// 5 min from launchd (uk.wpurcell.desk-calendar.plist). Needs Calendar access once (macOS asks on first run).
//   desk-calendar-push            fetch and PUT
//   desk-calendar-push --dry-run  fetch and print the count only
import EventKit
import Foundation

let dryRun = CommandLine.arguments.contains("--dry-run")
let store = EKEventStore()
let sem = DispatchSemaphore(value: 0)
var granted = false
store.requestFullAccessToEvents { ok, err in
    granted = ok
    if let err { FileHandle.standardError.write("calendar access error: \(err)\n".data(using: .utf8)!) }
    sem.signal()
}
sem.wait()
guard granted else { print("no calendar access (System Settings > Privacy & Security > Calendars)"); exit(2) }

let cal = Calendar.current
let start = cal.startOfDay(for: Date())
let end = cal.date(byAdding: .day, value: 8, to: start)!
let events = store.events(matching: store.predicateForEvents(withStart: start, end: end, calendars: nil))
let iso = ISO8601DateFormatter()

let payload: [[String: Any]] = events.map { e in
    // occurrenceDate keeps recurring events distinct
    let id = "\(e.calendarItemExternalIdentifier ?? e.eventIdentifier ?? UUID().uuidString)@\(iso.string(from: e.occurrenceDate ?? e.startDate))"
    return ["event_id": id, "calendar": e.calendar?.title ?? "", "title": e.title ?? "",
            "start": iso.string(from: e.startDate), "end": iso.string(from: e.endDate),
            "all_day": e.isAllDay, "location": e.location ?? "", "attendees": e.attendees?.count ?? 0]
}
print("\(payload.count) events \(iso.string(from: start)) .. \(iso.string(from: end))")
if dryRun { exit(0) }

let hub = ProcessInfo.processInfo.environment["HUB_URL"] ?? "http://nas.local:8787"
let tokPath = (NSHomeDirectory() as NSString).appendingPathComponent(".config/gsd/tokens/mac-agent")
guard let tok = try? String(contentsOfFile: tokPath, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines) else {
    print("no mac-agent token"); exit(3)
}
var req = URLRequest(url: URL(string: hub + "/api/calendar/events")!)
req.httpMethod = "PUT"
req.setValue("Bearer " + tok, forHTTPHeaderField: "Authorization")
req.setValue("application/json", forHTTPHeaderField: "Content-Type")
req.httpBody = try! JSONSerialization.data(withJSONObject: ["window_start": iso.string(from: start), "window_end": iso.string(from: end), "events": payload])
var code = 0
URLSession.shared.dataTask(with: req) { data, resp, err in
    code = (resp as? HTTPURLResponse)?.statusCode ?? -1
    print("PUT /api/calendar/events -> \(code) \(data.map { String(decoding: $0, as: UTF8.self) } ?? String(describing: err))")
    sem.signal()
}.resume()
sem.wait()
exit(code == 200 ? 0 : 1)
