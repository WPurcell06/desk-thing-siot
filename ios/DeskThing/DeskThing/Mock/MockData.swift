import Foundation

/// Sample data for previews, demo mode and screenshots. The app labels it "Sample data" wherever it shows.
extension AppModel {
    func loadMock() {
        let n = Date()
        let mins: (Double) -> Date = { n.addingTimeInterval($0 * 60) }
        now = NowResponse(
            desk: DeskState(state: "present", since: mins(-42), lastFrameAt: mins(-0.1), distanceCm: 64),
            now: [Todo(id: "t1", title: "Write the Software section of the report", notes: nil, tags: ["SIOT"],
                       deadline: nil, source: "things", when: When(kind: "context", date: nil))],
            lamp: Lamp(on: true, brightness: 70, available: true))
        forecast = Forecast(blockStartP15: 0.34,
                            blockLengthMin: .init(median: 40, lo: 25, hi: 62),
                            deepWorkMinutesToday: 135, inBlock: true, deadlines: nil)
        forecastMissing = false
        deadlines = [
            Deadline(title: "SIOT coursework report", due: mins(60 * 20), course: "SIOT"),
            Deadline(title: "Machine Learning problem sheet 4", due: mins(60 * 24 * 3), course: "ML"),
            Deadline(title: "Design Engineering portfolio", due: mins(60 * 24 * 8), course: "DE"),
        ]
        vitals = Vitals(breath: BreathReading(at: mins(-0.2), rateBpm: 14.2, quality: 0.81, accepted: true, reason: nil, presenceFrac: 1),
                        hr: HRReading(at: mins(-0.1), bpm: 68))
        vitalsMissing = false
        breathSeries = (0..<36).map { i -> BreathReading in
            let t = Double(i)
            let wobble: Double = sin(t / 4) * 1.4
            let bump: Double = i % 5 == 0 ? 0.6 : 0
            let at: Date = mins(-60 + t * 10 / 6)
            return BreathReading(at: at, rateBpm: 13.5 + wobble + bump, quality: 0.8,
                                 accepted: i % 9 != 4, reason: nil, presenceFrac: 1)
        }
        hrSeries = (0..<60).map { i -> HRReading in
            let wave: Double = sin(Double(i) / 7) * 5
            return HRReading(at: mins(Double(i) - 60), bpm: 66 + wave + Double(i % 4))
        }
        let day: (Int) -> Date = { Calendar.current.startOfDay(for: n.addingTimeInterval(Double($0) * 86400)) }
        heartRate = (0..<24).map { h -> ChartPoint in
            let phase: Double = Double(h - 6) / 24 * Double.pi * 2
            let day: Double = 22 * max(0, sin(phase))
            return ChartPoint(date: n.addingTimeInterval(Double(h - 24) * 3600), value: 58 + day + Double(h % 3) * 2)
        }
        hrv = (0..<14).map { ChartPoint(date: day($0 - 13), value: 52 + sin(Double($0) / 2) * 9 + Double($0 % 3) * 3) }
        restingHR = (0..<14).map { ChartPoint(date: day($0 - 13), value: 59 + cos(Double($0) / 3) * 2.5) }
        sleep = (0..<14).map { ChartPoint(date: day($0 - 13), value: 6.1 + sin(Double($0) / 1.7) * 1.2) }
        steps = (0..<7).map { ChartPoint(date: day($0 - 6), value: 6200 + Double(($0 * 2731) % 5000)) }
        healthError = nil
        todayError = nil
        todayLoadedAt = n
    }

    static var preview: AppModel { AppModel(demo: true) }
}
