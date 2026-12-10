import Foundation
import Security

/// Where the Hub is and how to sign in. All four values live in the Keychain.
struct HubConfig: Equatable, Sendable {
    var baseURL: URL
    var token: String
    var accessClientId: String
    var accessClientSecret: String

    /// Accepts "https://gsd.example.uk", a trailing slash or ".../api"; routes add "/api".
    static func normalisedBaseURL(_ text: String) -> URL? {
        var s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        while s.hasSuffix("/") { s.removeLast() }
        if s.hasSuffix("/api") { s.removeLast(4) }
        guard !s.isEmpty, let url = URL(string: s), let scheme = url.scheme?.lowercased(),
              ["http", "https"].contains(scheme), url.host != nil else { return nil }
        return url
    }
}

enum Keychain {
    private static let service = "uk.wpurcell.deskthing"

    enum Key: String, CaseIterable {
        case baseURL = "base_url"
        case token = "bearer_token"
        case accessClientId = "cf_access_client_id"
        case accessClientSecret = "cf_access_client_secret"
    }

    static func read(_ key: Key) -> String {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: key.rawValue, kSecReturnData as String: true,
                                kSecMatchLimit as String: kSecMatchLimitOne]
        var item: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &item) == errSecSuccess, let data = item as? Data else { return "" }
        return String(decoding: data, as: UTF8.self)
    }

    @discardableResult
    static func write(_ value: String, for key: Key) -> Bool {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                   kSecAttrAccount as String: key.rawValue]
        SecItemDelete(base as CFDictionary)
        if value.isEmpty { return true }
        var add = base
        add[kSecValueData as String] = Data(value.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }

    #if DEBUG
    /// Debug builds for the phone carry hub-seed.plist, made at build time from ~/.config/gsd on the Mac
    /// (the "Seed Hub credentials" script in project.yml). It fills an empty Keychain once.
    private static func seedFromBundleIfEmpty() {
        #if targetEnvironment(simulator)
        // Simulator screenshots: a seed placed in the app's Documents folder from the Mac (never in the bundle)
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first?.appendingPathComponent("hub-seed.plist")
        let seedURL = docs.flatMap { FileManager.default.fileExists(atPath: $0.path) ? $0 : nil }
        #else
        let seedURL = Bundle.main.url(forResource: "hub-seed", withExtension: "plist")
        #endif
        guard read(.baseURL).isEmpty,
              let url = seedURL,
              let seed = NSDictionary(contentsOf: url) as? [String: String] else { return }
        let keys: [(String, Key)] = [("baseURL", .baseURL), ("token", .token),
                                     ("accessClientId", .accessClientId), ("accessClientSecret", .accessClientSecret)]
        for (name, key) in keys { if let v = seed[name], !v.isEmpty { write(v, for: key) } }
    }
    #endif

    static func loadConfig() -> HubConfig? {
        #if DEBUG
        seedFromBundleIfEmpty()
        #endif
        guard let url = HubConfig.normalisedBaseURL(read(.baseURL)) else { return nil }
        return HubConfig(baseURL: url, token: read(.token), accessClientId: read(.accessClientId),
                         accessClientSecret: read(.accessClientSecret))
    }

    static func save(_ c: HubConfig) {
        write(c.baseURL.absoluteString, for: .baseURL)
        write(c.token, for: .token)
        write(c.accessClientId, for: .accessClientId)
        write(c.accessClientSecret, for: .accessClientSecret)
    }
}
