import Foundation
import Security

public enum KeychainWrite {
    public static func save(update: () -> OSStatus, insert: () -> OSStatus) -> Bool {
        let status = update()
        if status == errSecItemNotFound { return insert() == errSecSuccess }
        return status == errSecSuccess
    }
}

/// API keys live in the login Keychain as generic passwords (account = the env var name). They are never read back
/// into the UI, only "Saved in Keychain", and never written to files.
/// `OPENDIVE_KEYCHAIN_SERVICE` points tests at a throwaway service.
public enum KeychainStore {
    public static var service = ProcessInfo.processInfo.environment["OPENDIVE_KEYCHAIN_SERVICE"] ?? "app.opendive.mac"

    /// When the user chooses fresh entries, never look up or modify the
    /// external importer's items, even before saving.
    static func serviceName(for account: String, base: String, direct: Bool) -> String {
        if direct && (account == "DEEPGRAM_API_KEY" || account == "ANTHROPIC_API_KEY") {
            return base + ".direct"
        }
        return base
    }

    private static func query(for account: String) -> [String: Any] {
        let direct = service == "app.opendive.mac" && UserDefaults.standard.bool(forKey: "directProviderKeys")
        return [kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: serviceName(for: account, base: service, direct: direct),
                kSecAttrAccount as String: account]
    }

    @discardableResult
    public static func save(_ value: String, account: String) -> Bool {
        let query = query(for: account)
        let attributes: [String: Any] = [kSecValueData as String: Data(value.utf8),
                                         kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlocked]
        return KeychainWrite.save(
            update: { SecItemUpdate(query as CFDictionary, attributes as CFDictionary) },
            insert: { SecItemAdd(query.merging(attributes) { _, new in new } as CFDictionary, nil) }
        )
    }

    /// Only for handing the key to the brain process the app starts; never shown in the UI.
    public static func read(account: String) -> String? {
        var q = query(for: account)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    public static func has(account: String) -> Bool {
        var q = query(for: account)
        q[kSecReturnAttributes as String] = true
        return SecItemCopyMatching(q as CFDictionary, nil) == errSecSuccess
    }

    @discardableResult
    public static func delete(account: String) -> Bool {
        SecItemDelete(query(for: account) as CFDictionary) == errSecSuccess
    }

    /// The keys for `accounts` that are saved, as env var name -> value.
    public static func keys(for accounts: [String], read: (String) -> String? = KeychainStore.read) -> [String: String] {
        var out: [String: String] = [:]
        for a in accounts { if let v = read(a), !v.isEmpty { out[a] = v } }
        return out
    }
}
