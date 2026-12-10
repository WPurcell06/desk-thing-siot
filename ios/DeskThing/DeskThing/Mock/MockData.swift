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
        forecast = Forecast(available: true, stale: false, computedAt: n, hazard15m: 0.34,
                            blockLength: .init(median: 40, lo: 25, hi: 62), deepWorkMinutesToday: 135, inBlock: false)
        forecastMissing = false
        deskDays = (0..<24).map { i -> DeskDay in
            let date = Day.string(n.addingTimeInterval(Double(i - 23) * 86400))
            if [3, 4, 5, 19].contains(i) { return DeskDay(date: date, presentMinutes: nil, focusedMinutes: nil, source: "radar_artefact", sessions: nil) }
            let p: Double = 300 + 220 * sin(Double(i) / 3) + Double((i * 37) % 90)
            return DeskDay(date: date, presentMinutes: max(20, p), focusedMinutes: max(10, p * 0.55), source: "radar", sessions: 3 + i % 6)
        }
        let start0 = Calendar.current.startOfDay(for: n).addingTimeInterval(9 * 3600)
        deskSessions = [(0.0, 95.0, 82.0), (110, 40, 64), (170, 70, 91), (300, 25, 48)].map { (o, m, sc) -> DeskSession in
            let s = start0.addingTimeInterval(o * 60)
            return DeskSession(start: s, end: s.addingTimeInterval(m * 60), minutes: m, focusScore: sc,
                               components: ["working_share": sc / 100, "switches": 0.8, "interruptions": 0.75, "stillness": sc > 60 ? 0.9 : nil],
                               missing: sc > 60 ? [] : ["stillness"],
                               tasksCompleted: o == 0 ? [CompletedTask(title: "Calibrate the breathing filter", completedAt: s.addingTimeInterval(3000), source: "app")] : [])
        }.reversed()
        let d: (Int) -> String = { Day.string(n.addingTimeInterval(Double($0) * 86400)) }
        tasks = TaskStore(persist: false)
        tasks.replaceAll([
            Todo(id: "m1", title: "Write the Software section", notes: "Architecture, data flow, focus score", tags: ["SIOT"],
                 deadline: d(0), source: "app", status: "open", priority: 3, estimateMin: 45, createdAt: mins(-300)),
            Todo(id: "m2", title: "Film the demo video", notes: nil, tags: ["SIOT"], deadline: d(0), source: "app",
                 status: "open", priority: 2, estimateMin: 30, createdAt: mins(-200)),
            Todo(id: "m3", title: "SIOT Coursework Submission", notes: nil, tags: ["SIOT"], deadline: d(1), source: "api",
                 sourceRef: "canvas:siot", status: "open", priority: 3, createdAt: mins(-900)),
            Todo(id: "m4", title: "Email lab about the radar mount", notes: nil, tags: [], deadline: d(3), source: "app",
                 status: "open", priority: 1, estimateMin: 10, createdAt: mins(-100)),
            Todo(id: "m5", title: "Buy more post-its", notes: nil, tags: [], deadline: nil, source: "api",
                 sourceRef: "postit:2026-12-08", status: "open", priority: 0, createdAt: mins(-1000)),
            Todo(id: "m6", title: "Read the ML paper", notes: nil, tags: [], deadline: nil, source: "app",
                 status: "open", priority: 1, estimateMin: 60, createdAt: mins(-50)),
            Todo(id: "m7", title: "Calibrate the breathing filter", notes: nil, tags: [], deadline: d(0), source: "app",
                 status: "completed", priority: 2, estimateMin: 20, createdAt: mins(-400), completedAt: mins(-90)),
        ])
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
