import Foundation
import HealthKit

/// Reads HealthKit for the Body charts, and uploads raw samples to the Hub (POST /api/health/ingest).
/// Upload uses one anchored query per type, so each sync only sends what is new since the last one;
/// the Hub also de-duplicates on the HealthKit sample UUID, so a re-send never stores anything twice.
final class HealthService {
    static let shared = HealthService()
    let store = HKHealthStore()

    static var isAvailable: Bool { HKHealthStore.isHealthDataAvailable() }

    static let bpm = HKUnit.count().unitDivided(by: .minute())
    static let ms = HKUnit.secondUnit(with: .milli)

    /// Quantity types uploaded to the Hub: (HealthKit type, Hub type name, unit, unit label).
    static let quantityTypes: [(HKQuantityTypeIdentifier, String, HKUnit, String)] = [
        (.heartRate, "heart_rate", bpm, "count/min"),
        (.heartRateVariabilitySDNN, "hrv_sdnn", ms, "ms"),
        (.restingHeartRate, "resting_heart_rate", bpm, "count/min"),
        (.respiratoryRate, "respiratory_rate", bpm, "count/min"),
        (.stepCount, "step_count", .count(), "count"),
    ]

    var readTypes: Set<HKObjectType> {
        var s = Set<HKObjectType>(Self.quantityTypes.map { HKQuantityType($0.0) })
        s.insert(HKCategoryType(.sleepAnalysis))
        return s
    }

    func requestAuthorization() async throws {
        try await store.requestAuthorization(toShare: [], read: readTypes)
    }

    // MARK: Charts

    /// One statistic per interval (average or sum) over the last `days`.
    func series(_ id: HKQuantityTypeIdentifier, unit: HKUnit, days: Int, interval: DateComponents,
                sum: Bool = false) async throws -> [ChartPoint] {
        let end = Date()
        let start = Calendar.current.date(byAdding: .day, value: -days, to: end)!
        let pred = HKSamplePredicate.quantitySample(type: HKQuantityType(id),
                                                    predicate: HKQuery.predicateForSamples(withStart: start, end: end))
        let q = HKStatisticsCollectionQueryDescriptor(predicate: pred, options: sum ? .cumulativeSum : .discreteAverage,
                                                      anchorDate: Calendar.current.startOfDay(for: end),
                                                      intervalComponents: interval)
        let result = try await q.result(for: store)
        return result.statistics().compactMap { s in
            let q = sum ? s.sumQuantity() : s.averageQuantity()
            return q.map { ChartPoint(date: s.startDate, value: $0.doubleValue(for: unit)) }
        }
    }

    /// Hours asleep per night (credited to the day you woke up) for the last `days`.
    func sleepHours(days: Int) async throws -> [ChartPoint] {
        let end = Date()
        let start = Calendar.current.date(byAdding: .day, value: -days, to: end)!
        let d = HKSampleQueryDescriptor(
            predicates: [.categorySample(type: HKCategoryType(.sleepAnalysis),
                                         predicate: HKQuery.predicateForSamples(withStart: start, end: end))],
            sortDescriptors: [SortDescriptor(\.startDate)])
        let samples = try await d.result(for: store)
        let asleep = Set(HKCategoryValueSleepAnalysis.allAsleepValues.map(\.rawValue))
        var byDay: [Date: Double] = [:]
        for s in samples where asleep.contains(s.value) {
            let day = Calendar.current.startOfDay(for: s.endDate)
            byDay[day, default: 0] += s.endDate.timeIntervalSince(s.startDate) / 3600
        }
        return byDay.map { ChartPoint(date: $0.key, value: $0.value) }.sorted { $0.date < $1.date }
    }

    // MARK: Upload

    private func anchorKey(_ name: String) -> String { "hk.anchor." + name }

    private func loadAnchor(_ name: String) -> HKQueryAnchor? {
        guard let data = UserDefaults.standard.data(forKey: anchorKey(name)) else { return nil }
        return try? NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: data)
    }

    private func saveAnchor(_ a: HKQueryAnchor, _ name: String) {
        if let data = try? NSKeyedArchiver.archivedData(withRootObject: a, requiringSecureCoding: true) {
            UserDefaults.standard.set(data, forKey: anchorKey(name))
        }
    }

    private static func sleepStage(_ v: Int) -> String {
        switch HKCategoryValueSleepAnalysis(rawValue: v) {
        case .inBed: return "in_bed"
        case .awake: return "awake"
        case .asleepCore: return "asleep_core"
        case .asleepDeep: return "asleep_deep"
        case .asleepREM: return "asleep_rem"
        default: return "asleep_unspecified"
        }
    }

    /// Upload the last 7 days (first time) or everything new since the last sync. Returns totals.
    func sync(to hub: HubClient, progress: @escaping (String) -> Void) async throws -> HealthIngestResult {
        let since = Calendar.current.date(byAdding: .day, value: -7, to: Date())!
        let window = HKQuery.predicateForSamples(withStart: since, end: nil)
        var total = HealthIngestResult(received: 0, inserted: 0, duplicates: 0)

        var jobs: [(String, HKSampleType, (HKSample) -> HealthSampleDTO?)] = Self.quantityTypes.map { id, name, unit, label in
            (name, HKQuantityType(id), { s in
                guard let q = s as? HKQuantitySample else { return nil }
                return HealthSampleDTO(uuid: s.uuid.uuidString, type: name, start: s.startDate, end: s.endDate,
                                       value: q.quantity.doubleValue(for: unit), unit: label,
                                       source: s.sourceRevision.source.name)
            })
        }
        jobs.append(("sleep", HKCategoryType(.sleepAnalysis), { s in
            guard let c = s as? HKCategorySample else { return nil }
            return HealthSampleDTO(uuid: s.uuid.uuidString, type: "sleep_" + Self.sleepStage(c.value), start: s.startDate,
                                   end: s.endDate, value: s.endDate.timeIntervalSince(s.startDate) / 60, unit: "min",
                                   source: s.sourceRevision.source.name)
        }))

        for (name, type, map) in jobs {
            progress("Reading \(name.replacingOccurrences(of: "_", with: " "))…")
            let q = HKAnchoredObjectQueryDescriptor(predicates: [.sample(type: type, predicate: window)],
                                                    anchor: loadAnchor(name))
            let r = try await q.result(for: store)
            let dtos = r.addedSamples.compactMap(map)
            var sent = 0
            for chunk in stride(from: 0, to: dtos.count, by: 2000).map({ Array(dtos[$0..<min($0 + 2000, dtos.count)]) }) {
                progress("Sending \(name.replacingOccurrences(of: "_", with: " ")) (\(sent + chunk.count)/\(dtos.count))…")
                let res = try await hub.ingest(chunk)
                total.received += res.received; total.inserted += res.inserted; total.duplicates += res.duplicates
                sent += chunk.count
            }
            saveAnchor(r.newAnchor, name)   // only after every chunk of this type reached the Hub
        }
        return total
    }

    func resetAnchors() {
        for (_, name, _, _) in Self.quantityTypes { UserDefaults.standard.removeObject(forKey: anchorKey(name)) }
        UserDefaults.standard.removeObject(forKey: anchorKey("sleep"))
    }
}
