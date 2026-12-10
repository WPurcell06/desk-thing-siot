import Foundation

/// ISO 8601 times as the server sends them: "2026-12-09T20:10:00+00:00", or with microseconds.
enum ISODate {
    private static let plain: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; return f
    }()

    static func parse(_ text: String) -> Date? {
        // drop fractional seconds (Python sends six digits) so one formatter reads every variant
        let trimmed = text.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)
        if let d = plain.date(from: trimmed) { return d }
        // naive times from Mongo are UTC
        return plain.date(from: trimmed + "Z") ?? Day.date(text)
    }

    static func string(_ d: Date) -> String { plain.string(from: d) }
}

/// Calendar days ("YYYY-MM-DD") in Europe/London, the Hub's day.
enum Day {
    static var calendar: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "Europe/London") ?? .current
        return c
    }

    static func date(_ day: String) -> Date? {
        let p = day.split(separator: "-").compactMap { Int($0) }
        guard p.count == 3 else { return nil }
        return calendar.date(from: DateComponents(year: p[0], month: p[1], day: p[2], hour: 12))
    }

    static func string(_ d: Date) -> String {
        let c = calendar.dateComponents([.year, .month, .day], from: d)
        return String(format: "%04d-%02d-%02d", c.year!, c.month!, c.day!)
    }

    static var today: String { string(Date()) }
}

extension JSONDecoder {
    static let hub: JSONDecoder = {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .custom { dec in
            let s = try dec.singleValueContainer().decode(String.self)
            guard let date = ISODate.parse(s) else {
                throw DecodingError.dataCorrupted(.init(codingPath: dec.codingPath, debugDescription: "bad date \(s)"))
            }
            return date
        }
        return d
    }()
}

extension JSONEncoder {
    static let hub: JSONEncoder = {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .custom { date, enc in
            var c = enc.singleValueContainer(); try c.encode(ISODate.string(date))
        }
        return e
    }()
}
